import importlib
from pathlib import Path

from starlette.testclient import TestClient

fs = importlib.import_module("frontend_server")


def _make_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><html><body>shell</body></html>", encoding="utf-8")
    (dist / "assets" / "app-abc123.js").write_text("console.log('new-ui')", encoding="utf-8")
    return dist


def test_html_shell_is_no_store(tmp_path):
    client = TestClient(fs.create_app(_make_dist(tmp_path)))
    root = client.get("/")
    assert root.status_code == 200
    assert "shell" in root.text
    assert root.headers.get("cache-control") == "no-store"
    index = client.get("/index.html")
    assert index.status_code == 200
    assert index.headers.get("cache-control") == "no-store"


def test_hashed_asset_keeps_cache(tmp_path):
    client = TestClient(fs.create_app(_make_dist(tmp_path)))
    asset = client.get("/assets/app-abc123.js")
    assert asset.status_code == 200
    assert asset.headers.get("cache-control") != "no-store"
    assert "etag" in asset.headers
