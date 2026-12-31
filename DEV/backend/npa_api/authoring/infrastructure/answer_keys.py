"""Answer keys in PostgreSQL. An approved version is frozen by a trigger."""

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict
from datetime import datetime
from uuid import UUID

from psycopg.types.json import Jsonb

from ...shared.infrastructure.db import Conn
from ..application.ports import Row
from ..domain.answer_key import AnswerKey, Correction, Origin, StoredAnswer
from ..domain.key_import import KeyDraft
from ..domain.regions import BBox


def finite_bbox(bbox: BBox | None) -> BBox | None:
    """JSON cannot hold NaN or infinity."""
    return bbox if bbox is not None and all(math.isfinite(v) for v in bbox) else None


def approved_version(test_id: str) -> str:
    """SQL for the id of the approved version in use. `test_id` is a column or a placeholder, never input."""
    return f"""(select v.id from keys.answer_key_versions v
                where v.test_id = {test_id} and v.approved_at is not null
                order by v.version desc limit 1)"""  # noqa: S608  # the callers pass constants


class PostgresAnswerKeys:
    def __init__(self, tx: Conn) -> None:
        self.tx = tx

    def latest_version(self, test_id: UUID, *, create: bool = False) -> AnswerKey | None:
        row = self.tx.execute(
            """select id, version, approved_at from keys.answer_key_versions
               where test_id = %s order by version desc limit 1""",
            (test_id,),
        ).fetchone()
        if row is None and create:
            row = self.tx.execute(
                """insert into keys.answer_key_versions (test_id, teacher_id, version)
                   select id, teacher_id, 1 from tests where id = %s returning id, version, approved_at""",
                (test_id,),
            ).fetchone()
        return AnswerKey(**row) if row else None

    def add_next(self, test_id: UUID, teacher_id: UUID, key: AnswerKey) -> AnswerKey:
        [row] = self.tx.execute(
            """insert into keys.answer_key_versions (test_id, teacher_id, version)
               values (%s, %s, %s) returning id, version, approved_at""",
            (test_id, teacher_id, key.version + 1),
        ).fetchall()
        self.tx.execute(
            """insert into keys.answer_key_items (version_id, teacher_id, question_number, answers, origin,
                 flagged, note, source_page, source_bbox, reviewed_at, reviewed_by)
               select %s, teacher_id, question_number, answers, origin,
                 flagged, note, source_page, source_bbox, reviewed_at, reviewed_by
               from keys.answer_key_items where version_id = %s""",
            (row["id"], key.id),
        )
        return AnswerKey(**row)

    def answers(self, version_id: UUID) -> dict[int, StoredAnswer]:
        rows = self.tx.execute(
            """select question_number, answers, origin, reviewed_at is not null as reviewed,
                      corrected_revision, corrected_page, corrected_number
               from keys.answer_key_items where version_id = %s""",
            (version_id,),
        )
        return {
            r["question_number"]: StoredAnswer(
                r["answers"],
                r["origin"],
                r["reviewed"],
                None
                if r["corrected_revision"] is None
                else Correction(r["corrected_revision"], r["corrected_page"], r["corrected_number"]),
            )
            for r in rows
        }

    def upsert(
        self,
        version_id: UUID,
        items: Mapping[int, Sequence[str]],
        origin: Origin,
        correction: Correction | None = None,
    ) -> None:
        c = correction
        corrected = (None, None, None) if c is None else (c.revision, c.page, c.number)
        for number, answers in items.items():
            self.tx.execute(
                """insert into keys.answer_key_items
                     (version_id, teacher_id, question_number, answers, origin,
                      corrected_revision, corrected_page, corrected_number)
                   select id, teacher_id, %s, %s, %s, %s, %s, %s from keys.answer_key_versions where id = %s
                   on conflict (version_id, question_number) do update set
                     answers = excluded.answers,
                     origin = excluded.origin,
                     corrected_revision = excluded.corrected_revision,
                     corrected_page = excluded.corrected_page,
                     corrected_number = excluded.corrected_number,
                     reviewed_at = case when keys.answer_key_items.answers = excluded.answers
                                        then keys.answer_key_items.reviewed_at end,
                     reviewed_by = case when keys.answer_key_items.answers = excluded.answers
                                        then keys.answer_key_items.reviewed_by end,
                     source_page = case when keys.answer_key_items.answers = excluded.answers
                                        then keys.answer_key_items.source_page end,
                     source_bbox = case when keys.answer_key_items.answers = excluded.answers
                                        then keys.answer_key_items.source_bbox end""",
                (number, list(answers), origin, *corrected, version_id),
            )

    def flag(self, version_id: UUID, number: int) -> None:
        self.tx.execute(
            """update keys.answer_key_items set flagged = true
               where version_id = %s and question_number = %s""",
            (version_id, number),
        )

    def mark_source(self, version_id: UUID, draft: KeyDraft, *, flagged: bool) -> None:
        bbox = finite_bbox(draft.bbox)
        self.tx.execute(
            """update keys.answer_key_items
               set flagged = %s, source_page = %s, source_bbox = %s
               where version_id = %s and question_number = %s""",
            (flagged, draft.page, None if bbox is None else Jsonb(list(bbox)), version_id, draft.number),
        )

    def review(self, version_id: UUID, numbers: Collection[int], by: UUID, at: datetime) -> None:
        self.tx.execute(
            """update keys.answer_key_items
               set reviewed_at = %s, reviewed_by = %s, flagged = false
               where version_id = %s and question_number = any(%s)""",
            (at, by, version_id, list(numbers)),
        )

    def mark_approved(self, version_id: UUID, numbers: Collection[int], approval: Correction) -> None:
        self.tx.execute(
            """update keys.answer_key_items
               set corrected_revision = %(revision)s,
                   corrected_page = case when corrected_revision is null or corrected_page is not null
                                         then %(page)s end,
                   corrected_number = case when corrected_page = %(page)s
                                           then greatest(corrected_number, %(number)s)
                                           when corrected_revision is null or corrected_page is not null
                                           then %(number)s end
               where version_id = %(version)s and question_number = any(%(numbers)s)""",
            asdict(approval) | {"version": version_id, "numbers": list(numbers)},
        )

    def review_typed(self, version_id: UUID, teacher_id: UUID, numbers: Collection[int]) -> None:
        self.tx.execute(
            """update keys.answer_key_items set reviewed_at = now(), reviewed_by = %s, flagged = false
               where version_id = %s and question_number = any(%s)""",
            (teacher_id, version_id, list(numbers)),
        )

    def clear_reviews(self, version_id: UUID, numbers: Collection[int]) -> int:
        return self.tx.execute(
            """update keys.answer_key_items set reviewed_at = null, reviewed_by = null
               where version_id = %s and question_number = any(%s) and reviewed_at is not null""",
            (version_id, list(numbers)),
        ).rowcount

    def delete(self, version_id: UUID, numbers: Collection[int]) -> None:
        self.tx.execute(
            "delete from keys.answer_key_items where version_id = %s and question_number = any(%s)",
            (version_id, list(numbers)),
        )

    def delete_others(self, version_id: UUID, numbers: Collection[int]) -> int:
        return self.tx.execute(
            "delete from keys.answer_key_items where version_id = %s and not (question_number = any(%s))",
            (version_id, list(numbers)),
        ).rowcount

    def renumber(self, version_id: UUID, moves: Mapping[int, int]) -> None:
        # In two steps, through numbers no question can have: answers may swap places.
        self.tx.execute(
            """update keys.answer_key_items set question_number = question_number + 1000000
               where version_id = %s and question_number = any(%s)""",
            (version_id, list(moves)),
        )
        self.tx.execute(
            """update keys.answer_key_items i set question_number = m.new
               from unnest(%s::int[], %s::int[]) as m (old, new)
               where i.version_id = %s and i.question_number = m.old + 1000000""",
            (list(moves), list(moves.values()), version_id),
        )

    def delete_above(self, version_id: UUID, number: int) -> None:
        self.tx.execute(
            "delete from keys.answer_key_items where version_id = %s and question_number > %s",
            (version_id, number),
        )

    def add_imported(self, version_id: UUID, teacher_id: UUID, questions: Sequence[Row]) -> None:
        for q in questions:
            self.tx.execute(
                """insert into keys.answer_key_items
                     (version_id, teacher_id, question_number, answers, origin, flagged, note)
                   values (%s, %s, %s, %s, 'import', %s, %s)""",
                (version_id, teacher_id, q["number"], q["answers"], q["uncertain"], q["note"]),
            )

    def forget_source(self, test_id: UUID) -> None:
        self.tx.execute(
            """update keys.answer_key_items i
               set source_page = null, source_bbox = null,
                   flagged = i.flagged or (i.origin <> 'manual' and i.reviewed_at is null)
               from keys.answer_key_versions v
               where v.id = i.version_id and v.test_id = %s and v.approved_at is null
                 and (i.source_page is not null or i.source_bbox is not null
                      or (i.origin <> 'manual' and i.reviewed_at is null))""",
            (test_id,),
        )

    def approve(self, version_id: UUID, by: UUID, at: datetime) -> None:
        self.tx.execute(
            "update keys.answer_key_versions set approved_at = %s, approved_by = %s where id = %s",
            (at, by, version_id),
        )
