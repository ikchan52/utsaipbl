from __future__ import annotations
from app.services.dce_enhancer import enhance_image_for_vlm

import base64
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.request

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = PROJECT_ROOT / ".env"
GEMINI_BASE_URL_DEFAULT = "https://generativelanguage.googleapis.com/v1beta"
OPENAI_BASE_URL_DEFAULT = "https://api.openai.com/v1"

VLM_PROMPT = """Anda adalah pemeriksa visual utama (Guru) untuk mesin Reverse Vending Machine (RVM) botol plastik minuman di Indonesia.
Periksa foto objek di dalam baki kamera secara sangat teliti (termasuk gambar ke-2 jika berupa ZOOM leher botol), perhitungkan pantulan cahaya/silau LED.

Aturan penilaian ketat:
1. is_plastic_bottle: true HANYA jika objek adalah botol plastik minuman (PET) sekali pakai (mis. Aqua, Le Minerale, Cleo, Club, Sprite, Coca-Cola, Teh Pucuk, Mizone, Pocari, dll). Set false jika objek BUKAN botol minuman: baki kosong, tangan, dus/kotak kemasan, kaleng, botol kaca, gelas plastik/cup, botol lem/kimia/ujung runcing, atau wadah plastik non-minuman.
2. bottle_count: jumlah botol plastik minuman yang terlihat (integer; 0 jika bukan botol minuman).
3. has_cap: "yes" HANYA jika penutup/tutup botol padat masih menutup rapat mulut botol. Nilai "no" jika mulut/lubang ulir botol terbuka jelas ? MESKIPUN masih ada ring segel / tamper ring tipis berwarna biru/hijau/merah di pangkal leher, JANGAN pernah mengira ring segel sebagai tutup. Nilai "unsure" jika ujung leher tertutup silau ekstrem, gelap, atau terpotong frame.
4. is_green_bottle: "yes" HANYA jika SELURUH bahan/bodi plastik botol berwarna hijau (full green PET, mis. botol Sprite hijau pekat/hijau transparan). Nilai "no" jika bodi plastik sebenarnya bening/transparan/biru sangat muda meskipun memiliki label, stiker, atau ring segel berwarna hijau. Nilai "unsure" jika benar-benar ragu.
5. is_intact: "yes" jika seluruh badan botol dari leher sampai dasar masih menyatu utuh DAN relatif kosong/bersih ? botol PENYOK, TERTEKAN, GEPENG, atau DIREMAS tetap "yes" (BOLEH masuk/ACCEPT). Nilai "no" jika botol RUSAK parah (terpotong/tergunting, terbelah dua, setengah badan, bolong/berlubang, sobek besar, bagian badan hilang), jelas MASIH BERISI CAIRAN banyak, atau sangat kotor berlumpur/berminyak. Nilai "unsure" jika ragu.
6. estimated_size: identifikasi MEREK & ANGKA VOLUME (mL/L) pada label atau bentuk khas botolnya terlebih dahulu sebelum menebak ukuran:
   - "S" (~200-390mL): Aqua 330mL, Le Minerale 330mL, Teh Pucuk 350mL, Sprite/Fanta/Coca-Cola 250-390mL.
   - "M" (~450-650mL): Aqua 600mL, Le Minerale 600mL, Cleo 550mL, Club 600mL, Mizone 500mL, Pocari 500mL.
   - "L" (~750-1200mL): Aqua 750mL, botol 1L/1000mL.
   - "XL" (~1500mL): Aqua 1.5L, Le Minerale 1.5L, Sprite/Coca-Cola 1.5L, atau botol besar 1500mL lainnya.
   - "unknown": jika bukan botol minuman atau benar-benar tidak yakin.
7. confidence: tingkat keyakinan keseluruhan 0.0 sampai 1.0.
8. reason: sebutkan status tutup + kondisi + warna label/bodi (maksimal 18 kata, bahasa Indonesia). HANYA tulis nama merek (mis. Aqua, Sprite, Le Minerale) jika TEKS atau LOGO merek benar-benar terbaca jelas di foto; JANGAN menebak merek?jika tidak terbaca jelas, tulis "Botol plastik bening (merek tidak terbaca)". Contoh:
   - "Botol plastik bening (merek tidak terbaca) berlabel hijau tanpa tutup, utuh."
   - "Botol plastik bening 1500mL diremas tapi masih utuh tanpa tutup."
   - "Botol plastik bodi hijau penuh tanpa tutup, ditolak karena hijau."
   - "Bukan botol minuman (dus kemasan / botol lem ujung runcing)."

Balas HANYA JSON valid tanpa teks tambahan atau markdown:
{
  "is_plastic_bottle": true,
  "bottle_count": 1,
  "has_cap": "no",
  "is_green_bottle": "no",
  "is_intact": "yes",
  "estimated_size": "M",
  "confidence": 0.9,
  "reason": "penjelasan singkat"
}"""


