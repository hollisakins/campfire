"""Pipeline steps shared by every imaging instrument.

The combine steps (``apply_masks``, ``outlier``, ``resample``) and ``preview``.
A step an instrument alone runs lives in that instrument's ``steps`` package.
Nothing is imported here on purpose: a step module pulls in its own heavy
dependencies, and a caller should pay for only the one it runs.
"""
