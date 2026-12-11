from app.core.exceptions import ConflictError, NotFoundError


class EmailNotFound(NotFoundError):
    def __init__(self, email_id: int) -> None:
        super().__init__(f"Email {email_id} not found")
        self.email_id = email_id


class EmailAlreadyExists(ConflictError):
    def __init__(self, gmail_id: str) -> None:
        super().__init__(f"An email with gmail_id {gmail_id!r} already exists")
        self.gmail_id = gmail_id