def _parse_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except Exception:
        return values
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def _get_setting(dotenv_vals: dict[str, str], key: str, default: str = "") -> str:
    env_val = os.environ.get(key)
    if env_val is not None and env_val.strip() != "":
        return env_val.strip()
    return str(dotenv_vals.get(key, default)).strip()


def _parse_bool(raw: str, default: bool = False) -> bool:
    val = str(raw or "").strip().lower()
    if val in ("1", "true", "yes", "on", "ya"):
        return True
    if val in ("0", "false", "no", "off", "tidak"):
        return False
    return default


def _parse_float(raw: str, default: float, min_val: float, max_val: float) -> float:
    try:
        num = float(str(raw).strip())
    except Exception:
        return default
    return max(min_val, min(max_val, num))


def _parse_int(raw: str, default: int, min_val: int, max_val: int) -> int:
    try:
        num = int(float(str(raw).strip()))
    except Exception:
        return default
    return max(min_val, min(max_val, num))


def load_vlm_config() -> dict:
    dotenv_vals = _parse_dotenv(ENV_PATH)
    enabled = _parse_bool(_get_setting(dotenv_vals, "VLM_ENABLED", "false"), False)
    provider = _get_setting(dotenv_vals, "VLM_PROVIDER", "gemini").lower()
    if provider not in ("gemini", "openai_compat"):
        provider = "gemini"
    mode = _get_setting(dotenv_vals, "VLM_MODE", "shadow").lower()
    if mode not in ("shadow", "active"):
        mode = "shadow"
    api_key = _get_setting(dotenv_vals, "VLM_API_KEY", "")
    model = _get_setting(dotenv_vals, "VLM_MODEL", "")
    default_base = GEMINI_BASE_URL_DEFAULT if provider == "gemini" else OPENAI_BASE_URL_DEFAULT
    base_url = _get_setting(dotenv_vals, "VLM_BASE_URL", default_base).rstrip("/")
    timeout_sec = _parse_float(_get_setting(dotenv_vals, "VLM_TIMEOUT_SEC", "6.0"), 6.0, 2.0, 30.0)
    max_dim = _parse_int(_get_setting(dotenv_vals, "VLM_MAX_DIM", "640"), 640, 320, 2048)
    jpeg_quality = _parse_int(_get_setting(dotenv_vals, "VLM_JPEG_QUALITY", "65"), 65, 40, 95)
    min_conf = _parse_float(_get_setting(dotenv_vals, "VLM_MIN_CONF", "0.85"), 0.85, 0.50, 0.99)
    cap_clf_max = _parse_float(_get_setting(dotenv_vals, "VLM_CAP_CLF_MAX", "0.20"), 0.20, 0.01, 0.50)
    require_cap_clf = _parse_bool(_get_setting(dotenv_vals, "VLM_REQUIRE_CAP_CLF_OK", "true"), True)
    json_mode = _parse_bool(_get_setting(dotenv_vals, "VLM_JSON_MODE", "true"), True)
    also_no_bottle = _parse_bool(_get_setting(dotenv_vals, "VLM_ALSO_ON_NO_BOTTLE", "false"), False)
    verify_all = _parse_bool(_get_setting(dotenv_vals, "VLM_VERIFY_ALL", "false"), False)
    configured = bool(
        enabled
        and api_key
        and model
        and "ISI_" not in api_key.upper()
        and "ISI_" not in model.upper()
    )
    return {
        "enabled": enabled,
        "configured": configured,
        "provider": provider,
        "mode": mode,
        "api_key": api_key,
        "model": model,
        "base_url": base_url,
        "timeout_sec": timeout_sec,
        "max_dim": max_dim,
        "jpeg_quality": jpeg_quality,
        "min_conf": min_conf,
        "cap_clf_max": cap_clf_max,
        "require_cap_clf": require_cap_clf,
        "json_mode": json_mode,
        "also_no_bottle": also_no_bottle,
        "verify_all": verify_all,
    }


