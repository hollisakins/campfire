#!/usr/bin/env python
"""
Download JWST NIRSpec raw data from MAST using the JWST Search API.

Retrieves level 1b uncalibrated (*_uncal.fits) and MSA metadata (*_msa.fits)
files for a given program ID, filtering server-side to avoid downloading
product lists for all calibration levels.

Usage:
    python query.py --program 6585
    python query.py --program 6585 --dry-run
    python query.py --program 2561 --exp-type NRS_MSASPEC   # MSA only
"""

import argparse
import concurrent.futures
import csv
import io
import random
import sys
import threading
import time
from pathlib import Path

import requests
from tqdm import tqdm

from campfire_layout import Scope, raw_dir as layout_raw_dir, raw_path

BASE_URL = "https://mast.stsci.edu/search/jwst/api/v0.1"
CAOM_TAP_URL = "https://mast.stsci.edu/vo-tap/api/v0.1/caom/sync"
# CAOM "mast:JWST/product/..." URIs download through the MAST download
# service; the Search API's /retrieve_product only understands its own
# "<fileset>/<filename>" names and hangs on a mast: URI.
MAST_DOWNLOAD_URL = "https://mast.stsci.edu/api/v0.1/Download/file"

# Row cap sent with every TAP query. The service appends an OVERFLOW status
# to every response whether or not it truncated, so the only reliable
# truncation signal is a result that reaches the cap we asked for.
TAP_MAXREC = 500_000

BACKENDS = ("tap", "search")

# Exposure types downloaded when none is requested. A NIRSpec program can mix
# MSA and fixed-slit exposures (e.g. a fixed-slit target observed alongside
# the MSA), and the reduction handles both, so both are fetched by default.
DEFAULT_EXP_TYPES = {
    "NIRSPEC": ("NRS_MSASPEC", "NRS_FIXEDSLIT"),
    "NIRCAM": ("NRC_IMAGE",),
    "MIRI": ("MIR_IMAGE",),
}

# MIRI detectors that only ever take spectrograph (MRS) exposures. An imager
# exposure taken alongside MRS shares its fileset with them, and
# /list_products gives those files no exp_type of their own, so the product
# filter tells them apart by the detector in the filename.
MIRI_MRS_DETECTORS = ("mirifushort", "mirifulong")


def _miri_detector_mismatch(filename, requested):
    """True when a MIRI uncal's detector cannot hold a ``requested`` type."""
    detector = filename.rsplit("_uncal.fits", 1)[0].rsplit("_", 1)[-1].lower()
    wants_mrs = [("MRS" in e) for e in requested]
    if detector in MIRI_MRS_DETECTORS:
        return not any(wants_mrs)
    if detector == "mirimage":
        return all(wants_mrs)
    return False


# Imaging instruments: raw files are partitioned ``<inst>/{PID}/{filter}/``,
# ``--filters`` applies, and each PID directory carries a ``manifest.ecsv``.
IMAGING_INSTRUMENTS = ("NIRCAM", "MIRI")


def normalize_exp_types(exp_type, instrument=None):
    """Return the requested exposure types as a tuple of upper-case names.

    ``exp_type`` may be one name, an iterable of names, or ``None``/empty;
    ``None`` falls back to ``DEFAULT_EXP_TYPES[instrument]`` (or ``()``,
    meaning no exp_type filtering, when no instrument default exists).
    Names go into ADQL, so anything but ``[A-Za-z0-9_]`` is rejected.
    """
    if not exp_type:
        return DEFAULT_EXP_TYPES.get((instrument or "").upper(), ())
    names = [exp_type] if isinstance(exp_type, str) else list(exp_type)
    out = []
    for name in names:
        if not name or not name.replace("_", "").isalnum():
            raise ValueError(f"invalid exp_type {name!r}")
        name = name.upper()
        if name not in out:
            out.append(name)
    return tuple(out)


class MastTransientError(RuntimeError):
    """A MAST query failed in a way that a later re-run is likely to fix.

    Raised only for transient server-side conditions (batches that never
    stopped timing out, or an empty ``200`` for filesets that exist), never
    for programming errors — so callers can present it as a re-run hint
    without swallowing unrelated ``RuntimeError``s.
    """


class MastQueryError(RuntimeError):
    """A MAST query answered, but not with a usable result.

    Raised for conditions a plain re-run will not fix (a TAP error status, a
    result that reached the row cap), so the CLI can print the message and a
    hint rather than a traceback.
    """


def _looks_like_float(token):
    """True if ``token`` parses as a Python float (e.g. ``"215.0"``, ``"-3.5"``)."""
    try:
        float(token)
        return True
    except (TypeError, ValueError):
        return False


def _normalize_target(target):
    """Normalize one cone-search ``--target`` value for MAST's ``target`` field.

    MAST resolves each entry either as an object name (``"M1"``) or as a
    *space*-separated ``"RA Dec"`` pair in decimal degrees — matching
    astroquery's ``MastMissions``, which sends ``f"{ra.deg} {dec.deg}"``. A
    comma-separated coordinate pair such as ``"215.0,52.9"`` is *not* a valid
    name, so the server-side resolver raises and the search returns HTTP 500.
    Users habitually type coordinates with a comma, so fold an exact
    ``"num,num"`` pair into the space-separated form MAST expects. Anything
    else (object names, already-spaced coords) is returned unchanged.
    """
    s = (target or "").strip()
    parts = [p.strip() for p in s.split(",")]
    if len(parts) == 2 and all(_looks_like_float(p) for p in parts):
        return f"{parts[0]} {parts[1]}"
    return s


def _raise_for_status_verbose(resp, context=""):
    """Like ``resp.raise_for_status()`` but surface the response body.

    MAST returns an explanatory message in the body on 4xx/5xx; the stock
    ``raise_for_status`` discards it, which is exactly what turned this
    endpoint's errors into opaque tracebacks. Preserves the
    ``requests.HTTPError`` type so existing handlers still catch it.
    """
    if resp.ok:
        return
    body = (resp.text or "").strip()
    if len(body) > 500:
        body = body[:500] + "…"
    ctx = f" ({context})" if context else ""
    suffix = f"\n  server said: {body}" if body else ""
    raise requests.HTTPError(
        f"{resp.status_code} {resp.reason} for url: {resp.url}{ctx}{suffix}",
        response=resp,
    )


