from collections import deque
import csv
from datetime import datetime, timezone
import io
import json
from pathlib import Path

from app.config import DIAGNOSTIC_LOG_PATH, SNAPSHOT_DIR
from app.state import ScanStats, accumulate_stats, state, state_lock


def snapshot_paths(scan_id: int) -> tuple[Path, Path]:
    return (
        SNAPSHOT_DIR / f"scan_{scan_id}_raw.jpg",
        SNAPSHOT_DIR / f"scan_{scan_id}_result.jpg",
    )


def append_log_record(record: dict) -> None:
    DIAGNOSTIC_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with DIAGNOSTIC_LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def normalize_log_entry(entry: dict, has_snapshot: bool) -> dict:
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
        "est_dim_cm": entry.get("est_dim_cm"),
        "est_length_cm": entry.get("est_length_cm"),
        "est_width_cm": entry.get("est_width_cm"),
        "response_json": entry.get("response_json") if isinstance(entry.get("response_json"), dict) else {
            "timestamp": entry.get("timestamp_utc") or entry.get("timestamp", "-"),
            "bottle_detected": bottle_detected,
            "bottle_count": bottle_count,
            "bottle_size": entry.get("bottle_size"),
            "has_cap": bool(entry.get("has_cap", False)),
            "detection_type": detection_type,
            "decision": decision,
            "action": action,
            "confidence": float(entry.get("confidence", 0.0)),
            "reject_reason": reject_reason,
            "est_length_cm": entry.get("est_length_cm"),
            "est_width_cm": entry.get("est_width_cm"),
        },
        "note": entry.get("note", "-"),
        "has_snapshot": has_snapshot,
    }


def restore_state_from_log() -> None:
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

            if entry.get("event") == "delete":
                target_id = int(entry.get("scan_id") or 0)
                if target_id > 0:
                    restored_history = deque(
                        it for it in restored_history if int(it.get("scan_id") or 0) != target_id
                    )
                    restored_stats = ScanStats()
                    latest_valid = None
                    for it in reversed(restored_history):
                        accumulate_stats(restored_stats, it)
                        if it["decision"] in ("accept", "reject"):
                            latest_valid = it
                continue

            scan_id = int(entry.get("scan_id") or 0)
            if scan_id > max_scan_id:
                max_scan_id = scan_id

            raw_snap, result_snap = snapshot_paths(scan_id)
            has_snapshot = bool(scan_id > 0 and raw_snap.exists() and result_snap.exists())
            normalized = normalize_log_entry(entry, has_snapshot)
            accumulate_stats(restored_stats, normalized)
            restored_history.appendleft(normalized)

            if normalized["decision"] in ("accept", "reject"):
                latest_valid = normalized

    with state_lock:
        state.scan_id = max_scan_id
        state.stats = restored_stats
        state.history = restored_history
        if latest_valid is not None:
            state.last_updated = latest_valid["timestamp"]
            state.last_updated_utc = latest_valid["timestamp_utc"]
            state.status = latest_valid["decision"]
            state.decision = latest_valid["decision"]
            state.action = latest_valid["action"]
            state.bottle_detected = latest_valid["bottle_detected"]
            state.bottle_count = latest_valid["bottle_count"]
            state.bottle_size = latest_valid["bottle_size"]
            state.has_cap = latest_valid["has_cap"]
            state.detection_type = latest_valid["detection_type"]
            state.reject_reason = latest_valid["reject_reason"]
            state.confidence = latest_valid["confidence"]
            state.inference_ms = latest_valid["inference_ms"]
            state.note = latest_valid["note"]


def delete_scan_from_history(scan_id: int) -> bool:
    with state_lock:
        before_len = len(state.history)
        remaining = deque(it for it in state.history if int(it.get("scan_id") or 0) != scan_id)
        if len(remaining) == before_len:
            return False

        state.history = remaining
        rebuilt_stats = ScanStats()
        latest_valid = None
        for it in reversed(state.history):
            accumulate_stats(rebuilt_stats, it)
            if it.get("decision") in ("accept", "reject"):
                latest_valid = it
        state.stats = rebuilt_stats

        if latest_valid is not None:
            state.last_updated = latest_valid["timestamp"]
            state.last_updated_utc = latest_valid["timestamp_utc"]
            state.status = latest_valid["decision"]
            state.decision = latest_valid["decision"]
            state.action = latest_valid["action"]
            state.bottle_detected = latest_valid["bottle_detected"]
            state.bottle_count = latest_valid["bottle_count"]
            state.bottle_size = latest_valid["bottle_size"]
            state.has_cap = latest_valid["has_cap"]
            state.detection_type = latest_valid["detection_type"]
            state.reject_reason = latest_valid["reject_reason"]
            state.confidence = latest_valid["confidence"]
            state.inference_ms = latest_valid["inference_ms"]
            state.note = latest_valid["note"]
        else:
            state.last_updated = None
            state.last_updated_utc = None
            state.status = "waiting"
            state.decision = "waiting"
            state.action = None
            state.bottle_detected = False
            state.bottle_count = 0
            state.bottle_size = None
            state.has_cap = False
            state.detection_type = "none"
            state.reject_reason = None
            state.confidence = 0.0
            state.inference_ms = 0.0
            state.note = "Belum ada scan pada sesi ini."

        append_log_record(
            {
                "event": "delete",
                "scan_id": scan_id,
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    return True


def record_error_scan(source: str, client_ip: str, size_bytes: int, note: str) -> None:
    now_local = datetime.now()
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    timestamp_full = now_local.strftime("%Y-%m-%d %H:%M:%S")
    time_short = now_local.strftime("%H:%M:%S")
    size_kb = round(size_bytes / 1024.0, 1)

    with state_lock:
        state.scan_id += 1
        scan_id = state.scan_id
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
        accumulate_stats(state.stats, entry)
        append_log_record({"event": "scan", **entry})
        state.history.appendleft(entry)


def load_all_scan_records() -> list[dict]:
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
            raw_snap, result_snap = snapshot_paths(scan_id)
            has_snapshot = bool(scan_id > 0 and raw_snap.exists() and result_snap.exists())
            records.append(normalize_log_entry(entry, has_snapshot))
    return records


def find_scan_entry(scan_id: int) -> dict | None:
    with state_lock:
        for item in state.history:
            if int(item.get("scan_id") or 0) == scan_id:
                return dict(item)
    for item in load_all_scan_records():
        if int(item.get("scan_id") or 0) == scan_id:
            return item
    return None


def build_history_csv(rows: list[dict]) -> bytes:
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

    return output.getvalue().encode("utf-8")
