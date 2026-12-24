"""The files of a test and their OCR jobs in PostgreSQL. The files themselves are in the file store."""

from datetime import datetime
from uuid import UUID

from ...shared.infrastructure.db import Conn
from ..application.ports import PdfInfo
from ..domain.asset import Asset, AssetKind, OcrJob


class PostgresAssets:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def find(self, test_id: UUID, kind: AssetKind) -> Asset | None:
        row = self.tx.execute(
            """select id, storage_key, ocr_approved_at, has_text_layer from test_assets
               where test_id = %s and kind = %s""",
            (test_id, kind),
        ).fetchone()
        return Asset(**row) if row else None

    def remove(self, test_id: UUID, kind: AssetKind) -> str | None:
        old = self.tx.execute(
            "delete from test_assets where test_id = %s and kind = %s returning storage_key", (test_id, kind)
        ).fetchone()
        return None if old is None else str(old["storage_key"])

    def add(
        self, test_id: UUID, teacher_id: UUID, kind: AssetKind, storage_key: str, size: int, info: PdfInfo
    ) -> UUID:
        [created] = self.tx.execute(
            """insert into test_assets
                 (test_id, teacher_id, kind, storage_key, sha256, byte_size, page_count, has_text_layer)
               values (%s, %s, %s, %s, %s, %s, %s, %s) returning id""",
            (test_id, teacher_id, kind, storage_key, info.sha256, size, info.page_count, info.has_text_layer),
        ).fetchall()
        asset_id: UUID = created["id"]
        return asset_id

    def approve_ocr(self, asset_id: UUID, by: UUID, at: datetime) -> None:
        self.tx.execute(
            "update test_assets set ocr_approved_at = %s, ocr_approved_by = %s where id = %s",
            (at, by, asset_id),
        )


class PostgresOcrJobs:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def lock_latest(self, asset_id: UUID) -> OcrJob | None:
        row = self.tx.execute(
            "select id, state from ocr_jobs where asset_id = %s order by created_at desc limit 1 for update",
            (asset_id,),
        ).fetchone()
        return OcrJob(**row) if row else None

    def delete(self, job_id: UUID) -> None:
        self.tx.execute("delete from ocr_jobs where id = %s", (job_id,))

    def delete_all(self, asset_id: UUID) -> None:
        self.tx.execute("delete from ocr_jobs where asset_id = %s", (asset_id,))

    def scanning_key(self, test_id: UUID) -> bool:
        return (
            self.tx.execute(
                """select 1 from ocr_jobs j join test_assets a on a.id = j.asset_id
                   where a.test_id = %s and a.kind = 'key_source' and a.ocr_approved_at is not null
                     and j.state in ('queued', 'running')
                   limit 1""",
                (test_id,),
            ).fetchone()
            is not None
        )

    def add(self, asset_id: UUID, teacher_id: UUID) -> None:
        self.tx.execute(
            "insert into ocr_jobs (asset_id, teacher_id) values (%s, %s)", (asset_id, teacher_id)
        )
