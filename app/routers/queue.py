from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from app.config import LABEL_STUDIO_CONFIGURED
from app.services.label_studio import push_pending_to_label_studio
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
from app.state import queue_lock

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
        "label_studio_configured": LABEL_STUDIO_CONFIGURED,
        "max_sequences": collect_max_sequence_map(items),
        "items": enriched,
    }


@router.put("/settings")
async def update_queue_settings(payload: QueueSettingsPayload):
    with queue_lock:
        saved = save_queue_settings(payload.model_dump())
    return {"settings": saved}


@router.post("/push-label-studio")
async def push_queue_to_label_studio(include_labels: bool = True):
    if not LABEL_STUDIO_CONFIGURED:
        raise HTTPException(
            status_code=400,
            detail="Isi LABEL_STUDIO_URL, LABEL_STUDIO_PROJECT_ID, dan LABEL_STUDIO_API_TOKEN di file .env terlebih dahulu.",
        )
    try:
        result = push_pending_to_label_studio(include_labels=include_labels)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Gagal terhubung ke Label Studio: {exc}",
        ) from exc

    if result["pushed_count"] == 0:
        raise HTTPException(
            status_code=404,
            detail="Tidak ada foto berstatus pending yang siap dikirim.",
        )
    with queue_lock:
        summary = queue_summary(load_queue_items())
    return {**result, "summary": summary}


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
