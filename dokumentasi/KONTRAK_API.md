# Kontrak API V2 — RVM AI Engine (`pbl-aiengine`)

Dokumen ini menjelaskan kontrak HTTP/JSON **V2 (9 field ringkas)** antara **server AI (`pbl-aiengine`)**, **ESP32-CAM**, dan **Backend (BE)**.

- **Base URL (LAN):** `http://<IP_LAPTOP>:8000`
- **Base URL (Cloudflare Tunnel):** `https://wastebin-api.ikchandra.com`
- **Swagger UI (lokal):** `http://127.0.0.1:8000/docs`

---

## 1. Perbandingan Kontrak V1 vs V2

| Field | V1 (Lama, 12 field) | V2 (Baru, 9 field) | Keterangan |
| :--- | :--- | :--- | :--- |
| `timestamp` | Ada (UTC `Z`) | **Ada (Lokal `+08:00`)** | Mengikuti timezone laptop server |
| `decision` | Ada | **Ada** | `"accept"` atau `"reject"` |
| `bottle_size` | Ada | **Ada** | `"S"`, `"M"`, `"L"`, `"XL"`, atau `null` |
| `bottle_count` | Ada | **Ada** | Jumlah botol terdeteksi (hasil dedup IoU) |
| `has_cap` | Ada | **Ada** | `true` jika tutup terdeteksi |
| `confidence` | Ada | **Ada** | Skor keyakinan `0.0` – `1.0` |
| `reject_reason` | Ada | **Ada** | `null` jika `accept`, atau alasan tolak |
| `est_length_cm` | Opsional | **Ada** | Taksiran panjang kasar (`cm`) atau `null` |
| `est_width_cm` | Opsional | **Ada** | Taksiran lebar kasar (`cm`) atau `null` |
| `action` | Ada | **Dihapus** | Redundan 1:1 dengan `decision` |
| `bottle_detected` | Ada | **Dihapus** | Redundan 1:1 dengan `bottle_count > 0` |
| `detection_type` | Ada | **Dihapus** | Dipindah ke header `X-Model-Name` |

> **Catatan arsitektur:** Di V2, AI hanya mengeluarkan *verdict visual* (`decision`), bukan perintah aktuator (`open_gate`). Keputusan fisik membuka gate tetap dilakukan oleh ESP32 Utama (*AND gate* bersama load cell & IR).

---

## 2. Endpoint Utama: `POST /upload`

Menerima 1 frame gambar botol, menjalankan inferensi model **YOLOv8n 6-kelas** (`HIJAU`, `L`, `M`, `S`, `TUTUP`, `XL`), lalu mengembalikan kontrak JSON **9 field**.

### Request
- **Method:** `POST`
- **Path:** `/upload`
- **Body:** Binary gambar mentah (`JPEG`, `PNG`, atau `WEBP`)
- **Headers:**
  - `Content-Type: image/jpeg` *(wajib)*
  - `X-API-Key: <RVM_API_KEY>` *(wajib)*
  - `X-Device-Name: ESP32-CAM-RVM` *(opsional)*
  - `X-ESP-RSSI: -62` *(opsional)*
  - `X-Preview: 1` *(opsional — mode preview flash 1x tanpa masuk riwayat)*

### Response Headers Tambahan (`200 OK`)
- `X-Scan-Id` — ID scan berurutan pada server
- `X-Inference-Ms` — waktu inferensi model (`ms`)
- `X-Model-Name` — nama file model aktif (mis. `best.pt`)

---

## 3. Contoh Response JSON V2

### A. Diterima (`accept`)
```json
{
  "timestamp": "2026-12-25T10:30:00+08:00",
  "decision": "accept",
  "bottle_size": "M",
  "bottle_count": 1,
  "has_cap": false,
  "confidence": 0.9412,
  "reject_reason": null,
  "est_length_cm": 21.9,
  "est_width_cm": 6.5
}
```

