"""How an answer is read: one form for matching, and the values a question lets a student pick."""

import re
import unicodedata
from collections.abc import Sequence
from typing import Any, Literal

RuleSet = Literal["standard-1", "pilot-1"]

# The longest option, so also the longest answer of a student or a key: a pick is the whole option.
MAX_ANSWER = 300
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
_LABEL = re.compile(r"\(?([a-z]+)(?:[.):]|\s?[-–—]?\s|$)")


def normalize(text: str) -> str:
    s = " ".join(unicodedata.normalize("NFC", text).split())
    return s.rstrip(_TRAILING + " ").casefold()


def lettered(question_type: str) -> bool:
    return question_type.startswith("multiple_choice")


def listed(question_type: str, options: Sequence[str]) -> bool:
    """The room shows these options as a list and sends the whole one. Multiple choice sends a letter."""
    return bool(options) and not lettered(question_type)


def labelled(options: Sequence[str]) -> dict[str, str]:
    """Each label with its whole option: {"iv": "iv. problems with keeping time"}.

    Only when the list runs A, B, C… or i, ii, iii… from the start. Then the label and the place in the
    list name the same option, so "A new idea" or "B. Brown" in other lists is never read as a label.
    """
    forms = [normalize(o) for o in options]
    labels = [m[1] if (m := _LABEL.match(f)) else "" for f in forms]
    if len(labels) > 1 and any(labels == run[: len(labels)] for run in _LABEL_RUNS):
        return dict(zip(labels, forms, strict=True))
    return {}


def _whole_option(s: str, options: Sequence[str]) -> str:
    """The option that a label, or the words after it, stand for. `s` itself when that is not exactly one.

    A key is often the label alone. A whole option comes first, so a pick is never read as another option.
    """
    by_label = labelled(options)
    if s in by_label.values():
        return s
    if whole := by_label.get(s.strip("()")):
        return whole
    same = [o for o in by_label.values() if s and _LABEL.sub("", o, count=1).strip() == s]
    return same[0] if len(same) == 1 else s


def canonical(question_type: str, text: str, rules: RuleSet, options: Sequence[str]) -> str:
    s = normalize(text)
    if question_type == "multiple_choice_multi":
        # "C, A" and "a,c" are the same pick: an unordered set of option letters.
        return ",".join(sorted(set(re.findall(r"[a-z]", s))))
    forms = dict(_FORMS.get(question_type, {}))
    if question_type in _FORMS and (rules == "pilot-1" or options):  # an "NG" in a list can only mean this
        forms["ng"] = "not given"
    s = forms.get(s, s)
    return _whole_option(s, options) if listed(question_type, options) else s


def canon(question_type: str, text: str, options: Sequence[str]) -> str:
    # pilot-1 also folds "NG" into "not given", which only helps a lookup.
    return canonical(question_type, text, "pilot-1", options)


def key_values(question_type: str, accepted: Sequence[str], options: Sequence[str]) -> set[str]:
    values = {canon(question_type, a, options) for a in accepted}
    if question_type == "multiple_choice_multi":  # "a,c" is two letters, each correct
        return {c for v in values for c in v.split(",")}
    return values


def choices(question_type: str, options: list[str]) -> list[str]:
    """The values a student can pick, in the form they would type them."""
    if question_type in _FIXED and not options:
        return _FIXED[question_type]
    if lettered(question_type):
        return list(LETTERS[: len(options)])
    return options  # matching keys ("ii", "F") or a box of words: students write the value itself


def pickable(question_type: str, options: Sequence[str], accepted: Sequence[str]) -> bool:
    """Whether some pick is right. Always so for free text, or when the options are only on paper."""
    values = choices(question_type, list(options))
    if not values:
        return True
    # The stricter rules: without them a key "NG" marks a student who writes NOT GIVEN wrong.
    keys = {canonical(question_type, a, "standard-1", options) for a in accepted}
    picks = {canonical(question_type, v, "standard-1", options) for v in values}
    if question_type == "multiple_choice_multi":  # a pick is a set of letters, of any size
        return any(k and set(k.split(",")) <= picks for k in keys)
    return not picks.isdisjoint(keys)


def split_letters(question_type: str, accepted: Sequence[str]) -> bool:
    """Whether a key "A; C" stands where "A, C" was meant: A alone or C alone is right, but not both."""
    if question_type != "multiple_choice_multi":
        return False
    keys = {canon(question_type, a, []) for a in accepted} - {""}
    return len(keys) > 1 and all(len(k) == 1 for k in keys)


def typed_ahead(question_type: str, options: Sequence[str], accepted: Sequence[str]) -> bool:
    """Whether no part of the key is an option of the stored list yet, so it did not mean another one."""
    if listed(question_type, options):
        return not pickable(question_type, options, accepted)
    if not options:
        return False
    keys = [normalize(a) for a in accepted]
    # Letters only: the "feed" of a multiple choice is a word, not D, E and F.
    if not all(re.fullmatch(r"[a-z](?:[\s,]+[a-z])*", k) for k in keys):
        return False
    return set(LETTERS[: len(options)].casefold()).isdisjoint("".join(keys))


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
