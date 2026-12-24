# Kontrak API — RVM AI Engine (`pbl-aiengine`)

Dokumen ini menjelaskan kontrak HTTP/JSON antara **server AI (`pbl-aiengine`)**, **ESP32-CAM**, dan **Backend (BE)**.

- **Base URL (LAN):** `http://<IP_LAPTOP>:8000`
- **Base URL (Cloudflare Tunnel):** `https://wastebin-api.ikchandra.com`
- **Swagger UI (dokumentasi interaktif):** `<BASE_URL>/docs`

---

## 1. Perbandingan dengan Kontrak Lama (COCO)

| Versi | Field Utama | Cara Cek Lolos |
| :--- | :--- | :--- |
| **Lama (COCO)** | `"is_bottle": true/false` | `is_bottle == true` |
| **Baru (`pbl-aiengine`, 6 kelas)** | `"decision"`, `"action"`, `"bottle_size"`, `"has_cap"`, `"reject_reason"`, `"confidence"` | `decision == "accept" && action == "open_gate"` |

> **Penting:** Server **tidak lagi** mengirim field `"is_bottle"`. Gunakan `"decision"` dan `"action"` (atau `"bottle_detected"` jika hanya ingin tahu ada botol di frame).

---

## 2. Endpoint Utama: `POST /upload`

Menerima 1 frame gambar botol, menjalankan inferensi model **YOLOv8n 6-kelas** (`HIJAU`, `L`, `M`, `S`, `TUTUP`, `XL`), lalu mengembalikan keputusan penerimaan/penolakan.

> **Catatan:** Membuka `/upload` langsung di browser akan menghasilkan `405 Method Not Allowed`. Ini **normal** karena browser mengirim `GET`, sedangkan `/upload` khusus **`POST`**.

### Request
- **Method:** `POST`
- **Path:** `/upload`
- **Body:** Binary gambar mentah (`JPEG`, `PNG`, atau `WEBP`) — bukan multipart form
- **Headers:**
  - `Content-Type: image/jpeg` *(wajib)*
  - `X-API-Key: <RVM_API_KEY>` *(wajib)*
  - `X-Device-Name: ESP32-CAM-RVM` *(opsional, agar nama device tampil rapi di dashboard)*

### Response Headers Tambahan (saat `200 OK`)
- `X-Scan-Id` — ID scan berurutan pada server
- `X-Inference-Ms` — waktu inferensi model dalam milidetik

### Skema Response (`200 OK`) — 10 Field Tetap

| Field | Tipe | Nilai / Arti |
| :--- | :--- | :--- |
| `timestamp` | `string` | Waktu scan (`"YYYY-MM-DD HH:MM:SS"`) atau format ISO |
| `bottle_detected` | `boolean` | `true` jika minimal 1 objek botol terdeteksi |
| `bottle_count` | `integer` | Jumlah botol terdeteksi (hasil deduplikasi IoU) |
| `bottle_size` | `string \| null` | `"S"`, `"M"`, `"L"`, `"XL"`, atau `null` jika tidak terbaca |
| `has_cap` | `boolean` | `true` jika tutup botol (`TUTUP`) terdeteksi |
| `detection_type` | `string` | `"best.pt"` jika botol terdeteksi, `"none"` jika tidak ada botol |
| `decision` | `string` | `"accept"` atau `"reject"` |
| `action` | `string` | `"open_gate"` (jika `accept`) atau `"reject_gate"` (jika `reject`) |
| `confidence` | `float` | Nilai keyakinan `0.0` – `1.0` |
| `reject_reason` | `string \| null` | `null` jika `accept`, atau salah satu alasan penolakan di bawah |
| `est_length_cm` | `float \| null` | *(Eksperimental)* estimasi panjang kasar dalam `cm` (aktif jika `Jarak Kamera > 0`) |
| `est_width_cm` | `float \| null` | *(Eksperimental)* estimasi lebar kasar dalam `cm` (aktif jika `Jarak Kamera > 0`) |

### Nilai `reject_reason`

