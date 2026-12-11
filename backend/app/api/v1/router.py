from fastapi import APIRouter

from app.modules.emails.router import router as emails_router

api_router = APIRouter()
api_router.include_router(emails_router)
