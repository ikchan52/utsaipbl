from datetime import datetime
import math
import time

import cv2
import numpy as np
from ultralytics import YOLO

from app.config import (
    CAP_CLASS,
    CONF_RAW,
    GREEN_CLASS,
    IOU_SAME_BOTTLE_THRESHOLD,
    IS_DEV,
    MODEL_PATH,
    RESULT_PATH,
    SIZE_CLASSES,
    UPLOAD_PATH,
)
from app.services.ai_settings import load_ai_settings
from app.services.logging_store import append_log_record, snapshot_paths
from app.services.queue_store import (
    build_yolo_boxes,
    determine_auto_queue_reason,
    load_queue_settings,
    upsert_queue_item,
)
from app.state import accumulate_stats, inference_lock, model_lock, state, state_lock

_model: YOLO | None = None


def get_model() -> YOLO:
    global _model
    with model_lock:
        if _model is None:
            if not MODEL_PATH.exists():
                raise FileNotFoundError(f"Model tidak ditemukan: {MODEL_PATH}")
            _model = YOLO(str(MODEL_PATH))
        return _model


def warmup_model() -> None:
    model = get_model()
    warmup_frame = np.zeros((64, 64, 3), dtype=np.uint8)
    with inference_lock:
        model.predict(warmup_frame, conf=CONF_RAW, verbose=False)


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
    ordered = sorted(boxes, key=lambda item: item["conf"], reverse=True)
    kept: list[dict] = []
    for candidate in ordered:
        if all(
            _compute_iou(candidate["xyxy"], existing["xyxy"]) < iou_thresh
            for existing in kept
        ):
            kept.append(candidate)
    return kept


def _extract_detections(
    results,
    thresholds: dict,
) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    conf_raw = float(thresholds["conf_raw"])
    conf_cap_min = float(thresholds["conf_cap_min"])
    conf_green_min = float(thresholds["conf_green_min"])
    conf_size_min = float(thresholds["conf_size_min"])

    cap_candidates: list[dict] = []
    green_candidates: list[dict] = []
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
            xywhn = tuple(float(v) for v in box.xywhn[0].tolist())
            item = {
                "cls": cls,
                "label": label,
                "conf": conf,
                "xyxy": xyxy,
                "xywhn": xywhn,
            }
            if conf >= conf_raw:
                raw_candidates.append(item)
            if label == CAP_CLASS and conf >= conf_cap_min:
                cap_candidates.append(item)
            elif label == GREEN_CLASS and conf >= conf_green_min:
                green_candidates.append(item)
            elif label in SIZE_CLASSES and conf >= conf_size_min:
                size_candidates.append(item)

    cap_boxes = _deduplicate_boxes(cap_candidates, IOU_SAME_BOTTLE_THRESHOLD)
    green_boxes = _deduplicate_boxes(green_candidates, IOU_SAME_BOTTLE_THRESHOLD)
    size_boxes = _deduplicate_boxes(size_candidates, IOU_SAME_BOTTLE_THRESHOLD)
    return cap_boxes, green_boxes, size_boxes, raw_candidates


def _build_diagnostic_note(
    decision: str,
    reject_reason: str | None,
    bottle_size: str | None,
    bottle_count: int,
    confidence: float,
    raw_candidates: list[dict],
    accept_min: float = 0.85,
) -> str:
    if decision == "accept":
        return (
            f"ACCEPT (open_gate): Botol ukuran {bottle_size} "
            f"{confidence * 100:.1f}% (best.pt)"
        )
    if reject_reason == "cap_detected":
        size_part = f"Ukuran terdeteksi: {bottle_size}" if bottle_size else "Ukuran tidak terbaca"
        return f"REJECT (cap_detected): Tutup terdeteksi {confidence * 100:.1f}% | {size_part}"
    if reject_reason == "green_bottle_detected":
        return f"REJECT (green_bottle_detected): Botol hijau terdeteksi {confidence * 100:.1f}%"
    if reject_reason == "multiple_bottles_detected":
        return (
            f"REJECT (multiple_bottles_detected): Terdeteksi {bottle_count} botol "
            f"(maks. 1 botol per siklus)"
        )
    if reject_reason == "low_confidence_uncertain":
        return (
            f"REJECT (low_confidence_uncertain): Ukuran {bottle_size} "
            f"{confidence * 100:.1f}% < {accept_min * 100:.1f}%"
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
    green_boxes: list[dict],
    size_boxes: list[dict],
    raw_candidates: list[dict],
    timestamp_utc: str,
    accept_min: float = 0.85,
) -> dict:
    bottle_count = max(len(size_boxes), len(cap_boxes), len(green_boxes))
    has_cap = len(cap_boxes) > 0
    has_green = len(green_boxes) > 0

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
        top_green_conf = green_boxes[0]["conf"] if green_boxes else 0.0
        confidence = round(max(top_size_conf, top_cap_conf, top_green_conf), 4)
        reject_reason = "multiple_bottles_detected"
    elif has_cap:
        decision = "reject"
        action = "reject_gate"
        bottle_detected = True
        bottle_size = size_boxes[0]["label"] if size_boxes else None
        detection_type = "best.pt"
        confidence = round(cap_boxes[0]["conf"], 4)
        reject_reason = "cap_detected"
    elif has_green:
        decision = "reject"
        action = "reject_gate"
        bottle_detected = True
        bottle_size = size_boxes[0]["label"] if size_boxes else None
        detection_type = "best.pt"
        confidence = round(green_boxes[0]["conf"], 4)
        reject_reason = "green_bottle_detected"
    else:
        top_size = size_boxes[0]
        bottle_detected = True
        bottle_size = top_size["label"]
        detection_type = "best.pt"
        confidence = round(top_size["conf"], 4)
        if top_size["conf"] >= accept_min:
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
        accept_min=accept_min,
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


