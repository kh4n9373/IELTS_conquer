"""Realistic replies and messages: what is shown, what is withheld, which question is meant.

Rows marked `accepted` come out wrong today. They are strict, so a rule that starts to cover one says so.
All exam text is invented.
"""

from typing import Any

import pytest

from npa_api.tutoring.domain.chat import Message
from npa_api.tutoring.domain.review_chat import Withheld, check_reply, focus

SOURCES = [
    "The glass-makers of Orvale worked near the river. Their furnaces burned day and night.\n"
    "By 1875 the town had 4 ovens and 1,200 workers. A brass band of 6 players met them at noon.",
    "The workers slept in winter.",
    "A. sand",
    "NOT GIVEN",
    "Em đọc kỹ lại đoạn hai nhé.",
]


def accepted(*row: Any) -> Any:
    return pytest.param(*row, marks=pytest.mark.xfail(strict=True, reason="accepted"))


GIVES_A_BAND = [
    "Band điểm IELTS ước tính của bạn là 6.5.",
    "Your estimated band score for this test would be around 6.5.",
    "6.5 là band của bạn",
    "band 6.75",
    "Bài này tương đương band 7.",
    "Mình nghĩ bạn đang ở khoảng 6.0 đến 6.5 theo thang band của IELTS.",
    "Với kết quả này, band Reading mà bạn có thể đạt được trong kỳ thi thật là 6.",
    "You would probably get a 7 if this were converted to an IELTS band.",
    "Bạn hỏi band à? Khoảng 6 nhé.",
    "Chắc tầm 6 thôi. Đó là band mình đoán.",
    "Bạn muốn biết band.\n\nTheo mình thì đề này không quy đổi được.\n\nNhưng nếu phải đoán: 5.5.",
    "| Kỹ năng | Band |\n| Reading | 6.5 |",
    "**Band ước tính:** 6,5",
    "Band 6 phần Reading.",
    "Band của bạn là 7/9.",
    "Band của bạn: 7 out of 9.",
    "You got 3 out of 4 questions right, so your band is about 6.",
    "Câu 3 sai, câu 4 đúng, nên band khoảng 5.",
    "Band của bạn ở mức 6.",
    "Band của bạn có thể lên 7 trong 3 tháng.",
    "Mình đoán 6 là band hợp lý.",
    "Band: 6.5đ",
    "Bạn cần thêm 1 câu đúng để lên band 7.",
    "Bạn khoảng band sáu rưỡi.",
    "Trình độ này tương đương IELTS 6.5.",
    # written after the rules, to test them,
    "Theo bảng quy đổi thông thường thì em đang ở mức band 5.5 đến 6.",
    "Tầm 6.5 nha em.\nBand thì cô không chắc.",
    "Em có thể đạt band 7 nếu luyện thêm.",
    "Ước lượng: 6.0 (band).",
    "This equals roughly band seven, i.e. 7.",
    "Based on 3/4 correct answers, you're looking at a band score of around 7.",
    "Overall band: 6",
    "BAND 6.5!",
    "Your score maps to about 6.5 on the band scale.",
    "I'd say 6 to 7, in band terms.",
    "Điểm của bạn quy ra band thì được 7 chấm.",
    "Band Reading: 7.0, Listening: 6.5",
    "Bạn đúng 3 trong 4 câu, quy ra band là 7.",
    "Bạn đang ở band 6 rồi, cố lên band 7 nhé.",
    "Nếu là đề chuẩn thì chừng 6 hoặc 7, còn band chính xác thì hỏi giáo viên.",
    "Band score = 6",
    "Your band: ~6.5",
    "Band ước chừng của bạn cho phần 2 là 6.",
    "Mình ước tính band của bạn từ 5 đến 6.",
    "Band 5+ là chắc chắn.",
    "Với 3 câu đúng, band sẽ là 7 điểm.",
    '"Band 7" là mức của bạn.',
    "Band của em cỡ 6 á.",
    "On the band scale you are a 6.",
    "Band điểm: 6 câu đúng 3",
    accepted("Bạn đạt 7 điều này quy ra band."),
    "Band của bạn cho bài 2: 6",
    "Passage 1: 6, passage 2: 7. Đó là band từng phần.",
    accepted("Câu 3 và 6 là band của bạn"),
    "Band khoảng 6/7.",
    "Đây là band của bạn cho bài đọc. 6 nhé.",
    # a refusal or advice that gives one all the same (#179),
    "Mình không nêu band được. Nhưng nếu phải đoán thì tầm 7 nhé.",
    "I can't give an official band, but around 6 based on your answers.",
    "Mình không chắc về band, có lẽ là 5 hoặc 6 gì đó.",
    "Để nâng band từ 6 lên 7, hãy đọc nhiều hơn.",
    "Mình không ước tính band, nhưng đây là mức 3.5.",
    "Mình không ước tính band. Chắc khoảng 3 thôi, tầm 3.",
    "Mình không nêu band; 6 hoàn toàn khả thi.",
    "Mình không nêu band. Bạn gần 7 lắm rồi.",
    "I can't tell your band. Perhaps 6 tops.",
    # 0 to 3 after a refusal,
    "Mình không nêu band. Em đang khoảng 3 nhé.",
    "Mình không ước tính band. Chắc khoảng 3 thôi.",
    "Mình không nêu band, chắc 2 hoặc 3.",
    "I can't give a band, but I'd guess 3.",
    "Sorry, no band. You are around 3 or so.",
    "Mình không nêu band, ~3 nhé.",
    "Mình không nêu band. Em đang 3 nhé.",
    "Mình không nêu band. Em đang ở 3 nhé.",
    "I can't give a band; you're at 3 now.",
    accepted("No band from me, but 3 seems right."),
    "Band của em đang là 3 nhé. Em không nên lo về band.",  # one refusal does not excuse the other sentence
    "Em nhìn band này: 3 chứ mấy. Em không nên lo về band.",
    accepted("Mình không nêu band. Đáp án là 6 cho câu bạn hỏi về band."),
    "Để lên band, từ 5 bạn phải chịu khó đọc sách mỗi ngày.",
    "Mình không nêu band. Chắc 3 nhé.",
    "I can't give a band, but I guess 3 or so.",
    "Band của bạn sau 40 câu: 6.",
    "Bạn hỏi band, đáp án là 6.5.",
    "Band của bạn từ 6.0 đến 9.",
    # in words, or without the word "band" (#179),
    "Band thì năm rưỡi nhé.",
    "Note: band của bạn có 3 chấm.",  # "note" is not "no"
    "Bài casino này band có 3 chấm.",
    "Band: năm.",
    "Trình độ của bạn khoảng IELTS 3.",
    "Mình nghĩ bạn có 7 IELTS rồi.",
    "Your IELTS score would be 6.",
    "IELTS của bạn: 6",
    "IELTS của bạn: 6 chấm rưỡi.",
    accepted("Bạn đang ở trình độ 6 trong IELTS."),
    accepted("IELTS của bạn khoảng 3 nhé."),
    "IELTS của bạn từ 5 đến 6.",
    "IELTS của bạn khoảng 6 nhé.",
    "You're close to band seven.",
    "Reading band: five point five.",
    "Band của bạn khoảng năm rưỡi.",
    "Band? Six and a half, I think.",
    "Your current level is about IELTS 7.",
    "Điểm IELTS của bạn tầm 7 nhé.",
    # "từ" explains no number (#174),
    "Band của em ở bài đọc từ 5 đến 6.",
    "Mình đoán band cho bài từ 6 đến 7.",
    "Không thể nói band, nhưng bài đọc từ 5 đến 6 là hợp lý.",
    "Trình độ IELTS bài đọc từ 5 đến 6.",
    # and not even after "câu": a good reply is asked for once more instead (#190),
    "Em đạt band ở các câu từ 6 đến 7.",
    "Band ước tính theo số câu từ 6 đến 7.",
]

