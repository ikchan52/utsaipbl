from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response

from app.events import publish_event
from app.services.logging_store import (
    append_log_record,
    build_history_csv,
    delete_scan_from_history,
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
