from pathlib import Path
import os
import sys

BASE_DIR = Path(__file__).resolve().parent.parent
UPLOAD_DIR = BASE_DIR / "uploads"
RESULT_DIR = BASE_DIR / "results"
STATIC_DIR = BASE_DIR / "static"
LOG_DIR = BASE_DIR / "logs"
SNAPSHOT_DIR = LOG_DIR / "snapshots"

UPLOAD_PATH = UPLOAD_DIR / "esp32cam_image.jpg"
RESULT_PATH = RESULT_DIR / "cek_esp32cam_image.jpg"
DASHBOARD_PATH = STATIC_DIR / "dashboard.html"
DIAGNOSTIC_LOG_PATH = LOG_DIR / "diagnostic.jsonl"
QUEUE_LOG_PATH = LOG_DIR / "annotation_queue.json"
QUEUE_SETTINGS_PATH = LOG_DIR / "queue_settings.json"
MODEL_PATH = BASE_DIR / "best.pt"
ENV_FILE_PATH = BASE_DIR / ".env"


def _load_dotenv_file(path: Path) -> None:
    if not path.exists():
        return
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


_load_dotenv_file(ENV_FILE_PATH)

# Environment mode: "dev" or "prod"
RVM_ENV = os.environ.get("RVM_ENV", "prod").strip().lower()
if RVM_ENV not in ("dev", "prod"):
    RVM_ENV = "prod"

IS_DEV = RVM_ENV == "dev"

# Docs remain enabled in both dev and prod by default
ENABLE_DOCS = os.environ.get("ENABLE_DOCS", "true").strip().lower() in ("1", "true", "yes", "on")

# Static cache policy: no-store in dev, light cache in prod
STATIC_CACHE_CONTROL = "no-store" if IS_DEV else "public, max-age=3600"

SERVER_HOST = os.environ.get("SERVER_HOST", "0.0.0.0")
SERVER_PORT = 8000

# Optional Label Studio API integration
LABEL_STUDIO_URL = os.environ.get("LABEL_STUDIO_URL", "").strip().rstrip("/")
LABEL_STUDIO_PROJECT_ID = os.environ.get("LABEL_STUDIO_PROJECT_ID", "").strip()
LABEL_STUDIO_API_TOKEN = os.environ.get("LABEL_STUDIO_API_TOKEN", "").strip()
LABEL_STUDIO_FROM_NAME = os.environ.get("LABEL_STUDIO_FROM_NAME", "label").strip() or "label"
LABEL_STUDIO_TO_NAME = os.environ.get("LABEL_STUDIO_TO_NAME", "image").strip() or "image"
LABEL_STUDIO_CONFIGURED = bool(
    LABEL_STUDIO_URL and LABEL_STUDIO_PROJECT_ID and LABEL_STUDIO_API_TOKEN
)

# Optional path to existing raw images folder so export sequence numbers avoid collisions
_raw_dir_env = os.environ.get("DATASET_RAW_DIR", "").strip()
if _raw_dir_env:
    _raw_dir_path = Path(_raw_dir_env)
    DATASET_RAW_DIR = _raw_dir_path if _raw_dir_path.is_absolute() else (BASE_DIR / _raw_dir_path).resolve()
else:
    DATASET_RAW_DIR = (BASE_DIR.parent / "pbl-aiengine-training" / "datasets" / "raw" / "images").resolve()

# Asymmetric thresholding for best.pt RVM 6-class model
CONF_RAW = 0.10
CONF_CAP_MIN = 0.25
CONF_GREEN_MIN = 0.25
CONF_SIZE_MIN = 0.30
CONF_ACCEPT_MIN = 0.85

SIZE_CLASSES = {"S", "M", "L", "XL"}
CAP_CLASS = "TUTUP"
GREEN_CLASS = "HIJAU"
QUEUE_CLASSES = ["HIJAU", "L", "M", "S", "TUTUP", "XL"]
QUEUE_VALID_STATUSES = {"pending", "exported", "skipped"}
IOU_SAME_BOTTLE_THRESHOLD = 0.40

DEFAULT_QUEUE_SETTINGS = {
    "auto_queue_esp": True,
    "auto_queue_uncertain": True,
    "auto_queue_green": True,
}

REJECT_REASON_LABELS = {
    "no_bottle_detected": "Tidak ada botol terdeteksi",
    "multiple_bottles_detected": "Lebih dari satu botol terdeteksi",
    "cap_detected": "Tutup botol terdeteksi",
    "green_bottle_detected": "Botol hijau terdeteksi",
    "low_confidence_uncertain": "Confidence di bawah 85%",
    "invalid_jpeg": "Payload bukan gambar valid",
    "legacy_failed": "Ditolak (scan model lama)",
}

for _dir in (UPLOAD_DIR, RESULT_DIR, STATIC_DIR, LOG_DIR, SNAPSHOT_DIR):
    _dir.mkdir(parents=True, exist_ok=True)


def enforce_locked_port() -> None:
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