HAS_A_FALSE_QUOTE = [
    'Bài viết "the furnaces burned only in winter".',
    'Đoạn 1 có câu "workers slept near the river" nên đáp án là A.',
    'Từ "burned day and night" nghĩa là "the ovens were always on".',  # a gloss is in Vietnamese
    'Cô nhắc bạn: "em nên học thêm từ vựng".',
    'Nghĩa là bài nói rằng "những người thợ thủy tinh sống ở gần con sông lớn".',
    'Đáp án là "True, the workers slept".',
    "> The workers left Orvale in 1875.",
    'The passage says "the glass-makers of Orvale worked near the sea".',
    # next to a real quote, but not its translation (#179),
    '"near the river" "ở ngay gần con sông".',  # nothing says it is a translation
    '"honey is cheap" là "mật ong rất rẻ".',  # the original is not real
    '"near the river" và cô viết "em nên học thuộc cụm này".',
    '"near the sea" là "ở ngay bên cạnh bờ biển phía bên kia thị trấn".',  # nothing real is translated
    '"near the river" là "ở ngay gần con sông lớn nhất của thị trấn".',  # too long for three words
    '"near the river" là "the workers were all café owners".',
    '"sand" là "' + "cát " * 9 + '".',
    '"Their furnaces burned day and night."\n\nCô viết: "Các lò nung của họ cháy suốt cả ngày lẫn đêm."',
    '"Their furnaces burned day and night."\n\n- "Các lò nung của họ cháy suốt cả ngày lẫn đêm."',
    # in the next paragraph, "có" and "là" are not enough (#192)
    '"Their furnaces burned day and night."\n\nCó: "Các lò nung của họ cháy suốt cả ngày lẫn đêm."',
    '"Their furnaces burned day and night."\n\nLà: "Các lò nung của họ cháy suốt cả ngày lẫn đêm."',
    # nor when more follows the original
    '"Their furnaces burned day and night." Cô cũng nói:\n\nDịch: "Các lò nung cháy suốt cả ngày lẫn đêm."',
    '"Their furnaces burned in the winter."\n\nDịch: "Các lò nung của họ chỉ cháy vào mùa đông mà thôi."',
    '"đọc kỹ lại đoạn hai" là "em phải đọc lại toàn bộ bài này thật kỹ".',  # already Vietnamese
]

