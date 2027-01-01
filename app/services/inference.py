import re
import os
from concurrent.futures import ThreadPoolExecutor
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
CLAHE_CLIP_LIMIT = 3.0
CLAHE_CAP_MIN = 0.60
PASS2_CONSIST_MIN = 0.60
TRAY_RESOLUTIONS = {(800, 348), (800, 600)}
# Filter ROI area baki (buang deteksi di bagian atas frame 800x600 yang di luar papan hitam)
ENABLE_TRAY_ROI_FILTER = True
TRAY_ROI_CY_MIN_800x600 = 0.42
# (ratio_min, ratio_max, long_frac_min, long_frac_max)
TRAY_GEOM_BOUNDS = {
    "S": (1.80, 3.35, 0.42, 0.74),
    "M": (2.40, 3.40, 0.56, 0.85),
    "L": (2.25, 3.25, 0.62, 0.98),
    "XL": (2.55, 3.35, 0.85, 1.02),
}
ENABLE_FLIP_RESCUE = False
FLIP_RESCUE_P1_MIN = 0.60
FLIP_RESCUE_P2_MIN = 0.85
FLIP_RESCUE_CLAHE_BAKI_MIN = 0.50
GREEN_HSV_H_MIN = 38
GREEN_HSV_H_MAX = 80
GREEN_HSV_S_MIN = 55
GREEN_HSV_V_MIN = 45
GREEN_VERIFY_FULL_MIN = 45.0
GREEN_VERIFY_CORE_MIN = 35.0
ENABLE_GREEN_SIZE_RESCUE = False
GREEN_RESCUE_P1_MIN = 0.80
GREEN_RESCUE_P2_MIN = 0.60

# AI 2A (OpenCLIP Object Guard) & AI 2B (MobileNetV3-Small End-Pair Cap Guard)
ENABLE_CLIP_OBJECT_GUARD = True
CLIP_PAD_FRAC = 0.06
CLIP_FOREIGN_REJECT_MIN = 0.65
CLIP_BOTTLE_RESCUE_MIN = 0.80

ENABLE_CAP_CLF_GUARD = True
CAP_CLF_VETO_MIN = 0.50
CAP_CLF_RESCUE_MAX = 0.10

# Lapis 3 (Opsional Cloud VLM Fallback via .env, default nonaktif sampai VLM_ENABLED=true)
ENABLE_VLM_FALLBACK = True


def _call_clip_object_guard(
    image: np.ndarray,
    xyxy: tuple[float, float, float, float],
) -> tuple[dict | None, float]:
    if not ENABLE_CLIP_OBJECT_GUARD:
        return None, 0.0
    t0 = time.perf_counter()
    try:
        from app.services.clip_verifier import get_clip_verifier
        res = get_clip_verifier().verify_object(image, xyxy, pad_frac=CLIP_PAD_FRAC)
        return res, (time.perf_counter() - t0) * 1000.0
    except Exception as exc:
        print(f"[AI2-WARN] OpenCLIP Object Guard dilewati: {exc}")
        return None, (time.perf_counter() - t0) * 1000.0


def _call_cap_verifier(
    image: np.ndarray,
    xyxy: tuple[float, float, float, float],
) -> tuple[dict | None, float]:
    if not ENABLE_CAP_CLF_GUARD:
        return None, 0.0
    t0 = time.perf_counter()
    try:
        from app.services.cap_verifier import get_cap_verifier
        res = get_cap_verifier().verify_cap(image, xyxy)
        return res, (time.perf_counter() - t0) * 1000.0
    except Exception as exc:
        print(f"[AI2-WARN] Cap Classifier Guard dilewati: {exc}")
        return None, (time.perf_counter() - t0) * 1000.0