def search_filesets(program_id, instrument="NIRSPEC", exp_type=None,
                    obs_ids=None, filters=None, targets=None, radius=None,
                    radius_units=None, token=None):
    """Query MAST for level 1b filesets in a program.

    Returns a list of dicts with fileSetName and observation metadata.

    Parameters
    ----------
    exp_type : str or iterable of str, optional
        Exposure type(s); default ``DEFAULT_EXP_TYPES[instrument]``. Fanned
        out one search per type, like ``obs_ids``.
    obs_ids : list of int, optional
        Restrict to these observation numbers. Sent server-side as multiple
        equality conditions; an ``in`` operator isn't documented for the JWST
        search API, so we fan out one search per obs and merge.
    filters : list of str, optional
        Restrict to these filters (imaging instruments). Same fan-out reason.
    targets : list of str, optional
        Cone-search center(s). Each entry is either a resolvable object name
        (e.g. ``"M1"``) or a ``"RA Dec"`` string in decimal degrees. Sent as
        the API's top-level ``target`` field.
    radius : float, optional
        Cone-search radius. Server default is 3 arcminutes; server cap is 30
        arcminutes. Ignored when ``targets`` is empty.
    radius_units : str, optional
        ``"arcminutes"`` (default) or ``"arcseconds"``.
    """
    # Fold comma-separated coordinate pairs ("215.0,52.9") into the
    # space-separated "RA Dec" form MAST's resolver requires; a raw comma
    # 500s server-side. Object names and already-spaced coords pass through.
    if targets:
        targets = [_normalize_target(t) for t in targets]

    exp_list = list(normalize_exp_types(exp_type, instrument)) or [None]
    obs_list = list(obs_ids) if obs_ids else [None]
    filt_list = list(filters) if filters else [None]

    headers = {"Authorization": f"token {token}"} if token else {}
    select_cols = [
        "fileSetName", "productLevel", "opticalElements",
        "filter", "exp_type", "date_obs", "duration", "observtn", "exposure",
    ]
    if instrument in IMAGING_INSTRUMENTS:
        select_cols += ["targ_ra", "targ_dec", "s_region"]

    label_extras = []
    if obs_ids:
        label_extras.append(f"obs {','.join(str(o) for o in obs_ids)}")
    if filters:
        label_extras.append(f"filters {','.join(filters)}")
    if targets:
        units_short = {"arcminutes": "arcmin", "arcseconds": "arcsec"}.get(
            radius_units or "arcminutes", radius_units or "arcmin",
        )
        r_str = f", r={radius} {units_short}" if radius is not None else ""
        label_extras.append(f"near {'; '.join(targets)}{r_str}")
    extra = (" " + ", ".join(label_extras)) if label_extras else ""
    exp_label = "/".join(e for e in exp_list if e)
    print(f"Searching for {instrument} {exp_label} level 1b filesets in program {program_id}{extra}...")

    seen = set()
    merged = []
    for exp, obs_id, filt in (
            (e, o, f) for e in exp_list for o in obs_list for f in filt_list):
        conditions = [
            {"program": str(program_id)},
            {"instrume": instrument},
            {"productLevel": "1b"},
        ]
        if exp is not None:
            conditions.append({"exp_type": exp})
        if obs_id is not None:
            conditions.append({"observtn": str(obs_id)})
        if filt is not None:
            conditions.append({"filter": filt.upper()})

        payload = {
            "conditions": conditions,
            "select_cols": select_cols,
            "limit": 5000,
        }
        if targets:
            payload["target"] = list(targets)
            if radius is not None:
                payload["radius"] = radius
            if radius_units is not None:
                payload["radius_units"] = radius_units

        resp = requests.post(
            f"{BASE_URL}/search",
            json=payload,
            headers=headers,
        )
        _raise_for_status_verbose(
            resp, context=f"searching program {program_id}")
        data = resp.json()
        for r in data["results"]:
            key = r["fileSetName"]
            if key in seen:
                continue
            seen.add(key)
            merged.append(r)
        total = data["totalResults"]
        if total > len(data["results"]):
            print(f"  Warning: {total} filesets found but only {len(data['results'])} returned (limit 5000)")

    print(f"Found {len(merged)} filesets")
    return merged


def _list_products_request(batch, headers, max_retries=5, timeout=120,
                           base_url=BASE_URL):
    """GET ``{base_url}/list_products`` for one batch with exponential backoff on 429/5xx,
    on transient network errors (Timeout, ConnectionError), and on an empty
    ``200`` response for a non-empty batch.

    Honours the ``Retry-After`` response header when present; otherwise
    falls back to ``2**attempt`` seconds (1, 2, 4, 8, 16). Raises the
    underlying exception, HTTPError, or ``MastTransientError`` if all
    retries are exhausted.
    """
    for attempt in range(max_retries):
        try:
            resp = requests.get(
                f"{base_url}/list_products",
                params={"dataset_ids": ",".join(batch)},
                headers=headers,
                timeout=timeout,
            )
        except (requests.Timeout, requests.ConnectionError):
            if attempt + 1 == max_retries:
                raise
            # Jittered backoff so parallel workers don't retry in lockstep
            # against an already-overloaded endpoint.
            time.sleep(float(2 ** attempt) + random.uniform(0, 1))
            continue

        if resp.status_code == 429 or 500 <= resp.status_code < 600:
            if attempt + 1 == max_retries:
                resp.raise_for_status()
            retry_after = resp.headers.get("Retry-After")
            try:
                wait = float(retry_after) if retry_after else float(2 ** attempt)
            except ValueError:
                wait = float(2 ** attempt)
            time.sleep(wait + random.uniform(0, 1))
            continue

        resp.raise_for_status()
        products = resp.json()["products"]
        if batch and not products:
            # A fileset always has products, so an empty list for a non-empty
            # batch is a transient failure wearing a success code: under load
            # (large programs whose product lists take ~30s to build) MAST
            # intermittently answers 200 with an empty `products` array
            # instead of a 429/5xx. Back off and retry exactly as for a 429;
            # if it never fills in, raise so the caller's round loop can
            # isolate and retry this batch rather than silently dropping its
            # filesets.
            if attempt + 1 == max_retries:
                raise MastTransientError(
                    f"MAST /list_products returned an empty 200 for all "
                    f"{len(batch)} fileset(s) in this batch, across "
                    f"{max_retries} attempts"
                )
            time.sleep(float(2 ** attempt) + random.uniform(0, 1))
            continue
        return products
    return []  # unreachable; loop above always returns or raises