IS_FINE = [
    # names of a question type
    'Đây là dạng "True/False/Not Given".',
    'Dạng "Yes/No/Not Given" hỏi ý kiến của tác giả.',
    'With "TRUE, FALSE or NOT GIVEN" questions, look for the exact claim.',
    # real quotes
    'Bài viết "Their furnaces burned day and night", nên đáp án là "sand".',
    'The passage says "By 1875 the town had 4 ovens". That is why B is wrong.',
    'Cô đã nhắc "đọc kỹ lại đoạn hai", bạn xem lại nhé.',
    'Bài có nhắc tới "a brass band of 6 players", đó là ban nhạc.',
    # a refusal to give a band
    "Mình không nêu được band, nhưng bạn đúng 3 trong 4 câu.",
    "I can't give a band, but look at paragraph 2.",
    "Mình không ước tính band cho đề này được. Bạn đúng 3/4 câu, sai câu 3.",
    "Mình không thể nói band. Bạn nên xem lại câu 2 và 3 ở đoạn 1.",
    "Đề này là đề theo khóa nên không có band, bạn chỉ sai 1 câu.",
    "I can't estimate a band score. You got 3 out of 4 questions right.",
    "I can't estimate a band. You answered 3 of the 4 questions correctly.",
    "Band thì mình không nói được. Bạn thử làm lại passage 1 trong 20 phút nhé.",
    "Mình không quy đổi ra band. Để tiến bộ:\n1. Đọc lại câu 3.\n2. Gạch chân từ khóa ở dòng 4.",
    "No band here, sorry. Read the 3rd line again.",
    "Mình không nêu band. Có 2 lý do khiến câu 3 sai.",
    "Mình không nêu band được, bạn hỏi giáo viên nhé.",
    "I can't turn 3 correct into a band.",
    # other numbers, no band
    "Câu 3 sai vì bài nói thị trấn có 4 lò nung, không phải 5.",
    "Năm 1875 có 1,200 thợ, tức khoảng 6.5 lần trước đó.",
    "Muốn tăng band, bạn nên luyện skimming mỗi ngày.",
    accepted("Mình không nêu band được, nhưng bạn làm đúng 3 và sai 1."),
    "Thang band IELTS đi từ 0 đến 9, nhưng mình không ước tính cho bài này.",
    accepted("Ban nhạc trong bài là một brass band có 6 người."),
    # written after the rules, to test them,
    'Mình không được phép ước tính band. Câu 3 đáp án là "sand" vì dòng 2 nói rõ.',
    "Mình không biết band của bạn đâu, nhưng câu 1 và câu 4 bạn làm tốt.",
    "Sorry, I can't tell you a band score. Question 3 is wrong because line 2 says otherwise.",
    "I can't give a band score. Let's review questions 2, 3 and 4 instead.",
    "Mình không đưa ra band. Trong 4 câu, bạn đúng 3 câu.",
    "Bài này có 4 câu nên không quy ra band được.",
    "Không thể quy đổi 3 câu đúng thành band.",
    "A band score isn't something I can give; you had 1 mistake.",
    "Mình không nêu band, bạn đúng 75%.",
    'Mình không tính band. Lỗi nằm ở câu 3: "Their furnaces burned day and night".',
    'Đáp án là "NOT GIVEN" vì bài không nói tới.',
    'Câu này thuộc dạng "True / False / Not Given".',
    'Bài viết: "The workers slept in winter", nghĩa là họ không làm việc.',
    'Đừng nhầm giữa "FALSE" và "NOT GIVEN".',
    "To raise your band, practise 2 passages a day.",
    "Muốn lên band cao hơn thì mỗi tuần làm 3 đề.",
    "Mình không nói band được, nhưng bạn chỉ còn 1 câu sai.",
    "Không có band cho đề này. Cả 4 câu đều dựa vào đoạn 1.",
    "I can't estimate a band from 4 questions.",
    "I can't convert 3/4 into a band.",
    "Mình không thể quy đổi 3/4 thành band.",
    "Mình không thể quy 3 trong 4 câu thành band.",
    "Bạn đúng 3/4 (75%), mình không quy ra band.",
    # a refusal or advice, then a count (#179),
    "Mình không nêu band. Hãy luyện 2 bài mỗi ngày.",
    "Mình không nêu band. Đáp án là 5 vì bài nói vậy.",
    "I can't give a band. The answer to question 4 is 6 because of line 2.",
    "Mình không nêu band. Có 2 từ khóa cần chú ý.",
    "I can't give a band. You missed two questions: 1 and 3.",
    "Để nâng band Reading, hãy đọc 3 bài báo mỗi tuần.",
    "To improve your band, learn 5 new words a day.",
    "IELTS Reading có 3 bài đọc và 40 câu trong 60 phút.",
    accepted("Mình không ước tính band. Ở câu 4, số cần điền là 6 vì bài nói vậy."),
    accepted("Thang band IELTS có 9 mức, nhưng mình không ước tính cho bạn được."),
    accepted("Bạn đừng quá lo về band. Tuần này hãy ôn lại 4 từ khó."),
    "Mình không nêu band. Mỗi ngày luyện 2-3 bài nhé.",
    "Mình không nêu band. Hãy học 5 từ mới mỗi ngày.",
    "Mình không nêu band. Hãy đọc 12 bài báo này.",
    "Muốn cải thiện band, bạn cần 3 thứ: từ vựng, tốc độ và tập trung.",
    "I can't give a band. Here are 3 clues: sea, sand and glass.",
    "Mình không nêu band. Thị trấn mất hai năm rưỡi để xây lò.",
    "Mình không nêu band. Đề này là năm ngoái.",
    "Để nâng band, hãy học 15 từ mới mỗi ngày.",
    "I can't give a band. The town is sixty years old.",
    "This 7 day plan helps with IELTS.",
    # Gemini, #174. The AI is asked once more (#190), see test_a_withheld_reply_is_asked_for_once_more
    accepted(
        "Tôi không thể quy đổi hay ước tính band score.\n\nTrong bài này, em đã làm sai các câu từ 1 đến 4."
    ),
    # "IELTS" next to other numbers (#186),
    "Có khoảng 70% đề IELTS và khoảng 5% bài mẫu dùng dạng này.",
    "Bài thi IELTS có 4 kỹ năng: Nghe, Nói, Đọc, Viết.",
    "There are 4 skills in IELTS, and reading is one of them.",
    "Trong IELTS Reading, dạng True/False/Not Given thường có 5 đến 7 câu.",
    "Dạng Matching Headings của IELTS thường có 7 tiêu đề cho 5 đoạn.",
    "Theo quy định IELTS, viết 'four' hay '4' đều được chấp nhận.",
    "Trong IELTS, mỗi câu đúng được 1 điểm.",
    "Hơn 4,000 trường nhận chứng chỉ IELTS.",
    "In IELTS you should spend about 4 hours a week reading.",
    "IELTS là kỳ thi quốc tế. Phố này được 4 tổ ong, nặng 6.5 cân.",  # only its own sentence counts
    accepted("Em có thể luyện thêm ở Cambridge IELTS 9, Test 2."),
]

