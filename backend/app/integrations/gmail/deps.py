from typing import Annotated

from fastapi import Depends, Request

from app.integrations.gmail.client import GmailClient


def get_gmail_client(request: Request) -> GmailClient:
    # Single instance, created in the lifespan of app/api/main.py.
    return request.app.state.gmail_client


GmailClientDep = Annotated[GmailClient, Depends(get_gmail_client)]
