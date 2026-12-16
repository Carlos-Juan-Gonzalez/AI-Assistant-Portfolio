"""Authorize access to your Gmail and save the refresh token to secrets/token.json.

Run it once (or whenever the refresh token is revoked/expires), from backend/:

    uv run python -m app.integrations.gmail.authorize

Opens the browser to sign in with Google. Requires the dev dependencies
(google-auth-oauthlib).
"""

from datetime import UTC

from google_auth_oauthlib.flow import InstalledAppFlow

from app.core.config import settings
from app.core.logging import get_logger, setup_logging
from app.integrations.gmail.auth import GMAIL_SCOPES, OAuthToken

log = get_logger(__name__)


def main() -> None:
    flow = InstalledAppFlow.from_client_secrets_file(
        str(settings.gmail_credentials_file), scopes=GMAIL_SCOPES
    )
    # access_type=offline + prompt=consent: ensures Google returns a refresh token.
    credentials = flow.run_local_server(port=0, access_type="offline", prompt="consent")

    if not credentials.refresh_token:
        raise SystemExit("Google did not return a refresh token; please try again.")

    expiry = credentials.expiry.replace(tzinfo=UTC) if credentials.expiry else None
    OAuthToken(
        refresh_token=credentials.refresh_token,
        access_token=credentials.token,
        expiry=expiry,
        scopes=list(credentials.scopes or GMAIL_SCOPES),
    ).save(settings.gmail_token_file)

    log.info(
        "gmail.authorize.token_saved", path=str(settings.gmail_token_file.resolve())
    )


if __name__ == "__main__":
    setup_logging(log_dir=None)
    main()
