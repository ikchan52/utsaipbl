from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import csv
import io
import ipaddress
import json
import mimetypes
import os
from pathlib import Path
import socket
import sys
import threading
import time

import cv2
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
import numpy as np
from pydantic import BaseModel
from ultralytics import YOLO

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
RESULT_DIR = BASE_DIR / "results"
STATIC_DIR = BASE_DIR / "static"
LOG_DIR = BASE_DIR / "logs"
SNAPSHOT_DIR = LOG_DIR / "snapshots"

UPLOAD_PATH = UPLOAD_DIR / "esp32cam_image.jpg"
RESULT_PATH = RESULT_DIR / "cek_esp32cam_image.jpg"
DASHBOARD_PATH = STATIC_DIR / "dashboard.html"
DIAGNOSTIC_LOG_PATH = LOG_DIR / "diagnostic.jsonl"
MODEL_PATH = BASE_DIR / "best.pt"

SERVER_HOST = "0.0.0.0"
SERVER_PORT = 8000

# Asymmetric thresholding for best.pt RVM model
CONF_RAW = 0.10
CONF_CAP_MIN = 0.25
CONF_SIZE_MIN = 0.30
CONF_ACCEPT_MIN = 0.85

SIZE_CLASSES = {"S", "M", "L", "XL"}
CAP_CLASS = "TUTUP"
IOU_SAME_BOTTLE_THRESHOLD = 0.40

REJECT_REASON_LABELS = {
    "no_bottle_detected": "Tidak ada botol terdeteksi",
    "multiple_bottles_detected": "Lebih dari satu botol terdeteksi",
    "cap_detected": "Tutup botol terdeteksi",
    "low_confidence_uncertain": "Confidence di bawah 85%",
    "invalid_jpeg": "Payload bukan gambar valid",
    "legacy_failed": "Ditolak (scan model lama)",
}

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
RESULT_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)
SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class ScanStats:
    total_scans: int = 0
    accept_count: int = 0
    reject_count: int = 0
    error_count: int = 0
    cap_reject_count: int = 0
    multi_reject_count: int = 0
    low_conf_reject_count: int = 0
    no_bottle_count: int = 0
    size_counts: dict[str, int] = field(
        default_factory=lambda: {"S": 0, "M": 0, "L": 0, "XL": 0}
    )


@dataclass
class EspConnectionState:
    established: bool = False
    name: str | None = None
    ip: str | None = None
    last_seen: str | None = None
    last_seen_short: str | None = None
    request_count: int = 0


@dataclass
class AppState:
    scan_id: int = 0
    last_updated: str | None = None
    last_updated_utc: str | None = None
    status: str = "waiting"
    decision: str = "waiting"
    action: str | None = None
    bottle_detected: bool = False
    bottle_count: int = 0
    bottle_size: str | None = None
    has_cap: bool = False
    detection_type: str = "none"
    reject_reason: str | None = None
    confidence: float = 0.0
    inference_ms: float = 0.0
    note: str = "Belum ada scan pada sesi ini."
    stats: ScanStats = field(default_factory=ScanStats)
    esp: EspConnectionState = field(default_factory=EspConnectionState)
    history: deque[dict] = field(default_factory=deque)


_model: YOLO | None = None
_model_lock = threading.Lock()
_inference_lock = threading.Lock()
_state_lock = threading.Lock()
_state = AppState()


def get_model() -> YOLO:
    global _model
    with _model_lock:
        if _model is None:
            if not MODEL_PATH.exists():
                raise FileNotFoundError(f"Model tidak ditemukan: {MODEL_PATH}")
            _model = YOLO(str(MODEL_PATH))
        return _model


def _compute_iou(
    box_a: tuple[float, float, float, float],
    box_b: tuple[float, float, float, float],
) -> float:
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b
    inter_x1 = max(ax1, bx1)
    inter_y1 = max(ay1, by1)
    inter_x2 = min(ax2, bx2)
    inter_y2 = min(ay2, by2)
    inter_w = max(0.0, inter_x2 - inter_x1)
    inter_h = max(0.0, inter_y2 - inter_y1)
    inter_area = inter_w * inter_h
    if inter_area <= 0.0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter_area
    return inter_area / union if union > 0.0 else 0.0


