"""What a number in the chat stands for: a question, a place in the test, a count, or a band. Pure.

The word next to a number tells. A number without such a word may be a question when the student writes it,
and a band when the AI writes it near the word "band".
"""

import re
import unicodedata

# "3", "3, 5 và 6", "3-5". Stops before a decimal.
_LIST = r"\d+(?:(?:-|\s*(?:,|&|(?:và|va|với|voi|and|đến|den|to)\s)\s*)\d+)*(?![.,]?\d)"
_WHICH = r"(?: số| so| thứ| number| no)?[ #]*"
_QUESTION = re.compile(rf"(?<!\w)(?:c[âa]u(?: h[ỏo]i)?|questions?|q\.?){_WHICH}({_LIST})")
_PLACE = re.compile(
    r"(?<!\w)(?:đoạn(?: văn)?|doan|dòng|dong|phần|phan|bài(?: đọc)?|bai|trang|ý|cách|bước|ví dụ|vi du"
    r"|paragraphs?|passages?|lines?|sections?|parts?|pages?|steps?|options?|examples?)"
    rf"{_WHICH}{_LIST}"
)
_NOUN = (
    r"(?:c[âa]u|đề|đoạn|doan|dòng|dong|ý|lỗi|loi|phút|phut|v[íi] d[ụu]|vd|lý do|lí do|điều|cách|bước"
    r"|questions?|paragraphs?|passages?|lines?|mistakes?|errors?|minutes?|words?|examples?|reasons?"
    r"|things?|ways?|steps?|tips?|options?)\b"
)
_COUNT = re.compile(rf"(?<![\w.,])\d+(?:\s*[-–]\s*\d+)?(?=\s+{_NOUN})")
# Only of the AI: "is 5 wrong?" asks about question 5.
_RIGHT_OR_WRONG = re.compile(r"(?<![\w.,])\d+(?=\s+(?:correct|wrong)\b)")
# A score: "3/4", "28/40", "3 trong 4 câu", "3 out of 4". But "6/7" and "7 out of 9" may be a band.
_OF = r"(?:trong(?: tổng)?(?: số)?|trên(?: tổng)?(?: số)?|(?:out )?of(?: the)?)"
_SHARE = re.compile(
    r"(?<![\w.,])(?:[0-3]\s*/\s*\d+|\d+\s*/\s*\d{2,}"
    rf"|\d+\s*(?:/|{_OF})\s*\d+(?=\s+{_NOUN})"
    rf"|\d+\s*{_OF}\s*(?!9\b)\d+(?=\s*(?:[.,;:!?)]|$)))"
)

_BARE = re.compile(r"(?<!\d)(?<!\d\.)\d{1,4}(?!\d|\.\d)")

_BAND = re.compile(r"(?<![^\W\d_])bands?(?![^\W\d_])")
_BAND_THEN_NUMBER = re.compile(r"(?<![^\W\d_])bands?[\s:]*\d(?!\d)")
_ONE_DIGIT = r"(?<![\w.,])\d"
_MAYBE_BAND = re.compile(rf"{_ONE_DIGIT}(?:[.,]\d{{1,2}})?(?![\d%]|[.,]\d|(?:st|nd|rd|th)\b)")
_DECIMAL = re.compile(rf"{_ONE_DIGIT}[.,]\d{{1,2}}(?![\d%]|[.,]\d)")
_LIST_MARKER = re.compile(r"^[ \t]*\d+[.)]\s", re.MULTILINE)
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")


def _lower(text: str) -> str:
    return re.sub("[*_`]", "", unicodedata.normalize("NFC", text).lower())


def _unexplained(text: str) -> str:
    """The text without the numbers that the word next to them explains."""
    for pattern in (_QUESTION, _PLACE, _SHARE, _COUNT):
        text = pattern.sub(" # ", text)
    return text


def question_numbers(text: str) -> tuple[list[int], list[int]]:
    """Numbers called a question ("câu 3", "Q3"), and those that stand alone and may be one ("3?")."""
    text = _lower(text)
    named = [int(n) for m in _QUESTION.finditer(text) for n in re.findall(r"\d+", m[1])]
    return named, [int(n) for n in _BARE.findall(_unexplained(text))]


def gives_band(text: str) -> bool:
    """Whether a text that says "band" also gives one.

    A decimal counts anywhere, a single digit only in the sentence with "band" and the ones next to it.
    """
    text = _LIST_MARKER.sub("", _lower(text))
    if not _BAND.search(text):
        return False
    if _BAND_THEN_NUMBER.search(text):
        return True
    text = _RIGHT_OR_WRONG.sub(" # ", _unexplained(text))
    if _DECIMAL.search(text):
        return True
    sentences = [s for s in _SENTENCE_END.split(text) if s.strip()]
    return any(
        _BAND.search(s) and _MAYBE_BAND.search("\n".join(sentences[max(0, n - 1) : n + 2]))
        for n, s in enumerate(sentences)
    )