| Nilai `reject_reason` | Arti |
| :--- | :--- |
| `null` | Botol **diterima** (`decision == "accept"`) |
| `"no_bottle_detected"` | Tidak ada botol di dalam frame |
| `"multiple_bottles_detected"` | Terdeteksi 2 botol atau lebih sekaligus |
| `"cap_detected"` | Tutup botol (`TUTUP`) terdeteksi (conf ≥ `0.25`) |
| `"green_bottle_detected"` | Botol plastik hijau (`HIJAU`) terdeteksi (conf ≥ `0.25`) |
| `"low_confidence_uncertain"` | Ukuran botol terbaca, tapi confidence < `0.80` (80%) |

### Aturan Threshold Model (`best.pt`)
- `CONF_RAW`: `0.10`
- `CONF_CAP_MIN` (`TUTUP`): `0.25`
- `CONF_GREEN_MIN` (`HIJAU`): `0.25`
- `CONF_SIZE_MIN` (`S/M/L/XL`): `0.30`
- `CONF_ACCEPT_MIN`: `0.80`

### Cara Kerja `est_length_cm` & `est_width_cm` *(Opsional, Non-Keputusan)*
Kedua field ini bersifat **taksiran kasar** untuk keperluan diagnostik dan **tidak memengaruhi** `bottle_size`, `decision`, maupun `action`. Nilai akan bernilai `null` jika **`Jarak Kamera (cm)`** di menu **Pengaturan** diisi `0` atau jika tidak ada botol terdeteksi.

1. Setelah `best.pt` menentukan kelas ukuran (`S / M / L / XL`), server mengurangi jarak kamera ke papan belakang dengan **jari-jari (½ diameter) botol** sesuai kelasnya:
   - `d_efektif = max(1.0, cam_distance_cm - radius_cm)`
   - Default jari-jari: `S = 2.9 cm`, `M = 3.3 cm`, `L = 3.7 cm`, `XL = 4.4 cm` (dapat diubah di menu **Pengaturan**; isi `0` jika jarak diukur langsung ke tengah botol).
2. Lebar bidang gambar dihitung dari sudut pandang kamera (`cam_fov_deg`, default `56°` untuk OV2640):
   - `W_frame_cm = 2 × d_efektif × tan(cam_fov_deg / 2)`
   - `cm_per_px = W_frame_cm / lebar_gambar_px`
3. Estimasi diambil dari sisi terpanjang (`est_length_cm`) dan terpendek (`est_width_cm`) bounding box YOLO. Karena kotak YOLOv8 selalu tegak lurus, botol yang miring diagonal akan menghasilkan angka yang lebih besar dari panjang aslinya.

---

## 3. Contoh Response JSON

### A. Diterima (`accept`)
```json
{
  "timestamp": "2026-12-24 15:40:12",
  "bottle_detected": true,
  "bottle_count": 1,
  "bottle_size": "M",
  "has_cap": false,
  "detection_type": "best.pt",
  "decision": "accept",
  "action": "open_gate",
  "confidence": 0.9412,
  "reject_reason": null
}
```

### B. Ditolak — Botol Bertutup (`cap_detected`)
```json
{
  "timestamp": "2026-12-24 15:41:05",
  "bottle_detected": true,
  "bottle_count": 1,
  "bottle_size": null,
  "has_cap": true,
  "detection_type": "best.pt",
  "decision": "reject",
  "action": "reject_gate",
  "confidence": 0.4596,
  "reject_reason": "cap_detected"
}
```

### C. Ditolak — Botol Hijau (`green_bottle_detected`)
```json
{
  "timestamp": "2026-12-24 15:41:48",
  "bottle_detected": true,
  "bottle_count": 1,
  "bottle_size": "M",
  "has_cap": false,
  "detection_type": "best.pt",
  "decision": "reject",
  "action": "reject_gate",
  "confidence": 0.7821,
  "reject_reason": "green_bottle_detected"
}
```

### D. Ditolak — Lebih dari 1 Botol (`multiple_bottles_detected`)
```json
{
  "timestamp": "2026-12-24 15:42:10",
  "bottle_detected": true,
  "bottle_count": 2,
  "bottle_size": null,
  "has_cap": false,
  "detection_type": "best.pt",
  "decision": "reject",
  "action": "reject_gate",
  "confidence": 0.8910,
  "reject_reason": "multiple_bottles_detected"
}
```

