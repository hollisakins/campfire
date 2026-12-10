"""Silence the warnings NaN-aware reductions raise on all-NaN slices."""

import contextlib
import warnings

import numpy as np


@contextlib.contextmanager
def quiet():
    with np.errstate(all='ignore'), warnings.catch_warnings():
        warnings.simplefilter('ignore', category=RuntimeWarning)
        yield
