"""How an answer is read: one form for matching, and the values a question lets a student pick."""

import re
import unicodedata
from collections.abc import Sequence
from typing import Any, Literal

from .question_types import QUESTION_GROUPS

RuleSet = Literal["standard-1", "pilot-1"]

_TRAILING = ".,;:!?"
_FORMS = {
    "tfng": {"t": "true", "f": "false"},
    "ynng": {"y": "yes", "n": "no"},
}
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_FIXED = {"tfng": ["TRUE", "FALSE", "NOT GIVEN"], "ynng": ["YES", "NO", "NOT GIVEN"]}
_ROMANS = (
    "i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx xxi xxii xxiii xxiv xxv xxvi"
)
_LABEL_RUNS = (list(LETTERS.casefold()), _ROMANS.split())
# "iv. Text", "iv) Text", "(iv) Text", "F Text", "F – Text" or the label alone.
_LABEL = re.compile(r"\(?([a-z]+)(?:[.):]|[-–—]?\s|$)")


def normalize(text: str) -> str:
    s = " ".join(unicodedata.normalize("NFC", text).split())
    return s.rstrip(_TRAILING + " ").casefold()


def _labelled(options: Sequence[str]) -> dict[str, str]:
    """Each label with its whole option: {"iv": "iv. problems with keeping time"}.

    Only when the list runs A, B, C… or i, ii, iii… from the start. Then the label and the place in the
    list name the same option, so "A new idea" or "B. Brown" in other lists is never read as a label.
    """
    forms = [normalize(o) for o in options]
    labels = [m[1] if (m := _LABEL.match(f)) else "" for f in forms]
    if len(labels) > 1 and any(labels == run[: len(labels)] for run in _LABEL_RUNS):
        return dict(zip(labels, forms, strict=True))
    return {}


def canonical(question_type: str, text: str, rules: RuleSet, options: Sequence[str]) -> str:
    s = normalize(text)
    if QUESTION_GROUPS.get(question_type) == "matching":
        # The room sends the whole option, and a key is often its label alone.
        return _labelled(options).get(s.strip("()"), s)
    if question_type == "multiple_choice_multi":
        # "C, A" and "a,c" are the same pick: an unordered set of option letters.
        return ",".join(sorted(set(re.findall(r"[a-z]", s))))
    forms = dict(_FORMS.get(question_type, {}))
    if rules == "pilot-1" and question_type in _FORMS:
        forms["ng"] = "not given"
    return forms.get(s, s)


def canon(question_type: str, text: str, options: Sequence[str]) -> str:
    # pilot-1 also folds "NG" into "not given", which only helps a lookup.
    return canonical(question_type, text, "pilot-1", options)


def key_values(question_type: str, accepted: Sequence[str], options: Sequence[str]) -> set[str]:
    values = {canon(question_type, a, options) for a in accepted}
    if question_type == "multiple_choice_multi":  # "a,c" is two letters, each correct
        return {c for v in values for c in v.split(",")}
    return values


def lettered(question_type: str) -> bool:
    return question_type.startswith("multiple_choice")


def choices(question_type: str, options: list[str]) -> list[str]:
    """The values a student can pick, in the form they would type them."""
    if question_type in _FIXED:
        return _FIXED[question_type]
    if lettered(question_type):
        return list(LETTERS[: len(options)])
    return options  # matching keys ("ii", "F") or a box of words: students write the value itself


def pickable(question_type: str, options: Sequence[str], accepted: Sequence[str]) -> bool:
    """Whether some option of a matching question is right. Always so when the options are not stored."""
    if not options or QUESTION_GROUPS.get(question_type) != "matching":
        return True
    keys = key_values(question_type, accepted, options)
    return any(canon(question_type, o, options) in keys for o in options)


def marked_choices(
    question_type: str, options: list[str], accepted: list[str], given: str | None
) -> list[dict[str, Any]] | None:
    """Each pickable value with "key", "wrong" (the student's wrong pick) or None. None: free text."""
    values = choices(question_type, options)
    if not values:
        return None
    keys = key_values(question_type, accepted, options)
    picked = key_values(question_type, [given], options) if given and given.strip() else set()
    out = []
    for n, value in enumerate(values):
        v = canon(question_type, value, options)
        mark = "key" if v in keys else "wrong" if v in picked else None
        label, text = (value, options[n]) if lettered(question_type) else ("", value)
        out.append({"label": label, "text": text, "mark": mark})
    return out


def chosen_reason(
    reasons: dict[str, str], question_type: str, options: list[str], accepted: list[str], given: str | None
) -> str | None:
    """Why the student's own pick is wrong; None when blank, correct or not explained."""
    if given is None or not normalize(given):
        return None
    pick = canon(question_type, given, options)
    if pick in {canon(question_type, a, options) for a in accepted}:
        return None
    if question_type == "multiple_choice_multi":
        key = key_values(question_type, accepted, options)
        found = [reasons[c] for c in pick.split(",") if c not in key and c in reasons]
        return "\n".join(found) or None
    return reasons.get(pick)
