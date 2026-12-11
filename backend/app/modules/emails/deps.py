from typing import Annotated

from fastapi import Depends

from app.api.deps import provide_repository
from app.integrations.gmail.deps import GmailClientDep
from app.modules.emails.repository import EmailRepository
from app.modules.emails.service import EmailService

EmailRepositoryDep = Annotated[EmailRepository, Depends(provide_repository(EmailRepository))]


def get_email_service(repository: EmailRepositoryDep, gmail: GmailClientDep) -> EmailService:
    return EmailService(repository, gmail)


EmailServiceDep = Annotated[EmailService, Depends(get_email_service)]
