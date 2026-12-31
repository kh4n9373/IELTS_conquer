"""Tests and their questions in PostgreSQL. Row-level security hides every other teacher's rows."""

from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from ...shared.infrastructure.db import Conn
from ..application.ports import LastNumbers, NewTest, Row
from ..application.structure import StructureBody
from ..domain.structure import Shape
from ..domain.test import Test

COLUMNS = {
    "title": "title",
    "sourceType": "source_type",
    "testType": "test_type",
    "durationMinutes": "duration_minutes",
}


class PostgresTests:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def add(self, teacher_id: UUID, new: NewTest) -> UUID:
        [created] = self.tx.execute(
            """insert into tests (teacher_id, title, test_type, source_type, duration_minutes, authoring)
               values (%(teacher_id)s, %(title)s, %(test_type)s, %(source_type)s, %(duration_minutes)s,
                       %(authoring)s) returning id""",
            asdict(new) | {"teacher_id": teacher_id},
        ).fetchall()
        test_id: UUID = created["id"]
        return test_id

    def lock(self, test_id: UUID) -> Test | None:
        row = self.tx.execute(
            "select id, teacher_id, authoring, status from tests where id = %s for update", (test_id,)
        ).fetchone()
        return Test(**row) if row else None

    def update(self, test_id: UUID, changes: Mapping[str, Any]) -> None:
        # Column names come from COLUMNS only.
        assignments = ", ".join(f"{COLUMNS[name]} = %s" for name in changes)
        self.tx.execute(
            f"update tests set {assignments} where id = %s",  # noqa: S608
            (*changes.values(), test_id),
        )

    def shapes(self, test_id: UUID) -> dict[int, Shape]:
        rows = self.tx.execute(
            "select number, question_type, word_limit, options from questions where test_id = %s", (test_id,)
        )
        return {r["number"]: (r["question_type"], r["word_limit"], r["options"]) for r in rows}

    def grouped(self, test_id: UUID) -> set[int]:
        rows = self.tx.execute(
            """select number from questions q where test_id = %s and exists (
                 select 1 from questions o
                 where o.test_id = q.test_id and o.answer_group = q.answer_group and o.number <> q.number)""",
            (test_id,),
        )
        return {r["number"] for r in rows}

    def question_ids(self, test_id: UUID) -> dict[UUID, int]:
        rows = self.tx.execute("select id, number from questions where test_id = %s", (test_id,))
        return {r["id"]: r["number"] for r in rows}

    def accept_save(self, test_id: UUID, page: int, number: int) -> bool:
        updated = self.tx.execute(
            """update tests set page_saves = page_saves || jsonb_build_object(%(page)s::text, %(number)s::int)
               where id = %(id)s and coalesce((page_saves ->> %(page)s::text)::int, 0) < %(number)s""",
            {"id": test_id, "page": str(page), "number": number},
        ).rowcount
        return updated == 1

    # Kept in `page_saves` beside the page numbers, as "page:question" or "refused:page:question".
    # shortcut: one more small entry per answer changed on a page load, see 0020 for when to drop old ones.
    def decisions(self, test_id: UUID, page: int, refused: bool = False) -> dict[UUID, int]:
        [row] = self.tx.execute("select page_saves from tests where id = %s", (test_id,)).fetchall()
        prefix = f"{'refused:' * refused}{page}:"
        saves: dict[str, int] = row["page_saves"]
        return {UUID(k.removeprefix(prefix)): n for k, n in saves.items() if k.startswith(prefix)}

    def record_decisions(
        self, test_id: UUID, page: int, numbers: Mapping[UUID, int], refused: bool = False
    ) -> None:
        prefix = f"{'refused:' * refused}{page}:"
        self.tx.execute(
            "update tests set page_saves = page_saves || %s where id = %s",
            (Jsonb({f"{prefix}{question}": number for question, number in numbers.items()}), test_id),
        )

    # Kept there too, under a name no page can have.
    def mark_renumbered(self, test_id: UUID) -> None:
        self.tx.execute(
            """update tests set page_saves = page_saves || '{"renumbered": 1}' where id = %s""", (test_id,)
        )

    def renumbered(self, test_id: UUID) -> bool:
        [row] = self.tx.execute(
            "select page_saves ? 'renumbered' as renumbered from tests where id = %s", (test_id,)
        ).fetchall()
        return bool(row["renumbered"])

    def next_key_revision(self, test_id: UUID) -> int:
        [row] = self.tx.execute(
            "update tests set key_revision = key_revision + 1 where id = %s returning key_revision",
            (test_id,),
        ).fetchall()
        revision: int = row["key_revision"]
        return revision

    def replace_structure(
        self, test_id: UUID, teacher_id: UUID, body: StructureBody, ids: Mapping[int, UUID]
    ) -> None:
        self.tx.execute("delete from sections where test_id = %s", (test_id,))
        section_ids = []
        for position, s in enumerate(body.sections, start=1):
            [created] = self.tx.execute(
                """insert into sections (test_id, teacher_id, position, title, body, suggested_minutes,
                     passage_pages, question_pages, units_primary, units_secondary)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id""",
                (test_id, teacher_id, position, s.title, s.body, s.suggestedMinutes, s.passagePages,
                 s.questionPages, s.unitsPrimary, s.unitsSecondary),
            ).fetchall()  # fmt: skip
            section_ids.append(created["id"])
        for index, number, kind, word_limit, group, prompt, options in body.rows():
            self.tx.execute(
                """insert into questions (id, test_id, teacher_id, section_id, number, question_type,
                     word_limit, answer_group, prompt, options)
                   values (coalesce(%s, gen_random_uuid()), %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (ids.get(number), test_id, teacher_id, section_ids[index], number, kind, word_limit,
                 group, prompt, options),
            )  # fmt: skip

    def last(self, test_id: UUID) -> LastNumbers:
        [row] = self.tx.execute(
            """select (select coalesce(max(number), 0) from questions where test_id = %s) as number,
                      (select coalesce(max(position), 0) from sections where test_id = %s) as position""",
            (test_id, test_id),
        ).fetchall()
        return LastNumbers(**row)

    def append(self, test_id: UUID, teacher_id: UUID, position: int, sections: Sequence[Row]) -> None:
        for at, s in enumerate(sections, start=position + 1):
            src = s["section"]
            [created] = self.tx.execute(
                """insert into sections (test_id, teacher_id, position, title, body, suggested_minutes,
                     units_primary, units_secondary)
                   values (%s, %s, %s, %s, %s, %s, %s, %s) returning id""",
                (test_id, teacher_id, at, s["title"], s["body"], src.suggested_minutes,
                 src.units_primary, src.units_secondary),
            ).fetchall()  # fmt: skip
            for q in s["questions"]:
                self.tx.execute(
                    """insert into questions (test_id, teacher_id, section_id, number, question_type,
                         word_limit, answer_group, prompt, options)
                       values (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (test_id, teacher_id, created["id"], q["number"], q["type"], q["word_limit"],
                     q["answer_group"], q["prompt"], q["options"]),
                )  # fmt: skip

    def publish(self, test_id: UUID, at: datetime) -> None:
        self.tx.execute(
            "update tests set status = 'published', published_at = %s where id = %s", (at, test_id)
        )

    def archive(self, test_id: UUID) -> None:
        self.tx.execute("update tests set status = 'archived' where id = %s", (test_id,))
