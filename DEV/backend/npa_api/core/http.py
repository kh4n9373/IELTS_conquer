"""What the routes not moved yet take from the app. Moved routes get their use cases instead."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request

from ..shared.domain.clock import Clock
from ..shared.infrastructure.db import Pool


@dataclass
class Ctx:
    pool: Pool
    now: Clock


def get_ctx(request: Request) -> Ctx:
    ctx: Ctx = request.app.state.ctx
    return ctx


CtxDep = Annotated[Ctx, Depends(get_ctx)]
