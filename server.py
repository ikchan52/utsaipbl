import asyncio
from contextlib import asynccontextmanager
import logging
import mimetypes
import signal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import (
    ENABLE_DOCS,
    IS_DEV,
    RVM_ENV,
    SERVER_HOST,
    SERVER_PORT,
    STATIC_CACHE_CONTROL,
    STATIC_DIR,
    enforce_locked_port,
)
from app.events import esp_presence_watcher, notify_shutdown, reset_shutdown
from app.routers import dashboard, history, network, queue, settings, upload
from app.security import PUBLIC_TUNNEL_ENDPOINTS, enforce_api_key, is_proxied_request
from app.services.inference import warmup_model
from app.services.logging_store import restore_state_from_log


class QuietPollingLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if '"GET /api/esp/command ' in msg and ' 200' in msg:
            return False
        if '"GET /api/status ' in msg and ' 200' in msg:
            return False
        return True


logging.getLogger("uvicorn.access").addFilter(QuietPollingLogFilter())


def _install_shutdown_signal_hooks() -> list[tuple[int, object]]:
    previous: list[tuple[int, object]] = []
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            prev_handler = signal.getsignal(sig)
            if not callable(prev_handler):
                continue

            def _make_handler(orig):
                def _handler(signum, frame):
                    notify_shutdown()
                    orig(signum, frame)

                return _handler

            signal.signal(sig, _make_handler(prev_handler))
            previous.append((sig, prev_handler))
        except (ValueError, OSError):
            pass
    return previous


def _restore_signal_hooks(previous: list[tuple[int, object]]) -> None:
    for sig, prev_handler in previous:
        try:
            signal.signal(sig, prev_handler)
        except (ValueError, OSError):
            pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    enforce_locked_port()
    enforce_api_key()
    reset_shutdown()
    restore_state_from_log()
    warmup_model()
    prev_signals = _install_shutdown_signal_hooks()
    watcher_task = asyncio.create_task(esp_presence_watcher())
    print(f"[SERVER] Running in '{RVM_ENV}' mode (docs={'on' if ENABLE_DOCS else 'off'}, static='{STATIC_CACHE_CONTROL}')")
    try:
        yield
    finally:
        notify_shutdown()
        watcher_task.cancel()
        try:
            await watcher_task
        except asyncio.CancelledError:
            pass
        _restore_signal_hooks(prev_signals)


class ModeAwareStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = STATIC_CACHE_CONTROL
        return response


app = FastAPI(
    title="Lorenk Squad - RVM AI Engine (best.pt)",
    docs_url="/docs" if ENABLE_DOCS else None,
    redoc_url="/redoc" if ENABLE_DOCS else None,
    openapi_url="/openapi.json" if ENABLE_DOCS else None,
    lifespan=lifespan,
)

mimetypes.add_type("text/css", ".css")
mimetypes.add_type("text/javascript", ".js")


@app.middleware("http")
async def restrict_public_tunnel(request: Request, call_next):
    if is_proxied_request(request):
        if (request.method.upper(), request.url.path) not in PUBLIC_TUNNEL_ENDPOINTS:
            return JSONResponse({"detail": "Not Found"}, status_code=404)
    return await call_next(request)


app.mount("/static", ModeAwareStaticFiles(directory=str(STATIC_DIR)), name="static")

app.include_router(upload.router)
app.include_router(dashboard.router)
app.include_router(history.router)
app.include_router(queue.router)
app.include_router(network.router)
app.include_router(settings.router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "server:app" if IS_DEV else app,
        host=SERVER_HOST,
        port=SERVER_PORT,
        reload=IS_DEV,
        timeout_graceful_shutdown=2,
    )
