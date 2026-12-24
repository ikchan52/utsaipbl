import base64
from datetime import datetime

import httpx

from app.config import (
    LABEL_STUDIO_API_TOKEN,
    LABEL_STUDIO_CONFIGURED,
    LABEL_STUDIO_FROM_NAME,
    LABEL_STUDIO_PROJECT_ID,
    LABEL_STUDIO_TO_NAME,
    LABEL_STUDIO_URL,
    QUEUE_CLASSES,
)
from app.services.logging_store import snapshot_paths
from app.services.queue_store import (
    allocate_export_stems,
    apply_tag_to_boxes,
    ensure_item_tag,
    load_queue_items,
    save_queue_items,
)
from app.state import queue_lock


def _yolo_boxes_to_ls_results(yolo_boxes: list[list[float]]) -> list[dict]:
    results = []
    for row in yolo_boxes:
        if len(row) != 5:
            continue
        cls_id, xc, yc, bw, bh = row
        idx = int(cls_id)
        if not (0 <= idx < len(QUEUE_CLASSES)):
            continue
        label = QUEUE_CLASSES[idx]
        x_pct = max(0.0, min(100.0, (float(xc) - float(bw) / 2.0) * 100.0))
        y_pct = max(0.0, min(100.0, (float(yc) - float(bh) / 2.0) * 100.0))
        w_pct = max(0.0, min(100.0 - x_pct, float(bw) * 100.0))
        h_pct = max(0.0, min(100.0 - y_pct, float(bh) * 100.0))
        results.append(
            {
                "from_name": LABEL_STUDIO_FROM_NAME,
                "to_name": LABEL_STUDIO_TO_NAME,
                "type": "rectanglelabels",
                "value": {
                    "x": round(x_pct, 3),
                    "y": round(y_pct, 3),
                    "width": round(w_pct, 3),
                    "height": round(h_pct, 3),
                    "rotation": 0,
                    "rectanglelabels": [label],
                },
            }
        )
    return results


def push_pending_to_label_studio(include_labels: bool = True) -> dict:
    if not LABEL_STUDIO_CONFIGURED:
        raise RuntimeError(
            "Konfigurasi Label Studio di .env belum lengkap (URL, PROJECT_ID, API_TOKEN)."
        )

    with queue_lock:
        items = load_queue_items()
        exportable: list[dict] = []
        for it in items:
            if it.get("status") != "pending":
                continue
            sid = int(it.get("scan_id") or 0)
            raw_snap, _ = snapshot_paths(sid)
            if raw_snap.exists():
                exportable.append(it)

    if not exportable:
        return {"pushed_count": 0, "failed_count": 0, "errors": []}

    allocated = allocate_export_stems(exportable, items)
    tasks = []
    sent_ids: list[int] = []
    for it in exportable:
        sid = int(it.get("scan_id") or 0)
        raw_snap, _ = snapshot_paths(sid)
        tag = ensure_item_tag(it)
        final_stem = allocated[sid]
        encoded = base64.b64encode(raw_snap.read_bytes()).decode("ascii")
        task: dict = {
            "data": {
                LABEL_STUDIO_TO_NAME: f"data:image/jpeg;base64,{encoded}",
                "scan_id": sid,
                "filename": f"{final_stem}.jpg",
                "bottle_name": tag["bottle_name"],
                "volume_ml": tag["volume_ml"],
                "target_class": tag["target_class"] or "BG",
                "is_green": tag["is_green"],
                "is_capped": tag["is_capped"],
                "source": it.get("source", "-"),
            }
        }
        if include_labels:
            remapped = apply_tag_to_boxes(it.get("yolo_boxes") or [], tag)
            ls_results = _yolo_boxes_to_ls_results(remapped)
            if ls_results:
                task["predictions"] = [
                    {
                        "model_version": "best.pt-v2",
                        "score": float(it.get("pred_conf") or 0.0),
                        "result": ls_results,
                    }
                ]
        tasks.append(task)
        sent_ids.append(sid)

    url = f"{LABEL_STUDIO_URL}/api/projects/{LABEL_STUDIO_PROJECT_ID}/import"
    headers = {
        "Authorization": f"Token {LABEL_STUDIO_API_TOKEN}",
        "Content-Type": "application/json",
    }

    with httpx.Client(timeout=30.0) as client:
        resp = client.post(url, headers=headers, json=tasks)
        if resp.status_code >= 400:
            detail = resp.text[:240]
            raise RuntimeError(
                f"Label Studio menolak request (HTTP {resp.status_code}): {detail}"
            )

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sent_set = set(sent_ids)
    with queue_lock:
        fresh_items = load_queue_items()
        for it in fresh_items:
            sid = int(it.get("scan_id") or 0)
            if sid in sent_set:
                tag = ensure_item_tag(it)
                tag["export_stem"] = allocated[sid]
                it["tag"] = tag
                it["status"] = "exported"
                it["updated_at"] = now_str
        save_queue_items(fresh_items)

    return {"pushed_count": len(sent_ids), "failed_count": 0, "errors": []}