_BOTTLE_RADIUS_CM = {
    "S": 2.9,
    "M": 3.3,
    "L": 3.7,
    "XL": 4.4,
}
_DEFAULT_BOTTLE_RADIUS_CM = 3.3


def _estimate_box_cm(
    xyxy: tuple[float, float, float, float],
    img_width: int,
    cam_distance_cm: float,
    cam_fov_deg: float,
    bottle_size: str | None = None,
    radius_map: dict[str, float] | None = None,
) -> tuple[float, float] | None:
    if cam_distance_cm <= 0.0 or img_width <= 0:
        return None
    radii = radius_map or _BOTTLE_RADIUS_CM
    radius_cm = radii.get(bottle_size or "", radii.get("M", _DEFAULT_BOTTLE_RADIUS_CM))
    effective_dist_cm = max(1.0, cam_distance_cm - radius_cm)
    half_fov_rad = math.radians(cam_fov_deg / 2.0)
    frame_width_cm = 2.0 * effective_dist_cm * math.tan(half_fov_rad)
    cm_per_px = frame_width_cm / float(img_width)
    w_px = max(0.0, xyxy[2] - xyxy[0])
    h_px = max(0.0, xyxy[3] - xyxy[1])
    length_cm = round(max(w_px, h_px) * cm_per_px, 1)
    width_cm = round(min(w_px, h_px) * cm_per_px, 1)
    return length_cm, width_cm


def _draw_annotations(
    image: np.ndarray,
    size_boxes: list[dict],
    cap_boxes: list[dict],
    green_boxes: list[dict],
    accept_min: float = 0.85,
    cam_distance_cm: float = 0.0,
    cam_fov_deg: float = 56.0,
    bottle_size: str | None = None,
    radius_map: dict[str, float] | None = None,
) -> np.ndarray:
    canvas = image.copy()
    img_w = canvas.shape[1]

    def _dim_suffix(box: dict, size_hint: str | None = None) -> str:
        est = _estimate_box_cm(box["xyxy"], img_w, cam_distance_cm, cam_fov_deg, size_hint, radius_map)
        if not est:
            return ""
        return f" ~{est[0]:.1f}x{est[1]:.1f}cm"

    for box in size_boxes:
        is_accept = box["conf"] >= accept_min
        color = (74, 163, 22) if is_accept else (6, 119, 217)
        suffix = "" if is_accept else f" (<{int(round(accept_min * 100))}%)"
        _draw_labeled_box(
            canvas,
            box["xyxy"],
            f"{box['label']} {box['conf'] * 100:.1f}%{suffix}{_dim_suffix(box, box['label'])}",
            color,
        )

    for green in green_boxes:
        _draw_labeled_box(
            canvas,
            green["xyxy"],
            f"HIJAU {green['conf'] * 100:.1f}%{_dim_suffix(green, bottle_size)}",
            (133, 160, 22),
        )

    for cap in cap_boxes:
        _draw_labeled_box(
            canvas,
            cap["xyxy"],
            f"TUTUP {cap['conf'] * 100:.1f}%{_dim_suffix(cap, bottle_size)}",
            (38, 38, 220),
        )

    return canvas


