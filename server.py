from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
import csv
import io
import ipaddress
import json
import mimetypes
from pathlib import Path
import socket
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
MODEL_PATH = BASE_DIR / "yolov8n.pt"

CONFIDENCE_THRESHOLD = 0.6
DIAGNOSTIC_CONF_THRESHOLD = 0.25
BOTTLE_CLASS_ID = 39  # COCO class 39 = bottle

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
RESULT_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)
SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class ScanStats:
    total_scans: int = 0
    bottle_count: int = 0
    non_bottle_count: int = 0
    error_count: int = 0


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
    status: str = "waiting"
    is_bottle: bool = False
    detected_item: str = "Belum ada"
    confidence: float = 0.0
    threshold: float = CONFIDENCE_THRESHOLD
    inference_ms: float = 0.0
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
            _model = YOLO(str(MODEL_PATH))
        return _model


def _append_log_record(record: dict) -> None:
    DIAGNOSTIC_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with DIAGNOSTIC_LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def _snapshot_paths(scan_id: int) -> tuple[Path, Path]:
    return (
        SNAPSHOT_DIR / f"scan_{scan_id}_raw.jpg",
        SNAPSHOT_DIR / f"scan_{scan_id}_result.jpg",
    )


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

            status = entry.get("status", "failed")
            restored_stats.total_scans += 1
            if status == "success":
                restored_stats.bottle_count += 1
            elif status == "error":
                restored_stats.error_count += 1
            else:
                restored_stats.non_bottle_count += 1

            raw_snap, result_snap = _snapshot_paths(scan_id)
            has_snapshot = bool(
                scan_id > 0 and raw_snap.exists() and result_snap.exists()
            )

            normalized = {
                "scan_id": scan_id,
                "timestamp": entry.get("timestamp", "-"),
                "time_short": entry.get("time_short")
                or str(entry.get("timestamp", "-"))[-8:],
                "source": entry.get("source", "API / Lainnya"),
                "client_ip": entry.get("client_ip", "-"),
                "status": status,
                "detected_item": entry.get("detected_item", "Tidak ada"),
                "is_bottle": bool(entry.get("is_bottle", False)),
                "confidence": float(entry.get("confidence", 0.0)),
                "inference_ms": float(entry.get("inference_ms", 0.0)),
                "size_kb": float(entry.get("size_kb", 0.0)),
                "resolution": entry.get("resolution", "-"),
                "note": entry.get("note", "-"),
                "has_snapshot": has_snapshot,
            }
            restored_history.appendleft(normalized)
            if status in ("success", "failed"):
                latest_valid = normalized

    with _state_lock:
        _state.scan_id = max_scan_id
        _state.stats = restored_stats
        _state.history = restored_history
        if latest_valid is not None:
            _state.last_updated = latest_valid["timestamp"]
            _state.status = latest_valid["status"]
            _state.is_bottle = latest_valid["is_bottle"]
            _state.detected_item = latest_valid["detected_item"]
            _state.confidence = latest_valid["confidence"]
            _state.inference_ms = latest_valid["inference_ms"]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _restore_state_from_log()
    get_model()
    yield


app = FastAPI(title="Lorenk Squad - YOLO Diagnostic Tools", lifespan=lifespan)

mimetypes.add_type("text/css", ".css")
mimetypes.add_type("text/javascript", ".js")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class UploadResponse(BaseModel):
    status: str
    is_bottle: bool
    confidence: float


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
    now = datetime.now()
    timestamp_full = now.strftime("%Y-%m-%d %H:%M:%S")
    time_short = now.strftime("%H:%M:%S")
    size_kb = round(size_bytes / 1024.0, 1)

    with _state_lock:
        _state.scan_id += 1
        scan_id = _state.scan_id
        _state.stats.total_scans += 1
        _state.stats.error_count += 1

        entry = {
            "scan_id": scan_id,
            "timestamp": timestamp_full,
            "time_short": time_short,
            "source": source,
            "client_ip": client_ip,
            "status": "error",
            "detected_item": "Error JPEG",
            "is_bottle": False,
            "confidence": 0.0,
            "inference_ms": 0.0,
            "size_kb": size_kb,
            "resolution": "-",
            "note": note,
            "has_snapshot": False,
        }
        _append_log_record({"event": "scan", **entry})
        _state.history.appendleft(entry)


