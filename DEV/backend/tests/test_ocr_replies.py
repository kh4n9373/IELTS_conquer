"""Replies of the OCR provider and the question parser that are no use. All of them become a fixed code."""

import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_explanation_contract import USELESS
from test_ocr_provider import Handler, done, pdf, provider, served
from test_pdf_parse import PARSED, gemini_reply

from npa_api.authoring.domain.ocr import OcrError
from npa_api.authoring.infrastructure import paddle
from npa_api.authoring.infrastructure.gemini import MAX_INPUT_CHARS, MAX_REPLY_BYTES, GeminiParser


def refused(error: Exception) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    return handler


OFFLINE = httpx.ConnectError("https://secret.example.test")
SLOW = httpx.ReadTimeout("https://secret.example.test")


@pytest.mark.parametrize(("error", "code"), [(OFFLINE, "provider_error"), (SLOW, "provider_timeout")])
def test_a_network_error_while_polling_or_downloading_is_a_fixed_code(error: Exception, code: str) -> None:
    client = provider(refused(error))
    for ask in (lambda: client.status("job-1"), lambda: client.pages(done())):
        with pytest.raises(OcrError) as caught:
            ask()
        assert (caught.value.code, caught.value.__suppress_context__) == (code, True)
        assert "secret" not in str(caught.value)


@pytest.mark.parametrize(
    "body", [{"code": 0}, {"code": 0, "data": []}, {"code": 0, "data": {"jobId": "../x"}}, {"code": 1}, []]
)
def test_a_submit_without_a_usable_id_is_a_provider_error(tmp_path: Path, body: Any) -> None:
    with pytest.raises(OcrError) as caught:
        provider(lambda _: httpx.Response(200, json=body)).submit(pdf(tmp_path))
    assert caught.value.code == "provider_error"


def test_a_reply_that_is_not_json_is_a_provider_error() -> None:
    client = provider(lambda _: httpx.Response(200, content=b"<html>"))
    with pytest.raises(OcrError) as caught:
        client.status("job-1")
    assert caught.value.code == "provider_error"
    assert repr(client) == "PaddleOcrProvider()"  # no token


@pytest.mark.parametrize("url", [None, 7, "https://exa mple.test/\x00", "https://"])
def test_a_result_without_a_usable_url_is_a_bad_result(url: Any) -> None:
    with pytest.raises(OcrError) as caught:
        provider(refused(AssertionError("asked"))).pages(done(url))
    assert caught.value.code == "bad_result"


def test_a_result_that_is_not_there_is_a_provider_error() -> None:
    with pytest.raises(OcrError) as caught:
        provider(lambda _: httpx.Response(404)).pages(done())
    assert caught.value.code == "provider_error"


def test_a_download_that_takes_too_long_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter([0.0, 121.0])
    monkeypatch.setattr(paddle, "time", type("T", (), {"monotonic": staticmethod(lambda: next(ticks))}))
    with pytest.raises(OcrError) as caught:
        provider(lambda _: served(b"{}")).pages(done())
    assert caught.value.code == "provider_timeout"


@pytest.mark.parametrize(
    "page",
    [
        7,
        {},
        {"prunedResult": {}},
        {"prunedResult": {"parsing_res_list": [7]}},
        {"prunedResult": {"parsing_res_list": [{"block_content": 7}]}},
    ],
)
def test_a_page_in_another_form_is_a_bad_result(page: Any) -> None:
    body = json.dumps({"result": {"layoutParsingResults": [page]}}).encode()
    with pytest.raises(OcrError) as caught:
        provider(lambda _: served(body)).pages(done())
    assert caught.value.code == "bad_result"


def test_table_cells_drop_markup_and_empty_cells() -> None:
    markup = (
        "<table><tr><td></td><td>1</td><td>TR<b>UE</b><br>x</td></tr><script>bad()</script>"
        "<style>s</style><tr><th>2<td>FALSE<script>bad()</script></table>after"
    )
    assert paddle.block_lines(markup) == ["1 TRUE x", "2 FALSE", "after"]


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
    model = r"https://generativelanguage\.googleapis\.com/v1beta/models/gemini-2\.5-flash:generateContent"
    assert re.fullmatch(model, str(request.url))
    body = json.loads(request.content)
    text = "<test>\n=== Page 2 ===\ntwo\n\n=== Page 1 ===\n\n</test>"
    assert body["contents"] == [{"role": "user", "parts": [{"text": text}]}]
    assert body["generationConfig"]["temperature"] == 0
    assert request.extensions["timeout"]["read"] == 240
