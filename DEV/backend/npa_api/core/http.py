"""What the routes not moved yet take from the app. Moved routes get their use cases instead."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request

from ..shared.application.files import FileStore
from ..shared.domain.clock import Clock
from ..shared.infrastructure.db import Pool


@dataclass
class Ctx:
    pool: Pool
    now: Clock
    store: FileStore | None = None
    # explain.llm.Chat, spelled out: importing it here would be circular.
    chat: Callable[[str, list[dict[str, str]]], str] | None = None


def get_ctx(request: Request) -> Ctx:
    ctx: Ctx = request.app.state.ctx
    return ctx


CtxDep = Annotated[Ctx, Depends(get_ctx)]