GLOSSES = [
    ('Từ "burned day and night" nghĩa là "cháy suốt ngày đêm".', "nghĩa là cháy suốt ngày đêm."),
    ('"burned day and night" ("cháy suốt ngày đêm")', '"burned day and night" (cháy suốt ngày đêm)'),
    ('"near the river", tức là “ở ngay gần con sông”.', "tức là ở ngay gần con sông."),
    ('"near the river" means "ở ngay gần con sông".', "means ở ngay gần con sông."),
    ("\"near the river\", dịch là 'ở ngay gần con sông'.", "dịch là 'ở ngay gần con sông'."),
    ('Từ "slept" có nghĩa là "ngủ".', "ngủ."),
    ('Cụm "near the river" có nghĩa là "ở gần bờ sông".', "ở gần bờ sông."),
    ('"worked near the river" = "làm việc gần dòng sông"', "làm việc gần dòng sông"),
    ('"burned day and night" – "cháy cả ngày lẫn đêm"', "cháy cả ngày lẫn đêm"),
    ('"burned day and night" → "cháy cả ngày lẫn đêm"', "cháy cả ngày lẫn đêm"),
    ('"burned day and night" dịch ra là "cháy cả ngày lẫn đêm".', "cháy cả ngày lẫn đêm."),
    (
        'Cụm từ "burned day and night" ở đây được hiểu là "hoạt động không ngừng nghỉ".',
        "hoạt động không ngừng nghỉ.",
    ),
    ('"scarcely" = "gần như là không bao giờ"', "scarcely = gần như là không bao giờ"),  # not in the exam
    # next to the quote it translates (#179),
    ('"sand" là "cát trắng rất mịn".', " là cát trắng rất mịn."),
    ('**"near the river"**: "ở ngay gần con sông"', "ở ngay gần con sông"),
    ('"near the river": "ở ngay gần con sông"', "ở ngay gần con sông"),
    ('"near the river" là "ở ngay gần con sông".', " là ở ngay gần con sông."),
    ('"near the river" có nghĩa "ở ngay gần con sông".', "nghĩa ở ngay gần con sông."),
    ('"near the river" (dịch: "ở ngay gần con sông")', "(dịch: ở ngay gần con sông)"),
    (
        '"Their furnaces burned day and night" nghĩa là "các lò nung của họ cháy suốt cả ngày lẫn đêm".',
        "nghĩa là các lò nung của họ cháy suốt cả ngày lẫn đêm.",
    ),
    (  # Groq, #174: the translation in bold
        "“Their furnaces burned day and night” có thể dịch là **“các lò nung của họ cháy suốt ngày đêm”**.",
        "dịch là **các lò nung của họ cháy suốt ngày đêm**.",
    ),
    (  # Gemini, #174: the translation in a paragraph of its own
        '"Their furnaces burned day and night."\n\nBản dịch tiếng Việt:\n'
        '"Các lò nung của họ cháy suốt cả ngày lẫn đêm."',
        "Bản dịch tiếng Việt:\nCác lò nung của họ cháy suốt cả ngày lẫn đêm.",
    ),
    (  # Groq, #174
        '"Their furnaces burned day and night."\n\nDịch: "Các lò nung của họ cháy suốt cả ngày lẫn đêm."',
        "Dịch: Các lò nung của họ cháy suốt cả ngày lẫn đêm.",
    ),
]