def list_products_batched(filesets, batch_size=25, token=None, workers=4,
                          max_rounds=3, base_url=BASE_URL):
    """Retrieve product lists for filesets in parallel batches.

    *base_url* is the mission's Search API (JWST by default; the Roman
    download passes its own).

    Returns a flat list of all product dicts across all filesets. Batches
    are dispatched concurrently via a ThreadPoolExecutor; each request
    retries on 429 / 5xx — and on an empty ``200``, which MAST returns
    intermittently under load for filesets that do have products — with
    exponential backoff (honouring ``Retry-After``).

    A batch that exhausts its per-request retries is isolated rather than
    aborting the whole run: failed batches are collected and retried in up
    to ``max_rounds`` successive rounds, so a few persistently-slow
    ``/list_products`` responses don't discard the batches that already
    succeeded. If batches still fail after the final round, raises
    ``MastTransientError`` listing how many — an incomplete product list is
    never returned as if it were the whole answer.
    """
    fileset_names = [f["fileSetName"] for f in filesets]
    if not fileset_names:
        return []

    headers = {"Authorization": f"token {token}"} if token else {}
    batches = [
        fileset_names[i : i + batch_size]
        for i in range(0, len(fileset_names), batch_size)
    ]
    n_workers = max(1, min(workers, len(batches)))

    print(f"  Retrieving product lists for {len(fileset_names)} filesets "
          f"({len(batches)} batches of up to {batch_size}, {n_workers} parallel)...")

    all_products = []
    pending = list(batches)  # batches still needing a successful fetch
    with tqdm(total=len(batches), desc="  batches",
              unit="batch", dynamic_ncols=True) as pbar:
        for round_num in range(1, max_rounds + 1):
            if not pending:
                break
            if round_num > 1:
                print(f"  Retrying {len(pending)} batch(es) that timed out "
                      f"or came back empty (round {round_num}/{max_rounds})...")
            failed = []
            round_workers = max(1, min(workers, len(pending)))
            with concurrent.futures.ThreadPoolExecutor(
                    max_workers=round_workers) as ex:
                future_to_batch = {
                    ex.submit(_list_products_request, b, headers,
                              base_url=base_url): b
                    for b in pending
                }
                try:
                    for fut in concurrent.futures.as_completed(future_to_batch):
                        try:
                            products = fut.result()
                        except (requests.RequestException, OSError,
                                MastTransientError):
                            failed.append(future_to_batch[fut])
                            continue
                        all_products.extend(products)
                        pbar.update(1)
                except KeyboardInterrupt:
                    ex.shutdown(wait=False, cancel_futures=True)
                    raise
            pending = failed

    if pending:
        failed_filesets = sum(len(b) for b in pending)
        raise MastTransientError(
            f"{len(pending)} of {len(batches)} product-list batches "
            f"({failed_filesets} filesets) still failed after {max_rounds} "
            f"rounds — MAST /list_products kept timing out or answering with "
            f"an empty 200. Try re-running the download command, or wait and "
            f"retry when MAST is less loaded."
        )

    # Backstop: the per-batch empty-200 check above should already have
    # failed every batch that contributed nothing, so reaching here with no
    # products at all means something upstream changed. Either way it is not
    # a genuine "no products" answer — a fileset the search matched always
    # has products — so never let it fall through to "No matching files."
    if not all_products:
        raise MastTransientError(
            f"MAST /list_products returned 0 products for {len(fileset_names)} "
            f"fileset(s) that the search matched — a fileset always has "
            f"products, so this is a transient MAST failure (an empty 200 "
            f"response), not an empty result. Try re-running the download "
            f"command, or wait and retry when MAST is less loaded."
        )

    return all_products


# ---------------------------------------------------------------------------
# CAOM TAP backend
#
# MAST's CAOM catalog, queried in ADQL through its TAP service, answers in one
# request what the JWST Search API needs a /search plus batched /list_products
# for: every uncal artifact of a program with its URI, size and checksum, and
# the per-detector instrument keywords (EXP_TYPE, FILTER, PUPIL, EXPTIME).
# Each detector of an exposure is its own CAOM observation, so the filter
# comes straight from that detector's FILTER/PUPIL rather than being inferred
# from the fileset's opticalElements. Metadata is public, so no token is sent;
# the download itself still goes through /retrieve_product with the token.
# ---------------------------------------------------------------------------

_TAP_SELECT = (
    "a.productfilename, a.datauri, a.contentlength, a.contentchecksum, "
    "o.observationid, o.inskeywords, o.trgposra, o.trgposdec, "
    "p.posboundsstcs, p.timmin"
)

_INSTRUMENT_INSNAME = {"NIRCAM": "NIRCAM", "NIRSPEC": "NIRSPEC", "MIRI": "MIRI"}


def _tap_query(adql, max_retries=5, timeout=300):
    """Run one ADQL query against the CAOM TAP sync endpoint.

    Returns the rows as a list of dicts (CSV columns, string values). Retries
    429 / 5xx and network errors with jittered exponential backoff; raises
    ``MastQueryError`` when the service rejects the query or the result
    reaches ``TAP_MAXREC`` (it would be silently truncated otherwise).
    """
    params = {
        "REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv",
        "MAXREC": str(TAP_MAXREC), "QUERY": adql,
    }
    for attempt in range(max_retries):
        try:
            resp = requests.get(CAOM_TAP_URL, params=params, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError):
            if attempt + 1 == max_retries:
                raise
            time.sleep(float(2 ** attempt) + random.uniform(0, 1))
            continue
        if resp.status_code == 429 or 500 <= resp.status_code < 600:
            if attempt + 1 == max_retries:
                _raise_for_status_verbose(resp, context="CAOM TAP query")
            time.sleep(float(2 ** attempt) + random.uniform(0, 1))
            continue
        _raise_for_status_verbose(resp, context="CAOM TAP query")
        # A rejected query comes back as a VOTable error document even
        # when CSV was requested.
        if "csv" not in resp.headers.get("content-type", ""):
            body = (resp.text or "").strip()[:500]
            raise MastQueryError(f"CAOM TAP query failed: {body}")
        rows = list(csv.DictReader(io.StringIO(resp.text)))
        if len(rows) >= TAP_MAXREC:
            raise MastQueryError(
                f"CAOM TAP query returned {len(rows)} rows, the row cap — the "
                f"result is truncated. Narrow it with --obs-id, or use "
                f"--backend search."
            )
        return rows
    return []  # unreachable; loop above always returns or raises


def _parse_inskeywords(s):
    """Parse a CAOM ``inskeywords`` string (``"K1=v1 | K2=v2 | ..."``)."""
    out = {}
    for item in (s or "").split(" | "):
        key, sep, value = item.partition("=")
        if sep:
            out[key.strip()] = value.strip()
    return out


