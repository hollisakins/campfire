"""Every request to the API names the real client release: the server's client
floor reads the version from the User-Agent (login and token refresh used to
send a hard-coded 0.1.0)."""

from unittest.mock import MagicMock

from campfire._version import USER_AGENT, __version__
from campfire.auth.device_flow import DeviceFlowAuth
from campfire.auth.tokens import TokenManager


def test_the_user_agent_names_the_release():
    assert USER_AGENT == f"campfire-python/{__version__}"


def test_login_sends_it():
    assert DeviceFlowAuth("https://example.invalid/api/v1").session.headers["User-Agent"] == USER_AGENT


def test_token_refresh_sends_it():
    tm = TokenManager("https://example.invalid/api/v1", credentials_manager=MagicMock())
    assert tm.session.headers["User-Agent"] == USER_AGENT
