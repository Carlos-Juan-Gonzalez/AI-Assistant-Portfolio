"""Controls an email must pass before the classification agent sees it."""

from collections.abc import Sequence
from typing import Protocol

from app.modules.email_processing.schemas import GuardrailSignal
from app.modules.email_processing.service import EmailLike


class Guardrail(Protocol):
    """Any signal sends the email to quarantine and the agent is not called.

    Implementations look at everything the agent could read. If one raises, the
    email fails: an email that was not checked never reaches the agent.
    """

    async def inspect(self, email: EmailLike) -> Sequence[GuardrailSignal]: ...
