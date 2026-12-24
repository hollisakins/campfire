"""
ECSV summary reader — the primary metadata source for deployment.

Replaces all direct FITS metadata scanning. The pipeline writes a summary
ECSV per observation; this module reads it and builds the records needed
for Supabase upserts and upload planning.
"""

import json
import math
import re
import sys
from pathlib import Path

from astropy.table import Table

from campfire_layout import Scope, storage_key

from campfire.deploy.config import observation_sources


def _finite_or_none(value) -> float | None:
    """Coerce a scalar to a JSON-safe float, mapping non-finite to None.

    PostgREST/httpx serialize request bodies with ``allow_nan=False``, so any
    ``inf``, ``-inf``, or ``nan`` float raises
    ``ValueError: Out of range float values are not JSON compliant`` and aborts
    the whole upsert. Non-finite science values (e.g. signal_to_noise = inf
    from a zero-noise division, or NaN from a failed fit) carry no meaningful
    measurement, so they map to SQL NULL.

    Returns None for None input or any non-finite float; otherwise the value
    as a float.
    """
    if value is None:
        return None
    val = float(value)
    return val if math.isfinite(val) else None


def _clean_str(value) -> str | None:
    """Coerce a table cell to a clean string, mapping empty/sentinel to None.

    ECSV string columns surface absent cells as ``''`` or a masked value, and a
    Python ``None`` round-trips as the literal ``'None'``. None of those are
    real provenance, so they map to None (which deploy then omits from the
    upsert body, leaving the column NULL).
    """
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.lower() in ('none', 'nan', '--'):
        return None
    return s


# {obs}_{grating}_{filter}_{source}_spec.fits: a grating token followed by a
# filter token, so an observation name holding "prism" (followed by anything
# else) is skipped.
# Mirrors public.spectrum_filter_from_path (supabase/schemas/functions.sql).
_SPEC_FILTER_RE = re.compile(
    r'(?:^|_)(?:prism|g[0-9]{3}[mh])_(clear|f[0-9]{3}[a-z]+)_[^/]+_spec\.fits$',
    re.IGNORECASE,
)


# The one filter a grating can take; G140M/H pair with F070LP or F100LP and
# are absent. Mirrors the fallback in set_spectrum_filter.
_ONLY_FILTER = {
    'PRISM': 'CLEAR',
    'G235M': 'F170LP', 'G235H': 'F170LP',
    'G395M': 'F290LP', 'G395H': 'F290LP',
}


def spectrum_filter_from_path(path) -> str | None:
    """The NIRSpec filter named by a spectrum's file name or key (upper case), or None."""
    if not path:
        return None
    m = _SPEC_FILTER_RE.search(str(path).rsplit('/', 1)[-1])
    return m.group(1).upper() if m else None


def summary_row_filter(summary: Table, row) -> str | None:
    """A summary row's NIRSpec filter (upper case): the ``filter`` column, else
    the file name, else the grating's only filter; None for a G140M/H row that
    names none. The one rule every deploy path reads a row's filter by."""
    filt = (_clean_str(row['filter']) if 'filter' in summary.colnames else None)
    if not filt:
        name = row['fits_filename'] if 'fits_filename' in summary.colnames else row['spec_file']
        filt = spectrum_filter_from_path(name) or _ONLY_FILTER.get(str(row['grating']).upper())
    return filt.upper() if filt else None


SpectrumKey = tuple[str, str, str | None]


def spectrum_key(rec: dict) -> SpectrumKey:
    """A spectrum's identity, ``(target_name, grating, filter)`` (#683).

    The catalog's unique key: G140M/F070LP and G140M/F100LP of one target are
    two spectra. ``filter`` comes from the record, else from its ``fits_path``,
    else the grating's only filter (what set_spectrum_filter would write);
    None only for a G140M/H record that names none.
    """
    grating = str(rec['grating'])  # verbatim: the database key is case-sensitive
    filt = (rec.get('filter') or spectrum_filter_from_path(rec.get('fits_path'))
            or _ONLY_FILTER.get(grating.upper()))
    return (str(rec['target_name']), grating, filt.upper() if filt else None)


def summary_from_pipeline(summary: Table) -> Table:
    """The pipeline's summary table in the catalog's names, in place.

    The pipeline (``campfire_pipeline.metadata.summary``) calls the target's
    name ``object_id``; the catalog calls it ``target_name``. This is the one
    place the deploy maps it: every reader below sees ``target_name``.
    """
    if 'object_id' in summary.colnames and 'target_name' not in summary.colnames:
        summary.rename_column('object_id', 'target_name')
    return summary