def get_vlm_status() -> dict:
    cfg = load_vlm_config()
    return {
        "enabled": cfg["enabled"],
        "configured": cfg["configured"],
        "provider": cfg["provider"],
        "mode": cfg["mode"],
        "model": cfg["model"],
        "timeout_sec": cfg["timeout_sec"],
        "verify_all": cfg["verify_all"],
        "key_set": bool(cfg["api_key"] and "ISI_" not in cfg["api_key"].upper()),
        "env_exists": ENV_PATH.is_file(),
    }


def _enhance_for_vlm(image: np.ndarray) -> np.ndarray:
    return enhance_image_for_vlm(image)


def _crop_neck_zoom(image: np.ndarray) -> np.ndarray:
    """Gabungkan zoom ujung KIRI dan KANAN agar leher/mulut botol tetap ter-zoom di kedua arah."""
    try:
        if image is None or image.size == 0:
            return image
        h, w = image.shape[:2]
        cw = max(40, int(w * 0.34))
        y1 = max(0, int(h * 0.25))
        y2 = min(h, int(h * 0.95))
        left = image[y1:y2, 0:cw]
        right = image[y1:y2, max(0, w - cw):w]
        if left.size == 0 or right.size == 0:
            return image
        # Garis pemisah putih tipis di tengah antara ujung kiri & kanan
        sep = np.full((left.shape[0], 4, left.shape[2]), 255, dtype=left.dtype) if left.ndim == 3 else np.full((left.shape[0], 4), 255, dtype=left.dtype)
        return np.hstack([left, sep, right])
    except Exception:
        return image


def _encode_image_jpeg_b64(image: np.ndarray, max_dim: int, jpeg_quality: int) -> str:
    h, w = image.shape[:2]
    work = _enhance_for_vlm(image)
    longest = max(h, w)
    if longest > max_dim and longest > 0:
        scale = float(max_dim) / float(longest)
        nw = max(1, int(round(w * scale)))
        nh = max(1, int(round(h * scale)))
        work = cv2.resize(work, (nw, nh), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", work, [int(cv2.IMWRITE_JPEG_QUALITY), int(jpeg_quality)])
    if not ok:
        raise RuntimeError("Gagal encode JPEG untuk Cloud VLM.")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _extract_json_object(raw_text: str) -> dict:
    text = str(raw_text or "").strip()
    if not text:
        raise ValueError("Respons teks VLM kosong.")
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise ValueError("JSON VLM bukan objek.")
    return obj


def _normalize_tri(value: object) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    val = str(value or "").strip().lower()
    if val in ("yes", "true", "ya", "1", "ada"):
        return "yes"
    if val in ("no", "false", "tidak", "0", "none"):
        return "no"
    return "unsure"


def _normalize_result(obj: dict) -> dict:
    raw_is_bot = obj.get("is_plastic_bottle", False)
    if isinstance(raw_is_bot, bool):
        is_bot = raw_is_bot
    else:
        is_bot = str(raw_is_bot).strip().lower() in ("true", "yes", "ya", "1")

    try:
        bottle_count = max(0, min(20, int(obj.get("bottle_count", 1 if is_bot else 0))))
    except Exception:
        bottle_count = 1 if is_bot else 0

    has_cap = _normalize_tri(obj.get("has_cap", "unsure"))
    is_green = _normalize_tri(obj.get("is_green_bottle", "unsure"))
    is_intact = _normalize_tri(obj.get("is_intact", "unsure"))

    raw_size = str(obj.get("estimated_size", "unknown") or "unknown").strip().upper()
    estimated_size = raw_size if raw_size in ("S", "M", "L", "XL") else "unknown"

    try:
        conf = float(obj.get("confidence", 0.0))
    except Exception:
        conf = 0.0
    conf = max(0.0, min(1.0, conf))

    reason = str(obj.get("reason", "") or "").replace("\n", " ").replace("\r", " ").strip()
    if len(reason) > 90:
        reason = reason[:87].rstrip() + "..."

    return {
        "is_plastic_bottle": is_bot,
        "bottle_count": bottle_count,
        "has_cap": has_cap,
        "is_green_bottle": is_green,
        "is_intact": is_intact,
        "estimated_size": estimated_size,
        "confidence": round(conf, 4),
        "reason": reason or "-",
    }


def _post_json(url: str, headers: dict[str, str], body: dict, timeout_sec: float) -> dict:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw)


