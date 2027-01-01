import base64
from datetime import datetime

import cv2
from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
import numpy as np

from app.events import publish_event
from app.services.inference import rescan_image_readonly
from app.services.logging_store import (
    append_log_record,
    build_history_csv,
    delete_scan_from_history,
    find_scan_entry,
    load_all_scan_records,
    snapshot_paths,
)
from app.state import ScanStats, state, state_lock

router = APIRouter(prefix="/api/history")


@router.delete("")
async def clear_history():
    with state_lock:
        state.stats = ScanStats()
        state.history.clear()
        append_log_record(
            {
                "event": "clear",
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    publish_event("status")
    return {"status": "cleared"}


@router.delete("/{scan_id}")
async def delete_history_item(scan_id: int):
    removed = delete_scan_from_history(scan_id)
    if not removed:
        raise HTTPException(status_code=404, detail=f"Riwayat scan #{scan_id} tidak ditemukan.")
    publish_event("status")
    return {"status": "deleted", "scan_id": scan_id}


@router.get("/export")
async def export_history_csv(scope: str = "active"):
    if scope == "all":
        with state_lock:
            rows = load_all_scan_records()
    else:
        with state_lock:
            rows = list(reversed(state.history))

    csv_bytes = build_history_csv(rows)
    filename = f"diagnostic_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/{scan_id}/image/raw")
async def get_history_raw_image(scan_id: int):
    raw_path, _ = snapshot_paths(scan_id)
    if not raw_path.exists():
        raise HTTPException(status_code=404, detail="Snapshot foto asli tidak ditemukan.")
    return FileResponse(
        raw_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/{scan_id}/image/result")
async def get_history_result_image(scan_id: int):
    _, result_path = snapshot_paths(scan_id)
    if not result_path.exists():
        raise HTTPException(status_code=404, detail="Snapshot hasil deteksi tidak ditemukan.")
    return FileResponse(
        result_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.post("/{scan_id}/rescan")
async def rescan_history_item(scan_id: int):
    raw_path, _ = snapshot_paths(scan_id)
    if scan_id <= 0 or not raw_path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Snapshot foto asli scan #{scan_id} tidak ditemukan.",
        )

    raw_bytes = raw_path.read_bytes()
    image = cv2.imdecode(np.frombuffer(raw_bytes, np.uint8), cv2.IMREAD_COLOR)
    if image is None or image.size == 0:
        raise HTTPException(
            status_code=422,
            detail=f"Snapshot scan #{scan_id} rusak atau bukan gambar yang valid.",
        )

    try:
        new_res = await run_in_threadpool(rescan_image_readonly, raw_bytes, image)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Gagal menjalankan scan ulang: {exc}",
        ) from exc

    result_bytes = new_res.pop("result_bytes")
    result_image_b64 = base64.b64encode(result_bytes).decode("ascii")
    old_entry = find_scan_entry(scan_id)

    diff = None
    if old_entry is not None:
        decision_changed = old_entry.get("decision") != new_res.get("decision")
        size_changed = (old_entry.get("bottle_size") or None) != (new_res.get("bottle_size") or None)
        cap_changed = bool(old_entry.get("has_cap", False)) != bool(new_res.get("has_cap", False))
        reason_changed = (old_entry.get("reject_reason") or None) != (new_res.get("reject_reason") or None)
        conf_delta = round(float(new_res.get("confidence", 0.0)) - float(old_entry.get("confidence", 0.0)), 4)
        diff = {
            "any_changed": bool(decision_changed or size_changed or cap_changed or reason_changed),
            "decision_changed": decision_changed,
            "size_changed": size_changed,
            "cap_changed": cap_changed,
            "reason_changed": reason_changed,
            "confidence_delta": conf_delta,
        }

    return {
        "scan_id": scan_id,
        "readonly": True,
        "old": old_entry,
        "new": new_res,
        "diff": diff,
        "result_image_data_url": f"data:image/jpeg;base64,{result_image_b64}",
    }