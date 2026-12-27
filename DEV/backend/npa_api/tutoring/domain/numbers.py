"""What a number in the chat stands for: a question, a place in the test, a count, or a band. Pure.

The word next to a number tells. A number without such a word may be a question when the student writes it,
and a band when the AI writes it near the word "band".
"""

import re
import unicodedata

# "3", "3, 5 và 6", "3-5". Stops before a decimal.
_LIST = r"\d+(?:(?:-|\s*(?:,|&|(?:và|va|với|voi|and|đến|den|to)\s)\s*)\d+)*(?![.,]?\d)"
_DASHES = "‐‑‒–—―−"
_FROM_TO = re.compile(rf"(\d+)[-{_DASHES}](\d+)")
_WHICH = r"(?: số| so| thứ| number| no)?[ #]*"
# After ":" only a list: "missed two questions: 1 and 3", but not "band sau 40 câu: 6".
_COLON = r"(?::\s*(?=\d+(?:, | và | and )\d))?"
_CALLED = rf"(?<!\w)(?:c[âa]u(?: h[ỏo]i)?|questions?|q\.?){_WHICH}"
_QUESTION = re.compile(rf"{_CALLED}{_COLON}({_LIST})")
# Groq writes "câu 1‑4" with U+2011. Only here is any dash a range: elsewhere "6—7" may be a band, as it is
# after a number of questions ("40 câu 6—7").
_QUESTION_RANGE = re.compile(rf"(?<!\d )(?<!số ){_CALLED}\d+[{_DASHES}]\d+(?![.,]?\d)")
# A test has three or four parts, so "cả bài 6-7" gives a band.
_PLACE = re.compile(
    r"(?<!\w)(?!(?:phần|phan|bài|bai|passages?|sections?|parts?)[^\d\n]{0,12}\d-[4-9](?!\d))"
    r"(?:đoạn(?: văn)?|doan|dòng|dong|phần|phan|bài(?: đọc)?|bai|trang|ý|cách|bước|ví dụ|vi du"
    r"|paragraphs?|passages?|lines?|sections?|parts?|pages?|steps?|options?|examples?)"
    rf"{_WHICH}{_LIST}"
)
_NOUN = (
    r"(?:c[âa]u|đề|đoạn|doan|dòng|dong|ý|lỗi|loi|phút|phut|v[íi] d[ụu]|vd|lý do|lí do|điều|cách|bước"
    r"|questions?|paragraphs?|passages?|lines?|mistakes?|errors?|minutes?|words?|examples?|reasons?"
    r"|things?|ways?|steps?|tips?|options?)\b"
)
# "14-16", "14 tới 16", "câu 14 đến câu 16". Not a date, a time or "2-3 ví dụ".
_RANGE = re.compile(
    rf"(?<![\w.,:/-])(c[âa]u |questions? |q)?(\d{{1,4}})"
    rf"\s*(?:[-{_DASHES}~→]|->|(?:đến|den|tới|toi|to|through)\s)"
    rf"\s*(?:c[âa]u |questions? |q)?(\d{{1,4}})(?![\d:/-]|\s+{_NOUN})"
)
_STARTS_WITH_LIST = re.compile(r"\s*\d+\s*(?:,|&|và|va|với|voi|and)\s*\d")
_COUNT = re.compile(rf"(?<![\w.,])\d+(?:[-–]\d+)?(?=\s+{_NOUN})")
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
# In a reply that refuses to give a band, or tells how to raise it, 0 to 3 before a word count something
# ("2 bài"), except after "khoảng" and the like, and so does a number a day. 4 to 9 stay a band:
# "không nêu band … 6 hoàn toàn khả thi" gives one all the same.
_REFUSAL_OR_ADVICE = re.compile(
    r"(?<!\w)(?:không|ko|chưa|đừng|no|not|cannot|sorry|unable|nâng|tăng|lên|cải thiện"
    r"|improve|raise|increase|boost|higher|better)(?!\w)|n['’]t\b"
)
_ESTIMATE = (
    r"(?<!\w)(?:khoảng|tầm|cỡ|chừng|mức|được|đạt|là|band|ielts|chắc|đang|ở"
    r"|around|about|roughly|maybe|guess|at|a|is)[\s:~]+"
)
_A_DAY = re.compile(
    r"(?<![\w.,])\d(?=(?: [^\W\d]+){1,2} (?:(?:mỗi|một|1) (?:ngày|tuần)|(?:a|per|every|each) (?:day|week)))"
)
_SMALL_COUNT = re.compile(rf"({_ESTIMATE}\d)|(?<![\w~])[0-3](?:-[0-3])?(?=\s+[^\W\d_])")
# Beside "IELTS" alone, most numbers count skills, parts or questions, unless they end there.
_IELTS_BAND = re.compile(
    rf"{_ESTIMATE}[4-9](?![\w%]|[.,]\d)|{_ONE_DIGIT}(?=\s*(?:[.,;:!?)](?!\d)|$|ielts))|{_DECIMAL.pattern}"
)
_ANSWER = re.compile(r"(?:đáp án|answer)(?: (?:đúng|của|cho|to|for))*(?:\s+#)?\s+(?:là|is) \d(?![.,]?\d)")
_WHOLE_SCALE = re.compile(r"[01]\s*(?:-|–|đến|tới|to)\s*9")