def load_summary(obs_dir: Path, obs_name: str, required: bool = True) -> Table | None:
    """
    Load the observation summary ECSV (the stage3 finals manifest), its
    columns in the catalog's names (:func:`summary_from_pipeline`).

    When ``required`` (default), a missing file is a hard error. When
    ``required=False`` (epic #210, B5), a missing summary returns None instead —
    the caller then treats the deploy as intermediates-only (no stage3 finals yet),
    which is automatically a draft.

    Rows of sources that observations.toml excludes are dropped: the summary may
    have been written before it did.
    """
    ecsv_path = obs_dir / f"{obs_name}_summary.ecsv"
    if not ecsv_path.exists():
        if not required:
            return None
        print(f"Error: Summary file not found: {ecsv_path}")
        print(f"Run `cfpipe nirspec summary --obs {obs_name}` first.")
        sys.exit(1)

    summary = summary_from_pipeline(Table.read(ecsv_path, format='ascii.ecsv'))
    sources = observation_sources(obs_name)
    if sources and len(summary):
        keep = [int(s) in sources for s in summary['source_id']]
        if not all(keep):
            print(f"Leaving out {len(keep) - sum(keep)} spectra in {ecsv_path.name} of sources "
                  f"that observations.toml excludes")
            summary = summary[keep]
    return summary


def stale_summary_rows(summary: Table, obs_dir: Path) -> list[dict]:
    """The summary rows whose ``file_hash`` is not the sha256 of the FITS they
    name (issue #665).

    The catalog row's ``file_hash`` / ``science_hash`` come from the summary
    ECSV, written when ``cfpipe nirspec summary`` ran; the registry's come from
    the bytes ``campfire push`` reads. A final reprocessed in place after the
    summary was generated puts the two in disagreement, which only the freeze
    used to notice (the rehearsal of 2026-10-28). Each entry: ``spec_file``,
    ``summary_hash``, ``file_hash`` (None when the FITS is missing) and
    ``mtime`` (ISO, None when missing). Hashes compare without the
    ``sha256:`` prefix.
    """
    import hashlib
    from datetime import datetime, timezone

    def _bare(h) -> str:
        h = '' if h is None else str(h)
        return h.split(':', 1)[1] if h.startswith('sha256:') else h

    stale: list[dict] = []
    for row in summary:
        name = row['spec_file'] if 'spec_file' in summary.colnames else row['fits_filename']
        if not name:
            continue
        expected = _bare(row['file_hash'])
        path = obs_dir / name
        if not path.exists():
            stale.append({'spec_file': name, 'summary_hash': expected, 'file_hash': None, 'mtime': None})
            continue
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(8 << 20), b''):
                h.update(chunk)
        got = h.hexdigest()
        if got != expected:
            mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(timespec='seconds')
            stale.append({'spec_file': name, 'summary_hash': expected, 'file_hash': got, 'mtime': mtime})
    return stale


def format_stale_summary(obs_name: str, stale: list[dict]) -> str:
    """The refusal message for :func:`stale_summary_rows`."""
    lines = [f"✗ {obs_name}_summary.ecsv is stale: {len(stale)} final(s) on disk do not match the hash the "
             f"summary records, so the catalog rows would describe bytes that are not the file's."]
    for r in stale[:20]:
        if r['file_hash'] is None:
            lines.append(f"    {r['spec_file']}: missing on disk (summary {r['summary_hash'][:12]}…)")
        else:
            lines.append(f"    {r['spec_file']}: file {r['file_hash'][:12]}… (modified {r['mtime']}), "
                         f"summary {r['summary_hash'][:12]}…")
    if len(stale) > 20:
        lines.append(f"    … and {len(stale) - 20} more")
    lines.append(f"  Regenerate it first: cfpipe nirspec summary --obs {obs_name}")
    return '\n'.join(lines)


def filter_by_source_ids(summary: Table, source_ids: list[int]) -> Table:
    """Filter summary table to only rows matching the given source IDs."""
    if not source_ids:
        return summary

    str_ids = {str(sid) for sid in source_ids}
    mask = [str(row['source_id']) in str_ids for row in summary]
    return summary[mask]


def get_field(summary: Table) -> str:
    """Extract the field name from table metadata."""
    return summary.meta.get('field', '')


def get_obs_name(summary: Table) -> str:
    """Extract the observation name from table metadata."""
    return summary.meta.get('obs_name', '')


