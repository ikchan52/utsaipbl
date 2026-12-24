from datetime import datetime
import io
import json
from pathlib import Path
import re
import zipfile

from app.config import (
    DATASET_RAW_DIR,
    DEFAULT_QUEUE_SETTINGS,
    QUEUE_CLASSES,
    QUEUE_LOG_PATH,
    QUEUE_SETTINGS_PATH,
    QUEUE_VALID_STATUSES,
    SIZE_CLASSES,
)
from app.services.logging_store import snapshot_paths
from app.state import queue_lock

CLASS_TO_ID = {name: idx for idx, name in enumerate(QUEUE_CLASSES)}
_SEQ_SUFFIX_RE = re.compile(r"^(.+)_(\d{3,})$")
_VALID_IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def sanitize_bottle_slug(raw_name: str | None) -> str:
    if not raw_name:
        return ""
    tokens = [tok for tok in re.split(r"[\s_]+", str(raw_name).strip()) if tok]
    parts: list[str] = []
    for tok in tokens:
        cleaned = re.sub(r"[^A-Za-z0-9-]+", "", tok).strip("-")
        if not cleaned:
            continue
        # Capitalize first letter while preserving inner caps & hyphens (e.g. Coca-Cola, UC1000Orange)
        parts.append(cleaned[0].upper() + cleaned[1:])
    return "".join(parts)[:40]


def normalize_volume_ml(raw_volume) -> int | None:
    if raw_volume is None or raw_volume == "":
        return None
    if isinstance(raw_volume, bool):
        return None
    text = re.sub(r"[^0-9]", "", str(raw_volume))
    if not text:
        return None
    val = int(text)
    return val if 1 <= val <= 10000 else None


def resolve_target_class(
    *,
    is_bg: bool,
    is_green: bool,
    is_capped: bool,
    size: str | None,
) -> str | None:
    # Priority: BG > HIJAU (even when capped) > TUTUP > size
    if is_bg:
        return None
    if is_green:
        return "HIJAU"
    if is_capped:
        return "TUTUP"
    if size and size.upper() in SIZE_CLASSES:
        return size.upper()
    return None


def build_base_stem(tag: dict) -> str:
    if tag.get("is_bg"):
        return "BG"
    prefix = tag.get("target_class") or "UNLABELED"
    slug = sanitize_bottle_slug(tag.get("bottle_name"))
    vol = normalize_volume_ml(tag.get("volume_ml"))

    parts = [prefix]
    if slug:
        parts.append(slug)
    if vol is not None:
        parts.append(f"{vol}ml")
    return "_".join(parts)


def collect_max_sequence_map(items: list[dict] | None = None) -> dict[str, int]:
    max_seq: dict[str, int] = {}

    def _register_stem(stem: str) -> None:
        clean = stem.split("__", 1)[1] if "__" in stem else stem
        match = _SEQ_SUFFIX_RE.match(clean)
        if not match:
            return
        base, num_str = match.group(1), match.group(2)
        num = int(num_str)
        if num > max_seq.get(base, 0):
            max_seq[base] = num

    if DATASET_RAW_DIR and Path(DATASET_RAW_DIR).exists():
        for p in Path(DATASET_RAW_DIR).iterdir():
            if p.is_file() and p.suffix.lower() in _VALID_IMG_EXTS:
                _register_stem(p.stem)

    if items:
        for it in items:
            if it.get("status") != "exported":
                continue
            tag = it.get("tag")
            if isinstance(tag, dict) and tag.get("export_stem"):
                _register_stem(str(tag["export_stem"]))

    return max_seq


def build_tag_dict(
    scan_id: int,
    *,
    bottle_name: str = "",
    volume_ml=None,
    size: str | None = None,
    is_green: bool = False,
    is_capped: bool = False,
    is_bg: bool = False,
    tagged: bool = False,
    export_stem: str | None = None,
) -> dict:
    norm_size = size.upper() if isinstance(size, str) and size.upper() in SIZE_CLASSES else None
    norm_vol = normalize_volume_ml(volume_ml)
    if is_bg:
        is_green = False
        is_capped = False
        norm_size = None
        norm_vol = None

    target_class = resolve_target_class(
        is_bg=is_bg,
        is_green=is_green,
        is_capped=is_capped,
        size=norm_size,
    )
    tag = {
        "bottle_name": str(bottle_name or "").strip()[:60],
        "volume_ml": norm_vol,
        "size": norm_size,
        "is_green": bool(is_green),
        "is_capped": bool(is_capped),
        "is_bg": bool(is_bg),
        "target_class": target_class,
        "tagged": bool(tagged),
    }
    tag["base_stem"] = build_base_stem(tag)
    tag["export_stem"] = export_stem or f"{tag['base_stem']}_scan{scan_id}"
    return tag


