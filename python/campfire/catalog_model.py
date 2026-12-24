"""The catalog model this client is written for.

``CATALOG_MODEL_MAJOR`` is the version of the live catalog's tables (the rows
``campfire sync`` mirrors and ``campfire deploy`` writes) that this client
reads and writes. 0 is the tables as they were before the primary data model,
1 the tables under its names, 2 those with ``spectra.cal_version`` (it was
``jwst_version``), 3 those with ``spectra.do_not_use`` in place of ``dq_flags``.
A rename, a removal or a change of meaning is a new major; an added column or
table is a new minor, which an older client simply ignores, so only the major
is compared.

The server says which model it serves in ``GET /api/v1/version``
(``catalog_model: {major, minor}``). ``campfire sync`` checks it before
touching the mirror (``check_catalog_model``), and a deploy declares the major
when it takes its scope lease, so the database refuses a writer built for
another model before it writes anything (``deploy/supabase.py``).
"""

from typing import Optional

from ._version import __version__
from .exceptions import UPGRADE_HINT, CampfireError

CATALOG_MODEL_MAJOR = 3


class CatalogModelMismatch(CampfireError):
    """The server serves a catalog model of another major than this client's.

    ``server_major`` is None when the server refused without saying which
    model it serves."""

    def __init__(self, server_major: Optional[int], client_major: int = CATALOG_MODEL_MAJOR):
        self.server_major = server_major
        self.client_major = client_major
        if server_major is None:
            message = (f"The server refused this client (campfire v{__version__}, catalog model "
                       f"{client_major}) as written for another catalog model. Upgrade the "
                       f"client: {UPGRADE_HINT}.")
        elif server_major > client_major:
            message = (f"The CAMPFIRE catalog is now at model {server_major}, and this client "
                       f"(campfire v{__version__}) reads model {client_major}. Upgrade the "
                       f"client: {UPGRADE_HINT}.")
        else:
            message = (f"This client (campfire v{__version__}) is for a newer catalog (model "
                       f"{client_major}) than this server serves (model {server_major}). Use "
                       f"a client release made for model {server_major}.")
        super().__init__(message)


def _major(server) -> Optional[int]:
    """The major of a ``catalog_model`` value, or None when it names none."""
    if not isinstance(server, dict):
        return None
    major = server.get("major")
    if isinstance(major, bool):
        return None
    try:
        return int(major)
    except (TypeError, ValueError):
        return None


def check_catalog_model(server: Optional[dict]) -> None:
    """Raise :class:`CatalogModelMismatch` when the server's catalog model
    (the ``catalog_model`` of ``/api/v1/version``) has another major than
    ``CATALOG_MODEL_MAJOR``. A server that does not say (an older server, or
    one that could not reach its database) passes."""
    major = _major(server)
    if major is None or major == CATALOG_MODEL_MAJOR:
        return
    raise CatalogModelMismatch(major, CATALOG_MODEL_MAJOR)
