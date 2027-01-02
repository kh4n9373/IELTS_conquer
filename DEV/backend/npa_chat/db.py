"""Async PostgreSQL access for `npa_chat` as `npa_app` with per-transaction RLS identity."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from npa_api.delivery.domain.attempt import grace_cutoff
from npa_api.identity.domain.tokens import hash_token
from npa_api.shared.domain.identity import Identity
from npa_api.shared.infrastructure.db import SET_ROLE

AsyncConn = psycopg.AsyncConnection[DictRow]
AsyncPool = AsyncConnectionPool[AsyncConn]


def open_async_pool(url: str, max_size: int = 20, *, open_immediately: bool = False) -> AsyncPool:
    return AsyncConnectionPool(
        url,
        connection_class=psycopg.AsyncConnection[DictRow],
        kwargs={"row_factory": dict_row, "prepare_threshold": None},
        min_size=1,
        max_size=max_size,
        open=open_immediately,
    )


async def is_pg_ready(pool: AsyncPool) -> bool:
    try:
        async with pool.connection(timeout=3) as conn:
            await conn.execute("select 1")
    except psycopg.Error:
        return False
    return True


@asynccontextmanager
async def with_async_identity(pool: AsyncPool, identity: Identity) -> AsyncIterator[AsyncConn]:
    set_role = SET_ROLE.get(identity.role)
    if set_role is None:
        raise ValueError("Unknown role")
    async with pool.connection() as conn, conn.transaction():
        await conn.execute(
            "select set_config('app.user_id', %s, true), set_config('app.teacher_id', %s, true)",
            (str(identity.user_id), str(identity.teacher_id) if identity.teacher_id else ""),
        )
        await conn.execute(set_role)
        yield conn


async def async_session_identity(pool: AsyncPool, token: str, now: datetime) -> Identity | None:
    async with pool.connection() as conn:
        cur = await conn.execute("select * from app.session_identity(%s, %s)", (hash_token(token), now))
        row = await cur.fetchone()
    return Identity(row["user_id"], row["role"], row["teacher_id"]) if row else None


async def has_open_exam_attempt_async(pool: AsyncPool, identity: Identity, now: datetime) -> bool:
    if identity.role != "student":
        return False
    cutoff = grace_cutoff(now)
    async with with_async_identity(pool, identity) as tx:
        cur = await tx.execute(
            """select 1 from attempts
               where student_id = app.user_id()
                 and status = 'in_progress'
                 and mode = 'exam'
                 and deadline_at >= %s
               limit 1""",
            (cutoff,),
        )
        return (await cur.fetchone()) is not None


async def user_channels_async(pool: AsyncPool, identity: Identity) -> list[dict[str, Any]]:
    async with with_async_identity(pool, identity) as tx:
        cur = await tx.execute(
            """select ch.id, ch.class_id, ch.slug, ch.name, ch.is_default,
                      ch.muted_for_students, ch.last_seq, c.status as class_status
               from channels ch
               join classes c on c.id = ch.class_id
               order by ch.created_at asc"""
        )
        rows = await cur.fetchall()
    return [
        {
            "id": str(r["id"]),
            "classId": str(r["class_id"]),
            "slug": r["slug"],
            "name": r["name"],
            "isDefault": bool(r["is_default"]),
            "mutedForStudents": bool(r["muted_for_students"]),
            "lastSeq": int(r["last_seq"]),
            "readOnly": r["class_status"] != "active",
        }
        for r in rows
    ]


async def class_member_ids_async(pool: AsyncPool, identity: Identity, class_id: UUID) -> list[UUID] | None:
    """Returns member user IDs of `class_id`, or None if caller is not a teacher/student of that class."""
    async with with_async_identity(pool, identity) as tx:
        cur = await tx.execute("select user_id from app.class_member_user_ids(%s)", (class_id,))
        rows = await cur.fetchall()
    if not rows:
        return None
    return [r["user_id"] for r in rows]
