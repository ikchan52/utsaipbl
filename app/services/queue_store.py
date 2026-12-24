from datetime import datetime
import io
import json
import zipfile

from app.config import (
    DEFAULT_QUEUE_SETTINGS,
    QUEUE_CLASSES,
    QUEUE_LOG_PATH,
    QUEUE_SETTINGS_PATH,
    QUEUE_VALID_STATUSES,
)
from app.services.logging_store import snapshot_paths
from app.state import queue_lock


def load_queue_settings() -> dict:
    if not QUEUE_SETTINGS_PATH.exists():
        return dict(DEFAULT_QUEUE_SETTINGS)
    try:
        data = json.loads(QUEUE_SETTINGS_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return dict(DEFAULT_QUEUE_SETTINGS)
        return {
            "auto_queue_esp": bool(data.get("auto_queue_esp", True)),
            "auto_queue_uncertain": bool(data.get("auto_queue_uncertain", True)),
            "auto_queue_green": bool(data.get("auto_queue_green", True)),
        }
    except (OSError, json.JSONDecodeError):
        return dict(DEFAULT_QUEUE_SETTINGS)


def save_queue_settings(settings: dict) -> dict:
    clean = {
        "auto_queue_esp": bool(settings.get("auto_queue_esp", True)),
        "auto_queue_uncertain": bool(settings.get("auto_queue_uncertain", True)),
        "auto_queue_green": bool(settings.get("auto_queue_green", True)),
    }
    QUEUE_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    QUEUE_SETTINGS_PATH.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    return clean


def load_queue_items() -> list[dict]:
    if not QUEUE_LOG_PATH.exists():
        return []
    try:
        data = json.loads(QUEUE_LOG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def save_queue_items(items: list[dict]) -> None:
    QUEUE_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    QUEUE_LOG_PATH.write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def queue_summary(items: list[dict]) -> dict:
    pending = sum(1 for it in items if it.get("status") == "pending")
    exported = sum(1 for it in items if it.get("status") == "exported")
    skipped = sum(1 for it in items if it.get("status") == "skipped")
    return {
        "total": len(items),
        "pending": pending,
        "exported": exported,
        "skipped": skipped,
    }


def queue_pending_count() -> int:
    with queue_lock:
        return sum(1 for item in load_queue_items() if item.get("status") == "pending")


def build_yolo_boxes(
    cap_boxes: list[dict],
    green_boxes: list[dict],
    size_boxes: list[dict],
) -> list[list[float]]:
    yolo_rows: list[list[float]] = []
    for box in [*cap_boxes, *green_boxes, *size_boxes]:
        xywhn = box.get("xywhn")
        cls_id = box.get("cls")
        if xywhn is None or cls_id is None:
            continue
        xc, yc, bw, bh = xywhn
        yolo_rows.append(
            [
                int(cls_id),
                round(float(xc), 6),
                round(float(yc), 6),
                round(float(bw), 6),
                round(float(bh), 6),
            ]
        )
    return yolo_rows


def determine_auto_queue_reason(entry: dict, settings: dict) -> str | None:
    if settings.get("auto_queue_green") and entry.get("reject_reason") == "green_bottle_detected":
        return "green"
    if settings.get("auto_queue_uncertain") and entry.get("reject_reason") == "low_confidence_uncertain":
        return "low_conf"
    if settings.get("auto_queue_esp") and entry.get("source") == "ESP32-CAM":
        return "esp_auto"
    return None


def upsert_queue_item(
    entry: dict,
    reason_queued: str,
    yolo_boxes: list[list[float]] | None = None,
    force_pending: bool = False,
) -> dict:
    scan_id = int(entry.get("scan_id") or 0)
    pred_label = (
        "TUTUP"
        if entry.get("reject_reason") == "cap_detected"
        else ("HIJAU" if entry.get("reject_reason") == "green_bottle_detected" else (entry.get("bottle_size") or "-"))
    )
    with queue_lock:
        items = load_queue_items()
        existing = next((it for it in items if int(it.get("scan_id") or 0) == scan_id), None)
        if existing is not None:
            if force_pending:
                existing["status"] = "pending"
                existing["reason_queued"] = reason_queued
                existing["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if yolo_boxes is not None:
                existing["yolo_boxes"] = yolo_boxes
            save_queue_items(items)
            return existing

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        new_item = {
            "scan_id": scan_id,
            "status": "pending",
            "reason_queued": reason_queued,
            "source": entry.get("source", "API / Lainnya"),
            "timestamp": entry.get("timestamp", now_str),
            "decision": entry.get("decision", "reject"),
            "reject_reason": entry.get("reject_reason"),
            "pred_label": pred_label,
            "pred_conf": round(float(entry.get("confidence") or 0.0), 4),
            "yolo_boxes": yolo_boxes or [],
            "queued_at": now_str,
            "updated_at": now_str,
        }
        items.insert(0, new_item)
        save_queue_items(items)
        return new_item


def build_pending_queue_zip(include_labels: bool = True) -> tuple[bytes, int] | None:
    with queue_lock:
        items = load_queue_items()
        pending_items = [it for it in items if it.get("status") == "pending"]
        exportable: list[dict] = []
        for it in pending_items:
            sid = int(it.get("scan_id") or 0)
            raw_snap, _ = snapshot_paths(sid)
            if raw_snap.exists():
                exportable.append(it)

        if not exportable:
            return None

        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("classes.txt", "\n".join(QUEUE_CLASSES) + "\n")
            for it in exportable:
                sid = int(it.get("scan_id") or 0)
                raw_snap, _ = snapshot_paths(sid)
                stem = f"scan_{sid}"
                zf.write(raw_snap, arcname=f"images/{stem}.jpg")
                if include_labels:
                    lines = [
                        f"{int(r[0])} {r[1]:.6f} {r[2]:.6f} {r[3]:.6f} {r[4]:.6f}"
                        for r in (it.get("yolo_boxes") or [])
                        if len(r) == 5
                    ]
                    zf.writestr(f"labels/{stem}.txt", "\n".join(lines) + ("\n" if lines else ""))

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        exported_ids = {int(it.get("scan_id") or 0) for it in exportable}
        for it in items:
            if int(it.get("scan_id") or 0) in exported_ids:
                it["status"] = "exported"
                it["updated_at"] = now_str
        save_queue_items(items)

    return zip_buf.getvalue(), len(exportable)


def is_valid_queue_status(status: str) -> bool:
    return status in QUEUE_VALID_STATUSES
