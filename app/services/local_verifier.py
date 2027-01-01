from __future__ import annotations

import os
import threading
from typing import Any

import cv2
import torch

_MODEL_LOCK = threading.Lock()
_CLIP_MODEL = None
_CLIP_PREPROCESS = None
_CLIP_TOKENIZER = None
_CLIP_DEVICE = None
_CLIP_FAILED = False

PROMPTS = [
    "a clear plastic bottle without cap",
    "a plastic bottle with cap closed",
    "a solid green plastic bottle",
    "a non-bottle object like aluminum can, cup, or rock",
]


def _load_clip():
    global _CLIP_MODEL, _CLIP_PREPROCESS, _CLIP_TOKENIZER, _CLIP_DEVICE, _CLIP_FAILED
    if _CLIP_FAILED:
        return None
    if _CLIP_MODEL is not None:
        return _CLIP_MODEL, _CLIP_PREPROCESS, _CLIP_TOKENIZER, _CLIP_DEVICE

    # Jangan bikin request kamera antre lama kalau thread lain sedang load model
    if not _MODEL_LOCK.acquire(blocking=False):
        return None
    try:
        if _CLIP_FAILED:
            return None
        if _CLIP_MODEL is not None:
            return _CLIP_MODEL, _CLIP_PREPROCESS, _CLIP_TOKENIZER, _CLIP_DEVICE

        import open_clip

        model_name = os.getenv("RVM_LOCAL_CLIP_MODEL", "ViT-B-32").strip() or "ViT-B-32"
        pretrained = os.getenv("RVM_LOCAL_CLIP_PRETRAINED", "openai").strip() or "openai"
        device = "cuda" if torch.cuda.is_available() else "cpu"
        model, _, preprocess = open_clip.create_model_and_transforms(
            model_name, pretrained=pretrained, device=device
        )
        model.eval()
        tokenizer = open_clip.get_tokenizer(model_name)
        _CLIP_MODEL = model
        _CLIP_PREPROCESS = preprocess
        _CLIP_TOKENIZER = tokenizer
        _CLIP_DEVICE = device
        return _CLIP_MODEL, _CLIP_PREPROCESS, _CLIP_TOKENIZER, _CLIP_DEVICE
    except Exception:
        _CLIP_FAILED = True
        return None
    finally:
        _MODEL_LOCK.release()


def verify_uncertain_locally(
    image: Any,
    xyxy: tuple[float, float, float, float] | None,
    local_size: str | None,
    local_conf: float,
    accept_min: float = 0.80,
) -> dict[str, Any]:
    enabled = os.getenv("RVM_LOCAL_VERIFIER_ENABLED", "0").strip().lower() in {"1", "true", "yes", "on"}
    if not enabled or not local_size or image is None:
        return {"used": False, "status": "disabled_or_no_image"}

    loaded = _load_clip()
    if loaded is None:
        return {"used": False, "status": "clip_unavailable_or_busy"}

    model, preprocess, tokenizer, device = loaded
    h, w = image.shape[:2]
    crop = image
    if xyxy is not None and len(xyxy) == 4:
        pad_x = max(10.0, (xyxy[2] - xyxy[0]) * 0.10)
        pad_y = max(10.0, (xyxy[3] - xyxy[1]) * 0.10)
        x1 = max(0, int(xyxy[0] - pad_x))
        y1 = max(0, int(xyxy[1] - pad_y))
        x2 = min(w, int(xyxy[2] + pad_x))
        y2 = min(h, int(xyxy[3] + pad_y))
        if x2 > x1 and y2 > y1:
            crop = image[y1:y2, x1:x2]

    from PIL import Image

    rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    pil_img = Image.fromarray(rgb)
    img_tensor = preprocess(pil_img).unsqueeze(0).to(device)
    text_tokens = tokenizer(PROMPTS).to(device)

    with torch.no_grad():
        img_feat = model.encode_image(img_tensor)
        txt_feat = model.encode_text(text_tokens)
        img_feat = img_feat / img_feat.norm(dim=-1, keepdim=True)
        txt_feat = txt_feat / txt_feat.norm(dim=-1, keepdim=True)
        probs = (100.0 * img_feat @ txt_feat.T).softmax(dim=-1).squeeze(0).cpu().tolist()

    p_clear, p_cap, p_green, p_bg = [float(x) for x in probs]
    min_agree = float(os.getenv("RVM_LOCAL_VERIFIER_MIN_PROB", "0.55") or "0.55")

    if p_clear >= min_agree and float(local_conf or 0.0) >= 0.45:
        conf_out = max(float(local_conf or 0.0), accept_min)
        return {"used": True, "decision": "accept", "label": local_size, "confidence": round(min(conf_out, 0.92), 4)}

    if p_cap >= 0.70:
        return {"used": True, "decision": "reject", "reason": "cap_detected", "confidence": round(p_cap, 4)}

    if p_green >= 0.70:
        return {"used": True, "decision": "reject", "reason": "green_bottle_detected", "confidence": round(p_green, 4)}

    if p_bg >= 0.75:
        return {"used": True, "decision": "reject", "reason": "no_bottle_detected", "confidence": round(p_bg, 4)}

    return {"used": False, "status": "no_strong_consensus"}