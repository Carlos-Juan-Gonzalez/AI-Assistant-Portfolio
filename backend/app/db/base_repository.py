from collections.abc import Mapping, Sequence
from typing import Any, ClassVar, Generic, TypeVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.base import Base

ModelT = TypeVar("ModelT", bound=Base)


class BaseRepository(Generic[ModelT]):
    """Generic CRUD. Each subclass sets `model` and receives the shared session factory.

    Each operation opens and closes its own session; returned objects remain
    readable afterwards thanks to `expire_on_commit=False` and `refresh`.
    """

    model: ClassVar[type[Any]]

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get(self, id: int) -> ModelT | None:
        async with self._session_factory() as session:
            return await session.get(self.model, id)

    async def list(self, *, offset: int = 0, limit: int = 100) -> Sequence[ModelT]:
        stmt = select(self.model).order_by(self.model.id).offset(offset).limit(limit)
        async with self._session_factory() as session:
            return (await session.scalars(stmt)).all()

    async def create(self, obj: ModelT) -> ModelT:
        async with self._session_factory() as session:
            session.add(obj)
            await session.commit()
            await session.refresh(obj)  # load server defaults (created_at, ...)
            return obj

    async def update(self, id: int, values: Mapping[str, Any]) -> ModelT | None:
        async with self._session_factory() as session:
            obj = await session.get(self.model, id)
            if obj is None:
                return None
            for field, value in values.items():
                setattr(obj, field, value)
            await session.commit()
            await session.refresh(obj)  # reload updated_at (onupdate)
            return obj

    async def delete(self, id: int) -> bool:
        async with self._session_factory() as session:
            obj = await session.get(self.model, id)
            if obj is None:
                return False
            await session.delete(obj)
            await session.commit()
            return True