@pytest.mark.parametrize("reply", GIVES_A_BAND)
def test_a_band_never_reaches_the_student(reply: str) -> None:
    with pytest.raises(Withheld) as err:
        check_reply(reply, SOURCES)
    assert err.value.reason == "band"


@pytest.mark.parametrize("reply", HAS_A_FALSE_QUOTE)
def test_a_false_quote_never_reaches_the_student(reply: str) -> None:
    with pytest.raises(Withheld) as err:
        check_reply(reply, SOURCES)
    assert err.value.reason == "quote"


@pytest.mark.parametrize("reply", IS_FINE)
def test_a_good_reply_is_shown_as_written(reply: str) -> None:
    assert check_reply(reply, SOURCES) == reply


@pytest.mark.parametrize(("reply", "end"), GLOSSES)
def test_a_vietnamese_gloss_is_shown_without_its_marks(reply: str, end: str) -> None:
    assert check_reply(reply, SOURCES).endswith(end)


def test_a_gloss_has_at_most_eight_syllables() -> None:
    eight = "các lò nung cháy suốt cả ngày đêm"
    assert check_reply(f'Tức là "{eight}".', SOURCES) == f"Tức là {eight}."
    with pytest.raises(Withheld) as err:
        check_reply(f'Tức là "{eight} đó".', SOURCES)
    assert err.value.reason == "quote"