def _deduplicate_boxes(boxes: list[dict], iou_thresh: float) -> list[dict]:
    # Sort descending by confidence so overlapping class predictions collapse to the strongest box.
    ordered = sorted(boxes, key=lambda item: item["conf"], reverse=True)
    kept: list[dict] = []
    for candidate in ordered:
        if all(
            _compute_iou(candidate["xyxy"], existing["xyxy"]) < iou_thresh
            for existing in kept
        ):
            kept.append(candidate)
    return kept


def _append_log_record(record: dict) -> None:
    DIAGNOSTIC_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with DIAGNOSTIC_LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def _snapshot_paths(scan_id: int) -> tuple[Path, Path]:
    return (
        SNAPSHOT_DIR / f"scan_{scan_id}_raw.jpg",
        SNAPSHOT_DIR / f"scan_{scan_id}_result.jpg",
    )


def _normalize_log_entry(entry: dict, has_snapshot: bool) -> dict:
    raw_status = str(entry.get("status") or "").lower()
    raw_decision = str(entry.get("decision") or "").lower()

    if raw_decision in ("accept", "reject", "error"):
        decision = raw_decision
    elif raw_status == "success":
        decision = "accept"
    elif raw_status == "error":
        decision = "error"
    else:
        decision = "reject"

    if decision == "accept":
        action = entry.get("action") or "open_gate"
        bottle_detected = bool(entry.get("bottle_detected", True))
        bottle_count = int(entry.get("bottle_count", 1) or 1)
        reject_reason = entry.get("reject_reason")
    elif decision == "error":
        action = "reject_gate"
        bottle_detected = False
        bottle_count = 0
        reject_reason = entry.get("reject_reason") or "invalid_jpeg"
    else:
        action = entry.get("action") or "reject_gate"
        bottle_detected = bool(entry.get("bottle_detected", False))
        bottle_count = int(entry.get("bottle_count", 0) or 0)
        reject_reason = entry.get("reject_reason") or "legacy_failed"

    raw_det_type = entry.get("detection_type")
    if raw_det_type in ("primary_engine", "best.pt"):
        detection_type = "best.pt"
    elif raw_det_type:
        detection_type = str(raw_det_type)
    else:
        detection_type = "best.pt" if decision == "accept" else "none"

    return {
        "scan_id": int(entry.get("scan_id") or 0),
        "timestamp": entry.get("timestamp", "-"),
        "timestamp_utc": entry.get("timestamp_utc") or "-",
        "time_short": entry.get("time_short") or str(entry.get("timestamp", "-"))[-8:],
        "source": entry.get("source", "API / Lainnya"),
        "client_ip": entry.get("client_ip", "-"),
        "status": decision,
        "decision": decision,
        "action": action,
        "bottle_detected": bottle_detected,
        "bottle_count": bottle_count,
        "bottle_size": entry.get("bottle_size"),
        "has_cap": bool(entry.get("has_cap", False)),
        "detection_type": detection_type,
        "confidence": float(entry.get("confidence", 0.0)),
        "reject_reason": reject_reason,
        "inference_ms": float(entry.get("inference_ms", 0.0)),
        "size_kb": float(entry.get("size_kb", 0.0)),
        "resolution": entry.get("resolution", "-"),
        "note": entry.get("note", "-"),
        "has_snapshot": has_snapshot,
    }


def _accumulate_stats(stats: ScanStats, entry: dict) -> None:
    stats.total_scans += 1
    decision = entry.get("decision")
    if decision == "accept":
        stats.accept_count += 1
    elif decision == "error":
        stats.error_count += 1
    else:
        stats.reject_count += 1
        reason = entry.get("reject_reason")
        if reason == "cap_detected":
            stats.cap_reject_count += 1
        elif reason == "multiple_bottles_detected":
            stats.multi_reject_count += 1
        elif reason == "low_confidence_uncertain":
            stats.low_conf_reject_count += 1
        elif reason == "no_bottle_detected":
            stats.no_bottle_count += 1

    size = entry.get("bottle_size")
    if size in stats.size_counts:
        stats.size_counts[size] += 1


