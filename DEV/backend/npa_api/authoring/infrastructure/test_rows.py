"""Rows for the test screens, named as in the response. Never an answer."""

from uuid import UUID

from ...shared.infrastructure.db import Conn
from ..application.ports import ReadinessRows, Row

SELECT = """select id, title, authoring, test_type as "testType", source_type as "sourceType", status,
  duration_minutes as "durationMinutes", published_at as "publishedAt", created_at as "createdAt" """
# A row on an unapproved asset can never run, so it is not shown as pending. A finished attempt is
# still shown: that file may have been sent before approval existed.
VISIBLE_JOB = "(a.ocr_approved_at is not null or (j.state in ('done', 'failed') and j.attempts > 0))"


class PostgresTestRows:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    # noqa S608 below: SELECT and VISIBLE_JOB are constants, no input is interpolated.

    def all(self) -> list[Row]:
        # `processing`: the PDF's OCR and question parsing have not finished yet.
        return self.tx.execute(
            f"""{SELECT}, exists (
                  select 1 from ocr_jobs j join test_assets a on a.id = j.asset_id
                  where a.test_id = tests.id and a.kind = 'student_pdf' and j.state in ('queued', 'running')
                    and a.ocr_approved_at is not null) as processing
                from tests order by created_at desc"""  # noqa: S608
        ).fetchall()

    def one(self, test_id: UUID) -> Row | None:
        return self.tx.execute(f"{SELECT} from tests where id = %s", (test_id,)).fetchone()  # noqa: S608

    def student_pdf(self, test_id: UUID) -> Row | None:
        return self.tx.execute(
            """select page_count as "pageCount", has_text_layer as "hasTextLayer"
               from test_assets where test_id = %s and kind = 'student_pdf'""",
            (test_id,),
        ).fetchone()

    def ocr(self, test_id: UUID) -> Row | None:
        """State and fixed error code only: never OCR text, provider ids or lease data."""
        return self.tx.execute(
            f"""select j.state, j.error_code as "errorCode"
                from ocr_jobs j join test_assets a on a.id = j.asset_id
                where a.test_id = %s and a.kind = 'student_pdf' and {VISIBLE_JOB}
                order by j.created_at desc limit 1""",  # noqa: S608
            (test_id,),
        ).fetchone()

    def sections(self, test_id: UUID) -> list[Row]:
        sections = self.tx.execute(
            """select id, position, title, body, suggested_minutes as "suggestedMinutes",
                      passage_pages as "passagePages", question_pages as "questionPages",
                      units_primary as "unitsPrimary", units_secondary as "unitsSecondary"
               from sections where test_id = %s order by position""",
            (test_id,),
        ).fetchall()
        questions = self.tx.execute(
            """select id, section_id, number, question_type as "questionType", word_limit as "wordLimit",
                      answer_group as "answerGroup", prompt, options
               from questions where test_id = %s order by number""",
            (test_id,),
        ).fetchall()
        for section in sections:
            own = [q for q in questions if q["section_id"] == section["id"]]
            section["questions"] = [{k: v for k, v in q.items() if k != "section_id"} for q in own]
        return sections

    def for_readiness(self, test_id: UUID) -> ReadinessRows | None:
        test = self.tx.execute(
            "select test_type, duration_minutes, authoring from tests where id = %s", (test_id,)
        ).fetchone()
        if test is None:
            return None
        return ReadinessRows(
            test,
            assets=self.tx.execute(
                "select kind, page_count from test_assets where test_id = %s", (test_id,)
            ).fetchall(),
            sections=self.tx.execute(
                "select passage_pages, question_pages from sections where test_id = %s", (test_id,)
            ).fetchall(),
            questions=self.tx.execute(
                """select number, question_type, answer_group, prompt, options
                   from questions where test_id = %s""",
                (test_id,),
            ).fetchall(),
            items=self.tx.execute(
                """select question_number, answers, flagged, reviewed_at from keys.answer_key_items
                   where version_id = (select id from keys.answer_key_versions
                                       where test_id = %s order by version desc limit 1)""",
                (test_id,),
            ).fetchall(),
        )
