"""The explanation writer with the real Groq and Gemini, on an invented exam. Costs money, never by default.

It calls the provider and `parse_reply` as the worker does, without a worker or a database. The code tells
what was kept and why the rest was not. Whether a kept text agrees with the key is for the reader.
"""

import os
from collections import Counter
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import httpx
import pytest
from test_review_chat_live import MARKER, PASSAGE, Live

from npa_api.shared.domain.answers import canon, choices, key_values
from npa_api.shared.infrastructure.gemini import DEFAULT_MODEL
from npa_api.tutoring.application.ports import Llm, LlmError
from npa_api.tutoring.domain.explanations import (
    MAX_TEXT,
    REPLY_SCHEMA,
    Item,
    batches,
    build_prompt,
    parse_reply,
    quotable,
)
from npa_api.tutoring.domain.review_chat import false_quotes
from npa_api.tutoring.infrastructure.llm import GROQ_MODEL, gemini, groq

# As an imported exam has them: the list is in the prompt, and the options are what the student picks.
HEADINGS = """Choose the correct heading for the paragraph.

i  A teacher's early life
ii  New research in an old place
iii  Saved by those who cared
iv  Problems with keeping time
v  The price of a watch

"""
NUMERALS = ["i", "ii", "iii", "iv", "v"]
PARAGRAPHS = ["A", "B", "C", "D"]
QUESTIONS: list[tuple[str, str, list[str], list[str]]] = [
    ("tfng", "The first clock garden was in front of the customs house.", [], ["TRUE"]),
    ("tfng", "Marrand was still working as a teacher when she suggested the garden.", [], ["FALSE"]),
    ("tfng", "Ilse Marrand travelled abroad to study flowers.", [], ["NOT GIVEN"]),
    ("tfng", "Fishermen often complained that the garden showed the wrong time.", [], ["FALSE"]),
    ("tfng", "The town council pays for the laboratory.", [], ["NOT GIVEN"]),
    ("tfng", "The evening primrose now opens earlier than it did in Marrand's day.", [], ["TRUE"]),
    ("tfng", "The society's garden was the first in the country to charge a fee.", [], ["NOT GIVEN"]),
    (
        "multiple_choice",
        "Why did the first clock garden stop being useful for telling the time?",
        [
            "Its flowers died in the winter.",
            "Rail travel needed more exact time.",
            "Fishermen complained about it.",
            "Most sailors bought watches.",
        ],
        ["B"],
    ),
    (
        "multiple_choice",
        "Who was the first clock garden meant to help?",
        [
            "Travellers who had to catch a train",
            "Visitors who paid for a ticket",
            "Pupils who were learning about plants",
            "Sailors who had no money for a watch",
        ],
        ["D"],
    ),
    (
        "multiple_choice",
        "What did Marrand's former pupils do after the vote of 1893?",
        [
            "They dug up the flower beds.",
            "They planted a new garden elsewhere.",
            "They raised money and bought the land.",
            "They asked the council for a lower rent.",
        ],
        ["C"],
    ),
    (
        "multiple_choice_multi",
        "Which TWO things does the passage say about the garden today?",
        [
            "It closes in the winter.",
            "Volunteers plant the beds again each spring.",
            "It has about 60,000 visitors a year.",
            "It belongs to the town council.",
            "It stands beside the railway.",
        ],
        ["B,C"],
    ),
    ("matching_headings", HEADINGS + "Paragraph B", NUMERALS, ["iv"]),
    ("matching_headings", HEADINGS + "Paragraph C", NUMERALS, ["iii"]),
    ("matching_headings", HEADINGS + "Paragraph D", NUMERALS, ["ii"]),
    ("matching_information", "Which paragraph compares two sources of income?", PARAGRAPHS, ["C"]),
    ("matching_information", "Which paragraph says why a group was not upset?", PARAGRAPHS, ["B"]),
    ("sentence_completion", "The society asked visitors to pay a modest ______.", [], ["fee"]),
    ("sentence_completion", "Each bed held a ______ that opened at a different hour.", [], ["species"]),
    ("short_answer", "What told fishermen when to leave?", [], ["tide bell", "the tide bell"]),
    ("summary_completion", "Marrand's notebooks can now be read ______.", [], ["online"]),
]


def exam() -> list[Item]:
    return [Item(uuid4(), n, *question, PASSAGE) for n, question in enumerate(QUESTIONS, 1)]


