"""Download the CRDS references a ``jwst`` pipeline will use, before workers start.

Workers that each find the same reference missing download it at once, to the
same path, and some of them fail. The list of what to download is not kept
here by hand: the reference types are the ones the pipeline class itself
prefetches plus its ``pars-*`` types, and CRDS is asked which file each input
selects (``crds.getrecommendations``: local rmaps, no download). Inputs that
select the same files are downloaded once.

``imaging/prefetch.py`` does this for uncals of an imaging field, by its step
status, with the same functions.
"""

import os

from campfire_pipeline.common.io import log


_REFTYPES_CACHE = {}


def _config_reftype(cls):
    """The ``pars-*`` reftype stpipe looks up for a step or pipeline class."""
    getter = getattr(cls, 'get_config_reftype', None)
    if getter is not None:
        try:
            return getter()
        except Exception:
            pass
    return f"pars-{cls.__name__.lower()}"


def pipeline_reftypes(pipeline_name):
    """Return the deduplicated reftypes a JWST pipeline run asks CRDS for.

    The calibration ``reference_file_types`` (an instance property aggregated
    from the substeps, with duplicates when steps share refs) followed by the
    ``pars-*`` parameter reftypes of the pipeline and of each of its steps.
    """
    if pipeline_name in _REFTYPES_CACHE:
        return _REFTYPES_CACHE[pipeline_name]
    from jwst import pipeline as jwst_pipeline
    cls = getattr(jwst_pipeline, pipeline_name)
    candidates = list(cls().reference_file_types)
    candidates.append(_config_reftype(cls))
    for step_cls in getattr(cls, 'step_defs', {}).values():
        candidates.append(_config_reftype(step_cls))
    out = list(dict.fromkeys(candidates))
    _REFTYPES_CACHE[pipeline_name] = out
    return out


def crds_params(path):
    """Build the canonical CRDS lookup parameters dict from an exposure.

    Goes through the JWST datamodel layer so the rmap match resolves to the
    same files ``Step.get_reference_file()`` will pick at run-time. Building
    the dict by hand from ``fits.getheader`` risks drift on derived/normalized
    keys (e.g. ``CHANNEL`` for NIRCam) and silently downloads the wrong
    references.
    """
    from stdatamodels.jwst import datamodels
    with datamodels.open(path) as model:
        return dict(model.get_crds_parameters())


def is_file(value):
    """True for a recommended reference file name (not ``N/A`` / not found)."""
    if not isinstance(value, str) or not value:
        return False
    upper = value.upper()
    return 'N/A' not in upper and 'NOT FOUND' not in upper


def recommend(params, reftypes):
    """``{reftype: file}`` CRDS recommends for ``params``; downloads nothing."""
    import crds
    return crds.getrecommendations(params, reftypes=reftypes,
                                   observatory='jwst')


def fetch(params, reftypes, key_label):
    """Run one ``crds.getreferences()`` under the CRDS cache lock; non-fatal.

    A failure is logged and swallowed: the warm-up is best-effort, and a
    worker that still misses a reference downloads it itself.
    """
    import crds
    from crds.core import crds_cache_locking
    try:
        with crds_cache_locking.get_cache_lock():
            refs = crds.getreferences(params, reftypes=reftypes,
                                      observatory='jwst')
        cached = [k for k, v in refs.items() if is_file(v)]
        log(f"  Cached {len(cached)}/{len(reftypes)} references: "
            f"{', '.join(sorted(cached))}")
    except Exception as e:
        log(f"  CRDS prefetch warning for {key_label}: {e}")


def prefetch_references(files, pipeline_name):
    """Download every reference *pipeline_name* will use on *files*."""
    reftypes = pipeline_reftypes(pipeline_name)
    groups = {}   # the files selected -> (params, reftypes to fetch, an input)
    for path in files:
        name = os.path.basename(path)
        try:
            params = crds_params(path)
        except Exception as e:
            log(f"  CRDS prefetch warning for {name}: {e}")
            continue
        try:
            selected = {k: v for k, v in recommend(params, reftypes).items() if is_file(v)}
        except Exception as e:
            log(f"  CRDS recommendation failed for {name} ({e}); "
                "fetching its references directly")
            groups[name] = (params, reftypes, name)
            continue
        if selected:
            groups.setdefault(frozenset(selected.items()), (params, sorted(selected), name))
    for i, (params, types, name) in enumerate(groups.values(), 1):
        log(f"Pre-fetching CRDS reference set {i}/{len(groups)} using {name}")
        fetch(params, types, name)