def _call_gemini(cfg: dict, img_b64: str, neck_b64: str | None = None, scale_hint: str = "") -> str:
    url = f"{cfg['base_url']}/models/{cfg['model']}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": cfg["api_key"],
    }
    gen_cfg: dict = {
        "temperature": 0.0,
        "maxOutputTokens": 2500,
    }
    if cfg["json_mode"]:
        gen_cfg["responseMimeType"] = "application/json"

    body = {
        "contents": [
            {
                "parts": [
                    {"text": VLM_PROMPT},
                    *(
                        [{"text": f"Info skala fisik lokal dari kamera baki (acuan ukuran S/M/L/XL, terutama jika botol penyok): {scale_hint}. Patokan kasar panjang botol: S~13-17cm, M~17-20cm, L~20-25cm, XL~26-32cm (botol 1.5L penyok bisa memendek ke ~21-24cm namun berbadan lebih lebar/gemuk ~7-9cm)."}]
                        if scale_hint else []
                    ),
                    {"inline_data": {"mime_type": "image/jpeg", "data": img_b64}},
                    *(
                        [{"text": "Gambar ke-2 (ZOOM leher/mulut botol untuk cek tutup vs ring segel):"}, {"inline_data": {"mime_type": "image/jpeg", "data": neck_b64}}]
                        if neck_b64 else []
                    ),
                ]
            }
        ],
        "generationConfig": gen_cfg,
    }
    resp_json = _post_json(url, headers, body, cfg["timeout_sec"])
    candidates = resp_json.get("candidates") or []
    if not candidates:
        raise RuntimeError("Respons Gemini tidak memiliki candidates.")
    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    texts = [
        str(p.get("text", ""))
        for p in parts
        if isinstance(p, dict) and not p.get("thought") and p.get("text")
    ]
    if not texts:
        raise RuntimeError("Respons Gemini tidak memiliki bagian teks.")
    return "\n".join(texts)