def _mjd_to_iso(mjd):
    """MJD (string or float) → ISO timestamp, or ``""`` if unparseable."""
    try:
        from astropy.time import Time
        return Time(float(mjd), format="mjd").isot
    except (TypeError, ValueError):
        return ""


def _float_or_none(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _tap_fileset(row, kw):
    """Build the Search-API-shaped fileset dict the manifest writer reads."""
    obsid = row["observationid"]
    parts = obsid.split("_")
    s_region = (row.get("posboundsstcs") or "").strip()
    # CAOM writes "POLYGON ra1 dec1 ..."; every S_REGION reader in the
    # pipeline expects the frame token "POLYGON ICRS ra1 dec1 ...".
    if s_region.startswith("POLYGON ") and not s_region.startswith("POLYGON ICRS"):
        s_region = "POLYGON ICRS " + s_region[len("POLYGON "):]
    return {
        "fileSetName": "_".join(parts[:-1]) if len(parts) > 1 else obsid,
        "observtn": str(int(obsid[7:10])) if len(obsid) >= 10 else "",
        "exposure": str(int(parts[2])) if len(parts) > 2 and parts[2].isdigit() else "",
        "targ_ra": _float_or_none(row.get("trgposra")),
        "targ_dec": _float_or_none(row.get("trgposdec")),
        "s_region": s_region,
        "date_obs": _mjd_to_iso(row.get("timmin")),
        "duration": _float_or_none(kw.get("EXPTIME")),
    }


def search_products_tap(program_id, instrument="NIRSPEC", exp_type=None,
                        obs_ids=None):
    """Find a program's uncal (and NIRSpec MSA) files through CAOM TAP.

    Returns ``(uncal_files, aux_files)`` in the shape ``filter_products``
    returns: dicts with ``filename``, ``uri``, ``size`` and ``exp_type``.
    Uncal dicts also carry the detector's raw ``filter`` (NIRCam: the
    effective filter, a pupil-mounted bandpass winning over its wide
    companion; MIRI: the ``FILTER`` keyword) and a ``_fileset`` dict for the manifest. ``exp_type`` is one
    or more exposure types (default ``DEFAULT_EXP_TYPES[instrument]``).
    """
    exp_types = normalize_exp_types(exp_type, instrument)
    pid = int(program_id)
    prefixes = ([f"jw{pid:05d}{int(o):03d}" for o in obs_ids]
                if obs_ids else [f"jw{pid:05d}"])

    # ("_" is a LIKE wildcard; harmless here, filenames are checked exactly.)
    file_clauses = ["a.productfilename LIKE '%_uncal.fits'"]
    if instrument == "NIRSPEC":
        file_clauses.append("a.productfilename LIKE '%_msa.fits'")
    where = [
        "o.collection = 'JWST'",
        "(" + " OR ".join(f"o.observationid LIKE '{p}%'" for p in prefixes) + ")",
        f"o.insname LIKE '{_INSTRUMENT_INSNAME.get(instrument, instrument)}%'",
        "(" + " OR ".join(file_clauses) + ")",
    ]
    if exp_types:
        # Coarse server-side cut; the exact match is enforced per row below.
        where.append("(" + " OR ".join(
            f"o.inskeywords LIKE '%EXP_TYPE={e}%'" for e in exp_types) + ")")
    adql = (
        f"SELECT {_TAP_SELECT} FROM dbo.caomobservation o "
        "JOIN dbo.caomplane p ON p.observationtid = o.observationtid "
        "JOIN dbo.caomartifact a ON a.planetid = p.planetid "
        "WHERE " + " AND ".join(where)
    )

    label = f" obs {','.join(str(o) for o in obs_ids)}" if obs_ids else ""
    print(f"Querying MAST CAOM (TAP) for {instrument} {'/'.join(exp_types)} uncal files "
          f"in program {program_id}{label}...")
    t0 = time.time()
    rows = _tap_query(adql)
    print(f"  {len(rows)} artifact rows in {time.time() - t0:.1f}s")

    sw_set = lw_set = set()
    if instrument == "NIRCAM":
        from campfire_pipeline.nircam.constants import SW_FILTERS, LW_FILTERS
        sw_set, lw_set = set(SW_FILTERS), set(LW_FILTERS)

    uncal_files, aux_files = [], []
    seen = set()
    for row in rows:
        filename = row["productfilename"]
        if filename in seen:
            continue
        kw = _parse_inskeywords(row.get("inskeywords"))
        row_exp = kw.get("EXP_TYPE", "").upper()
        if exp_types and row_exp not in exp_types:
            continue
        product = {
            "filename": filename,
            "uri": row["datauri"],
            "size": int(row["contentlength"]),
            "exp_type": row_exp,
            "checksum": row.get("contentchecksum") or "",
        }
        if filename.endswith("_msa.fits"):
            seen.add(filename)
            aux_files.append(product)
            continue
        # Guide-star products (jw..._gs-acq1_..._uncal.fits) are attached
        # to the science exposure's plane; only the detector's own uncal
        # is named after its observation id.
        if filename != f"{row['observationid']}_uncal.fits":
            continue
        seen.add(filename)
        if instrument == "NIRCAM":
            product["filter"] = _effective_filter(
                kw.get("FILTER"), kw.get("PUPIL"), sw_set, lw_set) or None
        elif instrument == "MIRI":
            product["filter"] = (kw.get("FILTER") or "").strip() or None
        product["_fileset"] = _tap_fileset(row, kw)
        uncal_files.append(product)

    uncal_files.sort(key=lambda f: f["filename"])
    aux_files.sort(key=lambda f: f["filename"])
    return uncal_files, aux_files


def filter_products(products, instrument="NIRSPEC", exp_type=None):
    """Filter products to uncal FITS and instrument-specific auxiliary files.

    For NIRSPEC, also returns deduplicated MSA metadata files.

    When ``exp_type`` (one type or several) is given, uncal products whose
    own ``exp_type`` is set and isn't one of them are dropped. JWST visits
    can bundle imaging + WFSS exposures into the same MAST fileset, so the
    search-level fileset condition isn't enough — each product's exp_type
    has to be checked individually. A MIRI product with no ``exp_type`` is
    judged by its detector: the MRS detectors of an exposure taken alongside
    imaging are not imaging.

    Returns (uncal_files, aux_files) where each is a list of
    dicts with 'filename', 'uri', and 'size' keys.
    """
    requested = normalize_exp_types(exp_type) if exp_type else ()
    uncal_files = []
    dropped_by_exp_type = 0
    for p in products:
        if not p["filename"].endswith("_uncal.fits"):
            continue
        if requested:
            p_exp = (p.get("exp_type") or "").upper()
            if p_exp and p_exp not in requested:
                dropped_by_exp_type += 1
                continue
            if (not p_exp and instrument == "MIRI"
                    and _miri_detector_mismatch(p["filename"], requested)):
                dropped_by_exp_type += 1
                continue
        uncal_files.append(p)
    if dropped_by_exp_type:
        print(f"  Dropped {dropped_by_exp_type} uncal product(s) whose "
              f"exp_type wasn't {'/'.join(requested)}")

    aux_files = []
    if instrument == "NIRSPEC":
        # MSA files are duplicated across filesets in the same nod group;
        # deduplicate by filename, keeping the first occurrence
        seen_msa = set()
        for p in products:
            if p["filename"].endswith("_msa.fits") and p["filename"] not in seen_msa:
                seen_msa.add(p["filename"])
                aux_files.append(p)

    return uncal_files, aux_files


def format_size(size_bytes):
    """Format byte count as human-readable string."""
    if size_bytes >= 1024 ** 3:
        return f"{size_bytes / 1024 ** 3:.2f} GB"
    if size_bytes >= 1024 ** 2:
        return f"{size_bytes / 1024 ** 2:.1f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes} B"


def _download_one(file_info, token, pbar, pbar_lock):
    """Download a single file to ``file_info['_path']``, updating the shared bar.

    Returns ('downloaded' | 'error', filename, error_message_or_None).
    """
    filename = file_info["filename"]
    output_path = file_info["_path"]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".tmp")
    headers = {"Authorization": f"token {token}"} if token else {}

    uri = file_info["uri"]
    if uri.startswith("mast:"):
        url, params = MAST_DOWNLOAD_URL, {"uri": uri}
    else:
        # A mission search's "<fileset>/<filename>" name, retrieved from that
        # mission's endpoint (the JWST one unless the file names another).
        url = file_info.get("_retrieve_url") or f"{BASE_URL}/retrieve_product"
        params = {"product_name": uri}

    try:
        resp = requests.get(
            url,
            params=params,
            stream=True,
            headers=headers,
            timeout=60,
        )
        resp.raise_for_status()

        written = 0
        with open(tmp_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=1024 * 1024):
                if not chunk:
                    continue
                f.write(chunk)
                written += len(chunk)
                with pbar_lock:
                    pbar.update(len(chunk))

        # A stream can end early without an error: never let a short file
        # take the place of a whole one.
        expected = int(file_info.get("size") or 0)
        if expected and written != expected:
            raise OSError(f"truncated: got {written} of {expected} bytes")
        tmp_path.rename(output_path)
        return "downloaded", filename, None

    except (requests.RequestException, OSError) as e:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        return "error", filename, str(e)


