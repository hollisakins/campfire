"""The outlier pass's median is ``np.nanmedian``'s, bit for bit."""
import warnings

import numpy as np
import pytest

from campfire_pipeline.imaging import outlier
from campfire_pipeline.imaging.outlier import _nanmedian


@pytest.mark.parametrize('members', [1, 2, 3, 8, 41])
def test_the_sorted_median_is_nanmedian_bit_for_bit(members):
    rng = np.random.default_rng(members)
    stack = rng.normal(size=(members, 24, 31)).astype(np.float32)
    stack[rng.random(stack.shape) < 0.4] = np.nan
    stack[:, :3] = np.nan                    # no value at all
    stack[1:, 3:6] = np.nan                  # one value
    stack[0, 10, 10] = np.inf
    stack[-1, 10, 11] = -np.inf
    stack[:, 12, 12] = 0.0
    stack[::2, 12, 12] = -0.0
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)
        expected = np.nanmedian(stack, axis=0)
        got = _nanmedian(stack)
    assert got.dtype == expected.dtype == np.float32
    # equal as numbers and NaN where it is NaN (a median of +0 and -0 may
    # carry either sign: the two are the same value)
    np.testing.assert_array_equal(got, expected)
    nonzero = expected != 0
    assert np.array_equal(got[nonzero].view(np.uint32),
                          expected[nonzero].view(np.uint32))


def test_a_deep_block_done_in_quarters_is_the_same(tmp_path, monkeypatch):
    rng = np.random.default_rng(3)
    singles = []
    for k in range(12):
        y, x = int(rng.integers(0, 120)), int(rng.integers(0, 120))
        path = str(tmp_path / f'{k}.npy')
        single = rng.normal(size=(150, 140)).astype(np.float32)
        single[rng.random(single.shape) < 0.2] = np.nan
        np.save(path, single)
        singles.append((path, slice(y - 30, y + 120), slice(x - 30, x + 110),
                        float(rng.uniform(1, 2)), float(rng.uniform(0, 1))))

    def stacked():
        out = outlier._grid_arrays((200, 210))
        outlier._median_stack(singles, out, 1024)
        return out

    whole = stacked()
    monkeypatch.setattr(outlier, '_STACK_BYTES', 12 * 70 * 70 * 4)
    quartered = stacked()
    assert np.isfinite(whole['median']).sum() > 20000
    for name in whole:
        np.testing.assert_array_equal(quartered[name], whole[name])
