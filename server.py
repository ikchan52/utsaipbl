from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
import ipaddress
import socket
import threading
import time

import cv2
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse
import numpy as np
from pydantic import BaseModel
from ultralytics import YOLO

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
RESULT_DIR = BASE_DIR / "results"
STATIC_DIR = BASE_DIR / "static"

UPLOAD_PATH = UPLOAD_DIR / "esp32cam_image.jpg"
RESULT_PATH = RESULT_DIR / "cek_esp32cam_image.jpg"
DASHBOARD_PATH = STATIC_DIR / "dashboard.html"
MODEL_PATH = BASE_DIR / "yolov8n.pt"

CONFIDENCE_THRESHOLD = 0.6
BOTTLE_CLASS_ID = 39  # COCO class 39 = bottle

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
RESULT_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class ScanStats:
    total_scans: int = 0
    bottle_count: int = 0
    non_bottle_count: int = 0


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
    history: deque[dict] = field(default_factory=lambda: deque(maxlen=10))


_model: YOLO | None = None
_model_lock = threading.Lock()
_state_lock = threading.Lock()
_state = AppState()


def get_model() -> YOLO:
    global _model
    with _model_lock:
        if _model is None:
            _model = YOLO(str(MODEL_PATH))
        return _model


@asynccontextmanager
async def lifespan(_app: FastAPI):
    get_model()
    yield


app = FastAPI(title="PBL AI Engine", lifespan=lifespan)


class UploadResponse(BaseModel):
    status: str
    is_bottle: bool
    confidence: float


def _run_inference(raw_bytes: bytes, image: np.ndarray) -> UploadResponse:
    # Simpan raw bytes ke uploads/esp32cam_image.jpg untuk inspeksi/preview
    UPLOAD_PATH.write_bytes(raw_bytes)

    print("\n[SERVER] Foto diterima! Memproses dengan AI...")
    model = get_model()

    start_time = time.perf_counter()
    results = model.predict(image, conf=CONFIDENCE_THRESHOLD)
    inference_ms = (time.perf_counter() - start_time) * 1000.0

    detected_item = "Tidak ada"
    highest_conf = 0.0

    for r in results:
        im_array = r.plot()
        cv2.imwrite(str(RESULT_PATH), im_array)
        if r.boxes is None:
            continue
        for box in r.boxes:
            cls = int(box.cls[0])
            conf = float(box.conf[0])

            # Cek botol (COCO class 39)
            if cls == BOTTLE_CLASS_ID and conf > highest_conf:
                detected_item = "Botol Plastik"
                highest_conf = conf

    is_bottle = detected_item == "Botol Plastik"
    status = "success" if is_bottle else "failed"

    print(
        f"[AI RESULT] Status: {detected_item}, "
        f"Confidence: {highest_conf * 100:.2f}%, Time: {inference_ms:.1f} ms"
    )

    now = datetime.now()
    with _state_lock:
        _state.scan_id += 1
        scan_id = _state.scan_id
        _state.last_updated = now.strftime("%Y-%m-%d %H:%M:%S")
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
        _state.history.appendleft(
            {
                "scan_id": scan_id,
                "timestamp": now.strftime("%H:%M:%S"),
                "detected_item": detected_item,
                "is_bottle": is_bottle,
                "confidence": highest_conf,
                "inference_ms": round(inference_ms, 2),
            }
        )

    return UploadResponse(status=status, is_bottle=is_bottle, confidence=highest_conf)


@app.post("/upload", response_model=UploadResponse)
async def receive_image(request: Request):
    # 1. Terima raw bytes JPEG dari ESP32-CAM
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="Payload gambar kosong.")

    np_buffer = np.frombuffer(body, dtype=np.uint8)
    image = cv2.imdecode(np_buffer, cv2.IMREAD_COLOR)
    if image is None:
        raise HTTPException(status_code=400, detail="Payload bukan gambar valid.")

    # 2. Jalankan I/O dan inferensi AI di threadpool agar event loop tidak terblokir
    return await run_in_threadpool(_run_inference, body, image)


@app.get("/", response_class=HTMLResponse)
async def dashboard():
    if not DASHBOARD_PATH.exists():
        raise HTTPException(status_code=404, detail="Halaman dashboard tidak ditemukan.")
    return HTMLResponse(content=DASHBOARD_PATH.read_text(encoding="utf-8"))


@app.get("/api/status")
async def get_status():
    with _state_lock:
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
            "stats": {
                "total_scans": _state.stats.total_scans,
                "bottle_count": _state.stats.bottle_count,
                "non_bottle_count": _state.stats.non_bottle_count,
            },
            "history": list(_state.history),
        }


@app.delete("/api/history")
async def clear_history():
    with _state_lock:
        _state.stats = ScanStats()
        _state.history.clear()
    return {"status": "cleared"}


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