def _is_true_green_bottle(
    image: np.ndarray,
    xyxy: tuple[float, float, float, float],
) -> tuple[bool, float, float]:
    h, w = image.shape[:2]
    x1 = max(0, min(w - 1, int(round(xyxy[0]))))
    y1 = max(0, min(h - 1, int(round(xyxy[1]))))
    x2 = max(x1 + 1, min(w, int(round(xyxy[2]))))
    y2 = max(y1 + 1, min(h, int(round(xyxy[3]))))
    crop = image[y1:y2, x1:x2]
    if crop.size == 0 or crop.shape[0] < 3 or crop.shape[1] < 3:
        return True, 100.0, 100.0
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    mask = (
        (hsv[:, :, 0] >= GREEN_HSV_H_MIN)
        & (hsv[:, :, 0] <= GREEN_HSV_H_MAX)
        & (hsv[:, :, 1] >= GREEN_HSV_S_MIN)
        & (hsv[:, :, 2] >= GREEN_HSV_V_MIN)
    )
    ch, cw = mask.shape[:2]
    if cw >= ch:
        t1 = max(1, cw // 3)
        t2 = max(t1 + 1, (2 * cw) // 3)
        my1 = int(ch * 0.2)
        my2 = max(my1 + 1, int(ch * 0.8))
        core = mask[my1:my2, :]
        parts = (core[:, :t1], core[:, t1:t2], core[:, t2:])
    else:
        t1 = max(1, ch // 3)
        t2 = max(t1 + 1, (2 * ch) // 3)
        mx1 = int(cw * 0.2)
        mx2 = max(mx1 + 1, int(cw * 0.8))
        core = mask[:, mx1:mx2]
        parts = (core[:t1, :], core[t1:t2, :], core[t2:, :])
    core_ratios = [float(p.mean()) * 100.0 if p.size else 0.0 for p in parts]
    full_pct = float(mask.mean()) * 100.0 if mask.size else 0.0
    min_core_pct = min(core_ratios)
    is_green = (
        full_pct >= GREEN_VERIFY_FULL_MIN and min_core_pct >= GREEN_VERIFY_CORE_MIN
    )
    return is_green, full_pct, min_core_pct


ADJ_SIZE_MAP = {
    "S": {"M"},
    "M": {"S", "L"},
    "L": {"M", "XL"},
    "XL": {"L"},
}


def _estimate_size_from_long_frac(long_frac: float) -> str:
    if long_frac >= 0.85:
        return "XL"
    if long_frac >= 0.74:
        return "L"
    if long_frac >= 0.66:
        return "M"
    return "S"


def _apply_clahe(image: np.ndarray, clip_limit: float = CLAHE_CLIP_LIMIT) -> np.ndarray:
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    l_out = cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=(8, 8)).apply(l_ch)
    return cv2.cvtColor(cv2.merge((l_out, a_ch, b_ch)), cv2.COLOR_LAB2BGR)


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
    if ENABLE_CLIP_OBJECT_GUARD:
        try:
            from app.services.clip_verifier import get_clip_verifier
            get_clip_verifier()._ensure_loaded()
            print("[AI2] OpenCLIP Object Guard siap.")
        except Exception as exc:
            print(f"[AI2-WARN] Gagal warmup OpenCLIP Object Guard: {exc}")
    if ENABLE_CAP_CLF_GUARD:
        try:
            from app.services.cap_verifier import get_cap_verifier
            get_cap_verifier()._ensure_loaded()
            print("[AI2] Cap Classifier Guard (MobileNetV3-Small End-Pair) siap.")
        except Exception as exc:
            print(f"[AI2-WARN] Gagal warmup Cap Classifier Guard: {exc}")
    if ENABLE_VLM_FALLBACK:
        try:
            from app.services.vlm_fallback import get_vlm_status
            vs = get_vlm_status()
            if vs["configured"]:
                print(
                    f"[VLM] Cloud VLM Fallback siap ({vs['provider']}, mode={vs['mode']}, "
                    f"model={vs['model']}, timeout={vs['timeout_sec']:.1f}s)."
                )
            elif vs["enabled"]:
                print("[VLM-WARN] VLM_ENABLED=true tetapi VLM_API_KEY / VLM_MODEL belum lengkap di .env.")
            else:
                print("[VLM] Cloud VLM Fallback nonaktif (VLM_ENABLED=false).")
        except Exception as exc:
            print(f"[VLM-WARN] Gagal membaca status Cloud VLM: {exc}")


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


def _unflip_detections(boxes: list[dict], img_width: int) -> list[dict]:
    w = float(img_width)
    out: list[dict] = []
    for item in boxes:
        x1, y1, x2, y2 = item["xyxy"]
        cx, cy, bw, bh = item["xywhn"]
        out.append({
            **item,
            "xyxy": (max(0.0, w - x2), y1, min(w, w - x1), y2),
            "xywhn": (max(0.0, min(1.0, 1.0 - cx)), cy, bw, bh),
        })
    return out


def _filter_boxes_in_tray_roi(
    boxes: list[dict],
    img_w: int,
    img_h: int,
) -> list[dict]:
    if not ENABLE_TRAY_ROI_FILTER or (img_w, img_h) != (800, 600):
        return boxes
    return [b for b in boxes if float(b["xywhn"][1]) >= TRAY_ROI_CY_MIN_800x600]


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
            elif label == GREEN_CLASS and conf >= max(conf_green_min, 0.60):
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
    accept_min: float = 0.80,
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
<<<<<<< HEAD
    accept_min: float = 0.80,
=======
    accept_min: float = 0.85,
    image=None,
>>>>>>> 3bfdc99 (Update v1)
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


def _apply_ai2_verification(
    image: np.ndarray,
    verdict: dict,
    size_boxes: list[dict],
    cap_boxes: list[dict],
    green_boxes: list[dict],
    accept_min: float,
) -> tuple[dict, list[dict], list[dict], float]:
    """
    Validasi 2 lapis AI lokal setelah YOLO Pass 1 + Pass 2 + GREEN-VERIFY:
    - Case A (AI 1 ACCEPT): OpenCLIP menyaring benda asing, cap_clf menyaring tutup terlewat.
    - Case B (AI 1 cap_detected tunggal, bukan HIJAU): hanya rescue bila cap_clf <= CAP_CLF_RESCUE_MAX,
      OpenCLIP bottle >= CLIP_BOTTLE_RESCUE_MIN, dan geometri baki sesuai.
    """
    if not ENABLE_CLIP_OBJECT_GUARD and not ENABLE_CAP_CLF_GUARD:
        return verdict, size_boxes, cap_boxes, 0.0

    img_h, img_w = image.shape[:2]
    ai2_ms = 0.0

    # Case A: AI 1 mengusulkan ACCEPT -> verifikasi benda asing (CLIP) & tutup (cap_clf)
    if (
        verdict.get("decision") == "accept"
        and size_boxes
        and not cap_boxes
        and not green_boxes
    ):
        primary_box = size_boxes[0]
        xyxy = primary_box["xyxy"]

        clip_res, dt = _call_clip_object_guard(image, xyxy)
        ai2_ms += dt
        if clip_res is not None and float(clip_res["foreign"]) >= CLIP_FOREIGN_REJECT_MIN:
            verdict = {
                **verdict,
                "decision": "reject",
                "action": "reject_gate",
                "bottle_detected": False,
                "bottle_count": 0,
                "bottle_size": None,
                "has_cap": False,
                "detection_type": "none",
                "confidence": 0.0,
                "reject_reason": "no_bottle_detected",
                "note": (
                    f"REJECT (no_bottle_detected): [CLIP-BG-GUARD] "
                    f"foreign={clip_res['foreign'] * 100:.1f}%, "
                    f"bottle={clip_res['bottle'] * 100:.1f}% "
                    f"(YOLO {primary_box['label']} {primary_box['conf'] * 100:.1f}%)"
                ),
            }
            return verdict, [], cap_boxes, ai2_ms

        cap_res, dt = _call_cap_verifier(image, xyxy)
        ai2_ms += dt
        if cap_res is not None and float(cap_res["cap_prob"]) >= CAP_CLF_VETO_MIN:
            cap_cf = round(float(cap_res["cap_prob"]), 4)
            verdict = {
                **verdict,
                "decision": "reject",
                "action": "reject_gate",
                "bottle_detected": True,
                "bottle_count": 1,
                "bottle_size": primary_box["label"],
                "has_cap": True,
                "confidence": cap_cf,
                "reject_reason": "cap_detected",
                "note": (
                    f"REJECT (cap_detected): [CAP-CLF-VETO] "
                    f"P(cap)={cap_cf * 100:.1f}% "
                    f"(YOLO {primary_box['label']} {primary_box['conf'] * 100:.1f}%)"
                ),
            }
            cap_boxes = [{**primary_box, "label": CAP_CLASS, "conf": cap_cf}]
            return verdict, size_boxes, cap_boxes, ai2_ms

        tags: list[str] = []
        if clip_res is not None:
            tags.append(f"bot={clip_res['bottle'] * 100:.1f}%")
        if cap_res is not None:
            tags.append(f"P(cap)={cap_res['cap_prob'] * 100:.1f}%")
        if tags:
            verdict = {
                **verdict,
                "note": f"{verdict.get('note', '')} [AI2 OK: {', '.join(tags)}]".strip(),
            }
        return verdict, size_boxes, cap_boxes, ai2_ms

    # Case B: AI 1 menolak cap_detected pada 1 botol non-HIJAU -> cek silang AI 2B + AI 2A
    if (
        ENABLE_CAP_CLF_GUARD
        and ENABLE_CLIP_OBJECT_GUARD
        and verdict.get("reject_reason") == "cap_detected"
        and int(verdict.get("bottle_count") or 0) == 1
        and not green_boxes
        and (size_boxes or cap_boxes)
    ):
        ref_box = size_boxes[0] if size_boxes else cap_boxes[0]
        xyxy = ref_box["xyxy"]

        # [CASEB-CLIP-FOREIGN] Cek dulu apakah objek benar-benar botol sebelum melabeli cap_detected
        _clip_pre, _dt_pre = _call_clip_object_guard(image, xyxy)
        ai2_ms += _dt_pre
        if _clip_pre is not None and float(_clip_pre["bottle"]) < 0.35:
            _b_pct = float(_clip_pre["bottle"]) * 100.0
            verdict = {
                **verdict,
                "decision": "reject",
                "action": "reject_gate",
                "bottle_detected": False,
                "bottle_count": 0,
                "bottle_size": None,
                "has_cap": False,
                "reject_reason": "no_bottle_detected",
                "note": f"REJECT (no_bottle_detected): [CLIP-FOREIGN] bukan botol (bot={_b_pct:.1f}%)",
            }
            return verdict, [], [], ai2_ms

        cap_res, dt = _call_cap_verifier(image, xyxy)
        ai2_ms += dt
        if cap_res is None or float(cap_res["cap_prob"]) > CAP_CLF_RESCUE_MAX:
            if cap_res is not None:
                verdict = {
                    **verdict,
                    "note": (
                        f"{verdict.get('note', '')} "
                        f"[CAP-CLF: P(cap)={cap_res['cap_prob'] * 100:.1f}%]"
                    ).strip(),
                }
            return verdict, size_boxes, cap_boxes, ai2_ms

        clip_res, dt = _call_clip_object_guard(image, xyxy)
        ai2_ms += dt
        if clip_res is None or float(clip_res["bottle"]) < CLIP_BOTTLE_RESCUE_MIN:
            if clip_res is not None:
                verdict = {
                    **verdict,
                    "note": (
                        f"{verdict.get('note', '')} "
                        f"[CLIP: bot={clip_res['bottle'] * 100:.1f}%]"
                    ).strip(),
                }
            return verdict, size_boxes, cap_boxes, ai2_ms

        x1, y1, x2, y2 = xyxy
        bw = max(0.0, x2 - x1)
        bh = max(0.0, y2 - y1)
        long_px = max(bw, bh)
        short_px = max(1.0, min(bw, bh))
        ratio = long_px / short_px
        lf = long_px / max(1.0, float(max(img_w, img_h)))
        rescued_sz = (
            size_boxes[0]["label"]
            if size_boxes
            else _estimate_size_from_long_frac(lf)
        )

        if (img_w, img_h) in TRAY_RESOLUTIONS:
            bounds = TRAY_GEOM_BOUNDS.get(rescued_sz)
            if bounds is not None and not (
                bounds[0] <= ratio <= bounds[1] and bounds[2] <= lf <= bounds[3]
            ):
                verdict = {
                    **verdict,
                    "note": (
                        f"{verdict.get('note', '')} "
                        f"[HYBRID-RESCUE batal: geom {rescued_sz} "
                        f"ratio={ratio:.2f} lf={lf:.2f}]"
                    ).strip(),
                }
                return verdict, size_boxes, cap_boxes, ai2_ms

        if size_boxes and float(size_boxes[0]["conf"]) >= accept_min:
            rescued_conf = round(float(size_boxes[0]["conf"]), 4)
        else:
            rescued_conf = round(min(0.99, max(0.0, 1.0 - float(cap_res["cap_prob"]))), 4)

        yolo_cap_pct = (
            float(cap_boxes[0]["conf"]) * 100.0
            if cap_boxes
            else float(verdict.get("confidence") or 0.0) * 100.0
        )
        verdict = {
            **verdict,
            "bottle_detected": True,
            "bottle_count": 1,
            "bottle_size": rescued_sz,
            "has_cap": False,
            "detection_type": "best.pt",
            "decision": "accept",
            "action": "open_gate",
            "confidence": rescued_conf,
            "reject_reason": None,
            "note": (
                f"ACCEPT (open_gate): Botol ukuran {rescued_sz} {rescued_conf * 100:.1f}% "
                f"[HYBRID-RESCUE: YOLO_TUTUP={yolo_cap_pct:.1f}%, "
                f"P(cap)={cap_res['cap_prob'] * 100:.1f}%, "
                f"CLIP_bot={clip_res['bottle'] * 100:.1f}%]"
            ),
        }
        size_boxes = [{**ref_box, "label": rescued_sz, "conf": rescued_conf}]
        cap_boxes = []

    # [GREEN-AI2-RELABEL] Koreksi alasan jika objek hijau ternyata bukan botol atau bertutup
    if (
        verdict.get("reject_reason") == "green_bottle_detected"
        and int(verdict.get("bottle_count") or 0) == 1
        and green_boxes
    ):
        _g_box = green_boxes[0]
        _g_xyxy = _g_box["xyxy"]
        if ENABLE_CLIP_OBJECT_GUARD:
            _g_clip, _g_dt = _call_clip_object_guard(image, _g_xyxy)
            ai2_ms += _g_dt
            if _g_clip is not None and float(_g_clip["bottle"]) < 0.35:
                _gb_pct = float(_g_clip["bottle"]) * 100.0
                verdict = {
                    **verdict,
                    "decision": "reject",
                    "action": "reject_gate",
                    "bottle_detected": False,
                    "bottle_count": 0,
                    "bottle_size": None,
                    "has_cap": False,
                    "reject_reason": "no_bottle_detected",
                    "note": f"REJECT (no_bottle_detected): [CLIP-FOREIGN-GREEN] bukan botol (bot={_gb_pct:.1f}%)",
                }
                return verdict, [], [], ai2_ms
        if ENABLE_CAP_CLF_GUARD:
            _g_cap, _g_dt2 = _call_cap_verifier(image, _g_xyxy)
            ai2_ms += _g_dt2
            if _g_cap is not None and float(_g_cap["cap_prob"]) >= 0.15:
                _gp_pct = float(_g_cap["cap_prob"]) * 100.0
                verdict = {
                    **verdict,
                    "decision": "reject",
                    "action": "reject_gate",
                    "bottle_detected": True,
                    "bottle_count": 1,
                    "has_cap": True,
                    "confidence": round(float(_g_cap["cap_prob"]), 4),
                    "reject_reason": "cap_detected",
                    "note": f"REJECT (cap_detected): [CAP-CLF-OVER-GREEN] Tutup terdeteksi P(cap)={_gp_pct:.1f}%",
                }
                cap_boxes = [{**_g_box, "label": CAP_CLASS, "conf": round(float(_g_cap["cap_prob"]), 4)}]
                return verdict, size_boxes, cap_boxes, ai2_ms
        _dbg_b = f"{float(_g_clip['bottle']) * 100:.1f}%" if '_g_clip' in locals() and _g_clip is not None else "n/a"
        _dbg_c = f"{float(_g_cap['cap_prob']) * 100:.1f}%" if '_g_cap' in locals() and _g_cap is not None else "n/a"
        verdict = {**verdict, "note": f"{verdict.get('note', '')} [AI2-GREEN: bot={_dbg_b}, P(cap)={_dbg_c}]".strip()}

    return verdict, size_boxes, cap_boxes, ai2_ms


def _apply_vlm_fallback(
    image: np.ndarray,
    verdict: dict,
    size_boxes: list[dict],
    cap_boxes: list[dict],
    green_boxes: list[dict],
    accept_min: float,
    precomputed_vlm: dict | None = None,
) -> tuple[dict, list[dict], list[dict], list[dict], float]:
    """
    Lapis 3 opsional (Cloud VLM Fallback) khusus untuk kasus ragu (low_confidence_uncertain).
    - Default nonaktif bila VLM_ENABLED=false atau API key/model belum diisi di .env.
    - Tidak pernah membongkar cap_detected / green_bottle_detected / multiple_bottles_detected.
    - Mode shadow hanya menambahkan opini VLM ke note tanpa mengubah keputusan.
    - Mode active tetap meminta validasi silang cap_clf & TRAY_GEOM_BOUNDS sebelum accept.
    """
    if not ENABLE_VLM_FALLBACK:
        return verdict, size_boxes, cap_boxes, green_boxes, 0.0
    # [TEACHER-FIRST] Jika VLM_VERIFY_ALL=true, Gemini (Guru) tidak pernah di-skip
    _vlm_verify_all = os.getenv("VLM_VERIFY_ALL", "false").strip().lower() in ("1", "true", "yes")
    has_local_cap_or_green = bool(cap_boxes or green_boxes)
    if (not _vlm_verify_all) and has_local_cap_or_green and precomputed_vlm is None:
        return verdict, size_boxes, cap_boxes, green_boxes, 0.0

    try:
        from app.services.vlm_fallback import analyze_uncertain_bottle, load_vlm_config
    except Exception as exc:
        print(f"[VLM-WARN] Gagal memuat vlm_fallback: {exc}")
        return verdict, size_boxes, cap_boxes, green_boxes, 0.0

    cfg = load_vlm_config()
    if not cfg["enabled"]:
        return verdict, size_boxes, cap_boxes, green_boxes, 0.0

    is_local_accept = verdict.get("decision") == "accept"
    if is_local_accept and not cfg.get("verify_all", False):
        return verdict, size_boxes, cap_boxes, green_boxes, 0.0

    reason_now = verdict.get("reject_reason")
    bottle_cnt_now = int(verdict.get("bottle_count") or 0)
    allowed = (
        (is_local_accept and cfg.get("verify_all", False) and bottle_cnt_now == 1)
        or (reason_now == "low_confidence_uncertain" and bottle_cnt_now == 1)
        or (has_local_cap_or_green and (precomputed_vlm is not None or _vlm_verify_all))
    )
    if not allowed and cfg["also_no_bottle"] and reason_now == "no_bottle_detected":
        allowed = True
    if not allowed:
        return verdict, size_boxes, cap_boxes, green_boxes, 0.0

    _scale_hint_now = ""
    try:
        _ref_b = size_boxes[0] if size_boxes else (cap_boxes[0] if cap_boxes else (green_boxes[0] if green_boxes else None))
        if _ref_b is not None:
            _est_now = _estimate_box_cm(
                _ref_b["xyxy"],
                image.shape[1],
                float(locals().get("cam_distance_cm") or globals().get("DEFAULT_CAM_DISTANCE_CM", 28.0)),
                float(locals().get("cam_fov_deg") or globals().get("DEFAULT_CAM_FOV_DEG", 56.0)),
                verdict.get("bottle_size"),
                locals().get("radius_map"),
            )
            if _est_now:
                _scale_hint_now = f"estimasi dimensi ~{_est_now[0]:.1f}x{_est_now[1]:.1f} cm"
    except Exception as _est_exc:
        print(f"[VLM-WARN] Gagal hitung scale_hint lokal: {_est_exc}")

    if not _scale_hint_now:
        _m_est = re.search(r"Est:\s*~?([0-9]+(?:\.[0-9]+)?x[0-9]+(?:\.[0-9]+)?\s*cm)", str(verdict.get("note", "")))
        if _m_est:
            _scale_hint_now = f"estimasi dimensi ~{_m_est.group(1)}"

    vlm_out = precomputed_vlm if precomputed_vlm is not None else analyze_uncertain_bottle(image, scale_hint=_scale_hint_now)
    vlm_ms = float(vlm_out.get("elapsed_ms") or 0.0)
    if vlm_out.get("skipped"):
        if vlm_out.get("error") == "missing_api_key_or_model":
            verdict = {
                **verdict,
                "note": f"{verdict.get('note', '')} [VLM-SKIP: isi VLM_API_KEY & VLM_MODEL di .env]".strip(),
            }
        return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms

    if not vlm_out.get("ok") or not vlm_out.get("result"):
        err_msg = vlm_out.get("error") or "unknown"
        verdict = {
            **verdict,
            "note": f"{verdict.get('note', '')} [VLM-ERR: {err_msg}]".strip(),
        }
        return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms

    res = vlm_out["result"]
    vlm_conf = float(res["confidence"])
    vlm_bot = bool(res["is_plastic_bottle"])
    vlm_cnt = int(res["bottle_count"])
    vlm_cap = str(res["has_cap"])
    vlm_grn = str(res["is_green_bottle"])
    vlm_intact = str(res.get("is_intact", "unsure"))
    vlm_sz = str(res["estimated_size"])
    vlm_reason = str(res["reason"])
    mode = str(vlm_out.get("mode") or "shadow")

    summary = (
        f"bot={'ya' if vlm_bot else 'tidak'}, cnt={vlm_cnt}, cap={vlm_cap}, "
        f"grn={vlm_grn}, intact={vlm_intact}, sz={vlm_sz}, conf={vlm_conf * 100:.1f}%, alasan=\"{vlm_reason}\""
    )

    if mode != "active":
        verdict = {
            **verdict,
            "note": f"{verdict.get('note', '')} [VLM-SHADOW: {summary}]".strip(),
        }
        return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms

    # Mode active: gagal-aman kalau keyakinan VLM kurang
    if vlm_conf < float(cfg["min_conf"]):
        verdict = {
            **verdict,
            "note": f"{verdict.get('note', '')} [VLM-HOLD: conf < {cfg['min_conf'] * 100:.0f}% | {summary}]".strip(),
        }
        return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms

    # Prioritas utama: jika botol rusak/terbelah/terpotong/bolong, selalu labeli sebagai damaged_bottle
    if vlm_intact == "no":
        verdict = {
            **verdict,
            "decision": "reject",
            "action": "reject_gate",
            "bottle_detected": True,
            "bottle_count": max(1, vlm_cnt) if vlm_bot else 0,
            "bottle_size": None,
            "has_cap": vlm_cap == "yes",
            "detection_type": "best.pt+vlm",
            "confidence": round(vlm_conf, 4),
            "reject_reason": "damaged_bottle",
            "note": f"REJECT (damaged_bottle): [VLM-DAMAGED] botol rusak/terpotong/bolong | {summary}",
        }
        return verdict, [], [], [], vlm_ms

    # Mode AI Utama: jika VLM yakin (conf >= VLM_MIN_CONF), VLM boleh mengoreksi cap/green palsu dari YOLO lokal
    vlm_override_local = has_local_cap_or_green
    ref_box = size_boxes[0] if size_boxes else (cap_boxes[0] if cap_boxes else (green_boxes[0] if green_boxes else None))

    if not vlm_bot or vlm_cnt == 0:
        verdict = {
            **verdict,
            "decision": "reject",
            "action": "reject_gate",
            "bottle_detected": False,
            "bottle_count": 0,
            "bottle_size": None,
            "has_cap": False,
            "detection_type": "none",
            "confidence": 0.0,
            "reject_reason": "no_bottle_detected",
            "note": f"REJECT (no_bottle_detected): [VLM-REJECT] {summary}",
        }
        return verdict, [], cap_boxes, green_boxes, vlm_ms

    if vlm_cnt > 1:
        v_cf = round(vlm_conf, 4)
        verdict = {
            **verdict,
            "decision": "reject",
            "action": "reject_gate",
            "bottle_detected": True,
            "bottle_count": vlm_cnt,
            "has_cap": vlm_cap == "yes",
            "confidence": v_cf,
            "reject_reason": "multiple_bottles_detected",
            "note": f"REJECT (multiple_bottles_detected): [VLM-MULTI] {summary}",
        }
        return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms

    if vlm_cap == "yes":
        if ENABLE_CAP_CLF_GUARD and ref_box is not None:
            _vc_res, _vc_dt = _call_cap_verifier(image, ref_box["xyxy"])
            vlm_ms += _vc_dt
            if _vc_res is not None and float(_vc_res["cap_prob"]) <= CAP_CLF_RESCUE_MAX:
                _vc_p = float(_vc_res["cap_prob"]) * 100.0
                _old_sz = verdict.get("bottle_size")
                _sync_sz = vlm_sz if (_vlm_verify_all and vlm_sz in SIZE_CLASSES) else _old_sz
                _base_note = str(verdict.get("note", ""))
                if _sync_sz and _old_sz and _sync_sz != _old_sz:
                    _base_note = _base_note.replace(f"Botol ukuran {_old_sz}", f"Botol ukuran {_sync_sz}")
                    _base_note = _base_note.replace(f"ukuran {_old_sz} ", f"ukuran {_sync_sz} ")
                    if size_boxes:
                        size_boxes = [{**size_boxes[0], "label": _sync_sz}, *size_boxes[1:]]
                _sz_note = f" [VLM-SIZE-SYNC: {_old_sz}->{_sync_sz}]" if (_sync_sz and _sync_sz != _old_sz) else ""
                verdict = {
                    **verdict,
                    "bottle_size": _sync_sz,
                    "note": f"{_base_note} [VLM-CAP-BLOCKED: CAP-CLF P(cap)={_vc_p:.1f}%]{_sz_note}".strip(),
                }
                return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms
        v_cf = round(vlm_conf, 4)
        verdict = {
            **verdict,
            "decision": "reject",
            "action": "reject_gate",
            "bottle_detected": True,
            "bottle_count": 1,
            "has_cap": True,
            "bottle_size": vlm_sz if vlm_sz in SIZE_CLASSES else verdict.get("bottle_size"),
            "confidence": v_cf,
            "reject_reason": "cap_detected",
            "note": f"REJECT (cap_detected): [VLM-CAP] {summary}",
        }
        if ref_box is not None:
            cap_boxes = [{**ref_box, "label": CAP_CLASS, "conf": v_cf}]
        return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms

    if vlm_grn == "yes":
        v_cf = round(vlm_conf, 4)
        verdict = {
            **verdict,
            "decision": "reject",
            "action": "reject_gate",
            "bottle_detected": True,
            "bottle_count": 1,
            "has_cap": False,
            "confidence": v_cf,
            "reject_reason": "green_bottle_detected",
            "note": f"REJECT (green_bottle_detected): [VLM-GREEN] {summary}",
        }
        if ref_box is not None:
            green_boxes = [{**ref_box, "label": GREEN_CLASS, "conf": v_cf}]
        return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms

    if vlm_cap != "no" or vlm_grn != "no" or vlm_intact != "yes":
        verdict = {
            **verdict,
            "note": f"{verdict.get('note', '')} [VLM-HOLD: cap/hijau/keutuhan belum pasti | {summary}]".strip(),
        }
        return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms

    # Validasi silang lokal sebelum VLM boleh accept
    if vlm_conf < accept_min:
        verdict = {
            **verdict,
            "note": f"{verdict.get('note', '')} [VLM-HOLD: conf < accept_min {accept_min * 100:.0f}% | {summary}]".strip(),
        }
        return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms

    if ENABLE_CAP_CLF_GUARD and ref_box is not None:
        cap_res, dt = _call_cap_verifier(image, ref_box["xyxy"])
        vlm_ms += dt
        if cap_res is None:
            if cfg["require_cap_clf"]:
                verdict = {
                    **verdict,
                    "note": f"{verdict.get('note', '')} [VLM-BLOCK: cap_clf tidak tersedia | {summary}]".strip(),
                }
                return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms
        elif float(cap_res["cap_prob"]) >= float(cfg["cap_clf_max"]):
            cap_p = float(cap_res["cap_prob"])
            if cap_p >= CAP_CLF_VETO_MIN:
                cap_cf = round(cap_p, 4)
                verdict = {
                    **verdict,
                    "decision": "reject",
                    "action": "reject_gate",
                    "bottle_detected": True,
                    "bottle_count": 1,
                    "has_cap": True,
                    "confidence": cap_cf,
                    "reject_reason": "cap_detected",
                    "note": f"REJECT (cap_detected): [CAP-CLF-VETO vs VLM] P(cap)={cap_p * 100:.1f}% | {summary}",
                }
                cap_boxes = [{**ref_box, "label": CAP_CLASS, "conf": cap_cf}]
            else:
                verdict = {
                    **verdict,
                    "note": (
                        f"{verdict.get('note', '')} "
                        f"[VLM-BLOCK: P(cap)={cap_p * 100:.1f}% >= {cfg['cap_clf_max'] * 100:.0f}% | {summary}]"
                    ).strip(),
                }
            return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms

    img_h, img_w = image.shape[:2]
    target_sz: str | None = None
    if ref_box is not None:
        x1, y1, x2, y2 = ref_box["xyxy"]
        bw = max(0.0, x2 - x1)
        bh = max(0.0, y2 - y1)
        long_px = max(bw, bh)
        short_px = max(1.0, min(bw, bh))
        ratio = long_px / short_px
        lf = long_px / max(1.0, float(max(img_w, img_h)))
        _local_sz = ref_box["label"] if ref_box["label"] in SIZE_CLASSES else _estimate_size_from_long_frac(lf)
        _sz_rank = {"S": 0, "M": 1, "L": 2, "XL": 3}
        if _vlm_verify_all and vlm_sz in SIZE_CLASSES:
            # Cegah VLM menurunkan ukuran botol besar (L/XL di baki) ke S/M karena label mirip
            if _local_sz in ("L", "XL") and vlm_sz in ("S", "M") and lf >= 0.72:
                target_sz = _local_sz
            elif _local_sz in _sz_rank and abs(_sz_rank[vlm_sz] - _sz_rank[_local_sz]) >= 2:
                target_sz = _local_sz
            else:
                target_sz = vlm_sz
        else:
            target_sz = _local_sz
        if (not _vlm_verify_all) and (img_w, img_h) in TRAY_RESOLUTIONS:
            bounds = TRAY_GEOM_BOUNDS.get(target_sz)
            if bounds is not None and not (bounds[0] <= ratio <= bounds[1] and bounds[2] <= lf <= bounds[3]):
                verdict = {
                    **verdict,
                    "note": (
                        f"{verdict.get('note', '')} "
                        f"[VLM-BLOCK: geom {target_sz} ratio={ratio:.2f} lf={lf:.2f} | {summary}]"
                    ).strip(),
                }
                return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms
    elif vlm_sz in SIZE_CLASSES:
        target_sz = vlm_sz

    if not target_sz:
        verdict = {
            **verdict,
            "note": f"{verdict.get('note', '')} [VLM-HOLD: ukuran botol tidak pasti | {summary}]".strip(),
        }
        return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms

    vlm_tag = (
        "VLM-OVERRIDE-OK"
        if vlm_override_local
        else ("VLM-VERIFY-OK" if is_local_accept else "VLM-RESCUE")
    )
    if (not is_local_accept) or (verdict.get("bottle_size") and verdict.get("bottle_size") != target_sz):
        vlm_tag = f"{vlm_tag} [GURU!=MURID: lokal={verdict.get('decision')}/{verdict.get('bottle_size') or '-'}]" 
    rescued_conf = round(vlm_conf, 4)
    verdict = {
        **verdict,
        "bottle_detected": True,
        "bottle_count": 1,
        "bottle_size": target_sz,
        "has_cap": False,
        "detection_type": "best.pt+vlm",
        "decision": "accept",
        "action": "open_gate",
        "confidence": rescued_conf,
        "reject_reason": None,
        "note": (
            f"ACCEPT (open_gate): Botol ukuran {target_sz} {rescued_conf * 100:.1f}% "
            f"[{vlm_tag}: {summary}]"
        ),
    }
    if ref_box is not None:
        size_boxes = [{**ref_box, "label": target_sz, "conf": rescued_conf}]

    # Bersihkan kotak palsu cap/green jika VLM sudah mengoreksi jadi ACCEPT
    if verdict.get("decision") == "accept" and vlm_override_local:
        cap_boxes = []
        green_boxes = []
    return verdict, size_boxes, cap_boxes, green_boxes, vlm_ms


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
    accept_min: float = 0.80,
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

    has_override_reject = bool(cap_boxes or green_boxes) and len(size_boxes) <= 1
    if not has_override_reject:
        is_multi = len(size_boxes) > 1
        for box in size_boxes:
            is_accept = (not is_multi) and (box["conf"] >= accept_min)
            if is_accept:
                color = (74, 163, 22)
                suffix = ""
            elif is_multi:
                color = (139, 116, 100)  # BGR slate-gray (#64748b)
                suffix = " (REJECT)"
            else:
                color = (6, 119, 217)
                suffix = f" (<{int(round(accept_min * 100))}%)"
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


def _crop_to_tray(image: np.ndarray) -> np.ndarray:
    """Potong frame ESP32-CAM agar fokus hanya ke area baki hitam sesuai rasio .env."""
    if os.getenv("CROP_ENABLE", "false").strip().lower() not in ("1", "true", "yes", "on"):
        return image
    try:
        h, w = image.shape[:2]
        top = float(os.getenv("CROP_TOP", "0.40"))
        bottom = float(os.getenv("CROP_BOTTOM", "0.98"))
        left = float(os.getenv("CROP_LEFT", "0.11"))
        right = float(os.getenv("CROP_RIGHT", "0.88"))

        y1 = max(0, min(h - 1, int(h * top)))
        y2 = max(y1 + 10, min(h, int(h * bottom)))
        x1 = max(0, min(w - 1, int(w * left)))
        x2 = max(x1 + 10, min(w, int(w * right)))

        return image[y1:y2, x1:x2].copy()
    except Exception:
        return image


def _execute_pipeline(raw_bytes: bytes, image: np.ndarray) -> dict:
    image = _crop_to_tray(image)
    height, width = image.shape[:2]
    resolution = f"{width}x{height}"
    size_kb = round(len(raw_bytes) / 1024.0, 1)

    # Jika VLM_VERIFY_ALL=true, jalankan request Cloud VLM paralel bersama YOLO lokal
    _vlm_executor = None
    _vlm_future = None
    if ENABLE_VLM_FALLBACK:
        try:
            from app.services.vlm_fallback import analyze_uncertain_bottle, load_vlm_config
            _vlm_cfg_pre = load_vlm_config()
            if False and _vlm_cfg_pre.get("enabled") and _vlm_cfg_pre.get("configured") and _vlm_cfg_pre.get("verify_all"):  # tunggu YOLO selesai agar scale_hint (cm) tersedia
                _vlm_executor = ThreadPoolExecutor(max_workers=1)
                _pre_est = locals().get("est_dim_cm") or (
                    f"{est[0]:.1f}x{est[1]:.1f}" if isinstance(locals().get("est"), (tuple, list)) and len(locals().get("est")) >= 2 else ""
                )
                _pre_hint = f"estimasi dimensi ~{_pre_est} cm" if _pre_est else ""
                _vlm_future = _vlm_executor.submit(analyze_uncertain_bottle, image, _pre_hint)
        except Exception as _exc:
            print(f"[VLM-WARN] Gagal memulai thread paralel VLM: {_exc}")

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
    if ENABLE_TRAY_ROI_FILTER and (width, height) == (800, 600):
        cap_boxes = _filter_boxes_in_tray_roi(cap_boxes, width, height)
        green_boxes = _filter_boxes_in_tray_roi(green_boxes, width, height)
        size_boxes = _filter_boxes_in_tray_roi(size_boxes, width, height)
        raw_candidates = _filter_boxes_in_tray_roi(raw_candidates, width, height)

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
        image=image,
    )

    # Pass 2 (CLAHE 3.0 + Flip H) + GREEN-VERIFY + FLIP-rescue + Filter #1 & #2 + Opsi A/B
    img_h, img_w = image.shape[:2]
    green_false_note: str | None = None
    dropped_green_boxes: list[tuple[dict, float, float]] = []
    if green_boxes and (img_w, img_h) in TRAY_RESOLUTIONS:
        kept_green: list[dict] = []
        for _gb in green_boxes:
            _ok_g, _g_full, _g_min = _is_true_green_bottle(image, _gb["xyxy"])
            if _ok_g:
                kept_green.append(_gb)
            else:
                dropped_green_boxes.append((_gb, _g_full, _g_min))
        if dropped_green_boxes and not kept_green:
            _, _gf, _gm = dropped_green_boxes[0]
            green_false_note = f"[GREEN-VERIFY: full={_gf:.1f}%, min={_gm:.1f}% -> bukan botol hijau]"
            green_boxes = []
            verdict = evaluasi_keputusan_rvm(
                cap_boxes=cap_boxes,
                green_boxes=green_boxes,
                size_boxes=size_boxes,
                raw_candidates=raw_candidates,
                timestamp_utc=timestamp_iso,
                accept_min=accept_min,
                image=image,
            )
            verdict["note"] = f"{verdict['note']} {green_false_note}"
        else:
            green_boxes = kept_green
            dropped_green_boxes = []

    c_cap: list[dict] = []
    f_cap: list[dict] = []
    c_grn: list[dict] = []
    f_grn: list[dict] = []
    c_grn_raw: list[dict] = []
    f_grn_raw: list[dict] = []

    if verdict["decision"] == "accept" or verdict["reject_reason"] in (
        "no_bottle_detected",
        "low_confidence_uncertain",
    ):
        clahe_img = _apply_clahe(image, clip_limit=CLAHE_CLIP_LIMIT)
        flip_img = cv2.flip(image, 1)
        with inference_lock:
            t1 = time.perf_counter()
            clahe_results = model.predict(clahe_img, conf=conf_raw, verbose=False)
            flip_results = model.predict(flip_img, conf=conf_raw, verbose=False)
            inference_ms += (time.perf_counter() - t1) * 1000.0

        pass2_thresholds = dict(thresholds)
        pass2_thresholds["conf_cap_min"] = max(float(thresholds["conf_cap_min"]), CLAHE_CAP_MIN)

        c_cap, c_grn, c_sz, c_raw = _extract_detections(clahe_results, pass2_thresholds)
        f_cap, f_grn, f_sz, f_raw = _extract_detections(flip_results, pass2_thresholds)
        if ENABLE_TRAY_ROI_FILTER and (img_w, img_h) == (800, 600):
            c_cap = _filter_boxes_in_tray_roi(c_cap, img_w, img_h)
            c_grn = _filter_boxes_in_tray_roi(c_grn, img_w, img_h)
            c_sz = _filter_boxes_in_tray_roi(c_sz, img_w, img_h)
            c_raw = _filter_boxes_in_tray_roi(c_raw, img_w, img_h)
            f_cap = _filter_boxes_in_tray_roi(f_cap, img_w, img_h)
            f_grn = _filter_boxes_in_tray_roi(f_grn, img_w, img_h)
            f_sz = _filter_boxes_in_tray_roi(f_sz, img_w, img_h)
            f_raw = _filter_boxes_in_tray_roi(f_raw, img_w, img_h)
        f_cap = _unflip_detections(f_cap, img_w)
        f_grn = _unflip_detections(f_grn, img_w)
        f_sz = _unflip_detections(f_sz, img_w)
        f_raw = _unflip_detections(f_raw, img_w)

        c_grn_raw = list(c_grn)
        f_grn_raw = list(f_grn)
        if (img_w, img_h) in TRAY_RESOLUTIONS:
            c_grn = [b for b in c_grn if _is_true_green_bottle(image, b["xyxy"])[0]]
            f_grn = [b for b in f_grn if _is_true_green_bottle(image, b["xyxy"])[0]]

        cap_cands = sorted(
            [(b, "CLAHE") for b in c_cap] + [(b, "FLIP") for b in f_cap],
            key=lambda x: -x[0]["conf"],
        )
        grn_cands = sorted(
            [(b, "CLAHE") for b in c_grn] + [(b, "FLIP") for b in f_grn],
            key=lambda x: -x[0]["conf"],
        )

        if cap_cands or grn_cands:
            tags: list[str] = []
            if cap_cands:
                cap_boxes = [cap_cands[0][0]]
                tags.append(cap_cands[0][1])
            if grn_cands:
                green_boxes = [grn_cands[0][0]]
                if grn_cands[0][1] not in tags:
                    tags.append(grn_cands[0][1])

            verdict = evaluasi_keputusan_rvm(
                cap_boxes=cap_boxes,
                green_boxes=green_boxes,
                size_boxes=size_boxes,
                raw_candidates=raw_candidates + c_raw + f_raw,
                timestamp_utc=timestamp_iso,
                accept_min=accept_min,
                image=image,
            )
            tag_str = "+".join(tags) if tags else "P2"
            verdict["note"] = f"{verdict['note']} [{tag_str}-2pass]"

        # FLIP-rescue: selamatkan botol valid yang ragu di Pass 1 bila Flip H sangat yakin
        just_rescued = False
        if (
            ENABLE_FLIP_RESCUE
            and verdict["reject_reason"] == "low_confidence_uncertain"
            and len(size_boxes) == 1
            and not cap_boxes
            and not green_boxes
        ):
            top_box = size_boxes[0]
            top_lbl = top_box["label"]
            p1_conf = float(top_box["conf"])
            c_same = max((b["conf"] for b in c_sz if b["label"] == top_lbl), default=0.0)
            f_same = max((b["conf"] for b in f_sz if b["label"] == top_lbl), default=0.0)
            is_baki_crop = (img_w, img_h) == (800, 348)
            req_p2 = max(FLIP_RESCUE_P2_MIN, accept_min)
            clahe_ok = (c_same >= FLIP_RESCUE_CLAHE_BAKI_MIN) if is_baki_crop else True
            if p1_conf >= FLIP_RESCUE_P1_MIN and f_same >= req_p2 and clahe_ok:
                new_conf = round(f_same, 4)
                verdict = {
                    **verdict,
                    "decision": "accept",
                    "action": "open_gate",
                    "confidence": new_conf,
                    "reject_reason": None,
                    "note": (
                        f"ACCEPT (open_gate): Botol ukuran {top_lbl} {new_conf * 100:.1f}% "
                        f"(best.pt) [FLIP-rescue: P1={p1_conf * 100:.1f}%, "
                        f"FLIP={f_same * 100:.1f}%, CLAHE={c_same * 100:.1f}%]"
                    ),
                }
                size_boxes = [{**top_box, "conf": new_conf}]
                just_rescued = True

        # Filter #1: Konsistensi kelas ukuran di Pass 2 (baki ketat, non-baki boleh kelas tetangga)
        if (not just_rescued) and verdict["decision"] == "accept" and size_boxes:
            top_box = size_boxes[0]
            top_lbl = top_box["label"]
            c_same = max((b["conf"] for b in c_sz if b["label"] == top_lbl), default=0.0)
            f_same = max((b["conf"] for b in f_sz if b["label"] == top_lbl), default=0.0)
            is_baki_crop = (img_w, img_h) == (800, 348)
            is_tray_res = (img_w, img_h) in TRAY_RESOLUTIONS
            if is_baki_crop:
                consist_ok = c_same >= PASS2_CONSIST_MIN and f_same >= PASS2_CONSIST_MIN
            elif is_tray_res:
                consist_ok = max(c_same, f_same) >= PASS2_CONSIST_MIN
            else:
                adj_lbls = ADJ_SIZE_MAP.get(top_lbl, set())
                c_adj = max((b["conf"] for b in c_sz if b["label"] in adj_lbls), default=0.0)
                f_adj = max((b["conf"] for b in f_sz if b["label"] in adj_lbls), default=0.0)
                consist_ok = max(c_same, f_same, c_adj, f_adj) >= PASS2_CONSIST_MIN
            if not consist_ok:
                eff_conf = round(min(c_same, f_same) if is_baki_crop else max(c_same, f_same), 4)
                verdict = {
                    **verdict,
                    "decision": "reject",
                    "action": "reject_gate",
                    "confidence": eff_conf,
                    "reject_reason": "low_confidence_uncertain",
                    "note": (
                        f"REJECT (low_confidence_uncertain): [CONSIST-FILTER] "
                        f"{top_lbl} P1={top_box['conf'] * 100:.1f}%, "
                        f"CLAHE={c_same * 100:.1f}%, FLIP={f_same * 100:.1f}%"
                    ),
                }
                size_boxes = [{**top_box, "conf": eff_conf}]

        # Filter #2: Rasio & panjang bbox relatif khusus frame baki (800x348 / 800x600)
        if verdict["decision"] == "accept" and size_boxes and (img_w, img_h) in TRAY_RESOLUTIONS:
            top_box = size_boxes[0]
            top_lbl = top_box["label"]
            bounds = TRAY_GEOM_BOUNDS.get(top_lbl)
            if bounds is not None:
                x1, y1, x2, y2 = top_box["xyxy"]
                bw = max(0.0, x2 - x1)
                bh = max(0.0, y2 - y1)
                long_px = max(bw, bh)
                short_px = max(1.0, min(bw, bh))
                ratio = long_px / short_px
                long_frac = long_px / max(1.0, float(max(img_w, img_h)))
                r_min, r_max, lf_min, lf_max = bounds
                if not (r_min <= ratio <= r_max and lf_min <= long_frac <= lf_max):
                    top_conf = float(top_box["conf"])
                    verdict = {
                        **verdict,
                        "decision": "reject",
                        "action": "reject_gate",
                        "bottle_detected": False,
                        "bottle_count": 0,
                        "bottle_size": None,
                        "detection_type": "none",
                        "confidence": 0.0,
                        "reject_reason": "no_bottle_detected",
                        "note": (
                            f"REJECT (no_bottle_detected): [GEO-FILTER] "
                            f"ratio={ratio:.2f} (batas {top_lbl}:{r_min:.2f}-{r_max:.2f}), "
                            f"long_frac={long_frac:.2f} (batas {lf_min:.2f}-{lf_max:.2f}), "
                            f"skor_awal={top_conf * 100:.1f}%"
                        ),
                    }
                    size_boxes = []

    # Gabungan Opsi B (GREEN-SIZE-RESCUE sementara) + Opsi A (fallback jujur low_confidence_uncertain)
    if (
        dropped_green_boxes
        and len(dropped_green_boxes) == 1
        and not cap_boxes
        and not green_boxes
        and not c_cap
        and not f_cap
        and not c_grn
        and not f_grn
        and len(size_boxes) <= 1
        and verdict["decision"] != "accept"
        and verdict["reject_reason"] in ("no_bottle_detected", "low_confidence_uncertain")
        and (img_w, img_h) in TRAY_RESOLUTIONS
    ):
        _gb, _gf, _gm = dropped_green_boxes[0]
        _p1_g = float(_gb["conf"])
        _c_g = max((float(b["conf"]) for b in c_grn_raw), default=0.0)
        _f_g = max((float(b["conf"]) for b in f_grn_raw), default=0.0)
        _x1, _y1, _x2, _y2 = _gb["xyxy"]
        _bw, _bh = max(0.0, _x2 - _x1), max(0.0, _y2 - _y1)
        _long_px = max(_bw, _bh)
        _short_px = max(1.0, min(_bw, _bh))
        _ratio = _long_px / _short_px
        _lf = _long_px / max(1.0, float(max(img_w, img_h)))
        _est_sz = _estimate_size_from_long_frac(_lf)
        _bounds = TRAY_GEOM_BOUNDS.get(_est_sz)
        _geom_ok = (
            _bounds is not None
            and _bounds[0] <= _ratio <= _bounds[1]
            and _bounds[2] <= _lf <= _bounds[3]
        )
        _req_p1 = max(GREEN_RESCUE_P1_MIN, accept_min)
        _rescue_ok = (
            ENABLE_GREEN_SIZE_RESCUE
            and _geom_ok
            and _p1_g >= _req_p1
            and _c_g >= GREEN_RESCUE_P2_MIN
            and _f_g >= GREEN_RESCUE_P2_MIN
        )
        if _rescue_ok:
            _r_conf = round(_p1_g, 4)
            verdict = {
                **verdict,
                "bottle_detected": True,
                "bottle_count": 1,
                "bottle_size": _est_sz,
                "detection_type": "best.pt",
                "decision": "accept",
                "action": "open_gate",
                "confidence": _r_conf,
                "reject_reason": None,
                "note": (
                    f"ACCEPT (open_gate): Botol ukuran {_est_sz} {_r_conf * 100:.1f}% "
                    f"(best.pt) [GREEN-SIZE-RESCUE: P1={_p1_g * 100:.1f}%, "
                    f"CLAHE={_c_g * 100:.1f}%, FLIP={_f_g * 100:.1f}%, "
                    f"ratio={_ratio:.2f}, lf={_lf:.2f}, full={_gf:.1f}%, min={_gm:.1f}%]"
                ),
            }
            size_boxes = [{**_gb, "label": _est_sz, "conf": _r_conf}]
        elif not _geom_ok:
            verdict = {
                **verdict,
                "decision": "reject",
                "action": "reject_gate",
                "bottle_detected": False,
                "bottle_count": 0,
                "bottle_size": None,
                "detection_type": "none",
                "confidence": 0.0,
                "reject_reason": "no_bottle_detected",
                "note": (
                    f"REJECT (no_bottle_detected): [GEO-FILTER+GREEN-VERIFY] "
                    f"bukan botol hijau (full={_gf:.1f}%, min={_gm:.1f}%) & "
                    f"ratio={_ratio:.2f}/lf={_lf:.2f} di luar batas {_est_sz}"
                ),
            }
            size_boxes = []
        else:
            _fb_conf = round(float(size_boxes[0]["conf"]), 4) if size_boxes else 0.0
            _fb_sz = size_boxes[0]["label"] if size_boxes else _est_sz
            verdict = {
                **verdict,
                "bottle_detected": True,
                "bottle_count": 1,
                "bottle_size": _fb_sz,
                "detection_type": "best.pt",
                "decision": "reject",
                "action": "reject_gate",
                "confidence": _fb_conf,
                "reject_reason": "low_confidence_uncertain",
                "note": (
                    f"REJECT (low_confidence_uncertain): [GREEN-VERIFY] "
                    f"Bukan botol hijau (full={_gf:.1f}%, min={_gm:.1f}%), "
                    f"belum cukup konsisten 3 pass (P1={_p1_g * 100:.1f}%, "
                    f"CLAHE={_c_g * 100:.1f}%, FLIP={_f_g * 100:.1f}%) "
                    f"| Est. ukuran: {_fb_sz}"
                ),
            }
            if not size_boxes:
                size_boxes = [{**_gb, "label": _fb_sz, "conf": 0.0}]

    if (
        green_false_note
        and "GREEN-VERIFY" not in verdict.get("note", "")
        and "GREEN-SIZE-RESCUE" not in verdict.get("note", "")
    ):
        verdict = {**verdict, "note": f"{verdict.get('note', '')} {green_false_note}".strip()}

    # Validasi Lapis 2 Lokal: AI 2A (OpenCLIP Object Guard) + AI 2B (MobileNetV3-Small End-Pair)
    verdict, size_boxes, cap_boxes, ai2_ms = _apply_ai2_verification(
        image=image,
        verdict=verdict,
        size_boxes=size_boxes,
        cap_boxes=cap_boxes,
        green_boxes=green_boxes,
        accept_min=accept_min,
    )
    inference_ms += ai2_ms

    # Ambil hasil Cloud VLM paralel bila sudah dikirim di awal
    _pre_vlm = None
    if _vlm_future is not None:
        try:
            _pre_vlm = _vlm_future.result()
        except Exception as _exc:
            print(f"[VLM-WARN] Thread paralel VLM gagal: {_exc}")
    if _vlm_executor is not None:
        _vlm_executor.shutdown(wait=False)

    # Validasi Lapis 3 (Opsional): Cloud VLM Fallback / Verify-All
    verdict, size_boxes, cap_boxes, green_boxes, vlm_ms = _apply_vlm_fallback(
        image=image,
        verdict=verdict,
        size_boxes=size_boxes,
        cap_boxes=cap_boxes,
        green_boxes=green_boxes,
        accept_min=accept_min,
        precomputed_vlm=_pre_vlm,
    )
    # Saat paralel, hanya tambahkan sisa waktu VLM yang melebihi proses lokal
    if _pre_vlm is None:
        inference_ms += vlm_ms
    else:
        inference_ms = max(inference_ms, vlm_ms)

    # Estimasi ukuran untuk TUTUP/HIJAU bila model tidak mengeluarkan kotak ukuran (khusus baki)
    if (
        verdict["reject_reason"] in ("cap_detected", "green_bottle_detected")
        and not verdict["bottle_size"]
    ):
        _ih, _iw = image.shape[:2]
        if (_iw, _ih) in TRAY_RESOLUTIONS:
            ref_box = cap_boxes[0] if cap_boxes else (green_boxes[0] if green_boxes else None)
            if ref_box is not None:
                x1, y1, x2, y2 = ref_box["xyxy"]
                bw = max(0.0, x2 - x1)
                bh = max(0.0, y2 - y1)
                lf = max(bw, bh) / max(1.0, float(max(_iw, _ih)))
                est_sz = _estimate_size_from_long_frac(lf)
                note_now = verdict.get("note", "")
                est_tag = f"Est. ukuran: {est_sz} (geometri)"
                if "Ukuran tidak terbaca" in note_now:
                    note_now = note_now.replace("Ukuran tidak terbaca", est_tag)
                else:
                    note_now = f"{note_now} | {est_tag}"
                verdict = {
                    **verdict,
                    "bottle_size": est_sz,
                    "note": note_now,
                }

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

    payload = {
        "timestamp": verdict["timestamp"],
        "decision": verdict["decision"],
        "bottle_size": verdict["bottle_size"],
        "bottle_count": verdict["bottle_count"],
        "has_cap": verdict["has_cap"],
        "confidence": verdict["confidence"],
        "reject_reason": verdict["reject_reason"],
        "est_length_cm": est_length_cm,
        "est_width_cm": est_width_cm,
    }

    return {
        "verdict": verdict,
        "payload": payload,
        "result_bytes": result_bytes,
        "inference_ms": round(inference_ms, 2),
        "resolution": resolution,
        "size_kb": size_kb,
        "est_dim_cm": est_dim_cm,
        "est_length_cm": est_length_cm,
        "est_width_cm": est_width_cm,
        "timestamp_iso": timestamp_iso,
        "timestamp_local": timestamp_local,
        "time_short": time_short,
        "size_boxes": size_boxes,
        "cap_boxes": cap_boxes,
        "green_boxes": green_boxes,
    }


def rescan_image_readonly(raw_bytes: bytes, image: np.ndarray) -> dict:
    """
    Menjalankan ulang pipeline deteksi secara read-only untuk mode banding
    Riwayat Scan (tanpa mengubah state, snapshot, log, statistik, maupun antrean).
    """
    res = _execute_pipeline(raw_bytes=raw_bytes, image=image)
    verdict = res["verdict"]
    if IS_DEV:
        print(
            f"[RESCAN-RO] {verdict['decision']} ({verdict['action']}) | "
            f"Size={verdict['bottle_size']} Cap={verdict['has_cap']} "
            f"Conf={verdict['confidence'] * 100:.2f}% Time={res['inference_ms']:.1f}ms "
            f"Reason={verdict['reject_reason']}"
        )
    return {
        "timestamp": res["timestamp_local"],
        "timestamp_utc": res["timestamp_iso"],
        "decision": verdict["decision"],
        "action": verdict["action"],
        "bottle_detected": verdict["bottle_detected"],
        "bottle_count": verdict["bottle_count"],
        "bottle_size": verdict["bottle_size"],
        "has_cap": verdict["has_cap"],
        "detection_type": verdict["detection_type"],
        "confidence": verdict["confidence"],
        "reject_reason": verdict["reject_reason"],
        "inference_ms": res["inference_ms"],
        "resolution": res["resolution"],
        "size_kb": res["size_kb"],
        "est_dim_cm": res["est_dim_cm"],
        "est_length_cm": res["est_length_cm"],
        "est_width_cm": res["est_width_cm"],
        "note": verdict["note"],
        "response_json": res["payload"],
        "result_bytes": res["result_bytes"],
    }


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
            f"\n[SERVER] Foto diterima dari {source} ({client_ip}, {resolution}, {size_kb} KB). Memproses best.pt + AI2..."
        )

    res = _execute_pipeline(raw_bytes=raw_bytes, image=image)
    verdict = res["verdict"]
    payload = res["payload"]
    result_bytes = res["result_bytes"]
    inference_ms = res["inference_ms"]
    timestamp_iso = res["timestamp_iso"]
    timestamp_local = res["timestamp_local"]
    time_short = res["time_short"]
    est_dim_cm = res["est_dim_cm"]
    est_length_cm = res["est_length_cm"]
    est_width_cm = res["est_width_cm"]
    size_boxes = res["size_boxes"]
    cap_boxes = res["cap_boxes"]
    green_boxes = res["green_boxes"]

    print(
        f"[AI] {verdict['decision']} ({verdict['action']}) | "
        f"Size={verdict['bottle_size']} Cap={verdict['has_cap']} "
        f"Conf={verdict['confidence'] * 100:.2f}% Time={inference_ms:.1f}ms "
        f"Reason={verdict['reject_reason']}"
    )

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
        state.inference_ms = inference_ms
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
            "inference_ms": inference_ms,
            "size_kb": res["size_kb"],
            "resolution": res["resolution"],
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

    return payload, scan_id, inference_ms