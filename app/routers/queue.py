from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from app.config import PREVIEW_PATH
from app.services.logging_store import find_scan_entry, snapshot_paths
from app.services.queue_store import (
    build_pending_queue_zip,
    build_tag_dict,
    collect_max_sequence_map,
    ensure_item_tag,
    is_valid_queue_status,
    load_queue_items,
    load_queue_settings,
    queue_summary,
    save_queue_items,
    save_queue_settings,
    upsert_queue_item,
)
from app.state import queue_lock, state, state_lock

router = APIRouter(prefix="/api/queue")


class QueueSettingsPayload(BaseModel):
    auto_queue_esp: bool
    auto_queue_uncertain: bool
    auto_queue_green: bool


class QueueTagPayload(BaseModel):
    bottle_name: str = ""
    volume_ml: int | str | None = None
    size: str | None = None
    is_green: bool = False
    is_capped: bool = False
    is_bg: bool = False


class QueueStatusPayload(BaseModel):
    status: str | None = None
    tag: QueueTagPayload | None = None


@router.get("")
async def get_queue(status: str = "all"):
    with queue_lock:
        items = load_queue_items()
        settings = load_queue_settings()
    summary = queue_summary(items)
    filtered = [it for it in items if it.get("status") == status] if is_valid_queue_status(status) else items

    enriched = []
    for it in filtered:
        sid = int(it.get("scan_id") or 0)
        raw_snap, _ = snapshot_paths(sid)
        enriched.append({**it, "tag": ensure_item_tag(it), "has_snapshot": raw_snap.exists()})

    return {
        "summary": summary,
        "settings": settings,
        "max_sequences": collect_max_sequence_map(items),
        "items": enriched,
    }


@router.put("/settings")
async def update_queue_settings(payload: QueueSettingsPayload):
    with queue_lock:
        saved = save_queue_settings(payload.model_dump())
    return {"settings": saved}


@router.get("/export")
async def export_queue_zip(include_labels: bool = True):
    result = build_pending_queue_zip(include_labels=include_labels)
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Tidak ada foto berstatus pending yang siap diekspor.",
        )
    zip_bytes, exported_count = result
    filename = f"rvm_queue_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Exported-Count": str(exported_count),
            "Cache-Control": "no-store",
        },
    )


class FromPreviewPayload(BaseModel):
    tag: QueueTagPayload | None = None


@router.post("/from-preview")
async def add_preview_to_queue(payload: FromPreviewPayload | None = None):
    if not PREVIEW_PATH.exists():
        raise HTTPException(
            status_code=404,
            detail="Belum ada foto preview yang tersedia untuk disimpan.",
        )
    raw_bytes = PREVIEW_PATH.read_bytes()
    if not raw_bytes:
        raise HTTPException(
            status_code=400,
            detail="File preview kosong.",
        )

    with queue_lock:
        existing_items = load_queue_items()
        max_queue_id = max((int(it.get("scan_id") or 0) for it in existing_items), default=0)
    with state_lock:
        next_scan_id = max(state.scan_id, max_queue_id) + 1
        state.scan_id = next_scan_id

    raw_snap, _ = snapshot_paths(next_scan_id)
    raw_snap.parent.mkdir(parents=True, exist_ok=True)
    raw_snap.write_bytes(raw_bytes)

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = {
        "scan_id": next_scan_id,
        "source": "ESP32-CAM (Dataset 1x)",
        "timestamp": now_str,
        "decision": "reject",
        "reject_reason": None,
        "bottle_size": None,
        "confidence": 0.0,
    }
    item = upsert_queue_item(entry, reason_queued="dataset_1x", force_pending=True)
    if payload is not None and payload.tag is not None:
        with queue_lock:
            items = load_queue_items()
            target = next((it for it in items if int(it.get("scan_id") or 0) == next_scan_id), None)
            if target is not None:
                target["tag"] = build_tag_dict(
                    next_scan_id,
                    bottle_name=payload.tag.bottle_name,
                    volume_ml=payload.tag.volume_ml,
                    size=payload.tag.size,
                    is_green=payload.tag.is_green,
                    is_capped=payload.tag.is_capped,
                    is_bg=payload.tag.is_bg,
                    tagged=True,
                )
                target["updated_at"] = now_str
                save_queue_items(items)
                item = target
    with queue_lock:
        all_items = load_queue_items()
        summary = queue_summary(all_items)
        max_sequences = collect_max_sequence_map(all_items)
    return {
        "scan_id": next_scan_id,
        "item": {**item, "has_snapshot": True},
        "summary": summary,
        "max_sequences": max_sequences,
    }


@router.post("/{scan_id}")
async def add_to_queue(scan_id: int):
    raw_snap, _ = snapshot_paths(scan_id)
    if not raw_snap.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Snapshot foto asli scan #{scan_id} tidak ditemukan.",
        )
    entry = find_scan_entry(scan_id) or {
        "scan_id": scan_id,
        "source": "API / Lainnya",
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "decision": "reject",
        "reject_reason": None,
        "bottle_size": None,
        "confidence": 0.0,
    }
    item = upsert_queue_item(entry, reason_queued="manual", force_pending=True)
    with queue_lock:
        summary = queue_summary(load_queue_items())
    return {"item": {**item, "has_snapshot": True}, "summary": summary}


@router.patch("/{scan_id}")
async def update_queue_item(scan_id: int, payload: QueueStatusPayload):
    if payload.status is None and payload.tag is None:
        raise HTTPException(status_code=400, detail="Tidak ada perubahan yang dikirim.")

    next_status: str | None = None
    if payload.status is not None:
        next_status = payload.status.strip().lower()
        if not is_valid_queue_status(next_status):
            raise HTTPException(
                status_code=400,
                detail="Status tidak valid. Gunakan: pending, exported, atau skipped.",
            )

    with queue_lock:
        items = load_queue_items()
        target = next((it for it in items if int(it.get("scan_id") or 0) == scan_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Item antrean tidak ditemukan.")
        if next_status is not None:
            target["status"] = next_status
        if payload.tag is not None:
            target["tag"] = build_tag_dict(
                scan_id,
                bottle_name=payload.tag.bottle_name,
                volume_ml=payload.tag.volume_ml,
                size=payload.tag.size,
                is_green=payload.tag.is_green,
                is_capped=payload.tag.is_capped,
                is_bg=payload.tag.is_bg,
                tagged=True,
            )
        target["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_queue_items(items)
        summary = queue_summary(items)
    return {"item": target, "summary": summary}


@router.delete("/{scan_id}")
async def remove_from_queue(scan_id: int):
    with queue_lock:
        items = load_queue_items()
        next_items = [it for it in items if int(it.get("scan_id") or 0) != scan_id]
        if len(next_items) == len(items):
            raise HTTPException(status_code=404, detail="Item antrean tidak ditemukan.")
        save_queue_items(next_items)
        summary = queue_summary(next_items)
    return {"removed_scan_id": scan_id, "summary": summary}
