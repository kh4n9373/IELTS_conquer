"""Async PostgreSQL repository for Class Chat messages, channels, reads, attachments, and reactions."""

import logging
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
from fastapi.concurrency import run_in_threadpool
from psycopg import sql as psql

from npa_api.classroom.domain.files import detect_file_type, sanitize_filename
from npa_api.shared.application.files import FileStore
from npa_api.shared.domain.errors import DomainError
from npa_api.shared.domain.identity import Identity

from .ai import ChatContextMessage
from .db import AsyncConn, AsyncPool, with_async_identity
from .protocol import (
    AI_CONTEXT_LIMIT,
    ALLOWED_REACTIONS,
    MAX_ATTACHMENTS_PER_MESSAGE,
    MAX_MESSAGE_BODY_LEN,
    ChatError,
    sanitize_message_body,
    uuid7,
)

log = logging.getLogger("npa.chat.repo")
Row = dict[str, Any]


def _iso(val: Any) -> str | None:
    if isinstance(val, datetime):
        return val.isoformat()
    return str(val) if val is not None else None


async def _cleanup_storage_keys(store: FileStore | None, keys: list[str]) -> None:
    if store is None:
        return
    for key in keys:
        try:
            await run_in_threadpool(store.delete_object, key)
        except Exception:
            log.warning("Failed to delete chat attachment from storage: %s", key, exc_info=True)


async def _member_profiles_map(
    tx: AsyncConn, class_id: UUID
) -> dict[str, tuple[str, str, str | None]]:
    cur = await tx.execute(
        "select user_id, display_name, role, avatar_url from app.class_member_profiles(%s)",
        (class_id,),
    )
    rows = await cur.fetchall()
    return {
        str(r["user_id"]): (
            str(r["display_name"]),
            str(r["role"]),
            str(r["avatar_url"]) if r["avatar_url"] is not None else None,
        )
        for r in rows
    }


async def _hydrate_messages(
    tx: AsyncConn, class_id: UUID, rows: list[Row], viewer_id: UUID
) -> list[Row]:
    if not rows:
        return []
    msg_ids = [r["id"] for r in rows]
    profiles = await _member_profiles_map(tx, class_id)

    # Batch-fetch attachments
    att_cur = await tx.execute(
        """select ma.message_id, ma.file_id, ma.position,
                  cf.filename, cf.mime_type, cf.size_bytes
           from message_attachments ma
           join class_files cf on cf.id = ma.file_id
           where ma.message_id = any(%s)
           order by ma.position asc""",
        (msg_ids,),
    )
    att_by_msg: dict[UUID, list[Row]] = {}
    for a in await att_cur.fetchall():
        att_by_msg.setdefault(a["message_id"], []).append(
            {
                "fileId": str(a["file_id"]),
                "filename": str(a["filename"]),
                "mimeType": str(a["mime_type"]),
                "sizeBytes": int(a["size_bytes"]),
                "position": int(a["position"]),
            }
        )

    # Batch-fetch reactions
    react_cur = await tx.execute(
        """select message_id, emoji, count(*)::int as cnt,
                  bool_or(user_id = %s) as reacted_by_me
           from message_reactions
           where message_id = any(%s)
           group by message_id, emoji
           order by emoji asc""",
        (viewer_id, msg_ids),
    )
    react_by_msg: dict[UUID, list[Row]] = {}
    for rc in await react_cur.fetchall():
        react_by_msg.setdefault(rc["message_id"], []).append(
            {
                "emoji": str(rc["emoji"]),
                "count": int(rc["cnt"]),
                "reactedByMe": bool(rc["reacted_by_me"]),
            }
        )

    # Batch-fetch reply previews
    reply_ids = list({r["reply_to_id"] for r in rows if r["reply_to_id"] is not None})
    reply_map: dict[UUID, Row] = {}
    if reply_ids:
        rep_cur = await tx.execute(
            """select id, seq, sender_id, sender_kind, body, deleted_at
               from messages
               where id = any(%s)""",
            (reply_ids,),
        )
        for rep in await rep_cur.fetchall():
            rep_sender = str(rep["sender_id"]) if rep["sender_id"] else None
            rep_name = profiles.get(rep_sender, ("", "", None))[0] if rep_sender else "AI"
            reply_map[rep["id"]] = {
                "id": str(rep["id"]),
                "seq": int(rep["seq"]),
                "senderId": rep_sender,
                "senderName": rep_name,
                "body": "" if rep["deleted_at"] is not None else str(rep["body"])[:200],
                "deletedAt": _iso(rep["deleted_at"]),
            }

    result: list[Row] = []
    for r in rows:
        sender_id_str = str(r["sender_id"]) if r["sender_id"] else None
        sender_name, sender_role, sender_avatar_url = (
            profiles.get(sender_id_str, ("", "", None))
            if sender_id_str
            else ("Trợ lý AI", "ai", None)
        )
        result.append(
            {
                "id": str(r["id"]),
                "channelId": str(r["channel_id"]),
                "senderId": sender_id_str,
                "senderKind": str(r["sender_kind"]),
                "senderName": sender_name,
                "senderRole": sender_role,
                "senderAvatarUrl": sender_avatar_url,
                "clientMsgId": str(r["client_msg_id"]) if r["client_msg_id"] else None,
                "seq": int(r["seq"]),
                "body": "" if r["deleted_at"] is not None else str(r["body"]),
                "replyToId": str(r["reply_to_id"]) if r["reply_to_id"] else None,
                "replyTo": reply_map.get(r["reply_to_id"]) if r["reply_to_id"] else None,
                "isPinned": bool(r["is_pinned"]),
                "editedAt": _iso(r["edited_at"]),
                "deletedAt": _iso(r["deleted_at"]),
                "createdAt": _iso(r["created_at"]),
                "attachments": att_by_msg.get(r["id"], []),
                "reactions": react_by_msg.get(r["id"], []),
            }
        )
    return result


