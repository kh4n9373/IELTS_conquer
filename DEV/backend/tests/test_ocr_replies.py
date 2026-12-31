"""Replies of the question parser that are no use. All of them become a fixed code."""

import json
import logging
import re
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from test_explanation_contract import USELESS
from test_pdf_parse import PARSED, gemini_reply

from npa_api.authoring.domain.ocr import OcrError
from npa_api.authoring.infrastructure.gemini import MAX_INPUT_CHARS, MAX_REPLY_BYTES, GeminiParser
from npa_api.authoring.infrastructure.ocr_text import block_lines

Handler = Callable[[httpx.Request], httpx.Response]


def refused(error: Exception) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    return handler


OFFLINE = httpx.ConnectError("https://secret.example.test")
SLOW = httpx.ReadTimeout("https://secret.example.test")


def test_table_cells_drop_markup_and_empty_cells() -> None:
    markup = (
        "<table><tr><td></td><td>1</td><td>TR<b>UE</b><br>x</td></tr><script>bad()</script>"
        "<style>s</style><tr><th>2<td>FALSE<script>bad()</script></table>after"
    )
    assert block_lines(markup) == ["1 TRUE x", "2 FALSE", "after"]


def gemini(handler: Handler) -> GeminiParser:
    return GeminiParser("k", httpx.Client(transport=httpx.MockTransport(handler)))


@pytest.mark.parametrize("text", ["", "x" * MAX_INPUT_CHARS])
def test_text_that_is_empty_or_too_long_is_never_sent(text: str) -> None:
    """The page marker is part of the text, so an empty page alone is still sent."""
    rows = [(1, text)] if text else []
    with pytest.raises(OcrError) as caught:
        gemini(refused(AssertionError("asked")))(rows)
    assert caught.value.code == "parse_failed"


@pytest.mark.parametrize(
    "handler",
    [
        refused(OFFLINE),
        refused(SLOW),
        lambda _: httpx.Response(500),
        lambda _: httpx.Response(200, content=b"x" * (MAX_REPLY_BYTES + 1)),
        lambda _: httpx.Response(200, content=b"not json"),
        lambda _: httpx.Response(200, json={"candidates": []}),
    ],
)
def test_a_parser_that_does_not_answer_is_a_failed_parse(handler: Handler) -> None:
    with pytest.raises(OcrError) as caught:
        gemini(handler)([(1, "text")])
    assert (caught.value.code, caught.value.__cause__) == ("parse_failed", None)


def google_says(status: int, reason: str = "") -> Handler:
    """An error of Google, with what must never reach a log in its message."""
    details = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason}] if reason else []
    error = {"code": status, "message": "zorb-key, zorb text", "details": details}
    return lambda _: httpx.Response(status, json={"error": error})


@pytest.mark.parametrize(
    ("handler", "code", "logged"),
    [
        (google_says(400, "API_KEY_INVALID"), "auth_failed", "HTTP 400"),
        (google_says(401), "auth_failed", "HTTP 401"),
        (google_says(402), "auth_failed", "HTTP 402"),
        (google_says(403), "auth_failed", "HTTP 403"),
        (google_says(400), "parse_failed", "HTTP 400"),
        (google_says(400, "FIELD_INVALID"), "parse_failed", "HTTP 400"),
        (google_says(404), "parse_failed", "HTTP 404"),
        (google_says(429), "quota_exceeded", "HTTP 429"),
        (refused(OFFLINE), "parse_failed", "ConnectError"),
        (refused(SLOW), "parse_failed", "ReadTimeout"),
    ],
)
def test_the_log_says_why_gemini_did_not_answer_and_nothing_else(
    handler: Handler, code: str, logged: str, caplog: pytest.LogCaptureFixture
) -> None:
    parser = GeminiParser("zorb-key", httpx.Client(transport=httpx.MockTransport(handler)), "gemini-test")
    with caplog.at_level(logging.INFO, "npa"), pytest.raises(OcrError) as caught:
        parser([(1, "zorb text")])
    assert caught.value.code == code
    ours = [(r.levelname, r.getMessage()) for r in caplog.records if r.name.startswith("npa")]
    assert ours == [("WARNING", f"Gemini did not answer: {logged}, model gemini-test")]


def test_every_part_of_a_parsed_test_is_read() -> None:
    whole = PARSED.model_dump_json()
    cut = whole.index("Zorbs") + 2
    parts = [{"text": "Hm", "thought": True}, {"text": whole[:cut]}, {"text": whole[cut:]}]
    reply = {"candidates": [{"content": {"parts": parts}}]}
    assert gemini(lambda _: httpx.Response(200, json=reply))([(1, "text")]) == PARSED


@pytest.mark.parametrize("content", USELESS)
def test_a_parser_reply_without_usable_text_is_a_failed_parse(content: Any) -> None:
    with pytest.raises(OcrError) as caught:
        gemini(lambda _: httpx.Response(200, json={"candidates": [{"content": content}]}))([(1, "text")])
    assert caught.value.code == "parse_failed"


@pytest.mark.parametrize("reply", [[], {"sections": [7]}, {"sections": [{"title": "P", "questions": [7]}]}])
def test_questions_in_another_form_are_a_failed_parse(reply: Any) -> None:
    with pytest.raises(OcrError) as caught:
        GeminiParser("k", gemini_reply(reply))([(1, "text")])
    assert caught.value.code == "parse_failed"


def test_what_is_sent_to_the_parser() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(429)

    with pytest.raises(OcrError):
        gemini(handler)([(2, "two"), (1, "")])
    [request] = sent
    model = r"https://generativelanguage\.googleapis\.com/v1beta/models/gemini-3\.5-flash-lite:generateContent"
    assert re.fullmatch(model, str(request.url))
    body = json.loads(request.content)
    text = "<test>\n=== Page 2 ===\ntwo\n\n=== Page 1 ===\n\n</test>"
    assert body["contents"] == [{"role": "user", "parts": [{"text": text}]}]
    assert body["generationConfig"]["temperature"] == 0
    assert request.extensions["timeout"]["read"] == 240
