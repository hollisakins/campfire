"""Single source of the client release version.

Import-free on purpose: ``campfire/__init__.py`` imports the API modules before
it would otherwise define ``__version__``, so anything below the package root
(the HTTP session's User-Agent, the CLI's ``--version``) reads it from here.
Written, with ``python/pyproject.toml`` and ``latest`` in ``/api/v1/version``,
by ``scripts/release-pr.sh --client X.Y.Z``; don't bump it in a PR.
"""

__version__ = "1.0.0"

#: The User-Agent every request to the CAMPFIRE API sends (the API session,
#: login and token refresh). The server reads the version from it to refuse a
#: client older than its floor, so it must name the real release.
USER_AGENT = f"campfire-python/{__version__}"