async def list_user_channels(pool: AsyncPool, identity: Identity) -> list[Row]:
    async with with_async_identity(pool, identity) as tx:
        cur = await tx.execute(
            """select ch.id, ch.class_id, c.name as class_name, ch.slug, ch.name,
                      ch.is_default, ch.muted_for_students, ch.last_seq,
                      coalesce(cr.last_read_seq, 0) as last_read_seq,
                      c.status as class_status
               from channels ch
               join classes c on c.id = ch.class_id
               left join channel_reads cr
                 on cr.channel_id = ch.id and cr.user_id = app.user_id()
               order by ch.created_at asc"""
        )
        rows = await cur.fetchall()
    out: list[Row] = []
    for r in rows:
        last_seq = int(r["last_seq"])
        last_read = int(r["last_read_seq"])
        archived = r["class_status"] != "active"
        out.append(
            {
                "id": str(r["id"]),
                "classId": str(r["class_id"]),
                "className": str(r["class_name"]),
                "slug": str(r["slug"]),
                "name": str(r["name"]),
                "isDefault": bool(r["is_default"]),
                "mutedForStudents": bool(r["muted_for_students"]),
                "lastSeq": last_seq,
                "lastReadSeq": last_read,
                "unreadCount": max(0, last_seq - last_read),
                "archived": archived,
                "readOnly": archived,
            }
        )
    return out


async def mark_channel_read(
    pool: AsyncPool, identity: Identity, channel_id: UUID, last_read_seq: int
) -> Row:
    if last_read_seq < 0:
        raise ChatError("invalid_input", 400)
    async with with_async_identity(pool, identity) as tx:
        ch_cur = await tx.execute(
            "select id, last_seq from channels where id = %s",
            (channel_id,),
        )
        ch = await ch_cur.fetchone()
        if ch is None:
            raise ChatError("not_found", 404)
        channel_last_seq = int(ch["last_seq"])
        clamped = min(last_read_seq, channel_last_seq)
        cur = await tx.execute(
            """insert into channel_reads (channel_id, user_id, last_read_seq, updated_at)
               values (%s, app.user_id(), %s, now())
               on conflict (channel_id, user_id)
               do update set
                 last_read_seq = greatest(channel_reads.last_read_seq, excluded.last_read_seq),
                 updated_at = now()
               returning last_read_seq""",
            (channel_id, clamped),
        )
        [row] = await cur.fetchall()
        new_read = int(row["last_read_seq"])
    return {
        "channelId": str(channel_id),
        "lastReadSeq": new_read,
        "lastSeq": channel_last_seq,
        "unreadCount": max(0, channel_last_seq - new_read),
    }