def _build_diagnostic_note(
    highest_bottle_pass: float,
    total_boxes_pass: int,
    highest_bottle_below: float,
    other_objects: list[tuple[float, str]],
) -> str:
    if highest_bottle_pass > 0:
        return (
            f"Botol {highest_bottle_pass * 100:.1f}% "
            f"({total_boxes_pass} objek >= 60%)"
        )
    if highest_bottle_below > 0:
        return f"Botol di bawah threshold ({highest_bottle_below * 100:.1f}% < 60%)"
    if other_objects:
        seen_names: set[str] = set()
        top_items: list[str] = []
        for conf, name in sorted(other_objects, key=lambda item: item[0], reverse=True):
            if name in seen_names:
                continue
            seen_names.add(name)
            top_items.append(f"{name} ({conf * 100:.1f}%)")
            if len(top_items) == 2:
                break
        return f"Objek lain: {', '.join(top_items)}"
    return "Tidak ada objek terdeteksi (>= 25%)"


def _run_inference(
    raw_bytes: bytes,
    image: np.ndarray,
    source: str,
    client_ip: str,
) -> UploadResponse:
    height, width = image.shape[:2]
    resolution = f"{width}x{height}"
    size_kb = round(len(raw_bytes) / 1024.0, 1)

    print(
        f"\n[SERVER] Foto diterima dari {source} ({client_ip}, {resolution}, {size_kb} KB). Memproses dengan AI..."
    )
    model = get_model()

    # 1. Inferensi YOLO dan plot bounding box sepenuhnya di RAM sebelum menyentuh file disk
    with _inference_lock:
        start_time = time.perf_counter()
        results = model.predict(image, conf=DIAGNOSTIC_CONF_THRESHOLD, verbose=False)
        inference_ms = (time.perf_counter() - start_time) * 1000.0

    highest_bottle_pass = 0.0
    highest_bottle_below = 0.0
    total_boxes_pass = 0
    other_objects: list[tuple[float, str]] = []
    annotated_image = image

    for r in results:
        if r.boxes is None:
            annotated_image = r.plot()
            continue

        mask = r.boxes.conf >= CONFIDENCE_THRESHOLD
        annotated_image = r[mask].plot()

        names = r.names if isinstance(r.names, dict) else {}
        for box in r.boxes:
            cls = int(box.cls[0])
            conf = float(box.conf[0])
            label = str(names.get(cls, f"class_{cls}"))

            if conf >= CONFIDENCE_THRESHOLD:
                total_boxes_pass += 1

            if cls == BOTTLE_CLASS_ID:
                if conf >= CONFIDENCE_THRESHOLD and conf > highest_bottle_pass:
                    highest_bottle_pass = conf
                elif conf < CONFIDENCE_THRESHOLD and conf > highest_bottle_below:
                    highest_bottle_below = conf
            else:
                other_objects.append((conf, label))

    is_bottle = highest_bottle_pass >= CONFIDENCE_THRESHOLD
    detected_item = "Botol Plastik" if is_bottle else "Tidak ada"
    highest_conf = highest_bottle_pass if is_bottle else 0.0
    status = "success" if is_bottle else "failed"
    note = _build_diagnostic_note(
        highest_bottle_pass=highest_bottle_pass,
        total_boxes_pass=total_boxes_pass,
        highest_bottle_below=highest_bottle_below,
        other_objects=other_objects,
    )

    encoded_ok, encoded_buf = cv2.imencode(".jpg", annotated_image)
    result_bytes = encoded_buf.tobytes() if encoded_ok else raw_bytes

    print(
        f"[AI RESULT] Status: {detected_item}, "
        f"Confidence: {highest_conf * 100:.2f}%, Time: {inference_ms:.1f} ms, Note: {note}"
    )

    now = datetime.now()
    timestamp_full = now.strftime("%Y-%m-%d %H:%M:%S")
    time_short = now.strftime("%H:%M:%S")

    # 2. Simpan kedua jenis gambar, tulis log persisten, dan perbarui state setelah YOLO selesai
    with _state_lock:
        _state.scan_id += 1
        scan_id = _state.scan_id
        raw_snap_path, result_snap_path = _snapshot_paths(scan_id)

        UPLOAD_PATH.write_bytes(raw_bytes)
        raw_snap_path.write_bytes(raw_bytes)
        RESULT_PATH.write_bytes(result_bytes)
        result_snap_path.write_bytes(result_bytes)

        _state.last_updated = timestamp_full
        _state.status = status
        _state.is_bottle = is_bottle
        _state.detected_item = detected_item
        _state.confidence = highest_conf
        _state.inference_ms = round(inference_ms, 2)
        _state.stats.total_scans += 1
        if is_bottle:
            _state.stats.bottle_count += 1
        else:
            _state.stats.non_bottle_count += 1

        entry = {
            "scan_id": scan_id,
            "timestamp": timestamp_full,
            "time_short": time_short,
            "source": source,
            "client_ip": client_ip,
            "status": status,
            "detected_item": detected_item,
            "is_bottle": is_bottle,
            "confidence": highest_conf,
            "inference_ms": round(inference_ms, 2),
            "size_kb": size_kb,
            "resolution": resolution,
            "note": note,
            "has_snapshot": True,
        }
        _append_log_record({"event": "scan", **entry})
        _state.history.appendleft(entry)

    return UploadResponse(status=status, is_bottle=is_bottle, confidence=highest_conf)