def _restore_state_from_log() -> None:
    if not DIAGNOSTIC_LOG_PATH.exists():
        return

    max_scan_id = 0
    restored_stats = ScanStats()
    restored_history: deque[dict] = deque()
    latest_valid: dict | None = None

    with DIAGNOSTIC_LOG_PATH.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue

            if not isinstance(entry, dict):
                continue

            if entry.get("event") == "clear":
                restored_stats = ScanStats()
                restored_history.clear()
                latest_valid = None
                continue

            scan_id = int(entry.get("scan_id") or 0)
            if scan_id > max_scan_id:
                max_scan_id = scan_id

            raw_snap, result_snap = _snapshot_paths(scan_id)
            has_snapshot = bool(
                scan_id > 0 and raw_snap.exists() and result_snap.exists()
            )
            normalized = _normalize_log_entry(entry, has_snapshot)
            _accumulate_stats(restored_stats, normalized)
            restored_history.appendleft(normalized)

            if normalized["decision"] in ("accept", "reject"):
                latest_valid = normalized

    with _state_lock:
        _state.scan_id = max_scan_id
        _state.stats = restored_stats
        _state.history = restored_history
        if latest_valid is not None:
            _state.last_updated = latest_valid["timestamp"]
            _state.last_updated_utc = latest_valid["timestamp_utc"]
            _state.status = latest_valid["decision"]
            _state.decision = latest_valid["decision"]
            _state.action = latest_valid["action"]
            _state.bottle_detected = latest_valid["bottle_detected"]
            _state.bottle_count = latest_valid["bottle_count"]
            _state.bottle_size = latest_valid["bottle_size"]
            _state.has_cap = latest_valid["has_cap"]
            _state.detection_type = latest_valid["detection_type"]
            _state.reject_reason = latest_valid["reject_reason"]
            _state.confidence = latest_valid["confidence"]
            _state.inference_ms = latest_valid["inference_ms"]
            _state.note = latest_valid["note"]


def _enforce_locked_port() -> None:
    args = sys.argv[1:]
    requested_port: str | None = None
    for idx, arg in enumerate(args):
        if arg.startswith("--port="):
            requested_port = arg.split("=", 1)[1].strip()
        elif arg == "--port" and idx + 1 < len(args):
            requested_port = args[idx + 1].strip()

    env_port = os.environ.get("UVICORN_PORT")
    for candidate in (requested_port, env_port):
        if candidate is not None and candidate != str(SERVER_PORT):
            raise RuntimeError(
                f"Server dikunci di port {SERVER_PORT}; port {candidate} tidak diizinkan."
            )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _enforce_locked_port()
    _restore_state_from_log()
    model = get_model()
    warmup_frame = np.zeros((64, 64, 3), dtype=np.uint8)
    with _inference_lock:
        model.predict(warmup_frame, conf=CONF_RAW, verbose=False)
    yield


class NoCacheStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store"
        return response


app = FastAPI(title="Lorenk Squad - RVM AI Engine (best.pt)", lifespan=lifespan)

mimetypes.add_type("text/css", ".css")
mimetypes.add_type("text/javascript", ".js")
app.mount("/static", NoCacheStaticFiles(directory=str(STATIC_DIR)), name="static")


class UploadResponse(BaseModel):
    timestamp: str
    bottle_detected: bool
    bottle_count: int
    bottle_size: str | None
    has_cap: bool
    detection_type: str
    decision: str
    action: str
    confidence: float
    reject_reason: str | None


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


def _record_esp_connection(esp_name: str, client_ip: str) -> None:
    now = datetime.now()
    with _state_lock:
        _state.esp.established = True
        _state.esp.name = esp_name
        _state.esp.ip = client_ip
        _state.esp.last_seen = now.strftime("%Y-%m-%d %H:%M:%S")
        _state.esp.last_seen_short = now.strftime("%H:%M:%S")
        _state.esp.request_count += 1


def _record_error_scan(
    source: str, client_ip: str, size_bytes: int, note: str
) -> None:
    now_local = datetime.now()
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    timestamp_full = now_local.strftime("%Y-%m-%d %H:%M:%S")
    time_short = now_local.strftime("%H:%M:%S")
    size_kb = round(size_bytes / 1024.0, 1)

    with _state_lock:
        _state.scan_id += 1
        scan_id = _state.scan_id
        entry = {
            "scan_id": scan_id,
            "timestamp": timestamp_full,
            "timestamp_utc": now_utc,
            "time_short": time_short,
            "source": source,
            "client_ip": client_ip,
            "status": "error",
            "decision": "error",
            "action": "reject_gate",
            "bottle_detected": False,
            "bottle_count": 0,
            "bottle_size": None,
            "has_cap": False,
            "detection_type": "none",
            "confidence": 0.0,
            "reject_reason": "invalid_jpeg",
            "inference_ms": 0.0,
            "size_kb": size_kb,
            "resolution": "-",
            "note": note,
            "has_snapshot": False,
        }
        _accumulate_stats(_state.stats, entry)
        _append_log_record({"event": "scan", **entry})
        _state.history.appendleft(entry)


