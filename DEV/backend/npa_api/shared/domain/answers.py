"""How an answer is read: one form for matching, and the values a question lets a student pick."""

import re
import unicodedata
from typing import Any, Literal

RuleSet = Literal["standard-1", "pilot-1"]

_TRAILING = ".,;:!?"
_FORMS = {
    "tfng": {"t": "true", "f": "false"},
    "ynng": {"y": "yes", "n": "no"},
}
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_FIXED = {"tfng": ["TRUE", "FALSE", "NOT GIVEN"], "ynng": ["YES", "NO", "NOT GIVEN"]}


def normalize(text: str) -> str:
    s = " ".join(unicodedata.normalize("NFC", text).split())
    return s.rstrip(_TRAILING + " ").casefold()


def canonical(question_type: str, text: str, rules: RuleSet) -> str:
    s = normalize(text)
    if question_type == "multiple_choice_multi":
        # "C, A" and "a,c" are the same pick: an unordered set of option letters.
        return ",".join(sorted(set(re.findall(r"[a-z]", s))))
    forms = dict(_FORMS.get(question_type, {}))
    if rules == "pilot-1" and question_type in _FORMS:
        forms["ng"] = "not given"
    return forms.get(s, s)


def canon(question_type: str, text: str) -> str:
    # pilot-1 also folds "NG" into "not given", which only helps a lookup.
    return canonical(question_type, text, "pilot-1")


def key_values(question_type: str, accepted: list[str]) -> set[str]:
    values = {canon(question_type, a) for a in accepted}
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


def marked_choices(
    question_type: str, options: list[str], accepted: list[str], given: str | None
) -> list[dict[str, Any]] | None:
    """Each pickable value with "key", "wrong" (the student's wrong pick) or None. None: free text."""
    values = choices(question_type, options)
    if not values:
        return None
    keys = key_values(question_type, accepted)
    picked = key_values(question_type, [given]) if given and given.strip() else set()
    out = []
    for n, value in enumerate(values):
        v = canon(question_type, value)
        mark = "key" if v in keys else "wrong" if v in picked else None
        label, text = (value, options[n]) if lettered(question_type) else ("", value)
        out.append({"label": label, "text": text, "mark": mark})
    return out


def chosen_reason(
    options: dict[str, str], question_type: str, accepted: list[str], given: str | None
) -> str | None:
    """Why the student's own pick is wrong; None when blank, correct or not explained."""
    if given is None or not normalize(given):
        return None
    pick = canon(question_type, given)
    if pick in {canon(question_type, a) for a in accepted}:
        return None
    if question_type == "multiple_choice_multi":
        key = key_values(question_type, accepted)
        found = [options[c] for c in pick.split(",") if c not in key and c in options]
        return "\n".join(found) or None
    return options.get(pick)
