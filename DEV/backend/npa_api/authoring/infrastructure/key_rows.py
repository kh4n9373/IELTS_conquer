"""Rows for the answer key screen (Bảng đáp án), named as in the response."""

from uuid import UUID

from ...shared.infrastructure.db import Conn
from ..application.ports import Row
from .test_rows import VISIBLE_JOB


class PostgresKeyRows:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def hold(self, test_id: UUID) -> bool:
        found = self.tx.execute("select 1 from tests where id = %s for share", (test_id,)).fetchone()
        return found is not None

    def items(self, version_id: UUID) -> list[Row]:
        return self.tx.execute(
            """select question_number as number, answers, origin, flagged, note,
                      reviewed_at is not null as reviewed, reviewed_at as "reviewedAt",
                      source_page as "sourcePage", source_bbox as "sourceBbox"
               from keys.answer_key_items where version_id = %s order by question_number""",
            (version_id,),
        ).fetchall()

    def scan(self, test_id: UUID) -> Row | None:
        return self.tx.execute(
            f"""select j.state, j.error_code as "errorCode"
                from ocr_jobs j join test_assets a on a.id = j.asset_id
                where a.test_id = %s and a.kind = 'key_source' and {VISIBLE_JOB}
                order by j.created_at desc limit 1""",  # noqa: S608  # a constant, no input
            (test_id,),
        ).fetchone()

    def source(self, test_id: UUID) -> Row | None:
        return self.tx.execute(
            """select kind, page_count as "pageCount", has_text_layer as "hasTextLayer",
                      id::text as revision
               from test_assets where test_id = %s and kind = 'key_source'""",
            (test_id,),
        ).fetchone()
