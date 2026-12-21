from collections.abc import AsyncIterator, Callable
from typing import Annotated, Any, TypeVar

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.db.base_repository import BaseRepository

RepositoryT = TypeVar("RepositoryT", bound=BaseRepository[Any])


# Overridable in tests: app.dependency_overrides[get_settings] = lambda: ...
SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    # Single instance, created in the lifespan of app/api/main.py.
    return request.app.state.session_factory


SessionFactoryDep = Annotated[
    async_sessionmaker[AsyncSession], Depends(get_session_factory)
]


async def get_session(session_factory: SessionFactoryDep) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def provide_repository(
    repository_cls: type[RepositoryT],
) -> Callable[[async_sessionmaker[AsyncSession]], RepositoryT]:
    """Build the dependency that creates a repository with the shared session factory.

    Usage in app/modules/<module>/deps.py:
        EmailRepositoryDep = Annotated[
            EmailRepository, Depends(provide_repository(EmailRepository))
        ]
    """

    def _provide(session_factory: SessionFactoryDep) -> RepositoryT:
        return repository_cls(session_factory)

    return _provide