async def list_messages(
    pool: AsyncPool,
    identity: Identity,
    channel_id: UUID,
    *,
    before_seq: int | None = None,
    after_seq: int | None = None,
    limit: int = 50,
    query: str | None = None,
) -> Row:
    if before_seq is not None and after_seq is not None:
        raise ChatError("invalid_input", 400)
    clamped_limit = max(1, min(limit, 100))
    fetch_limit = clamped_limit + 1
    q = (query or "").strip()

    async with with_async_identity(pool, identity) as tx:
        ch_cur = await tx.execute(
            "select id, class_id from channels where id = %s",
            (channel_id,),
        )
        ch = await ch_cur.fetchone()
        if ch is None:
            raise ChatError("not_found", 404)
        class_id: UUID = ch["class_id"]

        where: list[psql.Composable] = [psql.SQL("channel_id = %s")]
        params: list[Any] = [channel_id]
        if q:
            where.append(psql.SQL("deleted_at is null"))
            where.append(psql.SQL("search_tsv @@ plainto_tsquery('simple', %s)"))
            params.append(q)

        if after_seq is not None:
            where.append(psql.SQL("seq > %s"))
            params.append(after_seq)
            order_sql = psql.SQL("seq asc")
            reverse_after = False
        elif before_seq is not None:
            where.append(psql.SQL("seq < %s"))
            params.append(before_seq)
            order_sql = psql.SQL("seq desc")
            reverse_after = True
        else:
            order_sql = psql.SQL("seq desc")
            reverse_after = True

        params.append(fetch_limit)
        stmt = psql.SQL(
            "select id, channel_id, sender_id, sender_kind, client_msg_id, seq, body, "
            "reply_to_id, is_pinned, edited_at, deleted_at, created_at "
            "from messages where {} order by {} limit %s"
        ).format(psql.SQL(" and ").join(where), order_sql)
        cur = await tx.execute(stmt, tuple(params))
        rows = await cur.fetchall()
        has_more = len(rows) > clamped_limit
        rows = rows[:clamped_limit]
        if reverse_after:
            rows.reverse()

        hydrated = await _hydrate_messages(tx, class_id, rows, identity.user_id)
    return {"messages": hydrated, "hasMore": has_more}


