"""Custom exceptions for the CAMPFIRE API client."""

from typing import Optional

from ._version import __version__

#: How to upgrade the client. It cannot tell a repo checkout from a pip
#: install, so it names both (the same commands as the CLI's version notice).
UPGRADE_HINT = (
    "pip install -U campfire-jwst, or in a repo checkout: git pull && python3 install.py"
)


class CampfireError(Exception):
    """Base exception for all CAMPFIRE API errors."""
    pass


class AuthenticationError(CampfireError):
    """Raised when API key authentication fails."""
    pass


class ReleasesOnly(AuthenticationError):
    """Raised when a live route refuses an account that reads the data
    releases only (HTTP 403 with ``code: releases_only``). The message is the
    server's, and it stops a command: the live catalog is not empty, it is
    not this account's."""
    pass


class NotFoundError(CampfireError):
    """Raised when a requested resource is not found."""
    pass


class DownloadError(CampfireError):
    """Raised when a file download fails."""
    pass


class ValidationError(CampfireError):
    """Raised when input validation fails."""
    pass


class APIError(CampfireError):
    """Raised when the API returns an unexpected error."""
    pass


class IndexBusy(CampfireError):
    """Raised when another process keeps the local index (``campfire.db``)
    locked for too long (``campfire.db.lock``)."""
    pass


class DRModeError(CampfireError):
    """Raised when a client opened on a data release (``Campfire(dr=...)``) is
    asked for something only the live service answers: a remote query, a
    sync, a download, a cutout. A release is read from its local store and
    never falls back to live routes."""
    pass


class DRLoadError(CampfireError):
    """Raised when a release's export files cannot be loaded: a file that does
    not verify against the sha256 / size / row count the files route gave, or
    a release of a format version this client does not know."""
    pass


class ClientTooOld(CampfireError):
    """Raised when the API refuses this client as older than the server's
    enforced floor (HTTP 426). ``details`` is the server's explanation and
    ``minimum_client_version`` the oldest release it accepts."""

    def __init__(self, details: Optional[str] = None,
                 minimum_client_version: Optional[str] = None):
        self.details = details
        self.minimum_client_version = minimum_client_version
        floor = f" (minimum: v{minimum_client_version})" if minimum_client_version else ""
        message = f"campfire v{__version__} is too old for this server{floor}."
        if details:
            message += f" {str(details).strip()}"
        message += f" Upgrade the client: {UPGRADE_HINT}."
        super().__init__(message)

    @classmethod
    def from_response(cls, response) -> "ClientTooOld":
        """Build from a 426 answer, ``{error, details, minimum_client_version}``;
        a body that is not that JSON still gives the generic message."""
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            body = {}
        details = body.get("details") or body.get("error")
        return cls(details=details, minimum_client_version=body.get("minimum_client_version"))
