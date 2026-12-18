"""Each frame's own master background, as stage 2b subtracts it before the nod subtraction."""
from types import SimpleNamespace

import numpy as np

from campfire_pipeline.nirspec import stage2 as S2


def _model(ystart, data):
    return SimpleNamespace(slits=[SimpleNamespace(ystart=ystart, xstart=5, data=data)])


def test_a_pixel_without_background_in_one_frame_is_left_in_every_frame(monkeypatch):
    data = np.ones((6, 4))
    bkg = {'a': np.full((6, 4), 2.0), 'b': np.full((6, 4), 3.0)}
    bkg['a'][2] = np.nan                 # detector row 12: not painted in frame a
    bkg['b'][0] = 0.0                    # detector row 11 (frame b starts a row higher): painted as nothing
    monkeypatch.setattr(S2, 'own_background', lambda f, m: bkg[f])
    a, b = S2.own_backgrounds(['a', 'b'], [_model(10, data), _model(11, data)])
    assert np.all(a[2] == 0) and np.all(b[1] == 0)         # row 12 in both
    assert np.all(a[1] == 0) and np.all(b[0] == 0)         # row 11 in both
    assert np.all(a[[0, 3, 4, 5]] == 2.0) and np.all(b[2:] == 3.0)


def test_a_pixel_without_data_does_not_veto(monkeypatch):
    da = np.ones((4, 3)); da[1] = np.nan
    bkg = {'a': np.full((4, 3), np.nan), 'b': np.full((4, 3), 3.0)}
    bkg['a'][[0, 2, 3]] = 2.0
    monkeypatch.setattr(S2, 'own_background', lambda f, m: bkg[f])
    a, b = S2.own_backgrounds(['a', 'b'], [_model(10, da), _model(10, np.ones((4, 3)))])
    assert np.all(a[1] == 0) and np.all(b == 3.0)


def test_no_master_background_for_a_frame_means_none(monkeypatch):
    monkeypatch.setattr(S2, 'own_background', lambda f, m: None if f == 'b' else np.ones((2, 2)))
    assert S2.own_backgrounds(['a', 'b'], [_model(1, np.ones((2, 2)))] * 2) is None