def why_dropped(text: Any, sources: list[str]) -> str:
    """Why `parse_reply` refused a text."""
    if not isinstance(text, str) or not text.strip():
        return "not written"
    found = false_quotes(" ".join(text.split()), sources)
    return f"false quote {found}" if found else f"cut at {MAX_TEXT} characters inside a quote"


def outcome(batch: list[Item], reply: dict[str, Any]) -> list[tuple[Item, str, dict[str, str], list[str]]]:
    """Each question: what became of its explanation and of the reasons, and the kept texts that were cut."""
    kept = {e.question_id: e for e in parse_reply(batch, reply)}
    entries: dict[Any, dict[str, Any]] = {}
    for entry in reply.get("items") or []:
        entries.setdefault(entry.get("number"), entry)
    out = []
    for item in batch:
        entry, sources, explanation = entries.get(item.number, {}), quotable(item), kept.get(item.question_id)
        kind = item.question_type
        written = {
            canon(kind, str(o.get("answer")), item.options): o.get("reason")
            for o in reversed(entry.get("options") or [])
        }
        wrong = [v for c in choices(kind, item.options) if (v := canon(kind, c, item.options))]
        reasons = {}
        for value in [v for v in wrong if v not in key_values(kind, item.accepted, item.options)]:
            if explanation and value in explanation.options:
                reasons[value] = "kept"
            elif explanation:
                reasons[value] = why_dropped(written.get(value), sources)
            else:
                reasons[value] = "dropped with its explanation"
        texts = [explanation.correct, *explanation.options.values()] if explanation else []
        state = "kept" if explanation else why_dropped(entry.get("correct"), sources)
        out.append((item, state, reasons, [t for t in texts if len(t) == MAX_TEXT]))
    return out


def connect_groq(key: str, client: httpx.Client) -> Llm:
    return groq(key, client, os.environ.get("GROQ_MODEL") or GROQ_MODEL)


def connect_gemini(key: str, client: httpx.Client) -> Llm:
    return gemini(key, client, os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL)


@pytest.fixture(
    scope="module", params=[("groq", connect_groq), ("gemini", connect_gemini)], ids=lambda p: p[0]
)
def live(request: pytest.FixtureRequest) -> Live:
    return Live(*request.param)


@pytest.fixture(scope="module")
def rows() -> Iterator[list[str]]:
    found: list[str] = []
    yield found
    print("\n\n| Provider | Run | Kept | Dropped | Reasons kept | Reasons dropped | Kept but cut |")
    print("|---|---|---|---|---|---|---|")
    print("\n".join(found))
    if not any("NOT RUN" not in row for row in found):
        pytest.fail("NOTHING WAS RUN: no provider answered")


@pytest.mark.live
@pytest.mark.parametrize("run", [1, 2])
def test_the_real_ai_explains_every_question(live: Live, rows: list[str], run: int) -> None:
    [batch] = batches(exam())
    try:
        reply = live(build_prompt(batch), REPLY_SCHEMA)
    except LlmError as err:
        rows.append(f"| {live.name} | {run} | {f'NOT RUN: {live.stopped}' if live.stopped else err.code} |")
        if live.stopped:
            pytest.skip(f"{live.name} NOT RUN: {live.stopped}")
        raise
    found = outcome(batch, reply)
    texts = {e.question_id: e for e in parse_reply(batch, reply)}
    entries = {e.get("number"): e for e in reversed(reply.get("items") or [])}
    for item, state, reasons, _ in found:
        print(f"\n--- {live.name} · run {run} · {item.number} · key {item.accepted} · {state}")
        kept = texts.get(item.question_id)
        print(kept.correct if kept else entries.get(item.number))
        for value, how in reasons.items():
            print(f"  [{value}] {kept.options[value] if kept and how == 'kept' else how}")
    states = Counter(state == "kept" for _, state, _, _ in found)
    # A dropped explanation takes its reasons with it, so only those of kept ones are counted.
    options = Counter(
        how == "kept" for _, state, how_all, _ in found if state == "kept" for how in how_all.values()
    )
    cut = sum(len(long) for *_, long in found)
    counts = [states[True], states[False], options[True], options[False], cut]
    rows.append(f"| {live.name} | {run} | {' | '.join(map(str, counts))} |")
    assert MARKER not in str(texts)
    assert not states[False], [(i.number, state) for i, state, *_ in found if state != "kept"]
