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


def test_resync_swaps_snapshot_when_dist_changes(tmp_path):
    import shutil
    from fastapi import FastAPI

    src = _make_dist(tmp_path / "src")          # live dist/ that the build rewrites
    snap = tmp_path / "snap" / "dist"            # per-process snapshot
    shutil.copytree(src, snap)

    static = fs.ResyncStaticFiles(snap, src, interval=0.0)
    app = FastAPI()
    app.mount("/", static, name="frontend")
    client = TestClient(app)

    assert "new-ui" in client.get("/assets/app-abc123.js").text

    # simulate `npm run build`: new hashed asset + new shell
    (src / "assets" / "app-def456.js").write_text("console.log('newer-ui')", encoding="utf-8")
    (src / "index.html").write_text("<!doctype html><html><body>shell-v2</body></html>", encoding="utf-8")

    client.get("/")  # first check: notices new fingerprint, not yet stable
    root = client.get("/")  # second check: stable → swap
    assert "shell-v2" in root.text
    assert "newer-ui" in client.get("/assets/app-def456.js").text
    # stara asset всё ещё отдаётся из нового снапшота (он полная копия)
    assert "new-ui" in client.get("/assets/app-abc123.js").text


def test_resync_does_not_swap_on_unstable_fingerprint(tmp_path):
    import shutil
    from fastapi import FastAPI

    src = _make_dist(tmp_path / "src")
    snap = tmp_path / "snap" / "dist"
    shutil.copytree(src, snap)

    static = fs.ResyncStaticFiles(snap, src, interval=0.0)
    app = FastAPI()
    app.mount("/", static, name="frontend")
    client = TestClient(app)

    (src / "index.html").write_text("<!doctype html><html><body>mid-build</body></html>", encoding="utf-8")
    client.get("/")  # fp changed, first sighting
    (src / "index.html").write_text("<!doctype html><html><body>mid-build-2</body></html>", encoding="utf-8")
    root = client.get("/")  # fp changed again → still not stable → old snapshot
    assert "shell" in root.text and "mid-build" not in root.text
