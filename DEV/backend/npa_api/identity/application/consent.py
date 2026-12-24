from dataclasses import dataclass

from ...shared.domain.identity import Identity
from ..domain.consent import TERMS_VERSION, ConsentPurpose
from .ports import Begin, Row


@dataclass(frozen=True)
class ConsentQueries:
    begin: Begin

    def all(self, identity: Identity) -> Row:
        with self.begin(identity) as work:
            history = work.consents.history()
        # The latest decision wins. No record means no consent.
        current = {"core_learning": False, "ai_processing": False}
        for row in history:
            current[row["purpose"]] = row["granted"]
        return {"termsVersion": TERMS_VERSION, "current": current, "history": history}


@dataclass(frozen=True)
class RecordConsent:
    begin: Begin

    def __call__(self, identity: Identity, purpose: ConsentPurpose, granted: bool) -> None:
        with self.begin(identity) as work:
            work.consents.record(purpose, granted)