### E. Ditolak — Confidence Rendah (`low_confidence_uncertain`)
```json
{
  "timestamp": "2026-12-24 15:42:40",
  "bottle_detected": true,
  "bottle_count": 1,
  "bottle_size": "L",
  "has_cap": false,
  "detection_type": "best.pt",
  "decision": "reject",
  "action": "reject_gate",
  "confidence": 0.6845,
  "reject_reason": "low_confidence_uncertain"
}
```

### F. Ditolak — Tidak Ada Botol (`no_bottle_detected`)
```json
{
  "timestamp": "2026-12-24 15:43:02",
  "bottle_detected": false,
  "bottle_count": 0,
  "bottle_size": null,
  "has_cap": false,
  "detection_type": "none",
  "decision": "reject",
  "action": "reject_gate",
  "confidence": 0.0,
  "reject_reason": "no_bottle_detected"
}
```

### G. Error Payload (`400 Bad Request`)
Terjadi jika body kosong atau bukan file gambar valid:
```json
{
  "detail": "Payload bukan gambar valid."
}
```

### H. Error Autentikasi (`401 Unauthorized`)
Terjadi jika request tidak mengirim header `X-API-Key` yang cocok dengan `RVM_API_KEY` di `.env`:
```json
{
  "detail": "API key tidak valid atau belum dikirim (header X-API-Key)."
}
```

---

## 4. Endpoint Pendukung (Remote Trigger / Photobooth)

### `GET /api/esp/command`
Dipanggil berkala oleh ESP32-CAM (tiap `2000 ms`) untuk mengecek apakah ada perintah jepret dari tombol **Live ESP Cam** di dashboard web.

- **Headers wajib:** `X-API-Key: <RVM_API_KEY>`
- **Headers opsional:** `X-Device-Name: ESP32-CAM-RVM`
- **Response (`200 OK`):**
  ```json
  { "command": "NONE" }
  ```
  atau saat tombol photobooth ditekan:
  ```json
  { "command": "CAPTURE" }
  ```
  *(Nilai `"CAPTURE"` otomatis di-reset ke `"NONE"` setelah dibaca satu kali.)*

### `POST /api/esp/trigger`
Dipanggil oleh Web Dashboard untuk menjadwalkan perintah jepret `"CAPTURE"`.
```json
{
  "ok": true,
  "command": "CAPTURE",
  "requested_at": "2026-12-24 15:45:00"
}
```

### `GET /api/status`
Cek kesehatan server (bisa dibuka langsung di browser untuk memastikan LAN / Cloudflare Tunnel aktif), berisi informasi `env`, `engine.model`, `engine.classes`, `engine.thresholds`, status `esp`, statistik sesi, dan riwayat scan.

---

## 5. Kontrak Serial / UART ESP32-CAM (`espreference/wastebin-cam-v2.ino`)

- **Baud rate:** `115200`
- **Line ending:** `Newline` (`\n`)
- **Trigger masuk (dari ESP32 Utama / tes manual):** `CEK_BOTOL` atau `1`
- **Voting:** `3` potret per sesi, lolos jika minimal **`2` potret `ACCEPT`**
- **Urutan balasan ke Serial:**
  1. `ACK_CEK`
  2. `STATUS:POTRET_1_ACCEPT_M_94%` / `STATUS:POTRET_2_REJECT_cap_detected_46%`
  3. `STATUS:SKOR_2_DARI_3_ERR_0_SIZE_M`
  4. Keputusan final:
     - `HASIL:BOTOL` — lolos voting (≥ 2 dari 3 `ACCEPT`)
     - `HASIL:BUKAN` — ditolak voting
     - `HASIL:ERROR` — server gagal dihubungi / kamera belum siap

---

## 6. Pembagian Tugas Sistem

- **AI Engine (`pbl-aiengine`):** deteksi visual botol (`S/M/L/XL`, `TUTUP`, `HIJAU`, multi-botol, confidence ≥ 85%), logging diagnostik, dan antrean anotasi dataset.
- **Backend / ESP32 Utama:** pembacaan sensor berat (*load cell*), aturan konversi poin, manajemen akun/user, dan kontrol aktuator pintu.
