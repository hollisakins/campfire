"""The redshift fitter's template grids: fingerprints, rebuilds, failures.

A grid on disk is used only if it was built by the current code and config;
anything else is rebuilt, and a grid that can't be rebuilt fails loudly
instead of the old one being used.
"""

import pickle
import sys
import types

import numpy as np
import pytest

from campfire_pipeline.nirspec import templates as T


GRID_CONFIG = {'format': 'sfhz', 'dv': 500, 'z_min': 0, 'z_max': 20,
               'z_bin_edges': [0.0, 0.5, 1.0, 2.0, 3.0, 4.0, 5.0, 7.0, 9.0, 12.0, 15.0, 20.0],
               'gratings': ['prism']}


def _fingerprint(cfg=GRID_CONFIG):
    return T.sfhz_fingerprint(T.sfhz_grid_spec(cfg))


def _write(path, **extra):
    grid = {'type': 'sfhz', 'grid': np.zeros((1, 1, 1)), **extra}
    with open(path, 'wb') as f:
        pickle.dump(grid, f)


@pytest.fixture
def fake_build(monkeypatch):
    """Replace the bagpipes build with one that writes a current grid; record calls."""
    calls = []

    def build(output_file, **spec):
        calls.append(spec)
        T._atomic_pickle({'type': 'sfhz', 'built': True,
                          'fingerprint': T.sfhz_fingerprint(spec)}, output_file)

    monkeypatch.setattr(T, 'make_sfhz_template_grid', build)
    return calls


@pytest.fixture
def fake_bagpipes(monkeypatch):
    """A stand-in bagpipes whose model spectra are flat (or raise, if asked)."""
    state = {'fail': False}

    class Model:
        def __init__(self, components, spec_wavs):
            self.spec_wavs = spec_wavs
            self.update(components)

        def update(self, components):
            if state['fail']:
                raise RuntimeError('model blew up')
            self.spectrum = np.column_stack([self.spec_wavs, np.ones_like(self.spec_wavs)])

    bp = types.ModuleType('bagpipes')
    bp.model_galaxy = Model
    bp.config = types.SimpleNamespace(live_frac=np.ones(1), stellar_file='fake_stellar.fits')
    monkeypatch.setitem(sys.modules, 'bagpipes', bp)
    monkeypatch.setitem(sys.modules, 'bagpipes.config', bp.config)
    return state


# --- fingerprint -----------------------------------------------------------

def test_fingerprint_ignores_spelling_of_the_same_config():
    """ints vs floats, and explicit default bin edges vs none, build the same grid."""
    same = {'dv': 500.0, 'z_min': 0.0, 'z_max': 20, 'gratings': ['prism']}
    assert _fingerprint(same) == _fingerprint()


@pytest.mark.parametrize('change', [{'dv': 100}, {'z_max': 15},
                                    {'z_bin_edges': [0, 1, 20]}])
def test_fingerprint_follows_the_grid_config(change):
    assert _fingerprint({**GRID_CONFIG, **change}) != _fingerprint()


def test_fingerprint_follows_the_continuum_seds_and_version(monkeypatch):
    before = _fingerprint()
    monkeypatch.setitem(T._SFHZ_CONTINUUM_PARAMS, 'new_sed',
                        {'age': 0.1, 'tau': 0.1, 'zmet': 1.0, 'av': 0.0})
    after_sed = _fingerprint()
    monkeypatch.setattr(T, 'SFHZ_GRID_VERSION', T.SFHZ_GRID_VERSION + 1)
    assert len({before, after_sed, _fingerprint()}) == 3


def test_only_sfhz_grids_are_supported():
    with pytest.raises(T.TemplateGridError, match="'legacy' is not supported"):
        T.sfhz_grid_spec({**GRID_CONFIG, 'format': 'legacy'})


# --- load_template_grid ----------------------------------------------------

def test_current_grid_is_loaded_without_a_rebuild(tmp_path, fake_build):
    path = tmp_path / 'g.pickle'
    _write(path, fingerprint=_fingerprint())
    grid = T.load_template_grid('prism', {**GRID_CONFIG, 'file': str(path)})
    assert grid['fingerprint'] == _fingerprint() and fake_build == []


