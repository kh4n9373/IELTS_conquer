"""The result and the review of one attempt. Both go through `_open`, so nothing shows before the release."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from ...delivery.domain.attempt import grace_cutoff
from ...delivery.domain.release import ReleaseFacts, expected_at, is_released
from ...shared.domain.answers import chosen_reason, marked_choices
from ...shared.domain.clock import Clock
from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Identity
from ..domain.feedback import shown_cause
from ..domain.results import (
    counts_for_progress,
    explanation_state,
    lacks_explanation,
    may_ask_again,
    may_see,
    shown_status,
)
from .ports import BeginSystem, BeginTeacher, Row, SettleIfDue


@dataclass(frozen=True)
class ResultQueries:
    begin: BeginSystem
    begin_teacher: BeginTeacher
    now: Clock
    settle_if_due: SettleIfDue
    explanations: bool  # off: students see none, and nobody asks for new ones

    def result(self, identity: Identity, attempt_id: UUID) -> Row:
        row, facts, released, visible = self._open(identity, attempt_id)
        if not visible:
            return _pending(row, facts, identity)
        return _result(row, released=released, feedback=self._feedback(attempt_id))

    def review(self, identity: Identity, attempt_id: UUID) -> Row:
        """Questions with explanations, comments and causes."""
        row, facts, released, visible = self._open(identity, attempt_id)
        if not visible:
            return _pending(row, facts, identity)
        with self.begin() as work:
            data = work.rows.review(attempt_id)
            last = data["lastJobAt"]
            generating = self.explanations and data["jobActive"]
            if (
                self.explanations
                and not generating
                and any(_lacking(q) for q in data["questions"])
                and may_ask_again(datetime.fromisoformat(last) if last else None, self.now())
            ):
                # Safety net: a failed or never-queued job is retried when someone reads the review.
                work.request_explanations(data["testId"])
                generating = True
        questions = data["questions"]
        if not self.explanations and identity.role == "student":
            questions = [q | {"explanation": None} for q in questions]
        name = None
        if identity.role == "teacher":
            with self.begin_teacher(identity) as attempts:
                name = attempts.student_name(attempt_id)
        out: Row = {
            "released": released,
            "testTitle": row["testTitle"],
            "items": _items(row, questions, self._feedback(attempt_id), generating=generating),
        }
        return out if name is None else out | {"student": {"name": name}}

    def _open(self, identity: Identity, attempt_id: UUID) -> tuple[Row, ReleaseFacts, bool, bool]:
        """The attempt, its release facts, whether it is released and whether the caller may see its marks."""
        self._own(identity, attempt_id)  # ownership first: settling must not reveal anything to strangers
        self.settle_if_due(attempt_id)
        row, facts = self._own(identity, attempt_id)
        released = is_released(facts, self.now())
        return row, facts, released, may_see(identity.role, graded=row["run"] is not None, released=released)

    def _own(self, identity: Identity, attempt_id: UUID) -> tuple[Row, ReleaseFacts]:
        with self.begin() as work:
            found = work.rows.result(attempt_id, grace_cutoff(self.now()))
        if found is None:
            raise DomainError("not_found")
        row, facts = found
        if identity.role == "student":
            if row["studentId"] != str(identity.user_id):
                raise DomainError("not_found")
        elif str(identity.user_id) not in row["classTeacherIds"]:
            raise DomainError("not_found")
        return row, facts

    def _feedback(self, attempt_id: UUID) -> list[Row]:
        with self.begin() as work:
            return work.rows.feedback(attempt_id)


# Allowlists: a field that is not named here never reaches the client.


def _pending(row: Row, facts: ReleaseFacts, identity: Identity) -> Row:
    return {
        "released": False,
        "status": shown_status(identity.role, row["status"]),
        "expectedAt": expected_at(facts).astimezone(UTC).isoformat(),
        "testTitle": row["testTitle"],
        "submittedAt": _utc(row["finalizedAt"]) if row["finalizedAt"] else None,
    }


def _result(row: Row, *, released: bool, feedback: list[Row]) -> Row:
    run, items = row["run"], row["items"]
    right = {i["number"] for i in items if i["correct"]}
    out: Row = {
        "released": released,
        "status": row["status"],
        "attemptNumber": row["number"],
        "maxAttempts": row["assignment"]["maxAttempts"],
        "testTitle": row["testTitle"],
        "submittedAt": _utc(row["finalizedAt"]),
        "correct": run["correct"],
        "total": run["total"],
        "percent": float(run["percent"]),
        "isTrial": row["isTrial"],
        "countsForProgress": counts_for_progress(
            number=row["number"], mode=row["mode"], is_trial=row["isTrial"]
        ),
        "sections": [
            {
                "position": s["position"],
                "title": s["title"],
                "unitsPrimary": s["unitsPrimary"],
                "unitsSecondary": s["unitsSecondary"],
                "correct": len(right.intersection(s["numbers"])),
                "total": len(s["numbers"]),
            }
            for s in row["sections"]
        ],
        "items": [
            {"number": i["number"], "answer": i["given"], "correct": i["correct"], "key": i["accepted"]}
            for i in items
        ],
        "comments": [{"number": n} | comment for n, comment in _comments(feedback).items()],
    }
    if run["scoreUpdatedAt"] is not None:  # a released score changed after a key correction
        out["scoreUpdatedAt"] = _utc(run["scoreUpdatedAt"])
    if run["band"] is not None:  # key absent, never null, for tests without a band
        out["band"] = run["band"]
        out["bandLabel"] = "estimated"
        out["bandTableVersion"] = run["bandTableVersion"]
    return out


def _items(row: Row, questions: list[Row], feedback: list[Row], *, generating: bool) -> list[Row]:
    marks = {i["number"]: i for i in row["items"]}
    comments = _comments(feedback)
    causes = {f["number"]: f["cause"] for f in feedback}
    items = []
    for q in questions:
        number, kind, stored = q["number"], q["type"], q["explanation"]
        mark: dict[str, Any] = marks.get(number, {})
        accepted, given, correct = mark.get("accepted", []), mark.get("given"), mark.get("correct", False)
        explanation = stored and {
            "correct": stored["correct"],
            "chosen": chosen_reason(stored["options"], kind, q["options"], accepted, given),
        }
        items.append(
            {
                "number": number,
                "type": kind,
                "sectionTitle": q["sectionTitle"],
                "prompt": q["prompt"],
                "options": q["options"],
                "choices": marked_choices(kind, q["options"], accepted, given),
                "answer": given,
                "correct": correct,
                "key": accepted,
                "explanation": explanation,
                "explanationState": explanation_state(
                    explained=stored is not None, lacking=_lacking(q), generating=generating
                ),
                "comment": comments.get(number),
                "cause": shown_cause(causes.get(number), correct=correct),
            }
        )
    return items


def _lacking(q: Row) -> bool:
    return lacks_explanation(prompt=q["prompt"], has_key=q["hasKey"], explained=q["explanation"] is not None)


def _comments(feedback: list[Row]) -> dict[int, Row]:
    return {
        f["number"]: {"text": f["comment"], "updatedAt": _utc(f["updatedAt"])}
        for f in feedback
        if f["comment"] is not None
    }


def _utc(value: str) -> str:
    return datetime.fromisoformat(value).astimezone(UTC).isoformat()
