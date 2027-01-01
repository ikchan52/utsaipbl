from __future__ import annotations

import os
from pathlib import Path
import cv2
import numpy as np

try:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
    _TORCH_OK = True
except Exception:
    _TORCH_OK = False


class _CSDN_Tem(nn.Module):
    def __init__(self, in_ch: int, out_ch: int):
        super().__init__()
        self.depth_conv = nn.Conv2d(in_ch, in_ch, 3, 1, 1, groups=in_ch, bias=True)
        self.point_conv = nn.Conv2d(in_ch, out_ch, 1, 1, 0, bias=True)

    def forward(self, x):
        return self.point_conv(self.depth_conv(x))


class _EnhanceNetNoPool(nn.Module):
    """Arsitektur Zero-DCE++ ringan untuk normalisasi pencahayaan adaptif."""
    def __init__(self, scale_factor: int = 12):
        super().__init__()
        self.relu = nn.ReLU(inplace=True)
        self.scale_factor = scale_factor
        number_f = 32
        self.e_conv1 = _CSDN_Tem(3, number_f)
        self.e_conv2 = _CSDN_Tem(number_f, number_f)
        self.e_conv3 = _CSDN_Tem(number_f, number_f)
        self.e_conv4 = _CSDN_Tem(number_f, number_f)
        self.e_conv5 = _CSDN_Tem(number_f * 2, number_f)
        self.e_conv6 = _CSDN_Tem(number_f * 2, number_f)
        self.e_conv7 = _CSDN_Tem(number_f * 2, 3)

    def enhance(self, x, x_r):
        x = x + x_r * (torch.pow(x, 2) - x)
        x = x + x_r * (torch.pow(x, 2) - x)
        x = x + x_r * (torch.pow(x, 2) - x)
        enhance_image_1 = x + x_r * (torch.pow(x, 2) - x)
        x = enhance_image_1 + x_r * (torch.pow(enhance_image_1, 2) - enhance_image_1)
        x = x + x_r * (torch.pow(x, 2) - x)
        x = x + x_r * (torch.pow(x, 2) - x)
        enhance_image = x + x_r * (torch.pow(x, 2) - x)
        return enhance_image

    def forward(self, x):
        x_down = x if self.scale_factor == 1 else F.interpolate(x, scale_factor=1 / self.scale_factor, mode="bilinear", align_corners=False)
        x1 = self.relu(self.e_conv1(x_down))
        x2 = self.relu(self.e_conv2(x1))
        x3 = self.relu(self.e_conv3(x2))
        x4 = self.relu(self.e_conv4(x3))
        x5 = self.relu(self.e_conv5(torch.cat([x3, x4], 1)))
        x6 = self.relu(self.e_conv6(torch.cat([x2, x5], 1)))
        x_r = torch.tanh(self.e_conv7(torch.cat([x1, x6], 1)))
        if self.scale_factor != 1:
            x_r = F.interpolate(x_r, size=x.shape[2:], mode="bilinear", align_corners=False)
        return self.enhance(x, x_r)


_MODEL = None
_DEVICE = None
_MODEL_LOADED = False


def _load_model():
    global _MODEL, _DEVICE, _MODEL_LOADED
    if _MODEL_LOADED:
        return _MODEL
    _MODEL_LOADED = True

    if not _TORCH_OK:
        return None

    weights_path = Path(os.getenv("DCE_WEIGHTS_PATH", r"C:\Project\utsaipbl\app\weights\Epoch99.pth"))
    if not weights_path.exists():
        return None

    try:
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        model = _EnhanceNetNoPool(scale_factor=12).to(device)
        state = torch.load(str(weights_path), map_location=device)
        model.load_state_dict(state)
        model.eval()
        _MODEL = model
        _DEVICE = device
    except Exception:
        _MODEL = None
    return _MODEL