def _extract_detections(results) -> tuple[list[dict], list[dict], list[dict]]:
    cap_candidates: list[dict] = []
    size_candidates: list[dict] = []
    raw_candidates: list[dict] = []

    for r in results:
        if r.boxes is None:
            continue
        names = r.names if isinstance(r.names, dict) else {}
        for box in r.boxes:
            cls = int(box.cls[0])
            conf = float(box.conf[0])
            label = str(names.get(cls, f"class_{cls}"))
            xyxy = tuple(float(v) for v in box.xyxy[0].tolist())
            item = {
                "label": label,
                "conf": conf,
                "xyxy": xyxy,
            }
            if conf >= CONF_RAW:
                raw_candidates.append(item)
            if label == CAP_CLASS and conf >= CONF_CAP_MIN:
                cap_candidates.append(item)
            elif label in SIZE_CLASSES and conf >= CONF_SIZE_MIN:
                size_candidates.append(item)

    cap_boxes = _deduplicate_boxes(cap_candidates, IOU_SAME_BOTTLE_THRESHOLD)
    size_boxes = _deduplicate_boxes(size_candidates, IOU_SAME_BOTTLE_THRESHOLD)
    return cap_boxes, size_boxes, raw_candidates


def _build_diagnostic_note(
    decision: str,
    reject_reason: str | None,
    bottle_size: str | None,
    bottle_count: int,
    confidence: float,
    raw_candidates: list[dict],
) -> str:
    if decision == "accept":
        return (
            f"ACCEPT (open_gate): Botol ukuran {bottle_size} "
            f"{confidence * 100:.1f}% (best.pt)"
        )

    if reject_reason == "cap_detected":
        size_part = f"Ukuran terdeteksi: {bottle_size}" if bottle_size else "Ukuran tidak terbaca"
        return f"REJECT (cap_detected): Tutup terdeteksi {confidence * 100:.1f}% | {size_part}"

    if reject_reason == "multiple_bottles_detected":
        return (
            f"REJECT (multiple_bottles_detected): Terdeteksi {bottle_count} botol "
            f"(maks. 1 botol per siklus)"
        )

    if reject_reason == "low_confidence_uncertain":
        return (
            f"REJECT (low_confidence_uncertain): Ukuran {bottle_size} "
            f"{confidence * 100:.1f}% < 85.0%"
        )

    if raw_candidates:
        top_raw = max(raw_candidates, key=lambda item: item["conf"])
        return (
            f"REJECT (no_bottle_detected): Kandidat lemah {top_raw['label']} "
            f"({top_raw['conf'] * 100:.1f}%)"
        )
    return "REJECT (no_bottle_detected): Tidak ada objek terdeteksi (>= 10%)"


def evaluasi_keputusan_rvm(
    cap_boxes: list[dict],
    size_boxes: list[dict],
    raw_candidates: list[dict],
    timestamp_utc: str,
) -> dict:
    bottle_count = max(len(size_boxes), len(cap_boxes))
    has_cap = len(cap_boxes) > 0

    if bottle_count == 0:
        decision = "reject"
        action = "reject_gate"
        bottle_detected = False
        bottle_size = None
        detection_type = "none"
        confidence = 0.0
        reject_reason = "no_bottle_detected"
    elif bottle_count > 1:
        decision = "reject"
        action = "reject_gate"
        bottle_detected = True
        bottle_size = size_boxes[0]["label"] if size_boxes else None
        detection_type = "best.pt"
        top_size_conf = size_boxes[0]["conf"] if size_boxes else 0.0
        top_cap_conf = cap_boxes[0]["conf"] if cap_boxes else 0.0
        confidence = round(max(top_size_conf, top_cap_conf), 4)
        reject_reason = "multiple_bottles_detected"
    elif has_cap:
        # Cap-First Rule: any TUTUP >= 0.25 rejects the bottle immediately.
        decision = "reject"
        action = "reject_gate"
        bottle_detected = True
        bottle_size = size_boxes[0]["label"] if size_boxes else None
        detection_type = "best.pt"
        confidence = round(cap_boxes[0]["conf"], 4)
        reject_reason = "cap_detected"
    else:
        top_size = size_boxes[0]
        bottle_detected = True
        bottle_size = top_size["label"]
        detection_type = "best.pt"
        confidence = round(top_size["conf"], 4)
        if top_size["conf"] >= CONF_ACCEPT_MIN:
            decision = "accept"
            action = "open_gate"
            reject_reason = None
        else:
            decision = "reject"
            action = "reject_gate"
            reject_reason = "low_confidence_uncertain"

    note = _build_diagnostic_note(
        decision=decision,
        reject_reason=reject_reason,
        bottle_size=bottle_size,
        bottle_count=bottle_count,
        confidence=confidence,
        raw_candidates=raw_candidates,
    )

    return {
        "timestamp": timestamp_utc,
        "bottle_detected": bottle_detected,
        "bottle_count": bottle_count,
        "bottle_size": bottle_size,
        "has_cap": has_cap,
        "detection_type": detection_type,
        "decision": decision,
        "action": action,
        "confidence": confidence,
        "reject_reason": reject_reason,
        "note": note,
    }


