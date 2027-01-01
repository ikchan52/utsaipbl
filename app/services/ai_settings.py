import json
import threading

from app.config import (
    CONF_ACCEPT_MIN,
    CONF_CAP_MIN,
    CONF_GREEN_MIN,
    CONF_RAW,
    CONF_SIZE_MIN,
    LOG_DIR,
)

AI_SETTINGS_PATH = LOG_DIR / "ai_settings.json"
_settings_lock = threading.Lock()

DEFAULT_AI_SETTINGS = {
    "conf_raw": CONF_RAW,
    "conf_cap_min": CONF_CAP_MIN,
    "conf_green_min": CONF_GREEN_MIN,
    "conf_size_min": CONF_SIZE_MIN,
    "conf_accept_min": CONF_ACCEPT_MIN,
    "cam_distance_cm": 25.0,
    "cam_fov_deg": 56.0,
    "radius_s_cm": 2.9,
    "radius_m_cm": 3.3,
    "radius_l_cm": 3.7,
    "radius_xl_cm": 4.4,
    "flash_brightness": 60,
    "roi_top_pct": 0,
}


def _clamp_float(val, fallback: float, min_val: float, max_val: float, decimals: int = 2) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return fallback
    if num < min_val:
        return min_val
    if num > max_val:
        return max_val
    return round(num, decimals)


def _clamp_conf(val, fallback: float, min_val: float = 0.05, max_val: float = 0.99) -> float:
    return _clamp_float(val, fallback, min_val, max_val, 2)


def _normalize_settings(raw: dict | None) -> dict:
    src = raw if isinstance(raw, dict) else {}
    return {
        "conf_raw": _clamp_conf(src.get("conf_raw"), DEFAULT_AI_SETTINGS["conf_raw"], 0.05, 0.50),
        "conf_cap_min": _clamp_conf(src.get("conf_cap_min"), DEFAULT_AI_SETTINGS["conf_cap_min"], 0.05, 0.99),
        "conf_green_min": _clamp_conf(src.get("conf_green_min"), DEFAULT_AI_SETTINGS["conf_green_min"], 0.05, 0.99),
        "conf_size_min": _clamp_conf(src.get("conf_size_min"), DEFAULT_AI_SETTINGS["conf_size_min"], 0.05, 0.99),
        "conf_accept_min": _clamp_conf(src.get("conf_accept_min"), DEFAULT_AI_SETTINGS["conf_accept_min"], 0.10, 0.99),
        "cam_distance_cm": _clamp_float(src.get("cam_distance_cm"), DEFAULT_AI_SETTINGS["cam_distance_cm"], 0.0, 300.0, 1),
        "cam_fov_deg": _clamp_float(src.get("cam_fov_deg"), DEFAULT_AI_SETTINGS["cam_fov_deg"], 20.0, 120.0, 1),
        "radius_s_cm": _clamp_float(src.get("radius_s_cm"), DEFAULT_AI_SETTINGS["radius_s_cm"], 0.0, 20.0, 1),
        "radius_m_cm": _clamp_float(src.get("radius_m_cm"), DEFAULT_AI_SETTINGS["radius_m_cm"], 0.0, 20.0, 1),
        "radius_l_cm": _clamp_float(src.get("radius_l_cm"), DEFAULT_AI_SETTINGS["radius_l_cm"], 0.0, 20.0, 1),
        "radius_xl_cm": _clamp_float(src.get("radius_xl_cm"), DEFAULT_AI_SETTINGS["radius_xl_cm"], 0.0, 20.0, 1),
        "flash_brightness": int(_clamp_float(src.get("flash_brightness"), DEFAULT_AI_SETTINGS["flash_brightness"], 0.0, 255.0, 0)),
        "roi_top_pct": int(_clamp_float(src.get("roi_top_pct"), DEFAULT_AI_SETTINGS["roi_top_pct"], 0.0, 60.0, 0)),
    }


def load_ai_settings() -> dict:
    with _settings_lock:
        if not AI_SETTINGS_PATH.exists():
            return dict(DEFAULT_AI_SETTINGS)
        try:
            data = json.loads(AI_SETTINGS_PATH.read_text(encoding="utf-8-sig"))
            return _normalize_settings(data)
        except (OSError, json.JSONDecodeError):
            return dict(DEFAULT_AI_SETTINGS)


def save_ai_settings(settings: dict) -> dict:
    clean = _normalize_settings(settings)
    with _settings_lock:
        AI_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        AI_SETTINGS_PATH.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    return clean


def reset_ai_settings() -> dict:
    return save_ai_settings(dict(DEFAULT_AI_SETTINGS))
