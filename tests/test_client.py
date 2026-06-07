"""Network-free unit tests for pyflatex."""

import pytest

from pyflatex import COUNTRIES, FlatexClient, FlatexError


def test_country_config_at():
    c = FlatexClient(country="at")
    assert c.host == "konto.flatex.at"
    assert c.login_sso == "https://konto.flatex.at/login.at/sso"
    assert c.ajax_url.endswith("/ajaxCommandServlet")


def test_explicit_overrides():
    c = FlatexClient(host="h.example", app="a", login_app="l")
    assert c.base == "https://h.example/a"
    assert c.login_page == "https://h.example/l/"


def test_unknown_country_raises():
    with pytest.raises(FlatexError):
        FlatexClient(country="xx")


def test_extract_download_path_documentviewer():
    resp = {"commands": [{"command": "execute",
            "script": 'DocumentViewer.display("/banking-flatex.at/downloadData/123/Depotumsaetze.csv", "text/csv")'}]}
    assert (FlatexClient._extract_download_path(resp)
            == "/banking-flatex.at/downloadData/123/Depotumsaetze.csv")


def test_extract_download_path_empty():
    assert FlatexClient._extract_download_path({"commands": []}) is None


def test_countries_have_required_keys():
    for cfg in COUNTRIES.values():
        assert {"host", "app", "login_app"} <= cfg.keys()