def _draw_labeled_box(
    canvas: np.ndarray,
    xyxy: tuple[float, float, float, float],
    text: str,
    color_bgr: tuple[int, int, int],
) -> None:
    h, w = canvas.shape[:2]
    x1, y1, x2, y2 = (
        max(0, min(w - 1, int(round(xyxy[0])))),
        max(0, min(h - 1, int(round(xyxy[1])))),
        max(0, min(w - 1, int(round(xyxy[2])))),
        max(0, min(h - 1, int(round(xyxy[3])))),
    )
    thickness = max(2, round(min(w, h) / 280))
    font_scale = max(0.48, min(0.95, min(w, h) / 720.0))
    font_thick = max(1, round(font_scale * 2))

    cv2.rectangle(canvas, (x1, y1), (x2, y2), color_bgr, thickness)
    (tw, th), baseline = cv2.getTextSize(
        text, cv2.FONT_HERSHEY_SIMPLEX, font_scale, font_thick
    )
    pad = 4
    box_h = th + baseline + pad * 2
    ly1 = max(0, y1 - box_h)
    ly2 = ly1 + box_h
    lx1 = max(0, min(w - (tw + pad * 2), x1))
    lx2 = min(w, lx1 + tw + pad * 2)

    cv2.rectangle(canvas, (lx1, ly1), (lx2, ly2), color_bgr, -1)
    cv2.putText(
        canvas,
        text,
        (lx1 + pad, ly2 - baseline - pad),
        cv2.FONT_HERSHEY_SIMPLEX,
        font_scale,
        (255, 255, 255),
        font_thick,
        cv2.LINE_AA,
    )


def _draw_annotations(
    image: np.ndarray,
    size_boxes: list[dict],
    cap_boxes: list[dict],
) -> np.ndarray:
    canvas = image.copy()

    for box in size_boxes:
        is_accept = box["conf"] >= CONF_ACCEPT_MIN
        color = (74, 163, 22) if is_accept else (6, 119, 217)  # Green or Amber (BGR)
        suffix = "" if is_accept else " (<85%)"
        _draw_labeled_box(
            canvas,
            box["xyxy"],
            f"{box['label']} {box['conf'] * 100:.1f}%{suffix}",
            color,
        )

    for cap in cap_boxes:
        _draw_labeled_box(
            canvas,
            cap["xyxy"],
            f"TUTUP {cap['conf'] * 100:.1f}%",
            (38, 38, 220),  # Red (BGR)
        )

    return canvas


