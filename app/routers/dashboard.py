import asyncio
from datetime import datetime
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse

from app.config import (
    CONF_ACCEPT_MIN,
    CONF_CAP_MIN,
    CONF_GREEN_MIN,
    CONF_RAW,
    CONF_SIZE_MIN,
    DASHBOARD_PATH,
    MODEL_PATH,
    PREVIEW_PATH,
    QUEUE_CLASSES,
    RESULT_PATH,
    RVM_ENV,
    UPLOAD_PATH,
)
from app.events import (
    SHUTDOWN_SENTINEL,
    is_esp_online,
    is_shutting_down,
    publish_event,
    subscribe,
    unsubscribe,
)
from app.security import verify_api_key
from app.services.ai_settings import load_ai_settings
from app.services.queue_store import queue_pending_count
from app.state import state, state_lock

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def dashboard():
    if not DASHBOARD_PATH.exists():
        raise HTTPException(status_code=404, detail="Halaman dashboard tidak ditemukan.")
    return HTMLResponse(
        content=DASHBOARD_PATH.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/status")
async def get_status():
    with state_lock:
        history_list = list(state.history)
        valid_count = state.stats.accept_count + state.stats.reject_count
        accept_rate_pct = (
            round((state.stats.accept_count / valid_count) * 100.0, 1)
            if valid_count > 0
            else 0.0
        )
        inference_samples = [
            float(item.get("inference_ms") or 0.0)
            for item in history_list
            if item.get("decision") in ("accept", "reject")
            and float(item.get("inference_ms") or 0.0) > 0
        ]
        avg_inference_ms = (
            round(sum(inference_samples) / len(inference_samples), 1)
            if inference_samples
            else 0.0
        )

        esp_scans = [item for item in history_list if item.get("source") == "ESP32-CAM"]
        esp_latest = esp_scans[0] if esp_scans else None
        esp_latest_valid = next(
            (item for item in esp_scans if item.get("decision") in ("accept", "reject")),
            None,
        )
        esp_error_count = sum(1 for item in esp_scans if item.get("decision") == "error")
        esp_is_online = is_esp_online()

        ai_thresholds = load_ai_settings()
        return {
            "env": RVM_ENV,
            "scan_id": state.scan_id,
            "last_updated": state.last_updated,
            "last_updated_utc": state.last_updated_utc,
            "status": state.status,
            "decision": state.decision,
            "action": state.action,
            "bottle_detected": state.bottle_detected,
            "bottle_count": state.bottle_count,
            "bottle_size": state.bottle_size,
            "has_cap": state.has_cap,
            "detection_type": state.detection_type,
            "reject_reason": state.reject_reason,
            "confidence": state.confidence,
            "inference_ms": state.inference_ms,
            "note": state.note,
            "has_result_image": RESULT_PATH.exists(),
            "has_raw_image": UPLOAD_PATH.exists(),
            "queue_pending_count": queue_pending_count(),
            "engine": {
                "model": MODEL_PATH.name,
                "classes": QUEUE_CLASSES,
                "thresholds": {
                    "raw": ai_thresholds["conf_raw"],
                    "cap_min": ai_thresholds["conf_cap_min"],
                    "green_min": ai_thresholds["conf_green_min"],
                    "size_min": ai_thresholds["conf_size_min"],
                    "accept_min": ai_thresholds["conf_accept_min"],
                },
            },
            "stats": {
                "total_scans": state.stats.total_scans,
                "accept_count": state.stats.accept_count,
                "reject_count": state.stats.reject_count,
                "error_count": state.stats.error_count,
                "cap_reject_count": state.stats.cap_reject_count,
                "green_reject_count": state.stats.green_reject_count,
                "multi_reject_count": state.stats.multi_reject_count,
                "low_conf_reject_count": state.stats.low_conf_reject_count,
                "no_bottle_count": state.stats.no_bottle_count,
                "accept_rate_pct": accept_rate_pct,
                "avg_inference_ms": avg_inference_ms,
                "size_counts": dict(state.stats.size_counts),
            },
            "esp": {
                "established": esp_is_online,
                "ever_connected": state.esp.established,
                "name": state.esp.name,
                "ip": state.esp.ip,
                "last_seen": state.esp.last_seen,
                "last_seen_short": state.esp.last_seen_short,
                "rssi": state.esp.rssi,
                "request_count": state.esp.request_count,
                "pending_command": state.esp.pending_command,
                "command_requested_at": state.esp.command_requested_at,
                "error_count": esp_error_count,
                "last_resolution": esp_latest.get("resolution") if esp_latest else None,
                "last_size_kb": esp_latest.get("size_kb") if esp_latest else None,
                "last_decision": esp_latest.get("decision") if esp_latest else None,
                "last_action": esp_latest.get("action") if esp_latest else None,
                "last_bottle_size": esp_latest.get("bottle_size") if esp_latest else None,
                "last_has_cap": esp_latest.get("has_cap") if esp_latest else None,
                "last_confidence": esp_latest.get("confidence") if esp_latest else None,
                "last_reject_reason": esp_latest.get("reject_reason") if esp_latest else None,
                "last_note": esp_latest.get("note") if esp_latest else None,
                "latest_scan": esp_latest_valid,
                "recent_scans": esp_scans[:5],
            },
            "history": history_list,
        }


@router.get("/api/events")
async def stream_events(request: Request):
    loop = asyncio.get_running_loop()
    event_queue = subscribe(loop)

    async def event_generator():
        try:
            yield 'data: {"type":"connected"}\n\n'
            while not is_shutting_down():
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(event_queue.get(), timeout=25.0)
                    if payload == SHUTDOWN_SENTINEL:
                        break
                    yield f"data: {payload}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            unsubscribe(event_queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/api/esp/trigger")
