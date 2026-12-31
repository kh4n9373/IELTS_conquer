"""#261: one page types and approves answers in both steps, and its requests arrive in any order. Whatever the
order, the key holds the last answer the teacher decided on. It is approved only if the teacher approved it or
picked it beside its question."""

import random
from typing import Any

import pytest

from conftest import Harness

Json = dict[str, Any]
PAGE = 5
SEND = ("pick", "pick", "correct", "correct", "approve")


@pytest.fixture(scope="module")
def cookie(h: Harness) -> str:
    h.create_user("order-a@test.local", "teacher")
    return h.login("order-a@test.local")


class Trial:
    def __init__(self, h: Harness, cookie: str, rng: random.Random) -> None:
        self.h, self.cookie, self.rng = h, cookie, rng
        body = {"title": "Zorbs", "sourceType": "self_authored", "testType": "course",
                "durationMinutes": 60, "authoring": "manual"}  # fmt: skip
        self.url = f"/api/tests/{self.call('POST', '/api/tests', body).json['id']}"
        saved = self.call("PUT", f"{self.url}/structure", self.structure("C", 0, None, 99, 1))
        self.question = saved.json["sections"][0]["questions"][0]["id"]
        self.sent = 0
        # What the teacher did, in order: kind, answer, whether the server took it.
        self.did: list[tuple[str, str, bool]] = [("pick", "C", True)]
        self.log: list[str] = []

    def call(self, method: str, url: str, body: Json | None = None) -> Any:
        return self.h.call(self.cookie, method, url, body)

    def structure(self, answer: str, at: int, qid: str | None, page: int, number: int) -> Json:
        q = {"id": qid, "uid": 1, "number": 1, "questionType": "multiple_choice", "prompt": "Pick",
             "options": ["red", "blue", "green"], "answers": [answer], "answerFrom": "typing",
             "typedAt": {"number": at, "revision": 0}}  # fmt: skip
        return {"sections": [{"title": "Part", "questions": [q]}], "save": {"page": page, "number": number}}

    def stored(self) -> tuple[str, bool]:
        [item] = self.call("GET", f"{self.url}/key").json["items"]
        return item["answers"][0], item["reviewed"] and not item["flagged"]

    def request(self) -> tuple[int, str, str, Json]:
        kind = self.rng.choice(SEND)
        answer = self.stored()[0] if kind == "approve" else self.rng.choice("AB")
        self.sent += 1
        save = {"page": PAGE, "number": self.sent}
        items = {"items": [{"number": 1, "id": self.question, "answers": [answer]}], "save": save}
        self.did.append((kind, answer, False))
        self.log.append(f"{kind} {answer}")
        at = len(self.did) - 1
        if kind == "pick":
            return at, "PUT", "structure", self.structure(answer, at - 1, self.question, PAGE, self.sent)
        return (at, "PUT", "key/items", items) if kind == "correct" else (at, "POST", "key/review", items)

    def run(self, requests: int) -> None:
        waiting: list[tuple[int, str, str, Json]] = []
        while self.sent < requests or waiting:
            if self.sent < requests and (not waiting or self.rng.random() < 0.6):
                waiting.append(self.request())
                continue
            at, method, path, body = waiting.pop(self.rng.randrange(len(waiting)))
            status = self.call(method, f"{self.url}/{path}", body).status
            kind, answer, _ = self.did[at]
            assert status == 200 or (status, kind) == (409, "approve")
            self.did[at] = (kind, answer, status == 200)
            self.log.append(f"{kind} {answer} arrives: {status}")


def test_the_last_decision_stands_whatever_arrives_last(h: Harness, cookie: str) -> None:
    rng = random.Random(10)  # its orders 0 and 28 went wrong while each answer kept only its last writer
    for _ in range(40):
        trial = Trial(h, cookie, rng)
        trial.run(rng.choice((3, 4, 5)))
        answer, approved = trial.stored()
        taken = [(kind, a) for kind, a, ok in trial.did if ok]
        assert answer == taken[-1][1], trial.log
        if approved:
            assert any(a == answer and kind != "correct" for kind, a in taken), trial.log
