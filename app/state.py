from collections import deque
from dataclasses import dataclass, field
import threading


@dataclass
class ScanStats:
    total_scans: int = 0
    accept_count: int = 0
    reject_count: int = 0
    error_count: int = 0
    cap_reject_count: int = 0
    green_reject_count: int = 0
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
    last_seen_ts: float | None = None
    rssi: int | None = None
    request_count: int = 0
    pending_command: str | None = None
    command_requested_at: str | None = None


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


model_lock = threading.Lock()
inference_lock = threading.Lock()
state_lock = threading.Lock()
queue_lock = threading.Lock()
state = AppState()


def accumulate_stats(stats: ScanStats, entry: dict) -> None:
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
        elif reason == "green_bottle_detected":
            stats.green_reject_count += 1
        elif reason == "multiple_bottles_detected":
            stats.multi_reject_count += 1
        elif reason == "low_confidence_uncertain":
            stats.low_conf_reject_count += 1
        elif reason == "no_bottle_detected":
            stats.no_bottle_count += 1

    size = entry.get("bottle_size")
    if size in stats.size_counts:
        stats.size_counts[size] += 1
