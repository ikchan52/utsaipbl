from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.config import (
    CFTUNNEL_BASE_URL,
    ENABLE_DOCS,
    MODEL_PATH,
    QUEUE_CLASSES,
    RVM_API_KEY,
    RVM_ENV,
    SNAPSHOT_DIR,
)
from app.events import publish_event
from app.services.ai_settings import (
    DEFAULT_AI_SETTINGS,
    load_ai_settings,
    reset_ai_settings,
    save_ai_settings,
)

router = APIRouter(prefix="/api/settings")


class AiSettingsPayload(BaseModel):
    conf_raw: float = Field(default=DEFAULT_AI_SETTINGS["conf_raw"], ge=0.05, le=0.50)
    conf_cap_min: float = Field(default=DEFAULT_AI_SETTINGS["conf_cap_min"], ge=0.05, le=0.99)
    conf_green_min: float = Field(default=DEFAULT_AI_SETTINGS["conf_green_min"], ge=0.05, le=0.99)
    conf_size_min: float = Field(default=DEFAULT_AI_SETTINGS["conf_size_min"], ge=0.05, le=0.99)
    conf_accept_min: float = Field(default=DEFAULT_AI_SETTINGS["conf_accept_min"], ge=0.10, le=0.99)
    cam_distance_cm: float = Field(default=DEFAULT_AI_SETTINGS["cam_distance_cm"], ge=0.0, le=300.0)
    cam_fov_deg: float = Field(default=DEFAULT_AI_SETTINGS["cam_fov_deg"], ge=20.0, le=120.0)
    radius_s_cm: float = Field(default=DEFAULT_AI_SETTINGS["radius_s_cm"], ge=0.0, le=20.0)
    radius_m_cm: float = Field(default=DEFAULT_AI_SETTINGS["radius_m_cm"], ge=0.0, le=20.0)
    radius_l_cm: float = Field(default=DEFAULT_AI_SETTINGS["radius_l_cm"], ge=0.0, le=20.0)
    radius_xl_cm: float = Field(default=DEFAULT_AI_SETTINGS["radius_xl_cm"], ge=0.0, le=20.0)
    flash_brightness: int = Field(default=DEFAULT_AI_SETTINGS["flash_brightness"], ge=0, le=255)
    roi_top_pct: int = Field(default=DEFAULT_AI_SETTINGS["roi_top_pct"], ge=0, le=60)


def _snapshot_storage_stats() -> tuple[int, float]:
    if not SNAPSHOT_DIR.exists():
        return 0, 0.0
    count = 0
    total_bytes = 0
    for p in SNAPSHOT_DIR.iterdir():
        if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            count += 1
            try:
                total_bytes += p.stat().st_size
            except OSError:
                pass
    return count, round(total_bytes / (1024.0 * 1024.0), 2)


def _build_response(settings: dict) -> dict:
    snap_count, snap_mb = _snapshot_storage_stats()
    return {
        "settings": settings,
        "defaults": DEFAULT_AI_SETTINGS,
        "system": {
            "env": RVM_ENV,
            "docs_enabled": ENABLE_DOCS,
            "model": MODEL_PATH.name,
            "classes": QUEUE_CLASSES,
            "api_key_active": bool(RVM_API_KEY),
            "cftunnel_configured": bool(CFTUNNEL_BASE_URL),
            "cftunnel_base_url": CFTUNNEL_BASE_URL or None,
            "snapshot_count": snap_count,
            "snapshot_size_mb": snap_mb,
        },
    }


@router.get("")
async def get_settings():
    return _build_response(load_ai_settings())


@router.put("")
async def update_settings(payload: AiSettingsPayload):
    saved = save_ai_settings(payload.model_dump())
    publish_event("status")
    return _build_response(saved)


@router.post("/reset")
async def reset_settings():
    restored = reset_ai_settings()
    publish_event("status")
    return _build_response(restored)
