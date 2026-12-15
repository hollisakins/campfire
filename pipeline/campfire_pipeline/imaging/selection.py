"""What a run's selection resolved to.

A field's membership is written as globs (``files``, ``skip``), and a glob
can match files that arrive later. So a combine records the exposures its
selection resolved to when it ran: the field's processed exposures of the
filter, less ``skip`` and the reviewer's exclusions, narrowed by ``--epoch``
when one is given. That is every exposure the run could compare and stack,
whichever tiles it built.

The list can be long (tens of thousands of names for a survey field) and is
the same for every tile of the filter, so a mosaic manifest carries its
count and hash (``selection``) and the names are written once, to
``selection_<name>_<hash>.json`` in the filter's work directory. The file is
named by its content: two runs that resolved the same exposures share it,
and two manifests with different hashes point at two files to compare.
The work tree is local and disposable, and is not deployed: when the file
is gone the manifest still says how many exposures there were and their
hash, which a later run's selection can be held against.

The selection is not part of a mosaic's identity (``manifest_identity``),
which is the exposures in the tile: an exposure added elsewhere in the field
does not make the tile a different mosaic.
"""

import hashlib
import json
import os
from datetime import datetime, timezone

FULL = 'full'


def resolve(field, filtname, epoch=None):
    """The names of the exposures *field* selects in *filtname* (for
    *epoch*, when given), sorted."""
    return sorted(os.path.basename(p).removesuffix('.fits')
                  for p in field.get_exposure_files(filtname, epoch=epoch))


def digest(names):
    return 'sha256:' + hashlib.sha256('\n'.join(names).encode()).hexdigest()


def record(field, filtname, epoch=None):
    """Write the selection of *filtname* (module docstring) and return its
    entry for a mosaic manifest: ``name`` (``'full'`` or the epoch),
    ``files`` and ``skip`` (the globs), ``n``, ``hash`` and ``record`` (the
    file holding the names)."""
    names = resolve(field, filtname, epoch)
    name = epoch or FULL
    entry = {
        'name': name,
        'files': [str(g) for g in field.files],
        'skip': sorted(str(g) for g in field.skip),
        'n': len(names),
        'hash': digest(names),
    }
    entry['record'] = f"selection_{name}_{entry['hash'][7:19]}.json"
    work_dir = field.filter_dir(filtname, work=True)
    path = os.path.join(work_dir, entry['record'])
    if not os.path.exists(path):
        os.makedirs(work_dir, exist_ok=True)
        tmp = f'{path}.{os.getpid()}.tmp'
        with open(tmp, 'w') as f:
            json.dump({
                **entry,
                'field': field.name,
                'instrument': getattr(field, 'instrument', None),
                'filter': filtname,
                'excluded': sorted(
                    field.excluded_exposures.get(filtname, [])),
                'created_at': datetime.now(timezone.utc).isoformat(),
                'exposures': names,
            }, f, indent=1)
        os.replace(tmp, path)
    return entry


def load(field, filtname, entry):
    """The names a manifest's ``selection`` *entry* stands for, or ``None``
    when its file is gone."""
    path = os.path.join(field.filter_dir(filtname, work=True),
                        entry['record'])
    try:
        with open(path) as f:
            return json.load(f)['exposures']
    except (FileNotFoundError, ValueError, KeyError):
        return None