@pytest.mark.parametrize('existing', [
    None,                                      # missing
    {},                                        # built before fingerprints
    {'fingerprint': 'something-else'},         # other code or config
])
def test_missing_or_stale_grid_is_rebuilt(tmp_path, fake_build, existing):
    path = tmp_path / 'g.pickle'
    if existing is not None:
        _write(path, **existing)
    grid = T.load_template_grid('prism', {**GRID_CONFIG, 'file': str(path)})
    assert grid['built'] and len(fake_build) == 1
    assert T.template_grid_status(str(path), _fingerprint())[1] is None


def test_failed_rebuild_raises_and_never_returns_the_stale_grid(tmp_path, monkeypatch):
    path = tmp_path / 'g.pickle'
    _write(path, fingerprint='old')

    def build(**_):
        raise T.TemplateGridError('cannot build template grids: no bagpipes')

    monkeypatch.setattr(T, 'make_sfhz_template_grid', build)
    with pytest.raises(T.TemplateGridError, match=r"is stale .* rebuilding it failed: .*no bagpipes"):
        T.load_template_grid('prism', {**GRID_CONFIG, 'file': str(path)})


def test_build_false_refuses_a_stale_grid(tmp_path, fake_build):
    path = tmp_path / 'g.pickle'
    with pytest.raises(T.TemplateGridError, match='is missing'):
        T.load_template_grid('prism', {**GRID_CONFIG, 'file': str(path)}, build=False)
    assert fake_build == []


# --- make_sfhz_template_grid -----------------------------------------------

SMALL = {'z_min': 0, 'z_max': 2, 'dv': 3000, 'z_bin_edges': [0, 1, 2]}


def test_built_grid_carries_the_fingerprint_load_checks(tmp_path, fake_bagpipes):
    path = tmp_path / 'g.pickle'
    T.make_sfhz_template_grid(**SMALL, output_file=str(path))
    grid, problem = T.template_grid_status(str(path), _fingerprint(SMALL))
    assert problem is None
    assert grid['grid'].shape[:2] == (2, len(T._SFHZ_CONTINUUM_PARAMS))
    assert grid['bagpipes_stellar_file'] == 'fake_stellar.fits'


def test_failed_build_leaves_the_previous_file_alone(tmp_path, fake_bagpipes):
    path = tmp_path / 'g.pickle'
    _write(path, fingerprint='old')
    before = path.read_bytes()
    fake_bagpipes['fail'] = True
    with pytest.raises(RuntimeError, match='model blew up'):
        T.make_sfhz_template_grid(**SMALL, output_file=str(path))
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ['g.pickle']


def test_bagpipes_without_stellar_grids_is_a_clear_error(tmp_path, fake_bagpipes):
    del sys.modules['bagpipes'].config.live_frac
    with pytest.raises(T.TemplateGridError, match='no stellar grids; place fake_stellar.fits'):
        T.make_sfhz_template_grid(**SMALL, output_file=str(tmp_path / 'g.pickle'))
    assert not (tmp_path / 'g.pickle').exists()


def test_bagpipes_import_failure_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, 'bagpipes', None)
    with pytest.raises(T.TemplateGridError, match='importing bagpipes failed'):
        T.make_sfhz_template_grid(**SMALL, output_file=str(tmp_path / 'g.pickle'))


# --- zfit ------------------------------------------------------------------

def test_zfit_fails_before_fitting_when_a_grid_cannot_be_built(tmp_path, monkeypatch):
    """No fitting starts (and nothing is silently skipped) without current grids."""
    import campfire_pipeline.config as config
    from campfire_pipeline.nirspec import redshift_fitting as rf
    (tmp_path / 'o_prism_clear_10_spec.fits').write_bytes(b'')
    monkeypatch.setattr(config, 'resolve_paths', lambda cfg: {'products_dir': str(tmp_path)})
    monkeypatch.setattr(config, 'resolve_template_grid_paths', lambda cfg: {
        'prism': {**GRID_CONFIG, 'file': str(tmp_path / 'missing.pickle')}})
    monkeypatch.setattr(config, 'get_r_curve_path', lambda g: pytest.fail('fitting started'))
    monkeypatch.setitem(sys.modules, 'bagpipes', None)
    with pytest.raises(T.TemplateGridError, match="'prism' .* is missing"):
        rf.fit_redshifts('o', config={}, workspace_dir=str(tmp_path))
