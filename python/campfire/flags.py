"""
The codes of the CAMPFIRE catalog: redshift quality, and the flags of a line fit.
"""

from enum import IntEnum, IntFlag


class RedshiftQuality(IntEnum):
    """
    Redshift quality codes assigned during visual inspection.

    Accepts integers or case-insensitive strings::

        RedshiftQuality.SECURE          # 4
        RedshiftQuality("secure")       # 4
        RedshiftQuality(4)              # 4
    """

    NOT_INSPECTED = 0
    """Not yet visually inspected."""

    IMPOSSIBLE = 1
    """Impossible to determine redshift from available data."""

    TENTATIVE = 2
    """Redshift uncertain but plausible (~50% confidence)."""

    PROBABLE = 3
    """Redshift likely correct (~80% confidence)."""

    SECURE = 4
    """Redshift definitely correct (>95% confidence)."""

    @classmethod
    def _missing_(cls, value):
        """Allow lookup by string name, e.g. RedshiftQuality('secure')."""
        if isinstance(value, str):
            key = value.upper().replace(" ", "_")
            for member in cls:
                if member.name == key:
                    return member
        return None


class LineFlags(IntFlag):
    """
    Per-line flags in the emission-line catalog (``lines.csv`` ``flag_<line>``
    columns / ``line_fits.lines[<line>].flags``).

    Set by ``cfpipe nirspec linefit``.
    """

    TIED = 1
    """Flux ratio-tied to its doublet primary ([OIII], [NII], [OI])."""

    BLENDED = 2
    """Unresolved at this resolution: folded into a blend primary, no flux of its own."""

    BLEND = 4
    """This line's flux includes blended companions (see ``blend_into`` on them)."""

    EDGE = 8
    """Fit window truncated by the valid wavelength range."""

    KIN_GLOBAL = 16
    """Velocity offset and width fixed to the spectrum's global (anchor) kinematics."""

    KIN_DEFAULT = 32
    """Velocity offset and width fixed to defaults (no line anchored the kinematics)."""

    BROAD = 64
    """A broad component was accepted on this line (``<line>_broad`` carries it)."""

    NO_CONTINUUM = 128
    """Continuum undetected at the line: no equivalent width."""

    FIT_FAILED = 256
    """Nonlinear refinement failed; the grid / linear solution was kept."""

    MASKED = 512
    """More than 30% of the window pixels were masked."""

    SIGMA_UNRESOLVED = 1024
    """Intrinsic width not constrained by the LSF."""

    RESOLVED = 2048
    """Doublet total (``component='doublet'``, e.g. ``CIII1908``) whose two members were
    fit as separate components, so each also carries its own flux; unset when the pair
    was unresolved and the total is the single blended measurement."""
