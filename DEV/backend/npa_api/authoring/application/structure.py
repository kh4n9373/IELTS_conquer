"""The one question schema. Teachers send it, the PDF parser returns it, and both write through here."""

from typing import Annotated, Literal
from uuid import UUID, uuid5

from pydantic import Field, field_validator, model_validator

from ...shared.application.fields import Body, NameField, OptionField, PassageField, PromptField
from ...shared.domain.question_types import QUESTION_GROUPS, QuestionType
from ..domain.answer_key import normalize_answers

MAX_SECTIONS = 10
MAX_QUESTIONS = 200
Minutes = Annotated[int, Field(ge=1, le=300)]
Pages = Annotated[list[Annotated[int, Field(ge=1, le=5000)]], Field(max_length=50)]
Units = Annotated[list[NameField], Field(max_length=50)]
Number = Annotated[int, Field(ge=1, le=MAX_QUESTIONS)]


class RangeBody(Body):
    """PDF tests mapped by hand: a run of numbers sharing one type."""

    from_: Annotated[int, Field(ge=1, le=MAX_QUESTIONS, alias="from")]
    to: Number
    questionType: QuestionType  # noqa: N815
    wordLimit: Annotated[int, Field(ge=1, le=20)] | None = None  # noqa: N815
    answerGroup: Number | None = None  # noqa: N815

    @model_validator(mode="after")
    def check(self) -> "RangeBody":
        if self.from_ > self.to:
            raise ValueError("invalid range")
        if self.wordLimit is not None and QUESTION_GROUPS[self.questionType] != "completion":
            raise ValueError("word limit applies to completion types only")
        return self


class TypedAt(Body):
    """When an answer was typed: the page's own count then, and the `keyRevision` it had last read."""

    number: Annotated[int, Field(ge=0, lt=2**31)]
    revision: Annotated[int, Field(ge=0, lt=2**31)]


class QuestionBody(Body):
    """One question. `answers` None leaves the key alone; [] clears this question's answer.

    `id` says which stored question this is, whatever its number is now; null is a new one.
    `answerFrom` says where the page has `answers` from: the teacher changed them since the last save
    (`typing`), typed them on this visit and saved them (`typed`), or only opened them (`stored`).
    Without it, an answer that differs from the stored one counts as typed.
    `uid` is the page's own number for a question it has no id for: sent twice, it is still one question."""

    id: Annotated[UUID, Field(strict=False)] | None = None
    number: Number
    questionType: QuestionType  # noqa: N815
    wordLimit: Annotated[int, Field(ge=1, le=20)] | None = None  # noqa: N815
    prompt: PromptField = ""
    options: Annotated[list[OptionField], Field(max_length=26)] = []
    answerGroup: Number | None = None  # noqa: N815  # "choose two": graded together, either order
    answers: Annotated[list[str], Field(max_length=20)] | None = None
    answerFrom: Literal["typing", "typed", "stored"] | None = None  # noqa: N815
    typedAt: TypedAt | None = None  # noqa: N815
    uid: Annotated[int, Field(ge=1, lt=2**53)] | None = None

    @model_validator(mode="after")
    def only_held(self) -> "QuestionBody":
        """A page that sends `uid` knows when each answer was typed. Without that, it only holds it."""
        if self.uid is not None and self.typedAt is None and self.answerFrom == "typing":
            self.answerFrom = "stored"
        return self

    @field_validator("answers")
    @classmethod
    def clean(cls, value: list[str] | None) -> list[str] | None:
        return normalize_answers(value) if value else value


class SectionBody(Body):
    title: NameField
    body: PassageField = ""
    questions: Annotated[list[QuestionBody], Field(max_length=MAX_QUESTIONS)] = []
    suggestedMinutes: Minutes | None = None  # noqa: N815
    passagePages: Pages = []  # noqa: N815
    questionPages: Pages = []  # noqa: N815
    unitsPrimary: Units = []  # noqa: N815
    unitsSecondary: Units = []  # noqa: N815
    ranges: Annotated[list[RangeBody], Field(max_length=50)] = []


class StructureBody(Body):
    sections: Annotated[list[SectionBody], Field(max_length=MAX_SECTIONS)]

    @model_validator(mode="after")
    def unique_numbers(self) -> "StructureBody":
        numbers = [n for _, n, *_ in self.rows()]
        if len(numbers) != len(set(numbers)) or len(numbers) > MAX_QUESTIONS:
            raise ValueError("repeated question number")
        ids = [i for i in self.ids().values() if i is not None]
        if len(ids) != len(set(ids)):
            raise ValueError("repeated question id")
        uids = [q.uid for s in self.sections for q in s.questions if q.uid is not None]
        if len(uids) != len(set(uids)):
            raise ValueError("repeated question uid")
        return self

    def ids(self) -> dict[int, UUID | None]:
        """By number, only for the questions sent with an id. Null counts: it says the question is new."""
        return {q.number: q.id for s in self.sections for q in s.questions if "id" in q.model_fields_set}

    def rows(self) -> list[tuple[int, int, str, int | None, int | None, str, list[str]]]:
        """Every question as (section index, number, type, word limit, answer group, prompt, options)."""
        return [
            (i, n, r.questionType, r.wordLimit, r.answerGroup, "", [])
            for i, s in enumerate(self.sections)
            for r in s.ranges
            for n in range(r.from_, r.to + 1)
        ] + [
            (i, q.number, q.questionType, q.wordLimit, q.answerGroup, q.prompt, q.options)
            for i, s in enumerate(self.sections)
            for q in s.questions
        ]


class SaveNumber(Body):
    """`page` is a random number the page picks when it loads; `number` goes up with each of its saves."""

    page: Annotated[int, Field(ge=0, lt=2**53)]
    number: Annotated[int, Field(ge=1, lt=2**31)]


class StructureSave(StructureBody):
    """What the page sends. Without `save` (a page opened before it existed) it is always written."""

    save: SaveNumber | None = None

    def new_ids(self, test_id: UUID) -> dict[int, UUID]:
        """By number, for the questions the page has no id for: the same question always gets the same one."""
        if self.save is None:
            return {}
        return {
            q.number: uuid5(test_id, f"{self.save.page}:{q.uid}")
            for s in self.sections
            for q in s.questions
            if q.id is None and q.uid is not None
        }