async def create_message(
    pool: AsyncPool,
    identity: Identity,
    *,
    channel_id: UUID,
    client_msg_id: UUID | None,
    raw_body: Any,
    reply_to_id: UUID | None = None,
    attachment_ids: list[UUID] | None = None,
) -> tuple[Row, bool]:
    """Creates a message atomically. Returns `(message_dict, is_duplicate)`."""
    body = sanitize_message_body(raw_body)
    dedup_attachments: list[UUID] = []
    seen: set[UUID] = set()
    for fid in attachment_ids or []:
        if fid not in seen:
            seen.add(fid)
            dedup_attachments.append(fid)

    if len(dedup_attachments) > MAX_ATTACHMENTS_PER_MESSAGE:
        raise ChatError("too_many_attachments", 400)
    if not body and not dedup_attachments:
        raise ChatError("empty_message", 400)

    async with with_async_identity(pool, identity) as tx:
        ch_cur = await tx.execute(
            """select ch.id, ch.class_id, ch.muted_for_students, c.status,
                      app.is_class_teacher(ch.class_id) as is_teacher,
                      app.has_class_permission(ch.class_id, 'chat.announce') as can_announce
               from channels ch
               join classes c on c.id = ch.class_id
               where ch.id = %s""",
            (channel_id,),
        )
        ch = await ch_cur.fetchone()
        if ch is None:
            raise ChatError("not_found", 404)
        class_id: UUID = ch["class_id"]
        if ch["status"] != "active":
            raise ChatError("class_archived", 409)
        if ch["muted_for_students"] and not (ch["is_teacher"] or ch["can_announce"]):
            raise ChatError("channel_muted", 403)

        # Idempotency check BEFORE incrementing channels.last_seq.
        if client_msg_id is not None:
            dup_cur = await tx.execute(
                """select id, channel_id, sender_id, sender_kind, client_msg_id, seq, body,
                          reply_to_id, is_pinned, edited_at, deleted_at, created_at
                   from messages
                   where channel_id = %s and sender_id = app.user_id() and client_msg_id = %s""",
                (channel_id, client_msg_id),
            )
            existing = await dup_cur.fetchone()
            if existing is not None:
                [hydrated] = await _hydrate_messages(tx, class_id, [existing], identity.user_id)
                return hydrated, True

        # Validate reply target is in the same channel.
        if reply_to_id is not None:
            rep_cur = await tx.execute(
                "select id from messages where id = %s and channel_id = %s",
                (reply_to_id, channel_id),
            )
            if await rep_cur.fetchone() is None:
                raise ChatError("invalid_reply_target", 400)

        # Validate each attachment is an unattached `source = 'chat'` file uploaded by sender in this class.
        if dedup_attachments:
            att_cur = await tx.execute(
                """select id from class_files
                   where class_id = %s
                     and source = 'chat'
                     and uploader_id = app.user_id()
                     and id = any(%s)
                     and not exists (
                       select 1 from message_attachments ma where ma.file_id = class_files.id
                     )""",
                (class_id, dedup_attachments),
            )
            found_ids = {r["id"] for r in await att_cur.fetchall()}
            if len(found_ids) != len(dedup_attachments):
                raise ChatError("invalid_attachment", 400)

        # Atomic seq increment + insert inside a savepoint so a concurrent client_msg_id race
        # rolls back last_seq cleanly and returns the original message.
        await tx.execute("savepoint msg_insert")
        try:
            seq_cur = await tx.execute("select app.next_channel_seq(%s) as seq", (channel_id,))
            seq_row = await seq_cur.fetchone()
            if seq_row is None or seq_row["seq"] is None:
                raise ChatError("forbidden", 403)
            seq = int(seq_row["seq"])
            msg_id = uuid7()
            ins_cur = await tx.execute(
                """insert into messages
                     (id, channel_id, sender_id, sender_kind, client_msg_id, seq, body, reply_to_id)
                   values (%s, %s, app.user_id(), 'user', %s, %s, %s, %s)
                   returning id, channel_id, sender_id, sender_kind, client_msg_id, seq, body,
                             reply_to_id, is_pinned, edited_at, deleted_at, created_at""",
                (msg_id, channel_id, client_msg_id, seq, body, reply_to_id),
            )
            [created] = await ins_cur.fetchall()
            for pos, fid in enumerate(dedup_attachments):
                await tx.execute(
                    "insert into message_attachments (message_id, file_id, position) values (%s, %s, %s)",
                    (msg_id, fid, pos),
                )
            await tx.execute("release savepoint msg_insert")
        except psycopg.errors.UniqueViolation:
            await tx.execute("rollback to savepoint msg_insert")
            if client_msg_id is None:
                raise
            dup_cur = await tx.execute(
                """select id, channel_id, sender_id, sender_kind, client_msg_id, seq, body,
                          reply_to_id, is_pinned, edited_at, deleted_at, created_at
                   from messages
                   where channel_id = %s and sender_id = app.user_id() and client_msg_id = %s""",
                (channel_id, client_msg_id),
            )
            existing = await dup_cur.fetchone()
            if existing is None:
                raise
            [hydrated] = await _hydrate_messages(tx, class_id, [existing], identity.user_id)
            return hydrated, True

        [hydrated] = await _hydrate_messages(tx, class_id, [created], identity.user_id)
        return hydrated, False


