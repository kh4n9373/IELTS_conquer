"""Class folders and files in PostgreSQL. RLS isolates tenants; exam lock blocks active exams."""

from datetime import datetime
from typing import Any
from uuid import UUID

from ...shared.infrastructure.db import Conn

Row = dict[str, Any]

FOLDER_COLUMNS = (
    'id, parent_id as "parentId", name, depth, is_system as "isSystem", '
    'system_key as "systemKey", created_by as "createdBy", created_at as "createdAt"'
)
FILE_COLUMNS = (
    'id, folder_id as "folderId", uploader_id as "uploaderId", filename, '
    'mime_type as "mimeType", size_bytes as "sizeBytes", source, created_at as "createdAt"'
)


class PostgresClassFiles:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def has_active_exam_attempt(self, cutoff: datetime) -> bool:
        """True iff the calling student has an in-progress `exam` attempt not past grace cutoff."""
        row = self.tx.execute(
            """select 1 from attempts
               where student_id = app.user_id()
                 and status = 'in_progress'
                 and mode = 'exam'
                 and deadline_at >= %s
               limit 1""",
            (cutoff,),
        ).fetchone()
        return row is not None

    def find_class_access(self, class_id: UUID) -> Row | None:
        """Returns class status, quota, and whether caller has `files.manage` permission."""
        return self.tx.execute(
            """select c.id,
                      c.status,
                      c.storage_quota_bytes as "quotaBytes",
                      app.has_class_permission(c.id, 'files.manage') as "canManage"
               from classes c
               where c.id = %s""",
            (class_id,),
        ).fetchone()

    def used_bytes(self, class_id: UUID) -> int:
        [row] = self.tx.execute(
            "select coalesce(sum(size_bytes), 0)::bigint as total from class_files where class_id = %s",
            (class_id,),
        ).fetchall()
        return int(row["total"])

    def list_folders(self, class_id: UUID) -> list[Row]:
        return self.tx.execute(
            f"""select {FOLDER_COLUMNS}
                from class_folders
                where class_id = %s
                order by is_system desc, depth asc, created_at asc, id asc""",  # noqa: S608
            (class_id,),
        ).fetchall()

    def list_files(self, class_id: UUID) -> list[Row]:
        return self.tx.execute(
            f"""select {FILE_COLUMNS}
                from class_files
                where class_id = %s
                order by created_at desc, id desc""",  # noqa: S608
            (class_id,),
        ).fetchall()

    def find_folder(self, class_id: UUID, folder_id: UUID) -> Row | None:
        return self.tx.execute(
            f"""select {FOLDER_COLUMNS}
                from class_folders
                where class_id = %s and id = %s""",  # noqa: S608
            (class_id, folder_id),
        ).fetchone()

    def create_folder(
        self, class_id: UUID, parent_id: UUID | None, name: str, depth: int, created_by: UUID
    ) -> Row:
        [row] = self.tx.execute(
            f"""insert into class_folders (class_id, parent_id, name, depth, created_by)
                values (%s, %s, %s, %s, %s)
                returning {FOLDER_COLUMNS}""",  # noqa: S608
            (class_id, parent_id, name, depth, created_by),
        ).fetchall()
        return row

    def rename_folder(self, class_id: UUID, folder_id: UUID, name: str) -> Row | None:
        return self.tx.execute(
            f"""update class_folders set name = %s
                where class_id = %s and id = %s
                returning {FOLDER_COLUMNS}""",  # noqa: S608
            (name, class_id, folder_id),
        ).fetchone()

    def folder_subtree_storage_keys(self, class_id: UUID, folder_id: UUID) -> list[str]:
        rows = self.tx.execute(
            """with recursive subtree as (
                 select id from class_folders where class_id = %s and id = %s
                 union all
                 select f.id from class_folders f
                 join subtree s on f.parent_id = s.id
                 where f.class_id = %s
               )
               select cf.storage_key
               from class_files cf
               join subtree s on cf.folder_id = s.id
               where cf.class_id = %s""",
            (class_id, folder_id, class_id, class_id),
        ).fetchall()
        return [str(r["storage_key"]) for r in rows]

    def delete_folder(self, class_id: UUID, folder_id: UUID) -> bool:
        res = self.tx.execute(
            "delete from class_folders where class_id = %s and id = %s",
            (class_id, folder_id),
        )
        return res.rowcount > 0

    def lock_class_for_quota(self, class_id: UUID) -> int | None:
        row = self.tx.execute(
            "select app.lock_class_for_quota(%s) as quota", (class_id,)
        ).fetchone()
        if row is None or row["quota"] is None:
            return None
        return int(row["quota"])

    def create_file(
        self,
        *,
        file_id: UUID,
        class_id: UUID,
        folder_id: UUID | None,
        uploader_id: UUID,
        filename: str,
        mime_type: str,
        size_bytes: int,
        storage_key: str,
    ) -> Row:
        [row] = self.tx.execute(
            f"""insert into class_files
                  (id, class_id, folder_id, uploader_id, filename, mime_type, size_bytes, storage_key, source)
                values (%s, %s, %s, %s, %s, %s, %s, %s, 'library')
                returning {FILE_COLUMNS}""",  # noqa: S608
            (file_id, class_id, folder_id, uploader_id, filename, mime_type, size_bytes, storage_key),
        ).fetchall()
        return row

    def find_file(self, class_id: UUID, file_id: UUID) -> Row | None:
        return self.tx.execute(
            f"""select {FILE_COLUMNS}, storage_key as "storageKey"
                from class_files
                where class_id = %s and id = %s""",  # noqa: S608
            (class_id, file_id),
        ).fetchone()

    def delete_file(self, class_id: UUID, file_id: UUID) -> str | None:
        row = self.tx.execute(
            """delete from class_files
               where class_id = %s and id = %s and source = 'library'
               returning storage_key""",
            (class_id, file_id),
        ).fetchone()
        return str(row["storage_key"]) if row else None

    def update_class_quota(self, class_id: UUID, quota_bytes: int) -> Row | None:
        return self.tx.execute(
            """update classes set storage_quota_bytes = %s
               where id = %s
               returning id as "classId", storage_quota_bytes as "quotaBytes" """,
            (quota_bytes, class_id),
        ).fetchone()
