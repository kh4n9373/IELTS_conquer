"""Where Gemini is. The question parser and the AI explanations both call it."""

from typing import Any

DEFAULT_MODEL = "gemini-3.5-flash-lite"
URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def reply_text(data: Any) -> str:
    """The text of every part of a reply: Gemini may cut one answer anywhere. Empty when there is none.

    Raises KeyError, IndexError or TypeError when the reply has another form.
    """
    parts = [p for p in data["candidates"][0]["content"]["parts"] if isinstance(p, dict)]
    return "".join(p["text"] for p in parts if isinstance(p.get("text"), str) and not p.get("thought"))