async def check_channel_can_upload(pool: AsyncPool, identity: Identity, channel_id: UUID) -> UUID:
    async with with_async_identity(pool, identity) as tx:
        cur = await tx.execute(
            """select ch.class_id, ch.muted_for_students, c.status,
                      app.is_class_teacher(ch.class_id) as is_teacher,
                      app.has_class_permission(ch.class_id, 'chat.announce') as can_announce
               from channels ch
               join classes c on c.id = ch.class_id
               where ch.id = %s""",
            (channel_id,),
        )
        ch = await cur.fetchone()
        if ch is None:
            raise ChatError("not_found", 404)
        if ch["status"] != "active":
            raise ChatError("class_archived", 409)
        if ch["muted_for_students"] and not (ch["is_teacher"] or ch["can_announce"]):
            raise ChatError("channel_muted", 403)
        return UUID(str(ch["class_id"]))


async def upload_chat_attachments(
    pool: AsyncPool,
    identity: Identity,
    *,
    channel_id: UUID,
    files: list[tuple[Path, str | None]],
    store: FileStore | None,
) -> list[Row]:
    if store is None:
        raise ChatError("storage_unavailable", 503)
    if not files:
        raise ChatError("invalid_input", 400)
    if len(files) > MAX_ATTACHMENTS_PER_MESSAGE:
        raise ChatError("too_many_attachments", 400)

    # Validate magic bytes & size for every file before touching DB/MinIO.
    prepared: list[tuple[Path, str, str, str, int]] = []
    for path, raw_name in files:
        try:
            mime_type, ext = detect_file_type(path)
        except DomainError as err:
            status = 413 if err.code == "file_too_large" else 400
            raise ChatError(err.code, status) from None
        size_bytes = path.stat().st_size
        filename = sanitize_filename(raw_name, ext)
        prepared.append((path, filename, mime_type, ext, size_bytes))

    total_new_bytes = sum(item[4] for item in prepared)
    uploaded_keys: list[str] = []
    created_items: list[Row] = []

    try:
        async with with_async_identity(pool, identity) as tx:
            ch_cur = await tx.execute(
                """select ch.class_id, ch.muted_for_students, c.status,
                          app.is_class_teacher(ch.class_id) as is_teacher,
                          app.has_class_permission(ch.class_id, 'chat.announce') as can_announce
                   from channels ch
                   join classes c on c.id = ch.class_id
                   where ch.id = %s""",
                (channel_id,),
            )
            ch = await ch_cur.fetchone()
            if ch is None:
                raise ChatError("not_found", 404)
            if ch["status"] != "active":
                raise ChatError("class_archived", 409)
            if ch["muted_for_students"] and not (ch["is_teacher"] or ch["can_announce"]):
                raise ChatError("channel_muted", 403)

            class_id: UUID = ch["class_id"]
            quota_cur = await tx.execute("select app.lock_class_for_chat_quota(%s) as q", (class_id,))
            quota_row = await quota_cur.fetchone()
            if quota_row is None or quota_row["q"] is None:
                raise ChatError("forbidden", 403)
            quota_bytes = int(quota_row["q"])

            used_cur = await tx.execute(
                "select coalesce(sum(size_bytes), 0)::bigint as total from class_files where class_id = %s",
                (class_id,),
            )
            used_row = await used_cur.fetchone()
            used_bytes = int(used_row["total"]) if used_row else 0
            if used_bytes + total_new_bytes > quota_bytes:
                raise ChatError("class_quota_exceeded", 413)

            folder_cur = await tx.execute(
                """select id from class_folders
                   where class_id = %s and is_system = true and system_key = 'chat_files'""",
                (class_id,),
            )
            folder_row = await folder_cur.fetchone()
            if folder_row is None:
                raise ChatError("not_found", 404)
            chat_folder_id: UUID = folder_row["id"]

            for path, filename, mime_type, ext, size_bytes in prepared:
                file_id = uuid4()
                storage_key = f"classes/{class_id}/{file_id}{ext}"
                await run_in_threadpool(store.put, storage_key, path)
                uploaded_keys.append(storage_key)
                ins_cur = await tx.execute(
                    """insert into class_files
                         (id, class_id, folder_id, uploader_id, filename,
                          mime_type, size_bytes, storage_key, source)
                       values (%s, %s, %s, app.user_id(), %s, %s, %s, %s, 'chat')
                       returning id, folder_id, uploader_id, filename,
                                 mime_type, size_bytes, source, created_at""",
                    (file_id, class_id, chat_folder_id, filename, mime_type, size_bytes, storage_key),
                )
                [row] = await ins_cur.fetchall()
                created_items.append(
                    {
                        "id": str(row["id"]),
                        "fileId": str(row["id"]),
                        "folderId": str(row["folder_id"]),
                        "uploaderId": str(row["uploader_id"]),
                        "filename": str(row["filename"]),
                        "mimeType": str(row["mime_type"]),
                        "sizeBytes": int(row["size_bytes"]),
                        "source": str(row["source"]),
                        "createdAt": _iso(row["created_at"]),
                    }
                )
    except Exception:
        await _cleanup_storage_keys(store, uploaded_keys)
        raise

    return created_items


