from datetime import datetime
import time

import cv2
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
import numpy as np
from pydantic import BaseModel

from app.config import MODEL_PATH, PREVIEW_PATH
from app.events import publish_event
from app.security import verify_api_key
from app.services.ai_settings import load_ai_settings
from app.services.inference import run_inference
from app.services.logging_store import record_error_scan
from app.state import state, state_lock

router = APIRouter()


class UploadResponse(BaseModel):
    timestamp: str
    decision: str
    bottle_size: str | None
    bottle_count: int
    has_cap: bool
    confidence: float
    reject_reason: str | None
    est_length_cm: float | None = None
    est_width_cm: float | None = None


def _detect_source(request: Request) -> tuple[str, str]:
    client_ip = request.client.host if request.client and request.client.host else "-"
    scan_source = (request.headers.get("x-scan-source") or "").strip().lower()
    user_agent = (request.headers.get("user-agent") or "").lower()
    esp_header = (
        request.headers.get("x-esp-name")
        or request.headers.get("x-device-name")
        or ""
    ).strip().lower()

    if scan_source == "manual":
        source = "Manual Check"
    elif "esp32" in user_agent or "esp" in esp_header:
        source = "ESP32-CAM"
    else:
        source = "API / Lainnya"

    return source, client_ip


def _extract_esp_name(request: Request) -> str:
    for header in ("x-device-name", "x-esp-name", "x-board-name"):
        value = (request.headers.get(header) or "").strip()
        if value:
            return value[:64]

    user_agent = (request.headers.get("user-agent") or "").strip()
    if user_agent:
        if user_agent.lower() == "esp32httpclient":
            return "ESP32-CAM (ESP32HTTPClient)"
        return f"ESP32-CAM ({user_agent[:48]})"
    return "ESP32-CAM"


def _parse_esp_rssi(request: Request) -> int | None:
    raw = (request.headers.get("x-esp-rssi") or "").strip()
    if not raw:
        return None
    try:
        val = int(raw)
        return val if -120 <= val <= 0 else None
    except ValueError:
        return None


def _record_esp_connection(esp_name: str, client_ip: str, rssi: int | None = None) -> None:
    now = datetime.now()
    with state_lock:
        state.esp.established = True
        state.esp.name = esp_name
        state.esp.ip = client_ip
        state.esp.last_seen = now.strftime("%Y-%m-%d %H:%M:%S")
        state.esp.last_seen_short = now.strftime("%H:%M:%S")
        state.esp.last_seen_ts = time.time()
        if rssi is not None:
            state.esp.rssi = rssi
        state.esp.request_count += 1


@router.post("/upload", response_model=UploadResponse)
async def receive_image(request: Request, response: Response):
    verify_api_key(request, allow_local_manual=True)
    source, client_ip = _detect_source(request)
    if source == "ESP32-CAM":
        _record_esp_connection(_extract_esp_name(request), client_ip, _parse_esp_rssi(request))

    body = await request.body()
    if not body:
        record_error_scan(source, client_ip, 0, "Payload gambar kosong")
        publish_event("status")
        raise HTTPException(status_code=400, detail="Payload gambar kosong.")

    np_buffer = np.frombuffer(body, dtype=np.uint8)
    image = cv2.imdecode(np_buffer, cv2.IMREAD_COLOR)
    if image is None:
        record_error_scan(source, client_ip, len(body), "Payload bukan gambar JPEG valid")
        publish_event("status")
        raise HTTPException(status_code=400, detail="Payload bukan gambar valid.")

    if source == "ESP32-CAM":
        roi_top_pct = int(load_ai_settings().get("roi_top_pct", 0) or 0)
        if roi_top_pct > 0:
            height = image.shape[0]
            top_px = min(max(0, int(round(height * roi_top_pct / 100.0))), max(0, height - 64))
            if top_px > 0:
                image = image[top_px:, :, :].copy()
                ok, encoded = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
                if ok:
                    body = encoded.tobytes()

    is_preview = (request.headers.get("x-preview") or "").strip() == "1"
    if is_preview:
        PREVIEW_PATH.parent.mkdir(parents=True, exist_ok=True)
        PREVIEW_PATH.write_bytes(body)
        publish_event("preview")
        return JSONResponse(
            {"ok": True, "preview": True, "size_kb": round(len(body) / 1024.0, 1)}
        )

    payload, scan_id, inference_ms = await run_in_threadpool(
        run_inference, body, image, source, client_ip
    )
    publish_event("status")
    response.headers["X-Scan-Id"] = str(scan_id)
    response.headers["X-Inference-Ms"] = f"{inference_ms:.2f}"
    response.headers["X-Model-Name"] = MODEL_PATH.name
    return UploadResponse(**payload)
