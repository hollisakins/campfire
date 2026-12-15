"""
The stuck-closed shutter list's per-source entries: ``sid = [ordinals]  # hand|web|auto``
under a ``[<root>]`` table of ``reference/nirspec/<obs>/stuck_closed_shutters.toml``.

This is the form ``campfire config push / pull`` syncs with the cloud
(``campfire.deploy.nirspec_flags``), and this module is its reader and writer. The
pipeline itself reads the list through ``stuck_list``, which maps these entries to
physical shutters and also holds the entries keyed by physical shutter
(``[<root>.shutters]``) that master-background step 1 writes. A file with such entries
is refused here (``read_stuck_shutters``): the writer below rewrites the whole file and
would drop them.
"""

import os

import toml

from campfire_pipeline.common.io import log


def read_stuck_shutters(filepath):
    """The stuck-shutters TOML as ``{(root, source_id_str): ([shutters], tag)}``.

    The values are what ``toml.load`` reads (so this is exactly the list stage 2
    uses, whatever the layout of the file), and the tags come from
    ``load_stuck_shutters_tagged``'s line parser; an entry that parser cannot
    see (a multi-line list, say) is ``hand``. Returns ``{}`` for a missing file
    and raises ``toml.TomlDecodeError`` for one that does not parse. This is the
    one reader a rewrite of the file should start from: nothing ``toml.load``
    sees can go missing in it.
    """
    if not os.path.exists(filepath):
        return {}
    tags = load_stuck_shutters_tagged(filepath)
    result = {}
    for root, table in toml.load(filepath).items():
        if not isinstance(table, dict):
            continue
        if isinstance(table.get('shutters'), dict):
            raise ValueError(
                f"[{root}.shutters] holds entries keyed by physical shutter, which the "
                f"per-source list sync does not carry")
        for sid, shutters in table.items():
            key = (str(root), str(sid))
            _, tag = tags.get(key, (None, 'hand'))
            result[key] = ([int(x) for x in shutters], tag)
    return result


def load_stuck_shutters_tagged(filepath):
    """Parse the stuck-shutters TOML raw, recovering each entry's provenance tag.

    ``toml.load`` drops the trailing ``# hand`` / ``# web`` / ``# auto`` comments,
    but those tags are the provenance that ``campfire config push / pull`` carries
    to and from the cloud (``nirspec_source_review.stuck_source``) and that
    the list sync reads to tell a detected entry from a vetted one.
    This is a comment-preserving line parser (regex over ``[root]``
    headers and ``sid = [..]  # tag`` lines), classifying each entry by the first
    word of its comment: ``web`` -> ``'web'``; ``auto`` (covers the legacy
    ``# auto-detected``) -> ``'auto'``; anything else, or no comment -> ``'hand'``
    (the conservative default — a hand entry is never replaced by a detection).
    Prefer ``read_stuck_shutters``, which takes the values from ``toml.load``.

    Parameters
    ----------
    filepath : str
        Path to the stuck-shutters TOML (may not exist).

    Returns
    -------
    dict
        ``{(root, source_id_str): ([shutters], tag)}``. Empty if the file is
        absent or has no entries.
    """
    import os
    import re

    result = {}
    if not os.path.exists(filepath):
        return result

    header_re = re.compile(r'^\[\s*([^\]]+?)\s*\]$')
    entry_re = re.compile(r'^\s*(-?\d+)\s*=\s*\[([^\]]*)\]\s*(?:#\s*(.*))?$')
    # The tag is the FIRST word of the trailing comment (`# auto`, `# auto-detected`,
    # `# web`, `# hand`). A word further in is prose: `# hand: auto-detect missed 2`
    # is a hand entry, and must never read as a detection (which a refresh drops).
    tag_re = re.compile(r'^(hand|web|auto)\b', re.IGNORECASE)

    current_root = None
    with open(filepath) as f:
        for line in f:
            # A table header, with or without a trailing comment.
            hm = header_re.match(line.split('#', 1)[0].strip())
            if hm:
                current_root = hm.group(1).strip().strip('"\'')
                continue
            em = entry_re.match(line)
            if em and current_root is not None:
                sid_str = em.group(1)
                body = em.group(2).strip()
                shutters = [int(x) for x in body.split(',') if x.strip()]
                tm = tag_re.match((em.group(3) or '').strip())
                tag = tm.group(1).lower() if tm else 'hand'
                result[(current_root, sid_str)] = (shutters, tag)

    return result


def write_stuck_shutters_toml(data, filepath, obs_name, auto_detected=None,
                              provenance=None, quiet=False):
    """Write the stuck shutters TOML file.

    Parameters
    ----------
    data : dict
        Full TOML data: {root: {source_id_str: [shutters]}}.
    filepath : str
        Path to write.
    obs_name : str
        Observation name for the header comment.
    auto_detected : set, optional
        Set of (root, source_id) pairs that were auto-detected. Used only when
        ``provenance`` is not given, preserving the legacy ``# auto-detected``
        output.
    provenance : dict, optional
        ``{(root, source_id_str_or_int): tag}`` giving the ``# hand`` / ``# web``
        / ``# auto`` tag to emit per entry (the provenance the config plane syncs).
        When provided it supersedes ``auto_detected``; any entry missing from the
        map defaults to ``hand``.
    quiet : bool
        Skip the log line (``campfire config pull`` reports the write itself).
    """
    if auto_detected is None:
        auto_detected = set()

    lines = []
    lines.append(f'# vetted stuck closed shutter list for {obs_name}')
    lines.append('# format is a table for each "root" file name, which')
    lines.append('# consists of obs/visit/config, e.g. "jw06368001001_03101"')
    lines.append('# the list of stuck closed shutters for a source ID should')
    lines.append('# be given as a key-value pair in the table; for example:')
    lines.append('# [jw06368001001_03101]')
    lines.append('#     12345 = [1,2,3]')
    lines.append('')

    for root in sorted(data.keys()):
        lines.append(f'[{root}]')
        for sid_str in sorted(data[root].keys(), key=int):
            shutters = data[root][sid_str]
            shutter_list = '[' + ', '.join(str(s) for s in shutters) + ']'
            sid_int = int(sid_str)
            if provenance is not None:
                tag = (provenance.get((root, sid_str))
                       or provenance.get((root, sid_int))
                       or 'hand')
                lines.append(f'    {sid_str} = {shutter_list}  # {tag}')
            elif (root, sid_int) in auto_detected:
                lines.append(f'    {sid_str} = {shutter_list}  # auto-detected')
            else:
                lines.append(f'    {sid_str} = {shutter_list}')
        lines.append('')

    with open(filepath, 'w') as f:
        f.write('\n'.join(lines))

    if not quiet:
        log(f'Wrote stuck shutter TOML to {filepath}')