async def edit_message(pool: AsyncPool, identity: Identity, message_id: UUID, raw_body: Any) -> Row:
    body = sanitize_message_body(raw_body)
    if not body:
        raise ChatError("empty_message", 400)
    async with with_async_identity(pool, identity) as tx:
        cur = await tx.execute(
            """select m.id, m.channel_id, m.sender_id, m.deleted_at, ch.class_id, c.status
               from messages m
               join channels ch on ch.id = m.channel_id
               join classes c on c.id = ch.class_id
               where m.id = %s""",
            (message_id,),
        )
        row = await cur.fetchone()
        if row is None or row["deleted_at"] is not None:
            raise ChatError("not_found", 404)
        if row["status"] != "active":
            raise ChatError("class_archived", 409)
        if row["sender_id"] != identity.user_id:
            raise ChatError("forbidden", 403)
        upd = await tx.execute(
            """update messages set body = %s, edited_at = now()
               where id = %s
               returning id, channel_id, sender_id, sender_kind, client_msg_id, seq, body,
                         reply_to_id, is_pinned, edited_at, deleted_at, created_at""",
            (body, message_id),
        )
        [updated] = await upd.fetchall()
        [hydrated] = await _hydrate_messages(tx, row["class_id"], [updated], identity.user_id)
        return hydrated


async def delete_message(
    pool: AsyncPool, identity: Identity, message_id: UUID, store: FileStore | None
) -> Row:
    cleanup_keys: list[str] = []
    async with with_async_identity(pool, identity) as tx:
        cur = await tx.execute(
            """select m.id, m.channel_id, m.sender_id, m.deleted_at, ch.class_id, c.status,
                      app.is_class_teacher(ch.class_id) as is_teacher,
                      app.has_class_permission(ch.class_id, 'chat.moderate') as can_moderate
               from messages m
               join channels ch on ch.id = m.channel_id
               join classes c on c.id = ch.class_id
               where m.id = %s""",
            (message_id,),
        )
        row = await cur.fetchone()
        if row is None or row["deleted_at"] is not None:
            raise ChatError("not_found", 404)
        if row["status"] != "active":
            raise ChatError("class_archived", 409)
        is_owner = row["sender_id"] == identity.user_id
        if not (is_owner or row["is_teacher"] or row["can_moderate"]):
            raise ChatError("forbidden", 403)

        att_cur = await tx.execute(
            "select file_id from message_attachments where message_id = %s",
            (message_id,),
        )
        attached_file_ids = [r["file_id"] for r in await att_cur.fetchall()]

        upd = await tx.execute(
            """update messages
               set deleted_at = now(), body = '', is_pinned = false
               where id = %s
               returning id, channel_id, deleted_at""",
            (message_id,),
        )
        [deleted] = await upd.fetchall()

        if attached_file_ids:
            await tx.execute("delete from message_attachments where message_id = %s", (message_id,))
            del_files = await tx.execute(
                """delete from class_files cf
                   where cf.id = any(%s)
                     and cf.source = 'chat'
                     and not exists (
                       select 1 from message_attachments ma where ma.file_id = cf.id
                     )
                   returning cf.storage_key""",
                (attached_file_ids,),
            )
            cleanup_keys = [str(r["storage_key"]) for r in await del_files.fetchall()]

    await _cleanup_storage_keys(store, cleanup_keys)
    return {
        "id": str(deleted["id"]),
        "channelId": str(deleted["channel_id"]),
        "deletedAt": _iso(deleted["deleted_at"]),
    }


