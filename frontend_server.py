"""Loopback production frontend: static snapshot plus streaming API proxy."""
import hashlib
import logging
import shutil
import tempfile
import time
from pathlib import Path

import requests
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, StreamingResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

ROOT = Path(__file__).resolve().parent
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
       "te", "trailer", "transfer-encoding", "upgrade", "host", "content-length"}


class SnapshotStaticFiles(StaticFiles):
    """Immutable per-process dist snapshot. HTML shells get Cache-Control: no-store so a
    browser always revalidates and picks up the new hashed assets after an update;
    content-hashed assets keep their cache."""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        # SPA fallback: unknown GET route without file extension -> index.html (text/html),
        # never a raw 404/XML page. /api/* and missing assets keep real 404.
        if (response.status_code == 404 and scope.get("method") == "GET"
                and not path.startswith("api/") and not Path(path).suffix):
            index = Path(self.directory) / "index.html"
            if index.is_file():
                response = FileResponse(str(index), media_type="text/html")
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-store"
        return response


def _dist_fingerprint(src: Path):
    """Cheap content fingerprint of a dist/ tree (name+size+mtime); None if unreadable."""
    try:
        h = hashlib.sha256()
        for p in sorted(src.rglob("*")):
            if p.is_file():
                st = p.stat()
                h.update(str(p.relative_to(src)).encode())
                h.update(str(st.st_size).encode())
                h.update(str(st.st_mtime_ns).encode())
        return h.hexdigest()
    except OSError:
        return None


class ResyncStaticFiles(SnapshotStaticFiles):
    """Per-process dist snapshot that hot-swaps when dist/ changes on disk (after
    `npm run build` in the update pipeline) — no frontend process restart needed.
    The new snapshot is adopted only after the fingerprint is stable across two checks,
    so a mid-build partial dist/ is never served."""

    def __init__(self, directory, source: Path, interval: float = 2.0):
        super().__init__(directory=str(directory), html=True)
        self._source = source
        self._interval = interval
        self._snap_fp = _dist_fingerprint(source)
        self._last_fp = None
        self._last_check = 0.0
        self._retired = []

    async def get_response(self, path: str, scope):
        now = time.monotonic()
        if now - self._last_check >= self._interval:
            self._last_check = now
            fp = _dist_fingerprint(self._source)
            if fp and fp != self._snap_fp:
                if fp == self._last_fp:
                    tmp = Path(tempfile.mkdtemp(prefix="drmaicu-ui-")) / "dist"
                    shutil.copytree(self._source, tmp)
                    self._retired.append(Path(self.directory))
                    self.directory = str(tmp)
                    self.all_directories = [str(tmp)]
                    self._snap_fp = fp
                    self._last_fp = None
                else:
                    self._last_fp = fp
            else:
                self._last_fp = None
        response = await super().get_response(path, scope)
        while self._retired:
            shutil.rmtree(self._retired.pop(), ignore_errors=True)
        return response


def create_app(directory, resync_source=None):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.on_event("startup")
    def _quiet_client_disconnects():
        # Windows ProactorEventLoop: обрыв соединения клиентом (WinError 10054) роняет
        # _ProactorBasePipeTransport._call_connection_lost внутри callback loop — глушим
        # только штатные ConnectionResetError/BrokenPipeError, остальное — default-handler.
        import asyncio
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        def _handler(loop, context):
            exc = context.get("exception")
            if isinstance(exc, (ConnectionResetError, BrokenPipeError)):
                return
            loop.default_exception_handler(context)
        loop.set_exception_handler(_handler)

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
    async def proxy(path: str, request: Request):
        # Fixed loopback upstream; never forward arbitrary URLs or follow redirects.
        raw_path = request.scope.get("raw_path", b"").decode("ascii")
        url = "http://127.0.0.1:8080" + raw_path
        if request.url.query:
            url += "?" + request.url.query
        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
        headers["Accept-Encoding"] = "identity"
        body = await request.body()
        def send():
            session = requests.Session()
            session.trust_env = False
            try:
                response = session.request(request.method, url, headers=headers, data=body,
                                           stream=True, timeout=(5, 3600), allow_redirects=False)
            except Exception:
                session.close()
                raise
            return session, response
        try:
            session, response = await run_in_threadpool(send)
        except requests.RequestException:
            logging.getLogger(__name__).warning("Core unavailable")
            return Response('{"success":false,"error":"Core unavailable"}', status_code=503, media_type="application/json")
        if response.status_code >= 400:
            logging.getLogger(__name__).warning("API request failed: %s %s (%s)", request.method, path, response.status_code)
        def chunks():
            try:
                yield from response.raw.stream(8192, decode_content=False)
            finally:
                response.close()
                session.close()
        return StreamingResponse(chunks(), status_code=response.status_code,
                                 headers={k: v for k, v in response.headers.items() if k.lower() not in HOP})

    if resync_source is not None:
        static = ResyncStaticFiles(directory, Path(resync_source))
    else:
        static = SnapshotStaticFiles(directory=str(directory), html=True)
    app.mount("/", static, name="frontend")
    return app


if __name__ == "__main__":
    import socket as _socket
    import uvicorn
    # Pre-bind check: занятый 5173 (зомби) раньше ронял uvicorn с нечитаемой ошибкой проктора.
    with _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM) as _s:
        try:
            _s.bind(('127.0.0.1', 5173))
        except OSError as exc:
            logging.getLogger(__name__).error("PORT 5173 BUSY (%s) — другой экземпляр UI держит порт; выход." % exc)
            raise SystemExit(2)
    # Per-process snapshot keeps the active UI available during rebuild; ResyncStaticFiles
    # hot-swaps to the freshly built dist/ once it is stable, so the panel picks up a new
    # UI after an update even if only the backend process was restarted.
    snap = Path(tempfile.mkdtemp(prefix="drmaicu-ui-")) / "dist"
    shutil.copytree(ROOT / "dist", snap)
    uvicorn.run(create_app(snap, resync_source=ROOT / "dist"), host="127.0.0.1", port=5173, access_log=False, use_colors=False)