### B. Ditolak — Botol Bertutup (`cap_detected`)
```json
{
  "timestamp": "2026-12-25T10:30:10+08:00",
  "decision": "reject",
  "bottle_size": "XL",
  "bottle_count": 1,
  "has_cap": true,
  "confidence": 0.8745,
  "reject_reason": "cap_detected",
  "est_length_cm": 20.1,
  "est_width_cm": 8.4
}
```

### C. Ditolak — Botol Hijau (`green_bottle_detected`)
```json
{
  "timestamp": "2026-12-25T10:30:20+08:00",
  "decision": "reject",
  "bottle_size": "M",
  "bottle_count": 1,
  "has_cap": false,
  "confidence": 0.7821,
  "reject_reason": "green_bottle_detected",
  "est_length_cm": 21.4,
  "est_width_cm": 6.4
}
```

### D. Ditolak — Lebih dari 1 Botol (`multiple_bottles_detected`)
```json
{
  "timestamp": "2026-12-25T10:30:30+08:00",
  "decision": "reject",
  "bottle_size": null,
  "bottle_count": 2,
  "has_cap": false,
  "confidence": 0.891,
  "reject_reason": "multiple_bottles_detected",
  "est_length_cm": null,
  "est_width_cm": null
}
```

### E. Ditolak — Confidence Rendah (`low_confidence_uncertain`)
```json
{
  "timestamp": "2026-12-25T10:30:40+08:00",
  "decision": "reject",
  "bottle_size": "L",
  "bottle_count": 1,
  "has_cap": false,
  "confidence": 0.6845,
  "reject_reason": "low_confidence_uncertain",
  "est_length_cm": 23.0,
  "est_width_cm": 7.4
}
```

### F. Ditolak — Tidak Ada Botol (`no_bottle_detected`)
```json
{
  "timestamp": "2026-12-25T10:30:50+08:00",
  "decision": "reject",
  "bottle_size": null,
  "bottle_count": 0,
  "has_cap": false,
  "confidence": 0.0,
  "reject_reason": "no_bottle_detected",
  "est_length_cm": null,
  "est_width_cm": null
}
```

### G. Error Autentikasi (`401 Unauthorized`)
```json
{
  "detail": "API key tidak valid atau belum dikirim (header X-API-Key)."
}
```

---

## 4. Aturan Threshold & Estimasi Dimensi
- Default threshold (`app/config.py`, dapat diubah live lewat menu **Pengaturan ESP**):
  - `CONF_RAW`: `0.10`
  - `CONF_CAP_MIN`: `0.25`
  - `CONF_GREEN_MIN`: `0.25`
  - `CONF_SIZE_MIN`: `0.30`
  - `CONF_ACCEPT_MIN`: `0.80`
- Estimasi dimensi kasar (`est_length_cm`, `est_width_cm`):
  - `d_efektif = max(1.0, cam_distance_cm - radius_cm)` (`S=2.9`, `M=3.3`, `L=3.7`, `XL=4.4 cm`; default `cam_distance_cm = 25.0`, `cam_fov_deg = 56.0`).
  - `W_frame_cm = 2 × d_efektif × tan(cam_fov_deg / 2)`
  - `cm_per_px = W_frame_cm / lebar_gambar_px`
  - Bersifat **non-keputusan** (tidak memengaruhi `decision` maupun `bottle_size`).

---

## 5. Endpoint Pendukung

### `GET /api/esp/command`
Dipanggil berkala oleh ESP32-CAM (tiap `2000 ms`) untuk mengecek perintah & menyinkronkan brightness flash PWM.
- **Headers wajib:** `X-API-Key: <RVM_API_KEY>`
- **Response (`200 OK`):**
  ```json
  { "command": "NONE", "flash_brightness": 60 }
  ```
  Nilai `command`: `"NONE"`, `"CAPTURE"` (3x voting), atau `"PREVIEW"` (1x preview flash).
