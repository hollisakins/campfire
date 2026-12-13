"""Shared session management for CAMPFIRE API access.

Provides authenticated HTTP sessions used by both the CLI and the Python client,
consolidating session creation that was previously duplicated across modules.
"""

import os
import threading
from typing import Optional

import requests

from ..auth.tokens import TokenManager
from ..exceptions import AuthenticationError, ClientTooOld

# The User-Agent names the real client release (it used to be a stale
# hard-coded "0.2.0", which made the header useless for telling keyset clients
# from offset clients — T2-F); the server's client floor reads it too.
from .._version import USER_AGENT

# Default API URL
DEFAULT_BASE_URL = "https://campfire-jwst.org/api/v1"


def resolve_base_url(base_url: Optional[str] = None) -> str:
    """Resolve the API base URL from argument, environment, config, or default."""
    if base_url:
        return base_url

    env_url = os.environ.get("CAMPFIRE_API_URL")
    if env_url:
        return env_url

    return DEFAULT_BASE_URL


class APISession:
    """Authenticated HTTP session for the CAMPFIRE API.

    Wraps a ``requests.Session`` with automatic credential loading and
    OAuth token refresh. Used by both ``APIClient`` and the CLI.

    Parameters
    ----------
    base_url : str, optional
        API base URL. Resolved from env/config/default if not provided.
    auto_refresh : bool, optional
        Automatically refresh OAuth tokens when they expire (default True).
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        auto_refresh: bool = True,
    ):
        self.base_url = resolve_base_url(base_url)
        self._auto_refresh = auto_refresh
        self._token_manager: Optional[TokenManager] = None
        self._auth_type: Optional[str] = None
        self._auth_token: Optional[str] = None
        # Serializes OAuth refresh so concurrent sync workers can't both rotate
        # the (single-use) refresh token or race on the shared auth header.
        self._token_lock = threading.Lock()

        # Load credentials
        self._load_credentials()

        # Create session
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": USER_AGENT,
        })
        self._update_auth_header()

    def _load_credentials(self) -> None:
        """Load credentials from ~/.campfire/credentials."""
        self._token_manager = TokenManager(self.base_url)

        if not self._token_manager.has_credentials():
            raise AuthenticationError(
                "No credentials found. Run 'campfire login' to authenticate."
            )

        if self._token_manager.is_api_key():
            self._auth_token = self._token_manager.get_valid_token(auto_refresh=False)
            self._auth_type = "api_key"
        else:
            self._auth_token = self._token_manager.get_valid_token(
                auto_refresh=self._auto_refresh
            )
            self._auth_type = "oauth"

    def _update_auth_header(self) -> None:
        """Update the session's Authorization header."""
        self._session.headers["Authorization"] = f"Bearer {self._auth_token}"

    def _ensure_valid_token(self) -> None:
        """Ensure we have a valid token, refreshing if necessary.

        Thread-safe: the /sync/* paginators call this from concurrent worker
        threads. Double-checked locking keeps the common (no-refresh) path
        lock-free while ensuring only one thread performs an actual refresh.
        """
        if self._auth_type != "oauth" or not self._auto_refresh:
            return

        if not (self._token_manager and self._token_manager.needs_refresh()):
            return

        with self._token_lock:
            # Re-check under the lock: a peer thread may have refreshed already.
            if self._token_manager.needs_refresh():
                try:
                    self._auth_token = self._token_manager.get_valid_token(auto_refresh=True)
                    self._update_auth_header()
                except AuthenticationError:
                    pass

    def request(self, method: str, path: str, **kwargs) -> requests.Response:
        """Make an authenticated request with automatic token refresh.

        Parameters
        ----------
        method : str
            HTTP method (GET, POST, etc.).
        path : str
            URL path relative to base_url (e.g., '/objects'), or an absolute URL.
        **kwargs
            Passed to ``requests.Session.request()``.

        Raises
        ------
        ClientTooOld
            When the server answers 426 (this client is below its floor).
        """
        self._ensure_valid_token()
        if path.startswith("http"):
            url = path
        else:
            url = f"{self.base_url}{path}"
        response = self._session.request(method, url, **kwargs)
        # 426: the server refuses this release as older than its floor. Every
        # route answers so, and no caller can do anything with it but stop.
        if response.status_code == 426:
            raise ClientTooOld.from_response(response)
        return response

    def get(self, path: str, **kwargs) -> requests.Response:
        """Authenticated GET request."""
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs) -> requests.Response:
        """Authenticated POST request."""
        return self.request("POST", path, **kwargs)

    @property
    def token_manager(self) -> Optional[TokenManager]:
        """Access the underlying TokenManager for credential inspection."""
        return self._token_manager

    @property
    def session(self) -> requests.Session:
        """Access the underlying requests.Session for direct use."""
        return self._session


def create_download_session(max_workers: int = 4) -> requests.Session:
    """Create a requests.Session with connection pooling and retry for downloads.

    Presigned URLs are self-authenticating, so no auth headers are needed.
    Thin wrapper over the shared transfer-session factory (GET-only retry);
    kept under this name for the established import path.
    """
    from ..storage.session import create_transfer_session
    return create_transfer_session(max_workers, methods=("GET",))