def download_files(files, token=None, workers=4, desc="downloading",
                   failed=None):
    """Download a list of files concurrently with a single aggregate progress bar.

    Each file_info must have ``_path`` precomputed (see ``_output_path_for``).

    Parameters
    ----------
    files : list of dict
        Each dict has 'filename', 'uri', 'size', and '_path' (target Path).
    token : str or None
        MAST API token for authentication.
    workers : int
        Number of parallel download streams.
    desc : str
        Label shown in the progress bar.

    failed : list or None
        If given, the file dicts that errored are appended to it.

    Returns the number of files that errored.
    """
    if not files:
        return 0

    total_size = sum(f["size"] for f in files)
    pbar_lock = threading.Lock()
    errors = 0

    workers = max(1, min(workers, len(files)))

    with tqdm(
        total=total_size,
        unit="B",
        unit_scale=True,
        unit_divisor=1024,
        desc=f"  {desc}",
        dynamic_ncols=True,
    ) as pbar:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futures = {
                ex.submit(_download_one, f, token, pbar, pbar_lock): f
                for f in files
            }
            try:
                for future in concurrent.futures.as_completed(futures):
                    status, name, err = future.result()
                    if status == "error":
                        errors += 1
                        if failed is not None:
                            failed.append(futures[future])
                        tqdm.write(f"    ERROR {name}: {err}")
            except KeyboardInterrupt:
                ex.shutdown(wait=False, cancel_futures=True)
                raise

    return errors


def _split_existing(files):
    """Partition files into (to_download, to_skip) based on what's on disk.

    Each file_info must have ``_path`` precomputed.
    """
    to_download = []
    to_skip = []
    for f in files:
        path = f["_path"]
        if path.exists() and path.stat().st_size == f["size"]:
            to_skip.append(f)
        else:
            to_download.append(f)
    return to_download, to_skip


def _build_fileset_index(filesets):
    """Map fileSetName → fileset metadata dict for fast joins to products."""
    return {fs["fileSetName"]: fs for fs in filesets}


def _output_path_for(file_info, download_root, instrument):
    """Compute the on-disk path for a downloaded product.

    NIRSpec: ``{download_root}/nirspec/{PID}/{filename}``  (per-PID).
    NIRCam:  ``{download_root}/nircam/{PID}/{filter}/{filename}``.
    MIRI:    ``{download_root}/miri/{PID}/{filter}/{filename}``.

    Issue #213 (PR-2): resolved through the shared layout contract, the single
    authority shared with the reader (``Observation.raw_dir``). For NIRSpec, the
    PID *is* the raw ``data_subdir`` partition — so the download writer and the
    reader's glob are now one definition; an observation that sets a non-default
    ``data_subdir`` must keep it equal to its PID for downloaded files to be found.
    """
    filename = file_info["filename"]
    pid = file_info["program_id"]
    root = Path(download_root).parent  # download_root == $CAMPFIRE_ROOT/raw
    if instrument in IMAGING_INSTRUMENTS:
        filt = (file_info.get("filter") or "unknown").lower()
        return raw_path(instrument.lower(), Scope(pid=pid, filt=filt), filename,
                        root=root)
    return raw_path("nirspec", Scope(data_subdir=pid), filename, root=root)


