from abc import ABC, abstractmethod
from typing import ClassVar

from app.modules.email_processing.schemas import ClassificationResult, EmailContent


class Classifier(ABC):
    """Receives an email already in plain text and returns zero or more labels.

    Async so that future classifiers (LLM, external services) fit the same interface.
    """

    name: ClassVar[str]

    @abstractmethod
    async def classify(self, content: EmailContent) -> list[ClassificationResult]: ...