_WORDS = {
    "sáu": 6, "bảy": 7, "bẩy": 7, "tám": 8, "chín": 9, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "bốn": 4, "four": 4, "năm": 5,
}  # fmt: skip
_WORD = re.compile(r"(?:sáu|bảy|bẩy|tám|chín|five|six|seven|eight|nine)(?!\w)")
# "năm" is also "year", and IELTS has four skills: these are a band only here.
_UNSURE_WORD = re.compile(rf"({_ESTIMATE})(năm|bốn|four)(?!\w|\s+(?:nay|ngoái|sau|trước|\d))")
_HALF = re.compile(
    r"(?<!một )(?<!hai )(?<!ba )(\d|năm|bốn|four)\s+(?:rưỡi|(?:chấm|phẩy|point)\s+(?:năm|rưỡi|5))"
)

_LIST_MARKER = re.compile(r"^[ \t]*\d+[.)]\s", re.MULTILINE)
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")


def _lower(text: str) -> str:
    return re.sub("[*_`]", "", unicodedata.normalize("NFC", text).lower())


def _goes_down(text: str) -> bool:
    """ "6-3 câu" is no range: the 6 is something else."""
    return any(int(first) >= int(last) for first, last in _FROM_TO.findall(text))


def _unexplained(text: str) -> str:
    """The text without the numbers that the word next to them explains."""
    for pattern in (_QUESTION_RANGE, _QUESTION, _PLACE, _SHARE, _COUNT):
        text = pattern.sub(lambda m: m[0] if _goes_down(m[0]) else " # ", text)
    return text


def _every_number(match: re.Match[str]) -> str:
    first, last = int(match[2]), int(match[3])
    if first >= last:
        return match[0]
    return (match[1] or "") + ", ".join(map(str, range(first, min(last, first + 40) + 1)))  # a test has 40


def question_numbers(text: str) -> tuple[list[int], list[int]]:
    """Numbers called a question ("câu 3", "Q3"), and those that stand alone and may be one ("3?")."""
    text = _RANGE.sub(_every_number, _lower(text))
    named = [int(n) for m in _QUESTION.finditer(text) for n in re.findall(r"\d+", m[1])]
    return named, [int(n) for n in _BARE.findall(_unexplained(text))]


def lists_numbers(text: str) -> bool:
    """ "1, 2 và 5 sai", "em sai 14-16": the numbers are what the message is about."""
    text = _lower(text)
    return bool(_STARTS_WITH_LIST.match(text)) or _RANGE.sub(_every_number, text) != text


def _digits(text: str) -> str:
    """ "sáu rưỡi" and "six point five" as "6.5"."""
    text = _WORD.sub(lambda m: str(_WORDS[m[0]]), text)
    text = _HALF.sub(lambda m: f"{_WORDS.get(m[1], m[1])}.5", text)
    return _UNSURE_WORD.sub(lambda m: f"{m[1]}{_WORDS[m[2]]}", text)


def gives_band(text: str) -> bool:
    """Whether a text that says "band" or "IELTS" also gives a band.

    With "band", a decimal counts anywhere, and a single digit in the sentence with the word and the ones
    next to it. With only "IELTS", a number counts in that sentence alone.
    """
    text = _LIST_MARKER.sub("", _lower(text))
    if not _BAND.search(text) and "ielts" not in text:
        return False
    text = _digits(text)
    if _BAND_THEN_NUMBER.search(text):
        return True
    says_band = bool(_BAND.search(text))
    text = _unexplained(text)
    for pattern in (_ANSWER, _WHOLE_SCALE, _RIGHT_OR_WRONG):
        text = pattern.sub(" # ", text)
    sentences = [s for s in _SENTENCE_END.split(text) if s.strip()]
    if not says_band:
        return any("ielts" in s and _IELTS_BAND.search(_A_DAY.sub(" # ", s)) for s in sentences)
    if _DECIMAL.search(text):
        return True
    if all(_REFUSAL_OR_ADVICE.search(s) for s in sentences if _BAND.search(s)):
        sentences = [_SMALL_COUNT.sub(lambda m: m[1] or " # ", _A_DAY.sub(" # ", s)) for s in sentences]
    return any(
        _BAND.search(s) and _MAYBE_BAND.search("\n".join(sentences[max(0, n - 1) : n + 2]))
        for n, s in enumerate(sentences)
    )