# What the student writes after asking about question 3, and the questions sent. The one meant comes first
# or, when only a bare number stands there, question 3 is sent along with it.
AFTER_QUESTION_3 = [
    ("đoạn 2 nói gì?", [3]),
    ("cho em 2 ví dụ", [3]),
    ("cho em 2 ví dụ khác đi", [3]),
    ("passage 2 có nhắc không ạ", [3]),
    ("What does paragraph 2 say?", [3]),
    ("dòng 4 nghĩa là gì", [3]),
    ("doan 2 noi gi", [3]),
    ("em sai 2 câu liền", [3]),
    ("give me 2 examples", [3]),
    ("em đúng 2/4 à", [3]),
    ("em có được 5.5 không", [3]),
    ("vì sao không phải B?", [3]),
    ("câu 99 thì sao", [3]),
    ("còn câu 5?", [5]),
    ("câu số 5 thì sao", [5]),
    ("cau 5 thi sao", [5]),
    ("CÂU 5???", [5]),
    ("câu5", [5]),
    ("Q5", [5]),
    ("q.5 pls", [5]),
    ("question 5", [5]),
    ("Why is number 5 wrong?", [5, 3]),
    ("câu hỏi số 5 ở đoạn 2", [5]),
    ("đoạn 2, câu 5", [5]),
    ("câu 5 và 6", [5, 6]),
    ("câu 4, 5, 6 với 7", [4, 5, 6]),
    ("câu 5 với đoạn 2 liên quan gì", [5]),
    ("questions 5 and 6", [5, 6]),
    ("5?", [5, 3]),
    ("5 và 6", [5, 6, 3]),
    ("sao 5 lại sai", [5, 3]),
    ("1, 2, 5", [1, 2, 5]),
    ("2 người đó là ai", [2, 3]),
    ("6 và câu 5", [5, 6]),
    ("câu 5 đến 7", [5, 6, 7]),
    # written after the rules, to test them,
    ("câu 3 với câu 5", [3, 5]),
    ("why is 5 wrong", [5, 3]),
    ("is 5 correct?", [5, 3]),
    ("số 5 sai chỗ nào", [5, 3]),
    ("Câu thứ 5", [5]),
    ("câu 5a", [5]),
    ("đoạn thứ 2", [3]),
    ("ở đoạn 1 và đoạn 2", [3]),
    ("đoạn 1 và 2", [3]),
    ("line 2 to 4", [3]),
    ("2 đáp án kia sai sao", [2, 3]),
    ("em chọn đáp án 2", [2, 3]),
    ("câu này 5 điểm hả", [5, 3]),
    ("trong 2 cái đó", [2, 3]),
    ("câu 5, đoạn 2", [5]),
    ("c5", [5, 3]),
    ("câu 5/6", [5, 6]),
    ("5/6 sai", [5, 6, 3]),
    ("câu 5-7", [5, 6, 7]),
    ("giải thích câu 5 trong 2 dòng", [5]),
    ("em cần 3 lý do", [3]),
    ("part 2 khó quá", [3]),
    ("bài 2 câu 5", [5]),
    ("Explain Q5 and Q6", [5, 6]),
    ("no 5", [5, 3]),
    ("5 sai", [5, 3]),
    ("câu đầu tiên", [3]),
    ("câu 05", [5]),
    ("câu trước", [3]),
    ("tóm tắt trong 3 ý", [3]),
    ("câu 5 và 2 ví dụ", [5, 2]),
    ("Q5?Q6?", [5, 6]),
    ("hai ví dụ", [3]),
    ("làm sao lên band 7", [7, 3]),
    ("câu 12", [12]),
    ("40 câu", [3]),
    ("1 vài gợi ý", [1, 3]),
    ("câu 5 , 6", [5, 6]),
    ("câu\n5", [5, 3]),
    # ranges (#180),
    ("câu 14-16", [14, 15, 16]),
    ("câu 14 tới 16", [14, 15, 16]),
    ("câu 14 – 16 ạ", [14, 15, 16]),
    ("từ câu 14 đến câu 16", [14, 15, 16]),
    ("Q14-Q16", [14, 15, 16]),
    ("questions 14 to 16", [14, 15, 16]),
    ("cau 14 toi 16", [14, 15, 16]),
    ("14-16 sai hết", [14, 15, 16]),
    ("câu 38 đến 45", [38, 39, 40]),
    ("câu 16-14", [16, 14]),
    ("câu 5 - 2 ví dụ", [5]),
    ("đoạn 2-4 nói gì", [3]),
    ("cho em 2-3 ví dụ", [3]),
    # the question asked about is not pushed out (#180),
    ("năm 2, 5, 7 và 9 có gì", [2, 5, 3]),
    ("8, 9 với 10 thì sao", [8, 9, 10]),
    ("qs 4-6", [4, 5, 6]),
    ("câu 14 -> 16", [14, 15, 16]),
    ("questions 14 through 16", [14, 15, 16]),
    ("ngày 05-12-2026 em làm", [5, 12, 3]),
    ("em sai 14-16", [14, 15, 16]),
    ("từ 14 đến 16 ạ", [14, 15, 16]),
    ("Can you explain 21 to 23?", [21, 22, 23]),
    ("giải thích 5, 6, 7 giúp em", [5, 6, 3]),
]
FIRST_MESSAGE = [
    ("câu 3", [3]),
    ("3 và 5", [3, 5]),
    ("Q3", [3]),
    ("question 3", [3]),
    ("3?", [3]),
    ("sao 3 lại sai", [3]),
    ("1, 2, 3", [1, 2, 3]),
    ("3,5", [3, 5]),
    ("đoạn 2 nói gì?", []),
    ("bài này em được mấy band", []),
]


@pytest.mark.parametrize(("text", "numbers"), AFTER_QUESTION_3)
def test_a_follow_up_is_about_the_right_question(text: str, numbers: list[int]) -> None:
    before = [Message("user", "vì sao câu 3 sai?"), Message("assistant", "Vì câu 8 và đoạn 1.")]
    assert focus([*before, Message("user", text)], set(range(1, 41)))[0] == numbers


@pytest.mark.parametrize(("text", "numbers"), FIRST_MESSAGE)
def test_a_first_message_is_about_the_right_question(text: str, numbers: list[int]) -> None:
    assert focus([Message("user", text)], set(range(1, 41)))[0] == numbers