@app.post("/upload", response_model=UploadResponse)
async def receive_image(request: Request):
    source, client_ip = _detect_source(request)
    if source == "ESP32-CAM":
        _record_esp_connection(_extract_esp_name(request), client_ip)

    # 1. Terima raw bytes JPEG dari ESP32-CAM atau Manual Check
    body = await request.body()
    if not body:
        _record_error_scan(source, client_ip, 0, "Payload gambar kosong")
        raise HTTPException(status_code=400, detail="Payload gambar kosong.")

    np_buffer = np.frombuffer(body, dtype=np.uint8)
    image = cv2.imdecode(np_buffer, cv2.IMREAD_COLOR)
    if image is None:
        _record_error_scan(source, client_ip, len(body), "Payload bukan gambar JPEG valid")
        raise HTTPException(status_code=400, detail="Payload bukan gambar valid.")

    # 2. Jalankan inferensi AI dulu, lalu simpan kedua gambar & log di threadpool
    return await run_in_threadpool(_run_inference, body, image, source, client_ip)


@app.get("/", response_class=HTMLResponse)
async def dashboard():
    if not DASHBOARD_PATH.exists():
        raise HTTPException(status_code=404, detail="Halaman dashboard tidak ditemukan.")
    return HTMLResponse(content=DASHBOARD_PATH.read_text(encoding="utf-8"))


@app.get("/api/status")
async def get_status():
    with _state_lock:
        history_list = list(_state.history)
        valid_count = _state.stats.bottle_count + _state.stats.non_bottle_count
        bottle_rate_pct = (
            round((_state.stats.bottle_count / valid_count) * 100.0, 1)
            if valid_count > 0
            else 0.0
        )
        inference_samples = [
            float(item.get("inference_ms") or 0.0)
            for item in history_list
            if item.get("status") in ("success", "failed")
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
        esp_error_count = sum(
            1 for item in esp_scans if item.get("status") == "error"
        )

        return {
            "scan_id": _state.scan_id,
            "last_updated": _state.last_updated,
            "status": _state.status,
            "is_bottle": _state.is_bottle,
            "detected_item": _state.detected_item,
            "confidence": _state.confidence,
            "threshold": _state.threshold,
            "inference_ms": _state.inference_ms,
            "has_result_image": RESULT_PATH.exists(),
            "has_raw_image": UPLOAD_PATH.exists(),
            "engine": {
                "model": MODEL_PATH.name,
                "threshold": CONFIDENCE_THRESHOLD,
                "diagnostic_threshold": DIAGNOSTIC_CONF_THRESHOLD,
                "bottle_class_id": BOTTLE_CLASS_ID,
            },
            "stats": {
                "total_scans": _state.stats.total_scans,
                "bottle_count": _state.stats.bottle_count,
                "non_bottle_count": _state.stats.non_bottle_count,
                "error_count": _state.stats.error_count,
                "bottle_rate_pct": bottle_rate_pct,
                "avg_inference_ms": avg_inference_ms,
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
                "last_confidence": esp_latest.get("confidence") if esp_latest else None,
                "last_note": esp_latest.get("note") if esp_latest else None,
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
            records.append(entry)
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
            "Waktu",
            "Sumber",
            "IP Pengirim",
            "Status",
            "Hasil Deteksi",
            "Confidence (%)",
            "Inference Time (ms)",
            "Resolusi",
            "Ukuran (KB)",
            "Diagnostik YOLO",
        ]
    )

    for item in rows:
        status = item.get("status", "failed")
        is_error = status == "error"
        hasil_label = (
            "Botol Plastik"
            if status == "success"
            else ("Error JPEG" if is_error else "Bukan Botol")
        )
        conf_val = "" if is_error else f"{float(item.get('confidence', 0.0)) * 100:.2f}"
        ms_val = "" if is_error else f"{float(item.get('inference_ms', 0.0)):.2f}"
        writer.writerow(
            [
                item.get("scan_id", ""),
                item.get("timestamp", ""),
                item.get("source", ""),
                item.get("client_ip", ""),
                status,
                hasil_label,
                conf_val,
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
    port = request.url.port or (443 if request.url.scheme == "https" else 80)
    return _detect_network_info(port=port, browser_host=request.url.hostname)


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