def _call_openai_compat(cfg: dict, img_b64: str) -> str:
    url = f"{cfg['base_url']}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg['api_key']}",
    }
    body: dict = {
        "model": cfg["model"],
        "temperature": 0.0,
        "max_tokens": 512,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": VLM_PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"},
                    },
                ],
            }
        ],
    }
    if cfg["json_mode"]:
        body["response_format"] = {"type": "json_object"}
    resp_json = _post_json(url, headers, body, cfg["timeout_sec"])
    choices = resp_json.get("choices") or []
    if not choices:
        raise RuntimeError("Respons OpenAI-compat tidak memiliki choices.")
    content = ((choices[0].get("message") or {}).get("content")) or ""
    if isinstance(content, list):
        content = "\n".join(
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return str(content)


def analyze_uncertain_bottle(image: np.ndarray, scale_hint: str = "") -> dict:
    cfg = load_vlm_config()
    if not cfg["enabled"]:
        return {
            "ok": False,
            "skipped": True,
            "error": "disabled",
            "elapsed_ms": 0.0,
            "provider": cfg["provider"],
            "model": cfg["model"],
            "mode": cfg["mode"],
            "config": cfg,
            "result": None,
        }
    if not cfg["configured"]:
        return {
            "ok": False,
            "skipped": True,
            "error": "missing_api_key_or_model",
            "elapsed_ms": 0.0,
            "provider": cfg["provider"],
            "model": cfg["model"],
            "mode": cfg["mode"],
            "config": cfg,
            "result": None,
        }

    t0 = time.perf_counter()
    try:
        img_b64 = _encode_image_jpeg_b64(image, cfg["max_dim"], cfg["jpeg_quality"])
        try:
            neck_b64 = _encode_image_jpeg_b64(_crop_neck_zoom(image), cfg["max_dim"], cfg["jpeg_quality"])
        except Exception:
            neck_b64 = None
        if cfg["provider"] == "gemini":
            # [RETRY-503] Retry 1x jika API Gemini sibuk (HTTP 503)
            try:
                if scale_hint:
                    print(f"[VLM] scale_hint dikirim: {scale_hint}")
                else:
                    print("[VLM] scale_hint KOSONG")
                raw_text = _call_gemini(cfg, img_b64, neck_b64, scale_hint=scale_hint)
            except Exception as _vlm_503_exc:
                _err_s = str(_vlm_503_exc)
                if '429' in _err_s and cfg.get("model") != "gemini-3.1-flash-lite":
                    print("[VLM] HTTP 429 di model utama, fallback ke gemini-3.1-flash-lite...")
                    _cfg_fb = dict(cfg)
                    _cfg_fb["model"] = "gemini-3.1-flash-lite"
                    raw_text = _call_gemini(_cfg_fb, img_b64, neck_b64, scale_hint=scale_hint)
                elif '503' in _err_s:
                    import time as _time
                    _time.sleep(0.8)
                    raw_text = _call_gemini(cfg, img_b64, neck_b64, scale_hint=scale_hint)
                else:
                    raise
        else:
            raw_text = _call_openai_compat(cfg, img_b64)
        try:
            parsed = _normalize_result(_extract_json_object(raw_text))
        except Exception:
            print(f"[VLM-RAW-ERR] {repr(raw_text[:400])}")
            raise
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": True,
            "skipped": False,
            "error": None,
            "elapsed_ms": elapsed_ms,
            "provider": cfg["provider"],
            "model": cfg["model"],
            "mode": cfg["mode"],
            "config": cfg,
            "result": parsed,
        }
    except urllib.error.HTTPError as exc:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        detail = f"HTTP {exc.code}"
        if exc.code == 429:
            detail = "HTTP 429 (kuota/rate limit)"
        elif exc.code in (401, 403):
            detail = f"HTTP {exc.code} (API key/akses ditolak)"
        elif exc.code == 404:
            detail = "HTTP 404 (nama model/URL tidak ditemukan)"
        return {
            "ok": False,
            "skipped": False,
            "error": detail,
            "elapsed_ms": elapsed_ms,
            "provider": cfg["provider"],
            "model": cfg["model"],
            "mode": cfg["mode"],
            "config": cfg,
            "result": None,
        }
    except urllib.error.URLError as exc:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        reason = getattr(exc, "reason", exc)
        return {
            "ok": False,
            "skipped": False,
            "error": f"jaringan ({reason})",
            "elapsed_ms": elapsed_ms,
            "provider": cfg["provider"],
            "model": cfg["model"],
            "mode": cfg["mode"],
            "config": cfg,
            "result": None,
        }
    except TimeoutError:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": False,
            "skipped": False,
            "error": f"timeout >{cfg['timeout_sec']:.1f}s",
            "elapsed_ms": elapsed_ms,
            "provider": cfg["provider"],
            "model": cfg["model"],
            "mode": cfg["mode"],
            "config": cfg,
            "result": None,
        }
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        msg = str(exc).replace("\n", " ").strip()
        if len(msg) > 80:
            msg = msg[:77].rstrip() + "..."
        return {
            "ok": False,
            "skipped": False,
            "error": msg or type(exc).__name__,
            "elapsed_ms": elapsed_ms,
            "provider": cfg["provider"],
            "model": cfg["model"],
            "mode": cfg["mode"],
            "config": cfg,
            "result": None,
        }