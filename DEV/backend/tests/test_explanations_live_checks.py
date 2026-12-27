"""What the live test of the explanations (tests/live) reports. Needs no provider."""

from test_explanations_live import exam, outcome


def test_each_question_tells_why_its_explanation_was_kept_or_not() -> None:
    batch = exam()
    long = "x" * 580 + ' "trains ran to the minute, and travellers could not wait"'
    options = [
        {"answer": "FALSE", "reason": "Vì sai."},
        {"answer": "NG", "reason": 'Có "words that nobody wrote".'},
    ]
    texts = {1: "Vì đúng.", 2: 'Có "words that nobody wrote".', 3: long, 4: " ", 5: "y" * 700}
    reply = {"items": [{"number": n, "correct": t, "options": options} for n, t in texts.items()]}
    found = outcome(batch, reply)
    assert [state for _, state, *_ in found[:6]] == [
        "kept",
        "false quote ['\"words that nobody wrote\"']",
        "cut at 600 characters inside a quote",
        "not written",
        "kept",
        "not written",
    ]
    assert found[0][2] == {"false": "kept", "not given": "false quote ['\"words that nobody wrote\"']"}
    assert found[1][2] == dict.fromkeys(["true", "not given"], "dropped with its explanation")
    assert list(found[11][2]) == ["i", "ii", "iii", "v"]  # not the key, iv
    assert found[4][2] == {"true": "not written", "false": "kept"}
    assert [len(long) for *_, long in found[:6]] == [0, 0, 0, 0, 1, 0]