def get_unique_objects(summary: Table) -> list[dict]:
    """
    Deduplicate by target name and return one record per unique target.

    Returns list of dicts with keys:
        target_name, source_id, program_slug, observation, ra, dec
    """
    program_slug = summary.meta.get('program_slug', '')
    observation = summary.meta.get('obs_name', '')

    seen = set()
    objects = []

    for row in summary:
        target_name = row['target_name']
        if target_name in seen:
            continue
        seen.add(target_name)
        objects.append({
            'target_name': target_name,
            'source_id': str(row['source_id']),
            'program_slug': program_slug,
            'observation': observation,
            'ra': float(row['ra']),
            'dec': float(row['dec']),
        })

    return objects


def meta_cal_version_of(summary: Table):
    """The summary's observation-level calibration software version."""
    # Summaries written before the rename carry it as 'jwst_version'.
    return summary.meta.get('cal_version', summary.meta.get('jwst_version'))


def get_spectra_records(summary: Table, obs_name: str) -> list[dict]:
    """
    Build per-spectrum records for Supabase spectra upserts.

    Returns list of dicts with keys:
        target_name, grating, fits_path (storage key), observation, program_slug,
        signal_to_noise, exposure_time, file_hash, file_size,
        science_hash (when the summary carries the column; P0b),
        cfpipe_version, crds_context, cal_version, date_obs, reduced_at,
        redshift_auto (per-grating zfit; Phase B),
        mode (msa, fixed_slit, ifu; when the summary carries the column),
        wave_min, wave_max, gap_min, gap_max, extraction, exposures (when the
        summary carries them)

    All provenance fields are carried verbatim from the FITS primary header
    (via the summary ECSV) — never recomputed — so a flux value traces back to
    the exact pipeline version, CRDS context, and reduction time.

    `observation` / `program_slug` are the row-local RLS scope columns
    (perf T2-A, #504). The database owns them: the sync_spectra_target_scope
    trigger re-copies both from the parent targets row on every insert/upsert,
    so what is sent here is belt and braces (and must agree with the targets
    upsert built from the same summary, which it does by construction).
    `program_slug` is omitted for old ECSVs whose metadata lacks it.

    `do_not_use` is intentionally absent: inspectors set it, and an existing
    row keeps theirs (PostgREST upsert only updates columns present in the
    request body). A changed `science_hash` is what puts a marked spectrum's
    object up for review.
    """
    meta_program_slug = _clean_str(summary.meta.get('program_slug'))
    # cfpipe_version is the single pipeline-version string. Prefer the per-row
    # value (read verbatim from each product's CMPFRVER header); fall back to the observation-
    # level meta for old ECSVs that only carried it there.
    meta_cfpipe_version = _clean_str(summary.meta.get('cfpipe_version'))

    # Check which per-row provenance columns exist (backward compat with old ECSVs)
    has_cfpipe_version = 'cfpipe_version' in summary.colnames
    # Pre-collapse ECSVs carried the per-row pipeline version as 'reduction_version'.
    has_reduction_version = 'reduction_version' in summary.colnames
    # Summaries written before the rename carry the column and meta key as 'jwst_version'.
    cal_version_col = next((c for c in ('cal_version', 'jwst_version') if c in summary.colnames), None)
    has_crds_context = 'crds_context' in summary.colnames
    has_date_obs = 'date_obs' in summary.colnames
    has_reduced_at = 'reduced_at' in summary.colnames
    # Phase B: per-grating redshift_auto from zfit. Older ECSVs may not have it.
    has_redshift_auto = 'redshift_auto' in summary.colnames
    # Perf T2-D2 (#508): the zfit scalars the object page shows, persisted on
    # the row so RedshiftFitSummary fetches no zfit sidecar for them.
    has_chi2_min = 'chi2_min' in summary.colnames
    has_confidence = 'redshift_confidence' in summary.colnames
    # P0b: the science-content hash (campfire_pipeline.metadata.science_hash),
    # the identity that survives a CMPFRTIM rerun and the DR stamp. Summaries
    # written before P0b have no column; those deploys leave the row's value
    # alone (the backfill fills it).
    has_science_hash = 'science_hash' in summary.colnames
    # How the spectrum was taken (msa, fixed_slit, ifu). Summaries written
    # before the column leave the row's value alone (msa on a new row).
    has_mode = 'mode' in summary.colnames
    # Wavelength range, detector gap, extraction and the exposure list
    # (campfire_pipeline.metadata.coverage). An older summary has none of them
    # and leaves the row's values alone.
    has_coverage = 'wave_min' in summary.colnames
    # #683: the NIRSpec filter (G140M takes F070LP or F100LP) is part of the
    # spectrum's unique key, so every record carries one (summary_row_filter).

    # Fallback to metadata for old ECSVs that lack per-row columns
    meta_cal_version = _clean_str(meta_cal_version_of(summary))
    meta_crds_context = _clean_str(summary.meta.get('crds_context'))
    meta_reduced_at = _clean_str(summary.meta.get('reduced_at'))

    records = []
    for row in summary:
        r2_key = storage_key('nirspec_spec', Scope(obs=obs_name), row['fits_filename'])
        rec = {
            'target_name': row['target_name'],
            'grating': row['grating'],
            'fits_path': r2_key,
            'observation': obs_name,
            'signal_to_noise': _finite_or_none(row['signal_to_noise']),
            'exposure_time': _finite_or_none(row['exposure_time']),
            'file_hash': row['file_hash'],
            'file_size': int(row['file_size']) if row['file_size'] is not None else None,
        }
        # Per-row provenance from FITS headers (preferred), falling back to metadata
        cfpipe_version = (
            (_clean_str(row['cfpipe_version']) if has_cfpipe_version else None)
            or (_clean_str(row['reduction_version']) if has_reduction_version else None)
            or meta_cfpipe_version
        )
        cal_version = (_clean_str(row[cal_version_col]) if cal_version_col else None) or meta_cal_version
        crds_context = (_clean_str(row['crds_context']) if has_crds_context else None) or meta_crds_context
        date_obs = _clean_str(row['date_obs']) if has_date_obs else None
        reduced_at = (_clean_str(row['reduced_at']) if has_reduced_at else None) or meta_reduced_at

        if meta_program_slug:
            rec['program_slug'] = meta_program_slug
        if cfpipe_version:
            rec['cfpipe_version'] = cfpipe_version
        if cal_version:
            rec['cal_version'] = cal_version
        if crds_context:
            rec['crds_context'] = crds_context
        if date_obs:
            rec['date_obs'] = date_obs
        if reduced_at:
            rec['reduced_at'] = reduced_at

        # Phase B: per-grating redshift_auto. Always include (even when null) so
        # the pipeline value is authoritative — a re-fit producing NULL clears
        # the previous value rather than silently keeping it.
        if has_redshift_auto:
            raw = row['redshift_auto']
            # zfit may emit NaN for failed fits (or inf); store either as NULL.
            rec['redshift_auto'] = _finite_or_none(raw)
        # Same authority rule for the zfit scalars: present => always sent.
        if has_chi2_min:
            rec['chi2_min'] = _finite_or_none(row['chi2_min'])
        if has_confidence:
            rec['confidence'] = _finite_or_none(row['redshift_confidence'])
        # Same rule for the science hash: present => always sent, '' => NULL
        # (a product the hasher could not read must not keep a stale hash).
        if has_science_hash:
            rec['science_hash'] = _clean_str(row['science_hash'])
        filt = summary_row_filter(summary, row)
        if not filt:
            raise ValueError(
                f"{row['fits_filename']}: no NIRSpec filter in the summary or the file "
                f"name; the spectra key is (target_name, grating, filter)"
            )
        rec['filter'] = filt
        if has_mode:
            rec['mode'] = _clean_str(row['mode']) or 'msa'
        if has_coverage:
            for col in ('wave_min', 'wave_max', 'gap_min', 'gap_max'):
                rec[col] = _finite_or_none(row[col])
            rec['extraction'] = _clean_str(row['extraction'])
            exposures = _clean_str(row['exposures'])
            rec['exposures'] = json.loads(exposures) if exposures else None

        records.append(rec)
    return records


def get_spec_paths(summary: Table, obs_dir: Path) -> list[Path]:
    """Resolve spec_file basenames to absolute paths."""
    paths = []
    for row in summary:
        spec_file = row['spec_file']
        if spec_file:
            paths.append(obs_dir / spec_file)
    return paths


def get_zfit_paths(summary: Table, obs_dir: Path) -> list[Path]:
    """Resolve zfit_file basenames to absolute paths (skip empty entries)."""
    paths = []
    seen = set()
    for row in summary:
        zfit_file = row['zfit_file']
        if zfit_file and zfit_file not in seen:
            seen.add(zfit_file)
            zfit_path = obs_dir / zfit_file
            if zfit_path.exists():
                paths.append(zfit_path)
    return paths


def get_program_slug(summary: Table) -> str:
    """Return the CAMPFIRE program slug from table metadata.

    Raises SystemExit if missing — all ECSVs must be regenerated
    with the updated pipeline before deploying.
    """
    slug = summary.meta.get('program_slug', '')
    if not slug:
        print("Error: ECSV missing 'program_slug' metadata.")
        print("Re-run: cfpipe nirspec summary --obs <name>")
        sys.exit(1)
    return slug