def _lift_shadows_lab(image: np.ndarray, strength: float) -> np.ndarray:
    """Angkat area bayangan gelap secara lokal + redam silau tanpa meratakan seluruh kontras."""
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    l_f = l_ch.astype(np.float32)

    glare_mask = l_f > 235.0
    if np.any(glare_mask):
        l_f[glare_mask] = 235.0 + (l_f[glare_mask] - 235.0) * 0.35

    # Shadow lift halus pada piksel gelap (L < 120)
    shadow_weight = np.clip((120.0 - l_f) / 120.0, 0.0, 1.0)
    l_f = l_f + shadow_weight * (strength * 38.0)

    l_out = np.clip(l_f, 0, 255).astype(np.uint8)
    clahe = cv2.createCLAHE(clipLimit=1.35, tileGridSize=(8, 8))
    l_out = clahe.apply(l_out)
    return cv2.cvtColor(cv2.merge((l_out, a_ch, b_ch)), cv2.COLOR_LAB2BGR)


def _save_debug_preview(orig: np.ndarray, out: np.ndarray, mode_label: str, orig_mean: float) -> None:
    if os.getenv("DCE_SAVE_DEBUG", "true").strip().lower() not in ("1", "true", "yes", "on"):
        return
    try:
        debug_dir = Path(os.getenv("DCE_DEBUG_DIR", r"C:\Project\utsaipbl\app\debug_dce"))
        debug_dir.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(debug_dir / "latest_vlm.jpg"), out)

        out_mean = float(cv2.cvtColor(out, cv2.COLOR_BGR2GRAY).mean())
        left = orig.copy()
        right = out.copy()
        cv2.putText(left, f"ASLI/YOLO (mean={orig_mean:.1f})", (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2, cv2.LINE_AA)
        cv2.putText(right, f"{mode_label} (mean={out_mean:.1f})", (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2, cv2.LINE_AA)

        if left.shape[:2] != right.shape[:2]:
            right = cv2.resize(right, (left.shape[1], left.shape[0]))
        cv2.imwrite(str(debug_dir / "latest_compare.jpg"), np.hstack([left, right]))
    except Exception:
        pass


def enhance_image_for_vlm(image: np.ndarray) -> np.ndarray:
    """Mode mandiri: adaptif kuat saat lampu mati, lembut saat lampu hidup."""
    if image is None or image.size == 0:
        return image
    if os.getenv("DCE_ENABLE", "true").strip().lower() not in ("1", "true", "yes", "on"):
        return image

    try:
        gray_mean = float(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).mean())
        dark_thresh = float(os.getenv("DCE_DARK_THRESHOLD", "95"))
        glare_ratio = float(np.mean(image >= 245))

        if gray_mean >= dark_thresh and glare_ratio < 0.04:
            _save_debug_preview(image, image, "BYPASS (TERANG)", gray_mean)
            return image

        # Semakin gelap, semakin tinggi blend agar mandiri tanpa lampu eksternal
        if gray_mean < 55.0:
            blend = float(os.getenv("DCE_DARK_BLEND", "0.72"))
            lift_strength = 0.85
        else:
            blend = float(os.getenv("DCE_BLEND", "0.45"))
            lift_strength = 0.40
        blend = max(0.0, min(1.0, blend))

        model = _load_model()
        if model is not None and _DEVICE is not None and gray_mean < dark_thresh:
            rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
            inp = torch.from_numpy(rgb).permute(2, 0, 1).unsqueeze(0).to(_DEVICE)
            with torch.no_grad():
                out = model(inp)
            out_np = (out.squeeze(0).permute(1, 2, 0).clamp(0, 1).cpu().numpy() * 255.0).astype(np.uint8)
            enhanced = cv2.cvtColor(out_np, cv2.COLOR_RGB2BGR)
            blended = cv2.addWeighted(enhanced, blend, image, 1.0 - blend, 0)
            result = _lift_shadows_lab(blended, strength=lift_strength)
            dev_tag = "CUDA" if _DEVICE.type == "cuda" else "CPU"
            _save_debug_preview(image, result, f"DCE-AUTO {dev_tag} ({int(blend*100)}%)", gray_mean)
            return result

        result = _lift_shadows_lab(image, strength=lift_strength if gray_mean < dark_thresh else 0.25)
        _save_debug_preview(image, result, "LAB-AUTO", gray_mean)
        return result
    except Exception:
        return image