def run_inference(
    raw_bytes: bytes,
    image: np.ndarray,
    source: str,
    client_ip: str,
) -> tuple[dict, int, float]:
    height, width = image.shape[:2]
    resolution = f"{width}x{height}"
    size_kb = round(len(raw_bytes) / 1024.0, 1)

    if IS_DEV:
        print(
            f"\n[SERVER] Foto diterima dari {source} ({client_ip}, {resolution}, {size_kb} KB). Memproses best.pt..."
        )
    model = get_model()
    thresholds = load_ai_settings()
    conf_raw = float(thresholds["conf_raw"])
    accept_min = float(thresholds["conf_accept_min"])
    cam_distance_cm = float(thresholds.get("cam_distance_cm", 0.0))
    cam_fov_deg = float(thresholds.get("cam_fov_deg", 56.0))
    radius_map = {
        "S": float(thresholds.get("radius_s_cm", _BOTTLE_RADIUS_CM["S"])),
        "M": float(thresholds.get("radius_m_cm", _BOTTLE_RADIUS_CM["M"])),
        "L": float(thresholds.get("radius_l_cm", _BOTTLE_RADIUS_CM["L"])),
        "XL": float(thresholds.get("radius_xl_cm", _BOTTLE_RADIUS_CM["XL"])),
    }

    with inference_lock:
        t0 = time.perf_counter()
        results = model.predict(image, conf=conf_raw, verbose=False)
        inference_ms = (time.perf_counter() - t0) * 1000.0

    cap_boxes, green_boxes, size_boxes, raw_candidates = _extract_detections(results, thresholds)

    now_local = datetime.now().astimezone()
    timestamp_iso = now_local.isoformat(timespec="seconds")
    timestamp_local = now_local.strftime("%Y-%m-%d %H:%M:%S")
    time_short = now_local.strftime("%H:%M:%S")

    verdict = evaluasi_keputusan_rvm(
        cap_boxes=cap_boxes,
        green_boxes=green_boxes,
        size_boxes=size_boxes,
        raw_candidates=raw_candidates,
        timestamp_utc=timestamp_iso,
        accept_min=accept_min,
    )

    est_dim_cm: str | None = None
    est_length_cm: float | None = None
    est_width_cm: float | None = None
    primary_box = (
        size_boxes[0]
        if size_boxes
        else (green_boxes[0] if green_boxes else (cap_boxes[0] if cap_boxes else None))
    )
    if primary_box and cam_distance_cm > 0.0:
        est = _estimate_box_cm(
            primary_box["xyxy"],
            width,
            cam_distance_cm,
            cam_fov_deg,
            verdict["bottle_size"],
            radius_map,
        )
        if est:
            est_length_cm, est_width_cm = est
            est_dim_cm = f"{est_length_cm:.1f}x{est_width_cm:.1f}"
            verdict["note"] = f"{verdict['note']} | Est: ~{est_dim_cm} cm"

    annotated_image = _draw_annotations(
        image=image,
        size_boxes=size_boxes,
        cap_boxes=cap_boxes,
        green_boxes=green_boxes,
        accept_min=accept_min,
        cam_distance_cm=cam_distance_cm,
        cam_fov_deg=cam_fov_deg,
        bottle_size=verdict["bottle_size"],
        radius_map=radius_map,
    )
    encoded_ok, encoded_buf = cv2.imencode(".jpg", annotated_image)
    result_bytes = encoded_buf.tobytes() if encoded_ok else raw_bytes

    print(
        f"[AI] {verdict['decision']} ({verdict['action']}) | "
        f"Size={verdict['bottle_size']} Cap={verdict['has_cap']} "
        f"Conf={verdict['confidence'] * 100:.2f}% Time={inference_ms:.1f}ms "
        f"Reason={verdict['reject_reason']}"
    )

    payload = {
        "timestamp": verdict["timestamp"],
        "bottle_detected": verdict["bottle_detected"],
        "bottle_count": verdict["bottle_count"],
        "bottle_size": verdict["bottle_size"],
        "has_cap": verdict["has_cap"],
        "detection_type": verdict["detection_type"],
        "decision": verdict["decision"],
        "action": verdict["action"],
        "confidence": verdict["confidence"],
        "reject_reason": verdict["reject_reason"],
        "est_length_cm": est_length_cm,
        "est_width_cm": est_width_cm,
    }

    with state_lock:
        state.scan_id += 1
        scan_id = state.scan_id
        raw_snap_path, result_snap_path = snapshot_paths(scan_id)

        if source == "ESP32-CAM":
            UPLOAD_PATH.write_bytes(raw_bytes)
            RESULT_PATH.write_bytes(result_bytes)
        raw_snap_path.write_bytes(raw_bytes)
        result_snap_path.write_bytes(result_bytes)

        state.last_updated = timestamp_local
        state.last_updated_utc = timestamp_iso
        state.status = verdict["decision"]
        state.decision = verdict["decision"]
        state.action = verdict["action"]
        state.bottle_detected = verdict["bottle_detected"]
        state.bottle_count = verdict["bottle_count"]
        state.bottle_size = verdict["bottle_size"]
        state.has_cap = verdict["has_cap"]
        state.detection_type = verdict["detection_type"]
        state.reject_reason = verdict["reject_reason"]
        state.confidence = verdict["confidence"]
        state.inference_ms = round(inference_ms, 2)
        state.note = verdict["note"]

        entry = {
            "scan_id": scan_id,
            "timestamp": timestamp_local,
            "timestamp_utc": timestamp_iso,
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
            "est_dim_cm": est_dim_cm,
            "est_length_cm": est_length_cm,
            "est_width_cm": est_width_cm,
            "response_json": payload,
            "note": verdict["note"],
            "has_snapshot": True,
        }
        accumulate_stats(state.stats, entry)
        append_log_record({"event": "scan", **entry})
        state.history.appendleft(entry)

    yolo_boxes = build_yolo_boxes(cap_boxes, green_boxes, size_boxes)
    queue_settings = load_queue_settings()
    auto_reason = determine_auto_queue_reason(entry, queue_settings)
    if auto_reason is not None:
        upsert_queue_item(entry, reason_queued=auto_reason, yolo_boxes=yolo_boxes)

    return payload, scan_id, round(inference_ms, 2)
