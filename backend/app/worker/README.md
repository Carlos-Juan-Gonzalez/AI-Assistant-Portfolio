# worker — work in progress

Placeholder for background jobs that run outside the HTTP process, for example
periodic Gmail synchronisation into the local database.

`main.py` (entry point) and `jobs.py` (job definitions) are intentionally empty
for now. The worker will reuse the same building blocks as the API:
`create_engine_and_session_factory` for the database and `GmailClient` for Gmail.