# ---------------------------------------------------------------------------
# NIRCam: per-detector filter resolution
#
# A NIRCam exposure images simultaneously through a SW filter (modules A1-A4,
# B1-B4) and an LW filter (NRCALONG/NRCBLONG, a.k.a. NRCA5/NRCB5). MAST
# returns one fileset row per searched filter, but ``list_products`` then
# yields uncal files for ALL ten detectors of that fileset — so the fileset's
# top-level ``filter`` field is wrong for half of them. The correct per-file
# filter has to be derived by classifying the detector and looking up the
# matching half of ``opticalElements`` (e.g. ``"F090W;CLEAR, F410M;CLEAR"``).
# ---------------------------------------------------------------------------

def _is_lw_detector(detector_token):
    """True if a NIRCam detector token (lowercased, e.g. 'nrca1', 'nrcalong')
    refers to a long-wavelength detector (NRCALONG/NRCBLONG = NRCA5/NRCB5)."""
    d = (detector_token or "").lower()
    return d.endswith("long") or d.endswith("5")


def _effective_filter(filter_str, pupil_str, sw_set, lw_set):
    """Pick the science filter from a (filter, pupil) pair.

    NIRCam can mount narrowband filters in the pupil wheel — when the pupil
    is itself a known bandpass, that's the actual filter being used and the
    filter wheel just holds a wide companion (e.g. F150W2 + F162M pupil).
    """
    f = (filter_str or "").strip()
    p = (pupil_str or "").strip()
    if p and p.upper() not in ("CLEAR", "CLEARP") and p.lower() in (sw_set | lw_set):
        return p
    return f


def _parse_optical_elements(s, sw_set, lw_set):
    """Parse a NIRCam ``opticalElements`` string into (sw_filter, lw_filter).

    Format is two ``"FILTER;PUPIL"`` pairs joined by ``", "`` — one SW, one LW.
    Either side may be ``None`` if the string is malformed or the filter
    isn't recognized.
    """
    if not s:
        return None, None
    sw_filter = lw_filter = None
    for pair in s.split(","):
        pair = pair.strip()
        if not pair:
            continue
        bits = pair.split(";")
        filt = bits[0].strip()
        pup = bits[1].strip() if len(bits) > 1 else ""
        eff = _effective_filter(filt, pup, sw_set, lw_set)
        if not eff:
            continue
        key = eff.lower()
        if key in sw_set:
            sw_filter = eff
        elif key in lw_set:
            lw_filter = eff
    return sw_filter, lw_filter


def _detector_token_from_filename(filename):
    """Extract the lowercase detector token from a NIRCam uncal filename.

    Example: ``jw06882025001_02101_00001_nrca1_uncal.fits`` → ``'nrca1'``.
    """
    stem = filename.rsplit("_uncal.fits", 1)[0]
    return stem.rsplit("_", 1)[-1].lower()


def _write_manifest(instrument, download_root, program_id, rows):
    """Upsert manifest rows into ``raw/<instrument>/{PID}/manifest.ecsv``
    (imaging instruments).

    `rows` is a list of dicts (one per uncal file). Existing rows with the same
    `filename` are replaced; new rows are appended; unrelated rows are kept.
    """
    if not rows:
        return
    from astropy.table import Table, vstack
    manifest_dir = layout_raw_dir(instrument.lower(), Scope(pid=program_id),
                                  root=Path(download_root).parent)
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = manifest_dir / "manifest.ecsv"

    new_tbl = Table(rows=rows)
    if manifest_path.exists():
        try:
            old_tbl = Table.read(manifest_path, format="ascii.ecsv")
            keep = [name not in set(new_tbl["filename"]) for name in old_tbl["filename"]]
            old_tbl = old_tbl[keep]
            tbl = vstack([old_tbl, new_tbl], join_type="outer")
        except Exception as e:
            print(f"  Warning: could not read existing manifest ({e}); overwriting.")
            tbl = new_tbl
    else:
        tbl = new_tbl

    tbl.sort("filename")
    tbl.write(manifest_path, format="ascii.ecsv", overwrite=True)
    print(f"  Manifest updated: {manifest_path} ({len(tbl)} rows)")


def _select_via_search(program_id, instrument, exp_type, obs_ids, filters,
                       targets, radius, radius_units, token, workers):
    """Select files through the JWST Search API (/search + /list_products).

    Returns ``(uncal_files, aux_files)``, or ``None`` when no fileset matched.
    """
    exp_type = normalize_exp_types(exp_type, instrument)
    # Step 1: Search for filesets
    filesets = search_filesets(
        program_id, instrument, exp_type,
        obs_ids=obs_ids, filters=filters,
        targets=targets, radius=radius, radius_units=radius_units,
        token=token,
    )
    if not filesets:
        print("No filesets found. Exiting.")
        return None

    # Step 2: List products
    print()
    products = list_products_batched(filesets, token=token, workers=workers)
    print(f"  {len(products)} total products across {len(filesets)} filesets")

    # Step 3: Filter to uncal + per-instrument aux files, enforcing exp_type
    # at the product level (MAST filesets can mix exposure types).
    uncal_files, aux_files = filter_products(products, instrument,
                                             exp_type=exp_type)

    # Annotate every NIRCam uncal with the parent fileset's filter, so the
    # path computation has what it needs.
    if instrument == "NIRCAM":
        from campfire_pipeline.nircam.constants import SW_FILTERS, LW_FILTERS
        sw_set = set(SW_FILTERS)
        lw_set = set(LW_FILTERS)
        fileset_index = _build_fileset_index(filesets)

        unresolved = 0
        for f in uncal_files:
            # NIRCam uncal filenames look like '{fileSetName}_{detector}_uncal.fits'
            # where fileSetName has no detector token. Walk back tokens until we
            # match an entry in the fileset index.
            stem = f["filename"].rsplit("_uncal.fits", 1)[0]
            fs = {}
            parts = stem.split("_")
            while parts:
                candidate = "_".join(parts)
                if candidate in fileset_index:
                    fs = fileset_index[candidate]
                    break
                parts.pop()

            # Resolve the actual filter for THIS detector. The fileset's
            # top-level `filter` is whichever of SW/LW matched our search and
            # would tag every detector identically — wrong for the other
            # half of the focal plane.
            sw_filt, lw_filt = _parse_optical_elements(
                fs.get("opticalElements"), sw_set, lw_set,
            )
            is_lw = _is_lw_detector(_detector_token_from_filename(f["filename"]))
            effective = lw_filt if is_lw else sw_filt
            if not effective:
                # Fall back to fileset's filter and warn — manifest will
                # reflect what MAST gave us, but it's likely wrong for the
                # mismatched module.
                effective = fs.get("filter") or ""
                unresolved += 1

            f["filter"] = effective or None
            f["_fileset"] = fs

        if unresolved:
            print(f"  Warning: {unresolved} uncal file(s) had no resolvable "
                  f"filter from opticalElements; using fileset.filter as fallback")
    elif instrument == "MIRI":
        # One detector per exposure: the fileset's own filter is the file's.
        fileset_index = _build_fileset_index(filesets)
        for f in uncal_files:
            stem = f["filename"].rsplit("_uncal.fits", 1)[0]
            fs = fileset_index.get(stem.rsplit("_", 1)[0], {})
            f["filter"] = fs.get("filter") or None
            f["_fileset"] = fs

    return uncal_files, aux_files