def default_tag_from_entry(entry: dict) -> dict:
    scan_id = int(entry.get("scan_id") or 0)
    reject_reason = entry.get("reject_reason")
    is_bg = reject_reason == "no_bottle_detected"
    is_green = reject_reason == "green_bottle_detected"
    is_capped = bool(entry.get("has_cap")) or reject_reason == "cap_detected"
    raw_size = entry.get("bottle_size")
    size = raw_size if isinstance(raw_size, str) and raw_size.upper() in SIZE_CLASSES else None
    return build_tag_dict(
        scan_id,
        bottle_name="",
        volume_ml=None,
        size=size,
        is_green=is_green,
        is_capped=is_capped,
        is_bg=is_bg,
        tagged=False,
    )


def ensure_item_tag(item: dict) -> dict:
    scan_id = int(item.get("scan_id") or 0)
    raw_tag = item.get("tag")
    if isinstance(raw_tag, dict):
        return build_tag_dict(
            scan_id,
            bottle_name=raw_tag.get("bottle_name", ""),
            volume_ml=raw_tag.get("volume_ml"),
            size=raw_tag.get("size"),
            is_green=bool(raw_tag.get("is_green")),
            is_capped=bool(raw_tag.get("is_capped")),
            is_bg=bool(raw_tag.get("is_bg")),
            tagged=bool(raw_tag.get("tagged")),
            export_stem=raw_tag.get("export_stem"),
        )
    return default_tag_from_entry(item)


def allocate_export_stems(exportable: list[dict], all_items: list[dict]) -> dict[int, str]:
    seq_map = collect_max_sequence_map(all_items)
    allocated: dict[int, str] = {}
    # Assign oldest-first so sequence numbers increase chronologically
    ordered = sorted(exportable, key=lambda it: int(it.get("scan_id") or 0))
    for it in ordered:
        sid = int(it.get("scan_id") or 0)
        tag = ensure_item_tag(it)
        base = tag["base_stem"]
        next_num = seq_map.get(base, 0) + 1
        seq_map[base] = next_num
        allocated[sid] = f"{base}_{next_num:03d}"
    return allocated


def apply_tag_to_boxes(yolo_boxes: list[list[float]], tag: dict) -> list[list[float]]:
    if tag.get("is_bg"):
        return []
    target_class = tag.get("target_class")
    if not target_class or target_class not in CLASS_TO_ID:
        return yolo_boxes or []
    target_id = CLASS_TO_ID[target_class]
    valid_boxes = [row for row in (yolo_boxes or []) if len(row) == 5]
    if not valid_boxes:
        return []
    if len(valid_boxes) == 1:
        _, xc, yc, bw, bh = valid_boxes[0]
        return [[target_id, xc, yc, bw, bh]]
    best = max(valid_boxes, key=lambda r: float(r[3]) * float(r[4]))
    _, xc, yc, bw, bh = best
    return [[target_id, xc, yc, bw, bh]]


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
            existing["tag"] = ensure_item_tag(existing)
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
            "tag": default_tag_from_entry(entry),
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

        allocated = allocate_export_stems(exportable, items)
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("classes.txt", "\n".join(QUEUE_CLASSES) + "\n")
            for it in exportable:
                sid = int(it.get("scan_id") or 0)
                raw_snap, _ = snapshot_paths(sid)
                tag = ensure_item_tag(it)
                stem = allocated[sid]
                zf.write(raw_snap, arcname=f"images/{stem}.jpg")
                if include_labels:
                    boxes = apply_tag_to_boxes(it.get("yolo_boxes") or [], tag)
                    lines = [
                        f"{int(r[0])} {r[1]:.6f} {r[2]:.6f} {r[3]:.6f} {r[4]:.6f}"
                        for r in boxes
                        if len(r) == 5
                    ]
                    zf.writestr(f"labels/{stem}.txt", "\n".join(lines) + ("\n" if lines else ""))

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for it in items:
            sid = int(it.get("scan_id") or 0)
            if sid in allocated:
                tag = ensure_item_tag(it)
                tag["export_stem"] = allocated[sid]
                it["tag"] = tag
                it["status"] = "exported"
                it["updated_at"] = now_str
        save_queue_items(items)

    return zip_buf.getvalue(), len(exportable)


def is_valid_queue_status(status: str) -> bool:
    return status in QUEUE_VALID_STATUSES
