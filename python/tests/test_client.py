"""Tests for CAMPFIRE API client."""

import warnings

import pytest
from unittest.mock import Mock, patch

from campfire import Campfire
from campfire.exceptions import AuthenticationError, NotFoundError


def _make_mock_response(status_code=200, json_data=None, text=""):
    resp = Mock()
    resp.status_code = status_code
    resp.json.return_value = json_data or {}
    resp.text = text
    return resp


@pytest.fixture
def mock_api_session():
    """Mock APISession that bypasses credential loading."""
    with patch("campfire.client.APISession") as MockSession:
        session_instance = MockSession.return_value
        session_instance.base_url = "https://campfire-jwst.org/api/v1"
        session_instance._auto_refresh = True
        session_instance._ensure_valid_token = Mock()
        session_instance._session = Mock()
        session_instance.session = session_instance._session
        yield session_instance


class TestClientInitialization:
    @patch("campfire.client.APISession")
    def test_init_creates_api_session(self, MockSession):
        MockSession.return_value.base_url = "https://campfire-jwst.org/api/v1"
        Campfire()
        MockSession.assert_called_once()

    @patch("campfire.client.APISession")
    def test_init_custom_base_url(self, MockSession):
        MockSession.return_value.base_url = "https://custom.com/api/v1"
        custom_url = "https://custom.com/api/v1"
        client = Campfire(base_url=custom_url)
        MockSession.assert_called_once_with(base_url=custom_url, auto_refresh=True)
        assert client.base_url == custom_url


class TestQueryObjects:
    def test_query_objects_success(self, mock_api_session, sample_objects_response):
        mock_api_session.get.return_value = _make_mock_response(
            json_data=sample_objects_response
        )
        client = Campfire()
        result = client.query_objects(remote=True)
        assert len(result) == 1
        assert result[0]["object_name"] == "CAMPFIRE-J023629.63-053243.2"
        assert result[0]["object_id"] == 1

    def test_query_objects_empty(self, mock_api_session):
        mock_api_session.get.return_value = _make_mock_response(
            json_data={"data": [], "pagination": {"total": 0}}
        )
        client = Campfire()
        result = client.query_objects(remote=True)
        assert len(result) == 0

    def test_query_objects_auth_error(self, mock_api_session):
        mock_api_session.get.return_value = _make_mock_response(
            status_code=401, text="Invalid API key"
        )
        client = Campfire()
        with pytest.raises(AuthenticationError):
            client.query_objects(remote=True)

    def test_query_objects_with_filters(self, mock_api_session, sample_objects_response):
        mock_api_session.get.return_value = _make_mock_response(
            json_data=sample_objects_response
        )
        client = Campfire()
        client.query_objects(
            programs=["ember-uds"],
            fields=["COSMOS", "UDS"],
            gratings=["PRISM"],
            redshift_range=(2.0, 4.0),
            redshift_quality=[2, 3],
            inspected_only=True,
            limit=100,
            remote=True,
        )
        call_args = mock_api_session.get.call_args
        params = call_args.kwargs.get("params", {})
        assert "programs" in params
        assert "fields" in params
        assert "gratings" in params
        assert "redshift_min" in params
        assert "redshift_quality" in params
        assert "inspected_only" in params
        assert params["limit"] == 100

    def test_query_objects_cone_search(self, mock_api_session, sample_objects_response):
        mock_api_session.get.return_value = _make_mock_response(
            json_data=sample_objects_response
        )
        client = Campfire()
        client.query_objects(cone_search=(150.0, 2.5, 5.0), remote=True)
        params = mock_api_session.get.call_args.kwargs.get("params", {})
        assert params["ra"] == 150.0
        assert params["dec"] == 2.5
        assert params["radius"] == 5.0

    def test_query_objects_predicate_tree(self, mock_api_session, sample_objects_response):
        # Catalog Read Model phase 3: q goes to the server as compact JSON and
        # forces the remote path (the tree is evaluated by the database)
        mock_api_session.get.return_value = _make_mock_response(
            json_data=sample_objects_response
        )
        client = Campfire()
        tree = {"exists": "lines", "where": [{"col": "line", "op": "eq", "v": "CIII1908"}]}
        client.query_objects(q=tree)
        params = mock_api_session.get.call_args.kwargs.get("params", {})
        assert params["q"] == '{"exists":"lines","where":[{"col":"line","op":"eq","v":"CIII1908"}]}'

    def test_iter_objects_predicate_tree_goes_remote_even_with_a_local_store(self, mock_api_session, sample_objects_response):
        mock_api_session.get.return_value = _make_mock_response(
            json_data=sample_objects_response
        )
        client = Campfire()
        client._local = object()   # a synced catalog is present; the tree must bypass it
        tree = {"col": "redshift", "op": "gt", "v": 4.9}
        rows = list(client.iter_objects(q=tree))
        assert rows == sample_objects_response["data"]
        params = mock_api_session.get.call_args.kwargs.get("params", {})
        assert params["q"] == '{"col":"redshift","op":"gt","v":4.9}'


class TestQuerySpectra:
    def test_query_spectra_success(self, mock_api_session, sample_spectra_response):
        mock_api_session.get.return_value = _make_mock_response(
            json_data=sample_spectra_response
        )
        client = Campfire()
        result = client.query_spectra(remote=True)
        assert len(result) == 1
        assert result[0]["spectrum_name"] == "ember_uds_p4_prism_clear_123456"
        assert result[0]["spectrum_id"] == 1

    def test_query_spectra_hits_list_endpoint(self, mock_api_session, sample_spectra_response):
        mock_api_session.get.return_value = _make_mock_response(
            json_data=sample_spectra_response
        )
        client = Campfire()
        client.query_spectra(remote=True)
        url = mock_api_session.get.call_args.args[0]
        assert url == "/spectra/list"

    def test_query_spectra_do_not_use_param(self, mock_api_session, sample_spectra_response):
        mock_api_session.get.return_value = _make_mock_response(
            json_data=sample_spectra_response
        )
        client = Campfire()
        client.query_spectra(do_not_use=False, remote=True)
        params = mock_api_session.get.call_args.kwargs.get("params", {})
        assert params["do_not_use"] == "false"
        client.query_spectra(remote=True)
        assert "do_not_use" not in mock_api_session.get.call_args.kwargs.get("params", {})


class TestMetadataMethods:
    def test_get_metadata(self, mock_api_session, sample_metadata_response):
        mock_api_session.get.return_value = _make_mock_response(
            json_data=sample_metadata_response
        )
        client = Campfire()
        result = client.get_metadata()
        assert "programs" in result
        assert "fields" in result

    def test_get_programs(self, mock_api_session, sample_metadata_response):
        mock_api_session.get.return_value = _make_mock_response(
            json_data=sample_metadata_response
        )
        client = Campfire()
        result = client.get_programs()
        assert len(result) == 2

    def test_get_fields(self, mock_api_session, sample_metadata_response):
        mock_api_session.get.return_value = _make_mock_response(
            json_data=sample_metadata_response
        )
        client = Campfire()
        result = client.get_fields()
        assert result == ["COSMOS", "UDS", "EGS"]


class TestSpectrumDataMethods:
    def test_get_spectrum_data(self, mock_api_session, sample_spectrum_data):
        mock_api_session.get.return_value = _make_mock_response(
            json_data=sample_spectrum_data
        )
        client = Campfire()
        result = client.get_spectrum_data("ember_uds_p4_prism_clear_123456")
        assert "wave" in result
        params = mock_api_session.get.call_args.kwargs.get("params", {})
        assert params == {"spectrum_name": "ember_uds_p4_prism_clear_123456"}

    def test_get_spectrum_data_not_found(self, mock_api_session):
        mock_api_session.get.return_value = _make_mock_response(
            status_code=404, text="Not found"
        )
        client = Campfire()
        with pytest.raises(NotFoundError):
            client.get_spectrum_data("nonexistent")

    def test_get_redshift_fit_data(self, mock_api_session, sample_redshift_fit_data):
        mock_api_session.get.return_value = _make_mock_response(
            json_data=sample_redshift_fit_data
        )
        client = Campfire()
        result = client.get_redshift_fit_data("ember_uds_p4_prism_clear_123456")
        assert result["redshift"] == 2.5


class TestImagingMethods:
    def test_get_cutout_object_name_param(self, mock_api_session, tmp_path):
        mock_api_session.get.return_value = _make_mock_response(json_data={})
        mock_api_session.get.return_value.content = b"PNGDATA"
        with patch("campfire.config.resolve_data_dir", return_value=tmp_path), \
                warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            client = Campfire()
            client.get_cutout("CAMPFIRE-J0001+0001", fov=3.0, cache=False)
        params = mock_api_session.get.call_args.kwargs.get("params", {})
        assert params["object_name"] == "CAMPFIRE-J0001+0001" and "object_id" not in params

    def test_get_shutters_object_name_param(self, mock_api_session, tmp_path):
        mock_api_session.get.return_value = _make_mock_response(
            json_data={"shutters": [], "meta": {}}
        )
        with patch("campfire.config.resolve_data_dir", return_value=tmp_path), \
                warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            client = Campfire()
            client.get_shutters("CAMPFIRE-J0001+0001", fov=3.0, cache=False)
        params = mock_api_session.get.call_args.kwargs.get("params", {})
        assert params["object_name"] == "CAMPFIRE-J0001+0001" and "object_id" not in params

    def test_get_fits_cutout_params_and_open(self, mock_api_session, tmp_path):
        # The response must be real FITS bytes: the client caches then opens it.
        import io
        import numpy as np
        from astropy.io import fits as afits

        hdul = afits.HDUList([
            afits.PrimaryHDU(),
            afits.ImageHDU(data=np.zeros((2, 2), dtype=np.float32), name="F444W"),
        ])
        buf = io.BytesIO()
        hdul.writeto(buf)

        mock_api_session.get.return_value = _make_mock_response()
        mock_api_session.get.return_value.content = buf.getvalue()
        with patch("campfire.config.resolve_data_dir", return_value=tmp_path), \
                warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            client = Campfire()
            result = client.get_fits_cutout(
                "cosmos", ra=150.1, dec=2.2, fov=6.0,
                bands=["f277w", "f444w"], scale=0.06, cache=False,
            )
        path, = mock_api_session.get.call_args.args
        assert path == "/cutout/fits"
        params = mock_api_session.get.call_args.kwargs.get("params", {})
        assert params["field"] == "cosmos"
        assert params["ra"] == 150.1 and params["dec"] == 2.2
        assert params["fov"] == 6.0
        assert params["bands"] == "f277w,f444w"
        assert params["scale"] == 0.06
        assert result["F444W"].data.shape == (2, 2)
        result.close()

    def test_get_cutout_figure_params(self, mock_api_session, tmp_path):
        mock_api_session.get.return_value = _make_mock_response()
        mock_api_session.get.return_value.content = b"PNGDATA"
        with patch("campfire.config.resolve_data_dir", return_value=tmp_path), \
                warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            client = Campfire()
            dest = client.get_cutout_figure(
                "cosmos", ra=150.1, dec=2.2, fov=6.0,
                size=200, cols=3, stretch="log", colormap="viridis", cache=False,
            )
        path, = mock_api_session.get.call_args.args
        assert path == "/cutout/figure"
        params = mock_api_session.get.call_args.kwargs.get("params", {})
        assert params["size"] == 200 and params["cols"] == 3
        assert params["stretch"] == "log" and params["colormap"] == "viridis"
        assert dest.read_bytes() == b"PNGDATA"
