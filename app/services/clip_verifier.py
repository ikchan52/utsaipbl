import threading
import cv2
import numpy as np
import torch
from PIL import Image

try:
    import open_clip
except ImportError as exc:
    raise RuntimeError(
        "open_clip_torch belum terinstall. Jalankan: .\\.venv\\Scripts\\pip.exe install open_clip_torch"
    ) from exc


class LocalClipObjectGuard:
    """
    AI 2A (Object Guard) berbasis OpenCLIP zero-shot lokal.
    Tugas tunggal: memverifikasi apakah objek pada crop YOLO adalah
    botol plastik (bottle) atau benda asing / background (foreign).
    """

    PROMPTS = {
        "bottle": [
            "a plastic water bottle or soda bottle lying sideways",
            "a clear transparent or green PET plastic bottle",
            "an empty drinking water bottle with a plastic wrapper label",
        ],
        "foreign": [
            "a metal aluminum soda can or drink can",
            "a plastic drinking cup, coffee cup, or glass",
            "a stone, rock, wallet, cloth, or crumpled paper",
            "an empty tray surface without any bottle",
        ],
    }

    def __init__(self, model_name: str = "ViT-B-32", pretrained: str = "laion2b_s34b_b79k"):
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model_name = model_name
        self.pretrained = pretrained
        self._lock = threading.Lock()
        self._model = None
        self._preprocess = None
        self._text_features = None
        self._labels = list(self.PROMPTS.keys())

    def _ensure_loaded(self):
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            model, _, preprocess = open_clip.create_model_and_transforms(
                self.model_name, pretrained=self.pretrained, device=self.device
            )
            model.eval()
            tokenizer = open_clip.get_tokenizer(self.model_name)
            feats = []
            with torch.no_grad():
                for label in self._labels:
                    tokens = tokenizer(self.PROMPTS[label]).to(self.device)
                    tf = model.encode_text(tokens)
                    tf = tf / tf.norm(dim=-1, keepdim=True)
                    mf = tf.mean(dim=0, keepdim=True)
                    feats.append(mf / mf.norm(dim=-1, keepdim=True))
            self._text_features = torch.cat(feats, dim=0)
            self._preprocess = preprocess
            self._model = model

    @staticmethod
    def _letterbox_square(bgr: np.ndarray, pad_color=(20, 20, 20)) -> np.ndarray:
        h, w = bgr.shape[:2]
        s = max(h, w)
        out = np.full((s, s, 3), pad_color, dtype=np.uint8)
        y0 = (s - h) // 2
        x0 = (s - w) // 2
        out[y0:y0 + h, x0:x0 + w] = bgr
        return out

    def verify_object(self, bgr_image: np.ndarray, xyxy=None, pad_frac: float = 0.06) -> dict:
        self._ensure_loaded()
        h, w = bgr_image.shape[:2]
        if xyxy is None:
            crop = bgr_image
        else:
            x1, y1, x2, y2 = (float(v) for v in xyxy)
            px = max(0.0, x2 - x1) * pad_frac
            py = max(0.0, y2 - y1) * pad_frac
            cx1 = max(0, int(y1 * 0) + int(x1 - px))
            cy1 = max(0, int(y1 - py))
            cx2 = min(w, int(x2 + px))
            cy2 = min(h, int(y2 + py))
            crop = bgr_image[cy1:cy2, cx1:cx2] if (cx2 > cx1 and cy2 > cy1) else bgr_image

        sq = self._letterbox_square(crop)
        pil_img = Image.fromarray(cv2.cvtColor(sq, cv2.COLOR_BGR2RGB))
        img_tensor = self._preprocess(pil_img).unsqueeze(0).to(self.device)
        with self._lock, torch.no_grad():
            img_feat = self._model.encode_image(img_tensor)
            img_feat = img_feat / img_feat.norm(dim=-1, keepdim=True)
            probs = (100.0 * img_feat @ self._text_features.T).softmax(dim=-1)[0]

        bottle_p = round(float(probs[0].item()), 4)
        foreign_p = round(float(probs[1].item()), 4)
        return {
            "top_label": "bottle" if bottle_p >= foreign_p else "foreign",
            "bottle": bottle_p,
            "foreign": foreign_p,
        }


_CLIP_SINGLETON = None
_CLIP_LOCK = threading.Lock()


def get_clip_verifier() -> LocalClipObjectGuard:
    global _CLIP_SINGLETON
    if _CLIP_SINGLETON is None:
        with _CLIP_LOCK:
            if _CLIP_SINGLETON is None:
                _CLIP_SINGLETON = LocalClipObjectGuard()
    return _CLIP_SINGLETON