def _keep_requested_filters(uncal_files, filters):
    """Lowercase each imaging uncal's filter and drop those not in ``filters``."""
    requested = {x.lower() for x in filters} if filters else None
    kept = []
    for f in uncal_files:
        f["filter"] = f["filter"].lower() if f.get("filter") else None
        if requested is not None and (f["filter"] or "") not in requested:
            continue
        kept.append(f)
    dropped = len(uncal_files) - len(kept)
    if dropped:
        print(f"  Dropped {dropped} uncal file(s) whose detector's actual "
              f"filter wasn't in --filters")
    return kept


def download_jwst_data(program_id, instrument="NIRSPEC", exp_type=None,
                       download_dir="data", dry_run=False, obs_ids=None,
                       filters=None, targets=None, radius=None,
                       radius_units=None, token=None, workers=4,
                       backend="tap", msa_only=False, keep=None):
    """Download JWST level 1b data for a program.

    Layout:
      NIRSpec → ``{download_dir}/nirspec/{PID}/{filename}``
      NIRCam  → ``{download_dir}/nircam/{PID}/{filter}/{filename}`` plus a
                ``manifest.ecsv`` per PID directory.
      MIRI    → ``{download_dir}/miri/{PID}/{filter}/{filename}``, likewise.

    Auxiliary metadata files (e.g. NIRSpec MSA metafiles) are downloaded
    first, so reduction can begin while the larger uncal files are still
    being fetched.

    Parameters
    ----------
    program_id : int
        JWST program ID.
    instrument : str
        Instrument name ('NIRSPEC', 'NIRCAM' or 'MIRI').
    exp_type : str or iterable of str, optional
        Exposure type(s) (e.g. 'NRS_MSASPEC', 'NRC_IMAGE'). Default
        ``DEFAULT_EXP_TYPES[instrument]``: NIRSpec MSA and fixed slit, NIRCam
        imaging.
    download_dir : str
        Base download directory (the ``raw/`` root).
    dry_run : bool
        If True, list files without downloading.
    obs_ids : iterable of int, optional
        Restrict to these observation numbers.
    filters : iterable of str, optional
        Restrict to these filters (NIRCam and MIRI).
    targets : iterable of str, optional
        Restrict to filesets within a cone of one or more sky positions —
        each entry is either a resolvable object name or a ``"RA Dec"``
        string in decimal degrees. Cone searches always use the Search API.
    radius : float, optional
        Cone-search radius. Server default is 3, max is 30 arcminutes.
    radius_units : str, optional
        ``"arcminutes"`` (default) or ``"arcseconds"``.
    token : str or None
        MAST API token for accessing proprietary data.
    workers : int
        Number of parallel download streams (default 4).
    backend : {'tap', 'search'}
        How files are found: ``'tap'`` (default) queries MAST's CAOM catalog
        in one ADQL request; ``'search'`` uses the JWST Search API's
        /search + /list_products, which can take very long under load.
    msa_only : bool
        If True, download only the auxiliary MSA metadata files, leaving
        the uncal files on MAST (NIRSpec only).
    keep : callable, optional
        ``keep(file)`` says whether an uncal file found is wanted (a field's
        `files` and `skip`: ``imaging/download.py``).
    """
    if backend not in BACKENDS:
        raise ValueError(f"backend must be one of {BACKENDS}, got {backend!r}")
    exp_type = normalize_exp_types(exp_type, instrument)
    if token:
        print("Using MAST API token for authentication.")
    if backend == "tap" and targets:
        print("Cone search (--target) is only supported by the Search API; "
              "using --backend search.")
        backend = "search"

    if backend == "tap":
        uncal_files, aux_files = search_products_tap(
            program_id, instrument, exp_type, obs_ids=obs_ids,
        )
    else:
        selected = _select_via_search(
            program_id, instrument, exp_type, obs_ids, filters,
            targets, radius, radius_units, token, workers,
        )
        if selected is None:
            return
        uncal_files, aux_files = selected

    if msa_only:
        # Keep the MSA metafiles, leave the ramps on MAST: the search still
        # finds both (one query either way); only the download list changes.
        if uncal_files:
            print(f"--msa-only: skipping {len(uncal_files)} uncal file(s)")
        uncal_files = []

    pid_str = str(int(program_id))
    for f in uncal_files + aux_files:
        f["program_id"] = pid_str
    if instrument in IMAGING_INSTRUMENTS:
        uncal_files = _keep_requested_filters(uncal_files, filters)
    if keep is not None:
        n_found = len(uncal_files)
        uncal_files = [f for f in uncal_files if keep(f)]
        if len(uncal_files) < n_found:
            print(f"  {n_found - len(uncal_files)} uncal file(s) are not "
                  f"selected by the field")

    # Aux first so reduction can start while uncal files stream in.
    all_files = aux_files + uncal_files
    total_size = sum(f["size"] for f in all_files)

    print()
    aux_label = f" and {len(aux_files)} unique MSA files" if aux_files else ""
    print(f"Selected {len(uncal_files)} uncal files{aux_label} ({format_size(total_size)} total)")

    if not all_files:
        print("No matching files found. Exiting.")
        return

    # Annotate every file with its target path, then split into existing-vs-new.
    download_root = Path(download_dir)
    for f in all_files:
        f["_path"] = _output_path_for(f, download_root, instrument)
    aux_to_dl, aux_skip = _split_existing(aux_files)
    uncal_to_dl, uncal_skip = _split_existing(uncal_files)
    to_skip = aux_skip + uncal_skip
    to_download = aux_to_dl + uncal_to_dl

    if to_skip:
        skip_size = sum(f["size"] for f in to_skip)
        print(f"  {len(to_skip)} files already exist ({format_size(skip_size)}), will be skipped")

    if dry_run:
        print()
        if to_download:
            dl_size = sum(f["size"] for f in to_download)
            print(f"Files to download ({len(to_download)}, {format_size(dl_size)}):")
            for f in to_download:
                rel = f["_path"].relative_to(download_root)
                print(f"  {str(rel):70s}  {format_size(f['size']):>10s}")
        else:
            print("Nothing to download — all files already exist.")
        if to_skip:
            print(f"\nAlready downloaded ({len(to_skip)}):")
            for f in to_skip:
                rel = f["_path"].relative_to(download_root)
                print(f"  {str(rel):70s}  {format_size(f['size']):>10s}  (exists)")
        if instrument in IMAGING_INSTRUMENTS:
            print(f"\nManifest would be written/updated at: "
                  f"{download_root / instrument.lower() / pid_str / 'manifest.ecsv'}")
        return

    if not to_download:
        print("\nNothing to download — all files already exist.")
        # Even with nothing new, refresh manifest from current selection so
        # filter/s_region info backfills for previously-downloaded files.
        if instrument in IMAGING_INSTRUMENTS:
            _write_manifest(
                instrument, download_root, pid_str,
                [_manifest_row(f) for f in uncal_files if f["_path"].exists()],
            )
        return

    dl_size = sum(f["size"] for f in to_download)
    print()
    print(f"Downloading {len(to_download)} files ({format_size(dl_size)}) "
          f"with {workers} parallel stream{'s' if workers != 1 else ''}")

    errors = 0

    # Step 4a: Aux/MSA metafiles first so reduction can start early
    if aux_to_dl:
        print(f"\nFetching {len(aux_to_dl)} metafile(s) first...")
        errors += download_files(
            aux_to_dl, token=token, workers=workers, desc="metafiles",
        )

    # Step 4b: Uncal data files
    if uncal_to_dl:
        print(f"\nFetching {len(uncal_to_dl)} uncal file(s)...")
        errors += download_files(
            uncal_to_dl, token=token, workers=workers, desc="uncal    ",
        )

    print()
    downloaded = len(to_download) - errors
    print(f"Complete: {downloaded} downloaded, {len(to_skip)} skipped, {errors} errors")

    # Belt-and-suspenders: read EXP_TYPE from each uncal's FITS header and
    # delete any whose value isn't one of the requested exp types. MAST's per-product
    # exp_type is the primary gate (in filter_products); this catches the
    # case where it came back empty or where a stale local file from a
    # previous --exp-type=NRC_WFSS run is now masquerading in the imaging
    # tree. The header is the source of truth.
    purged = _purge_mismatched_uncals(uncal_files, exp_type)
    if purged:
        uncal_files = [f for f in uncal_files if f["_path"].exists()]

    if instrument in IMAGING_INSTRUMENTS:
        # Manifest covers everything we know about (downloaded + previously present)
        _write_manifest(
            instrument, download_root, pid_str,
            [_manifest_row(f) for f in uncal_files if f["_path"].exists()],
        )


def _purge_mismatched_uncals(uncal_files, requested_exp_type):
    """Delete uncals on disk whose ``EXP_TYPE`` header doesn't match.

    Walks every uncal that we expect to be on disk after this download
    (newly fetched + previously present), reads ``EXP_TYPE`` from the
    primary header, and unlinks any mismatches. Returns the number removed.
    """
    if not requested_exp_type:
        return 0
    from astropy.io import fits
    requested = normalize_exp_types(requested_exp_type)
    removed = 0
    for f in uncal_files:
        path = f["_path"]
        if not path.exists():
            continue
        try:
            header_exp_type = fits.getval(str(path), 'EXP_TYPE', ext=0)
        except (OSError, KeyError):
            continue
        if (header_exp_type or "").upper() not in requested:
            try:
                path.unlink()
            except OSError:
                continue
            removed += 1
    if removed:
        print(f"  Removed {removed} uncal(s) whose EXP_TYPE header "
              f"wasn't {'/'.join(requested)}")
    return removed


def _manifest_row(f):
    """Build a manifest row dict from an imaging uncal file_info."""
    from datetime import datetime, timezone
    fs = f.get("_fileset") or {}
    return {
        "filename":       f["filename"],
        "fileSetName":    fs.get("fileSetName", ""),
        "filter":         (f.get("filter") or "").lower(),
        "exp_type":       (f.get("exp_type") or "").upper(),
        "observtn":       str(fs.get("observtn", "")),
        "exposure":       str(fs.get("exposure", "")),
        "targ_ra":        float(fs["targ_ra"]) if fs.get("targ_ra") is not None else float("nan"),
        "targ_dec":       float(fs["targ_dec"]) if fs.get("targ_dec") is not None else float("nan"),
        "s_region":       fs.get("s_region", "") or "",
        "date_obs":       fs.get("date_obs", "") or "",
        "duration":       float(fs["duration"]) if fs.get("duration") is not None else float("nan"),
        "size_bytes":     int(f["size"]),
        "downloaded_at":  datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def download_nirspec_uncal(program_id, download_dir="data", exp_type=None,
                           dry_run=False, workers=4):
    """Backwards-compatible wrapper for download_jwst_data()."""
    download_jwst_data(
        program_id=program_id,
        instrument="NIRSPEC",
        exp_type=exp_type,
        download_dir=download_dir,
        dry_run=dry_run,
        workers=workers,
    )


def main():
    parser = argparse.ArgumentParser(
        description="Download JWST NIRSpec raw (uncal + MSA) data from MAST",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python query.py --program 6585
  python query.py --program 6585 --dry-run
  python query.py --program 2561 --download-dir /data/jwst
  python query.py --program 1210 --exp-type NRS_FIXEDSLIT
        """,
    )

    parser.add_argument("--program", type=int, required=True, help="JWST program ID")
    parser.add_argument("--download-dir", default="data", help="Base directory for downloads (default: data)")
    parser.add_argument("--dry-run", action="store_true", help="List files without downloading")
    parser.add_argument("--exp-type", action="append", default=None,
                        help="NIRSpec exposure type; repeat for several "
                             "(default: NRS_MSASPEC and NRS_FIXEDSLIT)")
    parser.add_argument("-p", "--processes", type=int, default=4, help="Parallel download streams (default: 4)")

    args = parser.parse_args()

    try:
        download_jwst_data(
            program_id=args.program,
            instrument="NIRSPEC",
            exp_type=args.exp_type,
            download_dir=args.download_dir,
            dry_run=args.dry_run,
            workers=args.processes,
        )
    except requests.HTTPError as e:
        print(f"\nAPI error: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n\nInterrupted. Re-run to resume (existing files will be skipped).")
        sys.exit(130)


if __name__ == "__main__":
    main()
