# auth module — work in progress

Placeholder for authentication of the API itself (users, sessions/tokens).
The files in this folder are intentionally empty and the module is not wired
into the router yet.

Planned structure (same layering as `modules/emails`):

- `models.py` – SQLAlchemy models
- `schemas.py` – Pydantic schemas
- `repository.py` – data access (extends `BaseRepository`)
- `service.py` – business rules and domain exceptions
- `deps.py` – FastAPI dependencies (`Annotated[...]`)
- `router.py` – HTTP endpoints, mounted in `app/api/v1/router.py`