async def trigger_esp_capture(mode: str = "capture"):
    command = "PREVIEW" if str(mode).strip().lower() == "preview" else "CAPTURE"
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with state_lock:
        state.esp.pending_command = command
        state.esp.command_requested_at = now_str
    publish_event("status")
    return {"ok": True, "command": command, "requested_at": now_str}


@router.get("/api/esp/command")
async def poll_esp_command(request: Request):
    verify_api_key(request)
    now = datetime.now()
    client_ip = request.client.host if request.client and request.client.host else "-"
    device_name = (
        request.headers.get("x-device-name")
        or request.headers.get("x-esp-name")
        or ""
    ).strip()[:64] or "ESP32-CAM"
    raw_rssi = (request.headers.get("x-esp-rssi") or "").strip()
    rssi_val: int | None = None
    if raw_rssi:
        try:
            parsed = int(raw_rssi)
            if -120 <= parsed <= 0:
                rssi_val = parsed
        except ValueError:
            rssi_val = None

    with state_lock:
        was_online = is_esp_online()
        prev_rssi = state.esp.rssi
        state.esp.established = True
        state.esp.name = device_name
        if client_ip != "-":
            state.esp.ip = client_ip
        state.esp.last_seen = now.strftime("%Y-%m-%d %H:%M:%S")
        state.esp.last_seen_short = now.strftime("%H:%M:%S")
        state.esp.last_seen_ts = time.time()
        if rssi_val is not None:
            state.esp.rssi = rssi_val

        cmd = state.esp.pending_command or "NONE"
        state.esp.pending_command = None
        if cmd != "NONE":
            state.esp.command_requested_at = None

    rssi_changed = rssi_val is not None and (prev_rssi is None or abs(rssi_val - prev_rssi) >= 5)
    if not was_online or cmd != "NONE" or rssi_changed:
        publish_event("status")

    flash_brightness = int(load_ai_settings().get("flash_brightness", 60))
    return {"command": cmd, "flash_brightness": flash_brightness}


@router.get("/api/image/preview")
async def get_preview_image():
    if not PREVIEW_PATH.exists():
        raise HTTPException(status_code=404, detail="Gambar preview belum tersedia.")
    return FileResponse(
        PREVIEW_PATH,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/image/result")
async def get_result_image():
    if not RESULT_PATH.exists():
        raise HTTPException(status_code=404, detail="Gambar hasil belum tersedia.")
    return FileResponse(
        RESULT_PATH,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/image/raw")
async def get_raw_image():
    if not UPLOAD_PATH.exists():
        raise HTTPException(status_code=404, detail="Gambar raw belum tersedia.")
    return FileResponse(
        UPLOAD_PATH,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )
