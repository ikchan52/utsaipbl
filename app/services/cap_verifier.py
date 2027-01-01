import threading
from pathlib import Path

import cv2
import numpy as np
import torch
import torch.nn as nn
from PIL import Image
from torchvision import models, transforms

DEFAULT_CAP_MODEL_PATH = Path(__file__).resolve().parents[2] / "best_cap_clf.pt"


class LocalCapVerifier:
    """
    AI 2B (Cap Guard) berbasis MobileNetV3-Small End-Pair.
    Membuang bagian tengah botol (area label) dan hanya mengevaluasi
    gabungan potongan ujung kiri + kanan dengan 2x TTA.
    """

    def __init__(self, model_path: str | Path = DEFAULT_CAP_MODEL_PATH):
        self.model_path = Path(model_path)
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self._lock = threading.Lock()
        self._model = None
        self._tf = None
        self._cfg = None

    def _ensure_loaded(self):
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            if not self.model_path.is_file():
                raise FileNotFoundError(f"Model cap verifier tidak ditemukan: {self.model_path}")
            ckpt = torch.load(self.model_path, map_location=self.device, weights_only=False)
            model = models.mobilenet_v3_small(weights=None)
            model.classifier[3] = nn.Linear(model.classifier[3].in_features, 1)
            model.load_state_dict(ckpt["state_dict"])
            model.to(self.device)
            model.eval()
            self._cfg = {
                "frac": float(ckpt.get("frac", 0.33)),
                "pad": float(ckpt.get("pad", 0.05)),
                "strip_w": int(ckpt.get("strip_w", 256)),
                "strip_h": int(ckpt.get("strip_h", 128)),
                "mean": list(ckpt.get("mean", [0.485, 0.456, 0.406])),
                "std": list(ckpt.get("std", [0.229, 0.224, 0.225])),
            }
            self._tf = transforms.Compose([
                transforms.ToTensor(),
                transforms.Normalize(self._cfg["mean"], self._cfg["std"]),
            ])
            self._model = model

    @staticmethod
    def _letterbox_rect(bgr: np.ndarray, tw: int, th: int, pad_color=(20, 20, 20)) -> np.ndarray:
        h, w = bgr.shape[:2]
        if h == 0 or w == 0:
            return np.full((th, tw, 3), pad_color, dtype=np.uint8)
        scale = min(tw / float(w), th / float(h))
        nw = max(1, int(round(w * scale)))
        nh = max(1, int(round(h * scale)))
        interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
        resized = cv2.resize(bgr, (nw, nh), interpolation=interp)
        out = np.full((th, tw, 3), pad_color, dtype=np.uint8)
        y0 = (th - nh) // 2
        x0 = (tw - nw) // 2
        out[y0:y0 + nh, x0:x0 + nw] = resized
        return out

    def _make_end_pair(self, bgr: np.ndarray, xyxy, swap: bool = False, hflip_each: bool = False) -> np.ndarray:
        cfg = self._cfg
        h, w = bgr.shape[:2]
        x1, y1, x2, y2 = (float(v) for v in xyxy)
        bw = max(1.0, x2 - x1)
        bh = max(1.0, y2 - y1)
        px = bw * cfg["pad"]
        py = bh * cfg["pad"]
        cx1 = max(0, int(round(x1 - px)))
        cy1 = max(0, int(round(y1 - py)))
        cx2 = min(w, int(round(x2 + px)))
        cy2 = min(h, int(round(y2 + py)))
        if cx2 <= cx1 or cy2 <= cy1:
            return np.full((cfg["strip_h"] * 2, cfg["strip_w"], 3), 20, dtype=np.uint8)
        crop = bgr[cy1:cy2, cx1:cx2]
        if crop.shape[0] > crop.shape[1]:
            crop = cv2.rotate(crop, cv2.ROTATE_90_CLOCKWISE)
        _, cw = crop.shape[:2]
        sw = max(2, min(cw, int(round(cw * cfg["frac"]))))
        left = crop[:, :sw]
        right = crop[:, max(0, cw - sw):]
        if hflip_each:
            left = cv2.flip(left, 1)
            right = cv2.flip(right, 1)
        if swap:
            left, right = right, left
        return np.vstack([
            self._letterbox_rect(left, cfg["strip_w"], cfg["strip_h"]),
            self._letterbox_rect(right, cfg["strip_w"], cfg["strip_h"]),
        ])

    def verify_cap(self, bgr_image: np.ndarray, xyxy) -> dict:
        self._ensure_loaded()
        p_a = self._make_end_pair(bgr_image, xyxy, swap=False, hflip_each=False)
        p_b = self._make_end_pair(bgr_image, xyxy, swap=True, hflip_each=True)
        xa = self._tf(Image.fromarray(cv2.cvtColor(p_a, cv2.COLOR_BGR2RGB)))
        xb = self._tf(Image.fromarray(cv2.cvtColor(p_b, cv2.COLOR_BGR2RGB)))
        batch = torch.stack([xa, xb], dim=0).to(self.device)
        with self._lock, torch.no_grad():
            probs = torch.sigmoid(self._model(batch)).squeeze(1).cpu().numpy()
        pa, pb = float(probs[0]), float(probs[1])
        pm = round(0.5 * (pa + pb), 4)
        return {
            "cap_prob": pm,
            "prob_a": round(pa, 4),
            "prob_b": round(pb, 4),
            "is_cap": pm >= 0.50,
        }


_CAP_SINGLETON = None
_CAP_LOCK = threading.Lock()


def get_cap_verifier(model_path: str | Path = DEFAULT_CAP_MODEL_PATH) -> LocalCapVerifier:
    global _CAP_SINGLETON
    if _CAP_SINGLETON is None:
        with _CAP_LOCK:
            if _CAP_SINGLETON is None:
                _CAP_SINGLETON = LocalCapVerifier(model_path=model_path)
    return _CAP_SINGLETON