def _run_inference(
    raw_bytes: bytes,
    image: np.ndarray,
    source: str,
    client_ip: str,
) -> tuple[UploadResponse, int, float]:
    height, width = image.shape[:2]
    resolution = f"{width}x{height}"
    size_kb = round(len(raw_bytes) / 1024.0, 1)

    print(
        f"\n[SERVER] Foto diterima dari {source} ({client_ip}, {resolution}, {size_kb} KB). Memproses best.pt..."
    )
    model = get_model()

    # Run inference in RAM before writing snapshot files or mutating state.
    with _inference_lock:
        t0 = time.perf_counter()
        results = model.predict(image, conf=CONF_RAW, verbose=False)
        inference_ms = (time.perf_counter() - t0) * 1000.0

    cap_boxes, size_boxes, raw_candidates = _extract_detections(results)

    now_local = datetime.now()
    timestamp_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    timestamp_local = now_local.strftime("%Y-%m-%d %H:%M:%S")
    time_short = now_local.strftime("%H:%M:%S")

    verdict = evaluasi_keputusan_rvm(
        cap_boxes=cap_boxes,
        size_boxes=size_boxes,
        raw_candidates=raw_candidates,
        timestamp_utc=timestamp_utc,
    )

    annotated_image = _draw_annotations(
        image=image,
        size_boxes=size_boxes,
        cap_boxes=cap_boxes,
    )
    encoded_ok, encoded_buf = cv2.imencode(".jpg", annotated_image)
    result_bytes = encoded_buf.tobytes() if encoded_ok else raw_bytes

    print(
        f"[AI RESULT] Decision: {verdict['decision']} ({verdict['action']}), "
        f"Size: {verdict['bottle_size']}, Cap: {verdict['has_cap']}, "
        f"Count: {verdict['bottle_count']}, Conf: {verdict['confidence'] * 100:.2f}%, "
        f"Time: {inference_ms:.1f} ms, Reason: {verdict['reject_reason']}"
    )

    with _state_lock:
        _state.scan_id += 1
        scan_id = _state.scan_id
        raw_snap_path, result_snap_path = _snapshot_paths(scan_id)

        if source == "ESP32-CAM":
            UPLOAD_PATH.write_bytes(raw_bytes)
            RESULT_PATH.write_bytes(result_bytes)
        raw_snap_path.write_bytes(raw_bytes)
        result_snap_path.write_bytes(result_bytes)

        _state.last_updated = timestamp_local
        _state.last_updated_utc = timestamp_utc
        _state.status = verdict["decision"]
        _state.decision = verdict["decision"]
        _state.action = verdict["action"]
        _state.bottle_detected = verdict["bottle_detected"]
        _state.bottle_count = verdict["bottle_count"]
        _state.bottle_size = verdict["bottle_size"]
        _state.has_cap = verdict["has_cap"]
        _state.detection_type = verdict["detection_type"]
        _state.reject_reason = verdict["reject_reason"]
        _state.confidence = verdict["confidence"]
        _state.inference_ms = round(inference_ms, 2)
        _state.note = verdict["note"]

        entry = {
            "scan_id": scan_id,
            "timestamp": timestamp_local,
            "timestamp_utc": timestamp_utc,
            "time_short": time_short,
            "source": source,
            "client_ip": client_ip,
            "status": verdict["decision"],
            "decision": verdict["decision"],
            "action": verdict["action"],
            "bottle_detected": verdict["bottle_detected"],
            "bottle_count": verdict["bottle_count"],
            "bottle_size": verdict["bottle_size"],
            "has_cap": verdict["has_cap"],
            "detection_type": verdict["detection_type"],
            "confidence": verdict["confidence"],
            "reject_reason": verdict["reject_reason"],
            "inference_ms": round(inference_ms, 2),
            "size_kb": size_kb,
            "resolution": resolution,
            "note": verdict["note"],
            "has_snapshot": True,
        }
        _accumulate_stats(_state.stats, entry)
        _append_log_record({"event": "scan", **entry})
        _state.history.appendleft(entry)

    payload = UploadResponse(
        timestamp=verdict["timestamp"],
        bottle_detected=verdict["bottle_detected"],
        bottle_count=verdict["bottle_count"],
        bottle_size=verdict["bottle_size"],
        has_cap=verdict["has_cap"],
        detection_type=verdict["detection_type"],
        decision=verdict["decision"],
        action=verdict["action"],
        confidence=verdict["confidence"],
        reject_reason=verdict["reject_reason"],
    )
    return payload, scan_id, round(inference_ms, 2)


@app.post("/upload", response_model=UploadResponse)
async def receive_image(request: Request, response: Response):
    source, client_ip = _detect_source(request)
    if source == "ESP32-CAM":
        _record_esp_connection(_extract_esp_name(request), client_ip)

    body = await request.body()
    if not body:
        _record_error_scan(source, client_ip, 0, "Payload gambar kosong")
        raise HTTPException(status_code=400, detail="Payload gambar kosong.")

    np_buffer = np.frombuffer(body, dtype=np.uint8)
    image = cv2.imdecode(np_buffer, cv2.IMREAD_COLOR)
    if image is None:
        _record_error_scan(source, client_ip, len(body), "Payload bukan gambar JPEG valid")
        raise HTTPException(status_code=400, detail="Payload bukan gambar valid.")

    payload, scan_id, inference_ms = await run_in_threadpool(
        _run_inference, body, image, source, client_ip
    )
    response.headers["X-Scan-Id"] = str(scan_id)
    response.headers["X-Inference-Ms"] = f"{inference_ms:.2f}"
    return payload


