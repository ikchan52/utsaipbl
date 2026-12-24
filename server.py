from contextlib import asynccontextmanager
import mimetypes

from fastapi import FastAPI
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
from app.routers import dashboard, history, network, queue, upload
from app.services.inference import warmup_model
from app.services.logging_store import restore_state_from_log


@asynccontextmanager
async def lifespan(_app: FastAPI):
    enforce_locked_port()
    restore_state_from_log()
    warmup_model()
    print(f"[SERVER] Running in '{RVM_ENV}' mode (docs={'on' if ENABLE_DOCS else 'off'}, static='{STATIC_CACHE_CONTROL}')")
    yield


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
app.mount("/static", ModeAwareStaticFiles(directory=str(STATIC_DIR)), name="static")

app.include_router(upload.router)
app.include_router(dashboard.router)
app.include_router(history.router)
app.include_router(queue.router)
app.include_router(network.router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "server:app" if IS_DEV else app,
        host=SERVER_HOST,
        port=SERVER_PORT,
        reload=IS_DEV,
    )
