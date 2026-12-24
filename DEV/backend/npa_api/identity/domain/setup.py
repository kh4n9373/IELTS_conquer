"""First-run setup. Teachers send only the name and age; students send everything."""

from dataclasses import dataclass, fields, replace

from ...shared.domain.errors import DomainError
from ...shared.domain.identity import Role

SKILLS = ("listening", "reading", "writing", "speaking")


@dataclass(frozen=True)
class Setup:
    display_name: str
    age: int
    # Student only.
    occupation: str | None = None
    referral_source: str | None = None
    target_band: float | None = None
    cefr_level: str | None = None
    skill_rank: list[str] | None = None
    study_minutes: int | None = None
    study_time: str | None = None
    study_styles: list[str] | None = None
    reminders: bool | None = None

    def answers_of(self, role: Role) -> "Setup":
        """What is stored: a teacher's student answers are dropped, not refused."""
        if role != "student":
            return Setup(self.display_name, self.age)
        if any(getattr(self, field.name) is None for field in fields(self)):
            raise DomainError("setup_incomplete")
        if sorted(self.skill_rank or ()) != sorted(SKILLS):
            raise DomainError("setup_incomplete")
        return replace(self, study_styles=sorted(set(self.study_styles or ())))