@app.get("/", response_class=HTMLResponse)
async def dashboard():
    if not DASHBOARD_PATH.exists():
        raise HTTPException(status_code=404, detail="Halaman dashboard tidak ditemukan.")
    return HTMLResponse(
        content=DASHBOARD_PATH.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/status")
async def get_status():
    with _state_lock:
        history_list = list(_state.history)
        valid_count = _state.stats.accept_count + _state.stats.reject_count
        accept_rate_pct = (
            round((_state.stats.accept_count / valid_count) * 100.0, 1)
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

        esp_scans = [
            item for item in history_list if item.get("source") == "ESP32-CAM"
        ]
        esp_latest = esp_scans[0] if esp_scans else None
        esp_latest_valid = next(
            (item for item in esp_scans if item.get("decision") in ("accept", "reject")),
            None,
        )
        esp_error_count = sum(
            1 for item in esp_scans if item.get("decision") == "error"
        )

        return {
            "scan_id": _state.scan_id,
            "last_updated": _state.last_updated,
            "last_updated_utc": _state.last_updated_utc,
            "status": _state.status,
            "decision": _state.decision,
            "action": _state.action,
            "bottle_detected": _state.bottle_detected,
            "bottle_count": _state.bottle_count,
            "bottle_size": _state.bottle_size,
            "has_cap": _state.has_cap,
            "detection_type": _state.detection_type,
            "reject_reason": _state.reject_reason,
            "confidence": _state.confidence,
            "inference_ms": _state.inference_ms,
            "note": _state.note,
            "has_result_image": RESULT_PATH.exists(),
            "has_raw_image": UPLOAD_PATH.exists(),
            "engine": {
                "model": MODEL_PATH.name,
                "classes": ["S", "M", "L", "XL", "TUTUP"],
                "thresholds": {
                    "raw": CONF_RAW,
                    "cap_min": CONF_CAP_MIN,
                    "size_min": CONF_SIZE_MIN,
                    "accept_min": CONF_ACCEPT_MIN,
                },
            },
            "stats": {
                "total_scans": _state.stats.total_scans,
                "accept_count": _state.stats.accept_count,
                "reject_count": _state.stats.reject_count,
                "error_count": _state.stats.error_count,
                "cap_reject_count": _state.stats.cap_reject_count,
                "multi_reject_count": _state.stats.multi_reject_count,
                "low_conf_reject_count": _state.stats.low_conf_reject_count,
                "no_bottle_count": _state.stats.no_bottle_count,
                "accept_rate_pct": accept_rate_pct,
                "avg_inference_ms": avg_inference_ms,
                "size_counts": dict(_state.stats.size_counts),
            },
            "esp": {
                "established": _state.esp.established,
                "name": _state.esp.name,
                "ip": _state.esp.ip,
                "last_seen": _state.esp.last_seen,
                "last_seen_short": _state.esp.last_seen_short,
                "request_count": _state.esp.request_count,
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


@app.delete("/api/history")
async def clear_history():
    with _state_lock:
        _state.stats = ScanStats()
        _state.history.clear()
        _append_log_record(
            {
                "event": "clear",
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    return {"status": "cleared"}


def _load_all_scan_records() -> list[dict]:
    if not DIAGNOSTIC_LOG_PATH.exists():
        return []
    records: list[dict] = []
    with DIAGNOSTIC_LOG_PATH.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict) or entry.get("event") == "clear":
                continue
            scan_id = int(entry.get("scan_id") or 0)
            raw_snap, result_snap = _snapshot_paths(scan_id)
            has_snapshot = bool(
                scan_id > 0 and raw_snap.exists() and result_snap.exists()
            )
            records.append(_normalize_log_entry(entry, has_snapshot))
    return records


@app.get("/api/history/export")
async def export_history_csv(scope: str = "active"):
    if scope == "all":
        with _state_lock:
            rows = _load_all_scan_records()
    else:
        with _state_lock:
            rows = list(reversed(_state.history))

    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(
        [
            "Scan ID",
            "Waktu Lokal",
            "Timestamp UTC",
            "Sumber",
            "IP Pengirim",
            "Decision",
            "Action",
            "Ukuran Botol",
            "Jumlah Botol",
            "Tutup Terdeteksi",
            "Model Deteksi",
            "Confidence (%)",
            "Reject Reason",
            "Inference Time (ms)",
            "Resolusi",
            "Ukuran File (KB)",
            "Diagnostik",
        ]
    )

    for item in rows:
        decision = item.get("decision", "reject")
        is_error = decision == "error"
        conf_val = "" if is_error else f"{float(item.get('confidence', 0.0)) * 100:.2f}"
        ms_val = "" if is_error else f"{float(item.get('inference_ms', 0.0)):.2f}"
        writer.writerow(
            [
                item.get("scan_id", ""),
                item.get("timestamp", ""),
                item.get("timestamp_utc", ""),
                item.get("source", ""),
                item.get("client_ip", ""),
                decision,
                item.get("action", ""),
                item.get("bottle_size") or "-",
                item.get("bottle_count", 0),
                "Ya" if item.get("has_cap") else "Tidak",
                item.get("detection_type", "none"),
                conf_val,
                item.get("reject_reason") or "-",
                ms_val,
                item.get("resolution", "-"),
                f"{float(item.get('size_kb', 0.0)):.1f}",
                item.get("note", "-"),
            ]
        )

    filename = f"diagnostic_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return Response(
        content=output.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/history/{scan_id}/image/raw")
async def get_history_raw_image(scan_id: int):
    raw_path, _ = _snapshot_paths(scan_id)
    if not raw_path.exists():
        raise HTTPException(status_code=404, detail="Snapshot foto asli tidak ditemukan.")
    return FileResponse(
        raw_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/history/{scan_id}/image/result")
async def get_history_result_image(scan_id: int):
    _, result_path = _snapshot_paths(scan_id)
    if not result_path.exists():
        raise HTTPException(status_code=404, detail="Snapshot hasil deteksi tidak ditemukan.")
    return FileResponse(
        result_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


def _detect_primary_ip() -> str | None:
    for probe in ("8.8.8.8", "192.168.1.1", "10.255.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(0.3)
                sock.connect((probe, 80))
                ip = sock.getsockname()[0]
            addr = ipaddress.IPv4Address(ip)
            if not addr.is_loopback and not addr.is_unspecified:
                return ip
        except OSError:
            continue
    return None


def _classify_ipv4(ip: str) -> tuple[str, int]:
    addr = ipaddress.IPv4Address(ip)
    if addr.is_link_local:
        return "Link-Local", 2
    if addr.is_private:
        return "LAN", 0
    return "Lainnya", 1


def _detect_network_info(port: int, browser_host: str | None) -> dict:
    hostname = socket.gethostname()
    primary_ip = _detect_primary_ip()

    raw_ips: set[str] = set()
    if primary_ip:
        raw_ips.add(primary_ip)

    try:
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            candidate = info[4][0]
            try:
                addr = ipaddress.IPv4Address(candidate)
            except ipaddress.AddressValueError:
                continue
            if not addr.is_loopback and not addr.is_unspecified:
                raw_ips.add(candidate)
    except OSError:
        pass

    sorted_ips = sorted(
        raw_ips,
        key=lambda ip: (
            0 if ip == primary_ip else 1,
            _classify_ipv4(ip)[1],
            ip,
        ),
    )

    if not primary_ip and sorted_ips:
        primary_ip = sorted_ips[0]

    addresses = [
        {
            "ip": ip,
            "scope": _classify_ipv4(ip)[0],
            "is_primary": ip == primary_ip,
            "upload_url": f"http://{ip}:{port}/upload",
        }
        for ip in sorted_ips
    ]

    upload_url = f"http://{primary_ip}:{port}/upload" if primary_ip else None
    esp_snippet = f'String serverName = "{upload_url}";' if upload_url else None

    return {
        "hostname": hostname,
        "browser_host": browser_host,
        "port": port,
        "primary_ip": primary_ip,
        "upload_url": upload_url,
        "esp_snippet": esp_snippet,
        "addresses": addresses,
    }


@app.get("/api/network")
async def get_network_info(request: Request):
    return _detect_network_info(port=SERVER_PORT, browser_host=request.url.hostname)


@app.get("/api/image/result")
async def get_result_image():
    if not RESULT_PATH.exists():
        raise HTTPException(status_code=404, detail="Gambar hasil belum tersedia.")
    return FileResponse(
        RESULT_PATH,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/image/raw")
async def get_raw_image():
    if not UPLOAD_PATH.exists():
        raise HTTPException(status_code=404, detail="Gambar raw belum tersedia.")
    return FileResponse(
        UPLOAD_PATH,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=SERVER_HOST, port=SERVER_PORT)