async def toggle_pin_message(pool: AsyncPool, identity: Identity, message_id: UUID) -> Row:
    async with with_async_identity(pool, identity) as tx:
        cur = await tx.execute(
            """select m.id, m.channel_id, m.deleted_at, ch.class_id, c.status,
                      app.is_class_teacher(ch.class_id) as is_teacher,
                      app.has_class_permission(ch.class_id, 'chat.moderate') as can_moderate
               from messages m
               join channels ch on ch.id = m.channel_id
               join classes c on c.id = ch.class_id
               where m.id = %s""",
            (message_id,),
        )
        row = await cur.fetchone()
        if row is None:
            raise ChatError("not_found", 404)
        if row["status"] != "active":
            raise ChatError("class_archived", 409)
        if row["deleted_at"] is not None:
            raise ChatError("message_deleted", 400)
        if not (row["is_teacher"] or row["can_moderate"]):
            raise ChatError("forbidden", 403)
        upd = await tx.execute(
            "update messages set is_pinned = not is_pinned where id = %s returning id, channel_id, is_pinned",
            (message_id,),
        )
        [res] = await upd.fetchall()
        return {
            "id": str(res["id"]),
            "channelId": str(res["channel_id"]),
            "isPinned": bool(res["is_pinned"]),
        }


async def toggle_reaction(pool: AsyncPool, identity: Identity, message_id: UUID, emoji: str) -> Row:
    if emoji not in ALLOWED_REACTIONS:
        raise ChatError("invalid_emoji", 400)
    async with with_async_identity(pool, identity) as tx:
        cur = await tx.execute(
            """select m.id, m.channel_id, m.deleted_at, c.status
               from messages m
               join channels ch on ch.id = m.channel_id
               join classes c on c.id = ch.class_id
               where m.id = %s""",
            (message_id,),
        )
        row = await cur.fetchone()
        if row is None:
            raise ChatError("not_found", 404)
        if row["status"] != "active":
            raise ChatError("class_archived", 409)
        if row["deleted_at"] is not None:
            raise ChatError("message_deleted", 400)

        del_cur = await tx.execute(
            """delete from message_reactions
               where message_id = %s and user_id = app.user_id() and emoji = %s
               returning emoji""",
            (message_id, emoji),
        )
        if await del_cur.fetchone() is not None:
            reacted = False
        else:
            await tx.execute(
                """insert into message_reactions (message_id, user_id, emoji)
                   values (%s, app.user_id(), %s)
                   on conflict do nothing""",
                (message_id, emoji),
            )
            reacted = True

        summary_cur = await tx.execute(
            """select emoji, count(*)::int as cnt
               from message_reactions
               where message_id = %s
               group by emoji
               order by emoji asc""",
            (message_id,),
        )
        reactions = [{"emoji": str(r["emoji"]), "count": int(r["cnt"])} for r in await summary_cur.fetchall()]
        return {
            "messageId": str(row["id"]),
            "channelId": str(row["channel_id"]),
            "userId": str(identity.user_id),
            "emoji": emoji,
            "reacted": reacted,
            "reactions": reactions,
        }


