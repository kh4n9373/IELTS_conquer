"""First-time Google onboarding and the signed-in user's own profile."""

import re
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import AfterValidator, Field

from ...shared.api.http import GuardedRoute, HttpError, IdentityDep, access
from ...shared.application.fields import CamelBody, InviteCode, NameField, TokenField
from ..application.ports import Profile
from ..application.profile import CompleteSetup, ProfileQueries, SavePhoto, UpdateProfile
from ..application.sign_up import SignUpStudent, SignUpTeacher, StudentAnswers
from ..domain.setup import Setup
from .auth import AUTH_LIMIT, set_session_cookie
from .consent import RegisterConsents

router = APIRouter(route_class=GuardedRoute)
PHONE_RE = re.compile(r"\+?[0-9 .-]{8,20}")
PHOTO_MAX = 300 * 1024


@dataclass(frozen=True)
class ProfileUseCases:
    sign_up_teacher: SignUpTeacher
    sign_up_student: SignUpStudent
    update: UpdateProfile
    complete_setup: CompleteSetup
    save_photo: SavePhoto
    queries: ProfileQueries
    secure_cookies: bool


def get_use_cases(request: Request) -> ProfileUseCases:
    use_cases: ProfileUseCases = request.app.state.profile
    return use_cases


UseCases = Annotated[ProfileUseCases, Depends(get_use_cases)]


def _phone(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    if not PHONE_RE.fullmatch(value):
        raise ValueError("invalid phone")
    return value


PhoneField = Annotated[str | None, AfterValidator(_phone)]
Band = Annotated[float, Field(ge=0, le=9, multiple_of=0.5)]
Referral = Literal["facebook", "tiktok", "instagram", "youtube", "friend", "teacher", "search", "other"]
Skill = Literal["listening", "reading", "writing", "speaking"]
Style = Literal["video", "exercise", "flashcard", "tutor"]


class ProfileBody(CamelBody):
    display_name: NameField
    phone: PhoneField = None
    current_band: Band | None = None
    target_band: Band | None = None

    def profile(self) -> Profile:
        return Profile(self.display_name, self.phone, self.current_band, self.target_band)


class OnboardingBody(ProfileBody):
    """The invite code, bands, age group and consents are for students only."""

    ticket: TokenField
    role: Literal["student", "teacher"]
    # Asked again, with more choices, on the setup screens after sign-up.
    referral_source: Referral | None = None
    invite_code: InviteCode | None = None
    age_group: Literal["18_plus", "under_18"] | None = None
    consents: RegisterConsents | None = None


class SetupBody(CamelBody):
    """First-run setup. Teachers send only the name and age; students send everything."""

    display_name: NameField
    age: Annotated[int, Field(ge=18, le=100)]
    occupation: Literal["school", "university", "working", "other"] | None = None
    referral_source: Referral | None = None
    target_band: Annotated[float, Field(ge=5, le=9, multiple_of=0.5)] | None = None
    cefr_level: Literal["A1", "A2", "B1", "B2", "C1", "C2"] | None = None
    skill_rank: list[Skill] | None = None
    study_minutes: Literal[10, 20, 30, 45, 60] | None = None
    study_time: Literal["morning", "noon", "evening", "night"] | None = None
    study_styles: list[Style] | None = None
    reminders: bool | None = None


@router.post("/api/onboarding", status_code=201)
@access("public", limit=AUTH_LIMIT)
def onboarding(body: OnboardingBody, use: UseCases, response: Response) -> dict[str, Any]:
    if body.role == "teacher":
        use.sign_up_teacher(body.ticket, body.profile(), body.referral_source)
        response.status_code = 202
        return {"status": "pending"}
    answers = StudentAnswers(
        invite_code=body.invite_code,
        age_group=body.age_group,
        core_learning=body.consents is not None and body.consents.core_learning,
        ai_processing=body.consents is not None and body.consents.ai_processing,
    )
    session = use.sign_up_student(body.ticket, body.profile(), body.referral_source, answers)
    set_session_cookie(response, session, secure=use.secure_cookies)
    return {"id": session.user_id, "status": "active"}


@router.get("/api/me")
@access(("student", "teacher", "admin"))
def me(use: UseCases, identity: IdentityDep) -> Any:
    return use.queries.me(identity)


@router.patch("/api/me")
@access(("student", "teacher", "admin"))
def update_me(body: ProfileBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.update(identity, body.profile())


@router.post("/api/me/setup")
@access(("student", "teacher"))
def setup(body: SetupBody, use: UseCases, identity: IdentityDep) -> Any:
    return use.complete_setup(identity, Setup(**body.model_dump()))


def _is_jpeg(data: bytes) -> bool:
    return data[:3] == b"\xff\xd8\xff" and data[-2:] == b"\xff\xd9"


@router.put("/api/me/photo")
@access(("student", "teacher", "admin"))
async def put_photo(request: Request, use: UseCases, identity: IdentityDep) -> Any:
    """The browser crops and re-encodes the picture to a small JPEG before sending it."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "image/jpeg":
        raise HttpError(415, "not_jpeg")
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > PHOTO_MAX:
        raise HttpError(413, "file_too_large")
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > PHOTO_MAX:
            raise HttpError(413, "file_too_large")
    if len(data) < 100 or not _is_jpeg(bytes(data)):
        raise HttpError(415, "not_jpeg")
    await run_in_threadpool(use.save_photo, identity, bytes(data))
    return await run_in_threadpool(use.queries.me, identity)


@router.get("/api/me/photo")
@access(("student", "teacher", "admin"))
def get_photo(use: UseCases, identity: IdentityDep) -> Response:
    return Response(
        use.queries.photo(identity),
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )
