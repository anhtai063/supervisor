"""Response headers of the management app; needs no database (anonymous requests never reach it)."""
import pytest
from starlette.testclient import TestClient

from modules.bootstrap.interface.management import build_management

ORIGIN = "https://admin.example.test"


def _app(static_dir=None):
    pytest.importorskip("psycopg")
    pytest.importorskip("cryptography")
    return TestClient(build_management("host=unused", "a" * 40, ORIGIN, static_dir), base_url=ORIGIN)


def test_api_responses_are_never_cached_including_errors():
    client = _app()
    for method, path in (("get", "projects"), ("get", "session"), ("post", "login"), ("get", "nope")):
        response = getattr(client, method)(f"/api/admin/{path}", **({"headers": {"Origin": "https://evil.example.test"}} if method == "post" else {}))
        assert response.status_code in (401, 403, 404)
        assert response.headers["Cache-Control"] == "no-store", path


def test_static_portal_is_served_without_the_api_cache_header(tmp_path):
    (tmp_path / "index.html").write_text("<html>portal</html>", encoding="utf-8")
    response = _app(str(tmp_path)).get("/admin/")
    assert response.status_code == 200 and "portal" in response.text
    assert response.headers.get("Cache-Control") != "no-store"