async def toggle_channel_mute(
    pool: AsyncPool, identity: Identity, channel_id: UUID, muted: bool | None = None
) -> Row:
    async with with_async_identity(pool, identity) as tx:
        cur = await tx.execute(
            """select ch.id, ch.class_id, ch.muted_for_students, c.status,
                      app.is_class_teacher(ch.class_id) as is_teacher
               from channels ch
               join classes c on c.id = ch.class_id
               where ch.id = %s""",
            (channel_id,),
        )
        row = await cur.fetchone()
        if row is None:
            raise ChatError("not_found", 404)
        if not row["is_teacher"]:
            raise ChatError("forbidden", 403)
        if row["status"] != "active":
            raise ChatError("class_archived", 409)
        next_muted = (not bool(row["muted_for_students"])) if muted is None else bool(muted)
        upd = await tx.execute(
            "update channels set muted_for_students = %s where id = %s returning muted_for_students",
            (next_muted, channel_id),
        )
        [res] = await upd.fetchall()
        return {
            "id": str(row["id"]),
            "channelId": str(row["id"]),
            "classId": str(row["class_id"]),
            "mutedForStudents": bool(res["muted_for_students"]),
        }


async def fetch_ai_context_messages(
    pool: AsyncPool,
    identity: Identity,
    channel_id: UUID,
    *,
    limit: int = AI_CONTEXT_LIMIT,
) -> list[ChatContextMessage]:
    """Fetches at most `limit` (1..15) recent non-deleted text messages of this channel only."""
    clamped = max(1, min(limit, AI_CONTEXT_LIMIT))
    async with with_async_identity(pool, identity) as tx:
        ch_cur = await tx.execute("select class_id from channels where id = %s", (channel_id,))
        ch = await ch_cur.fetchone()
        if ch is None:
            raise ChatError("not_found", 404)
        class_id: UUID = ch["class_id"]
        profiles = await _member_profiles_map(tx, class_id)
        cur = await tx.execute(
            """select sender_id, sender_kind, body
               from messages
               where channel_id = %s
                 and deleted_at is null
                 and body <> ''
               order by seq desc
               limit %s""",
            (channel_id, clamped),
        )
        rows = await cur.fetchall()
    rows.reverse()
    out: list[ChatContextMessage] = []
    for r in rows:
        sender_kind = str(r["sender_kind"])
        if sender_kind == "ai" or r["sender_id"] is None:
            name, role = "Trợ lý AI", "ai"
        else:
            name, role, _ = profiles.get(str(r["sender_id"]), ("Thành viên", "student", None))
        out.append(
            ChatContextMessage(
                sender_kind=sender_kind,
                sender_name=name,
                sender_role=role,
                body=str(r["body"]),
            )
        )
    return out


async def create_ai_message(
    pool: AsyncPool,
    identity: Identity,
    *,
    channel_id: UUID,
    body: str,
    reply_to_id: UUID | None = None,
) -> Row:
    """Persists a single complete AI reply with atomic channel `seq` and `sender_kind = 'ai'`."""
    cleaned = body.replace("\x00", "").strip()[:MAX_MESSAGE_BODY_LEN]
    if not cleaned:
        raise ChatError("empty_message", 400)
    async with with_async_identity(pool, identity) as tx:
        ch_cur = await tx.execute(
            """select ch.id, ch.class_id, c.status
               from channels ch
               join classes c on c.id = ch.class_id
               where ch.id = %s""",
            (channel_id,),
        )
        ch = await ch_cur.fetchone()
        if ch is None:
            raise ChatError("not_found", 404)
        if ch["status"] != "active":
            raise ChatError("class_archived", 409)
        class_id: UUID = ch["class_id"]

        seq_cur = await tx.execute("select app.next_channel_seq(%s) as seq", (channel_id,))
        seq_row = await seq_cur.fetchone()
        if seq_row is None or seq_row["seq"] is None:
            raise ChatError("forbidden", 403)
        seq = int(seq_row["seq"])
        msg_id = uuid7()
        ins_cur = await tx.execute(
            """insert into messages
                 (id, channel_id, sender_id, sender_kind, client_msg_id, seq, body, reply_to_id)
               values (%s, %s, NULL, 'ai', NULL, %s, %s, %s)
               returning id, channel_id, sender_id, sender_kind, client_msg_id, seq, body,
                         reply_to_id, is_pinned, edited_at, deleted_at, created_at""",
            (msg_id, channel_id, seq, cleaned, reply_to_id),
        )
        [created] = await ins_cur.fetchall()
        [hydrated] = await _hydrate_messages(tx, class_id, [created], identity.user_id)
        return hydrated
