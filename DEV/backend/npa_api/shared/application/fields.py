"""Input types shared by every endpoint. Pydantic, so not in `domain`."""

from collections.abc import Callable
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from ..domain.answers import MAX_ANSWER
from ..domain.text import normalize_email, storable


class Body(BaseModel):
    """Strict: no coercion such as "true" to True. Unknown fields are dropped."""

    model_config = ConfigDict(strict=True)


class CamelBody(Body):
    """`test_id` here is `testId` in the JSON."""

    model_config = ConfigDict(alias_generator=to_camel)


def _sized(minimum: int, maximum: int, trim: bool = False) -> Callable[[str], str]:
    def check(value: str) -> str:
        value = storable(value.strip() if trim else value)
        if not minimum <= len(value) <= maximum:
            raise ValueError("invalid length")
        return value

    return check


EmailField = Annotated[str, AfterValidator(normalize_email)]
PasswordField = Annotated[str, AfterValidator(_sized(8, 200))]
LoginPassword = Annotated[str, AfterValidator(_sized(1, 200))]
TokenField = Annotated[str, AfterValidator(_sized(1, 200))]
# Google ID tokens are signed JWTs, well over 1000 characters.
CredentialField = Annotated[str, AfterValidator(_sized(1, 8192))]
NameField = Annotated[str, AfterValidator(_sized(1, 120, trim=True))]
PassageField = Annotated[str, AfterValidator(_sized(0, 50000))]
PromptField = Annotated[str, AfterValidator(_sized(0, 2000, trim=True))]
CommentField = Annotated[str, AfterValidator(_sized(1, 2000, trim=True))]
OptionField = Annotated[str, AfterValidator(_sized(1, MAX_ANSWER, trim=True))]
InviteCode = Annotated[str, AfterValidator(_sized(1, 32, trim=True))]
