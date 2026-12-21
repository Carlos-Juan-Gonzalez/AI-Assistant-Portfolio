from fastapi import APIRouter

from app.modules.email_processing.router import keyword_rules_router, triage_router
from app.modules.emails.router import router as emails_router

api_router = APIRouter()
api_router.include_router(emails_router)
api_router.include_router(keyword_rules_router)
api_router.include_router(triage_router)
