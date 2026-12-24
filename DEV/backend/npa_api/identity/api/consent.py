from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from ...shared.api.http import GuardedRoute, IdentityDep, access
from ...shared.application.fields import Body
from ...shared.domain.identity import Role
from ..application.consent import ConsentQueries, RecordConsent
from ..domain.consent import ConsentPurpose

router = APIRouter(route_class=GuardedRoute)
ALLOWED: tuple[Role, ...] = ("student", "teacher")


@dataclass(frozen=True)
class ConsentUseCases:
    record: RecordConsent
    queries: ConsentQueries


def get_use_cases(request: Request) -> ConsentUseCases:
    use_cases: ConsentUseCases = request.app.state.consent
    return use_cases


UseCases = Annotated[ConsentUseCases, Depends(get_use_cases)]


class ConsentBody(Body):
    purpose: ConsentPurpose
    granted: bool


class RegisterConsents(Body):
    """The answers given while signing up, here and with an invite."""

    core_learning: bool
    ai_processing: bool


@router.get("/api/consents")
@access(ALLOWED)
def list_consents(use: UseCases, identity: IdentityDep) -> dict[str, Any]:
    return use.queries.all(identity)


@router.post("/api/consents", status_code=204)
@access(ALLOWED)
def record_consent(body: ConsentBody, use: UseCases, identity: IdentityDep) -> None:
    use.record(identity, body.purpose, body.granted)
