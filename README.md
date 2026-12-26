# Lorenk Squad - RVM AI Inference Engine (RVM Aquahub)

Dokumentasi teknis proyek `pbl-aiengine` untuk arsitektur sistem **RVM Aquahub** (ESP32 Utama + ESP32-CAM + FastAPI modular `app/` + YOLOv8n 6-kelas `best.pt` + Web Dashboard DaisyUI 6-menu).

---

## 1. Gambaran Umum Sistem

Sistem terdiri dari 3 komponen utama yang bekerja berurutan (*AND gate*):
1. **ESP32 Utama (`wastebin.txt`):** Mengendalikan motor drum, 3 limit switch (`L` potret, `V` standby/timbang, `B` buang), sensor berat Load Cell (`HX711`, `5.0–50.0 g`), dan sensor Infrared (`IR_PIN 32`).
2. **ESP32-CAM (`espreference/wastebin-cam-v2.ino`):** Terhubung ke ESP32 Utama melalui UART (`Serial2` `115200 baud`). Saat menerima perintah `CEK_BOTOL`, kamera mengambil **3x potret** (`SVGA 800×600`, flash PWM yang disinkronkan dari web) dan mengirimkannya lewat `POST /upload` ke server FastAPI. Potret dinilai lolos jika minimal **2 dari 3** mengembalikan `"decision": "accept"`.
3. **FastAPI + YOLOv8n 6-kelas (`server.py` + `app/` + `static/`):** Menerima raw JPEG bytes dari ESP32-CAM atau Manual Check, menjalankan inferensi model tunggal `best.pt` (6 kelas: `HIJAU`, `L`, `M`, `S`, `TUTUP`, `XL`), membalas **kontrak JSON V2 (9 field)** dengan timestamp lokal `ISO 8601` (`GMT+8`), mengelola **Antrean Anotasi** (active learning + ekspor ZIP YOLO), serta menyajikan Web Dashboard **6 menu** bertema **Deep Blue / Slate** (DaisyUI v4 lokal, 100% offline-safe, default Light, live update via **SSE**).

> **Arah Komunikasi:** Server FastAPI tidak menarik (*pull*) video/foto dari kamera dan tidak membuka MJPEG stream. Pengiriman foto bersifat *snapshot on-demand* (`push` ke `POST /upload`).

### Alur Kerja End-to-End

```mermaid
sequenceDiagram
    participant USER as Pengguna / Botol
    participant MCU as ESP32 Utama (wastebin.txt)
    participant CAM as ESP32-CAM (wastebin-cam-v2.ino)
    participant API as FastAPI Server (app/routers/upload.py)
    participant AI as YOLOv8n 6-kelas (best.pt)
    participant Q as Antrean Anotasi (queue_store.py)
    participant WEB as Web Dashboard (Browser)

    USER->>MCU: Masukkan botol di posisi V
    MCU->>MCU: Validasi berat HX711 (5.0 g - 50.0 g)
    MCU->>MCU: Putar drum V -> L & cek sensor IR (GPIO 32)
    MCU->>CAM: UART "CEK_BOTOL"
    CAM-->>MCU: UART "ACK_CEK" (mulai 3x potret AI)
    CAM->>API: HTTPS POST /upload (Raw JPEG + X-API-Key + X-ESP-RSSI)
    API->>AI: Inferensi best.pt & evaluasi_keputusan_rvm()
    AI-->>API: Verdict visual (decision, bottle_size, has_cap, confidence, est_dim)
    API->>Q: Auto-queue jika toggle aktif (ESP32-CAM / Uncertain / HIJAU)
    API-->>CAM: JSON V2 9 field {timestamp, decision, bottle_size, bottle_count, has_cap, confidence, reject_reason, est_length_cm, est_width_cm}
    alt Minimal 2 dari 3 potret decision == "accept"
        CAM-->>MCU: UART "HASIL:BOTOL"
        MCU->>MCU: Putar drum ke B (buang), tunggu 2.5 dtk, balik ke V
    else Error jaringan / server
        CAM-->>MCU: UART "HASIL:ERROR"
    else Ditolak
        CAM-->>MCU: UART "HASIL:BUKAN"
        MCU->>MCU: Putar drum balik ke V (ambil kembali)
    end
    WEB-->>API: SSE GET /api/events (event-driven push)
    API-->>WEB: Refresh status, riwayat, preview flash, & badge antrean
```

> Flowchart lengkap pembagian tugas & integrasi BE General tersedia di [dokumentasi/ALUR_TEKNIS.md](dokumentasi/ALUR_TEKNIS.md).

---

## 2. Struktur Proyek

```text
pbl-aiengine/
├── server.py                        # Entrypoint tipis FastAPI (mode dev/prod, locked port 8000, tunnel allowlist, fast SSE shutdown)
├── .env.example                     # Template konfigurasi RVM_ENV, RVM_API_KEY (wajib), CFTUNNEL_BASE_URL, DATASET_RAW_DIR
├── best.pt                          # Model aktif YOLOv8n 6-kelas (HIJAU, L, M, S, TUTUP, XL)
├── app/
│   ├── config.py                    # Paths, default threshold AI, mode dev/prod, & kebijakan cache static
│   ├── events.py                    # Thread-safe SSE EventBus, ESP 15s offline watcher, & shutdown sentinel
│   ├── security.py                  # Validasi RVM_API_KEY (mandatory) & allowlist request proxy/tunnel
│   ├── state.py                     # AppState, ScanStats, EspConnectionState (incl. RSSI), & thread locks
│   ├── services/
│   │   ├── ai_settings.py           # Persistensi live logs/ai_settings.json (threshold, dimensi, flash PWM)
│   │   ├── inference.py             # Load best.pt, IoU dedup, evaluasi_keputusan_rvm(), estimasi P x L cm
│   │   ├── logging_store.py         # diagnostic.jsonl, arsip snapshots, restore state, export CSV
│   │   ├── queue_store.py           # annotation_queue.json, queue_settings.json, & export ZIP YOLO
│   │   └── network.py               # Deteksi IPv4 LAN laptop, Cloudflare Tunnel URL, & snippet sketch
│   └── routers/
│       ├── upload.py                # POST /upload (kontrak V2 9 field + mode X-Preview: 1)
│       ├── dashboard.py             # GET /, /api/status, /api/events (SSE), /api/esp/trigger, /api/esp/command, /api/image/*
│       ├── history.py               # DELETE /api/history & /api/history/{scan_id}, export CSV, snapshot images
│       ├── queue.py                 # /api/queue* & export ZIP
│       ├── network.py               # GET /api/network
│       └── settings.py              # GET/PUT /api/settings & POST /api/settings/reset
├── espreference/
│   └── wastebin-cam-v2.ino          # Sketch ESP32-CAM (3x voting, kontrak V2, X-API-Key, RSSI, flash PWM & Preview)
├── static/
│   ├── dashboard.html               # Halaman utama Web Dashboard (6 menu)
│   └── assets/
│       ├── css/ (tokens.css, dashboard.css)
│       ├── js/
│       │   ├── main.js              # Collapsible sidebar, routing 6 menu, & SSE listener
│       │   ├── core/ (theme-init.js, utils.js)
│       │   └── modules/
│       │       ├── esp-telemetry.js # Live ESP Cam (Photobooth Focus Mode 3 foto + RSSI)
│       │       ├── manual-check.js  # Uji gambar manual + tombol Antrean + kontrak JSON V2
│       │       ├── history.js       # Riwayat Scan (pencarian, pagination, kolom Estimasi cm, hapus per baris, Log JSON)
│       │       ├── queue.js         # Antrean Anotasi (grid, toggle auto-queue, & ekspor ZIP)
│       │       ├── network.js       # IP Laptop (mode LAN & Cloudflare Tunnel HTTPS)
│       │       └── settings.js      # Pengaturan ESP (threshold live, dimensi + Panduan, flash PWM & Preview 1x Foto)
│       └── vendor/daisyui.min.css   # DaisyUI v4.12.23 standalone (offline-safe)
├── uploads/                         # 1 foto raw terbaru dari ESP32-CAM
├── results/                         # 1 foto bbox terbaru & preview_esp32cam.jpg
├── logs/
│   ├── ai_settings.json             # Konfigurasi runtime AI & ESP (live tanpa restart)
│   ├── queue_settings.json          # Preferensi toggle auto-queue persisten
│   ├── annotation_queue.json        # Daftar antrean anotasi & koordinat pre-annotation YOLO
│   ├── diagnostic.jsonl             # Log persisten seluruh riwayat scan, response_json, & delete events
│   └── snapshots/                   # Arsip snapshot foto raw & hasil bbox tiap scan_id
├── dokumentasi/
│   ├── CARA_JALANKAN.md             # Panduan server dev/prod, GPU, generate RVM_API_KEY, & setup .venv
│   ├── KONTRAK_API.md               # Kontrak HTTP/JSON V2 (9 field) & GET /api/esp/command
│   └── ALUR_TEKNIS.md               # Flowchart AND gate, pembagian tugas 4 komponen, & checklist demo
├── requirements.txt                 # Daftar dependensi Python
└── .venv/                           # Virtual environment Python 3.14.3 (PyTorch CUDA cu130)
```

---

## 3. Arsitektur RVM Inference Engine (`app/services/inference.py`)

### A. Model Tunggal 6 Kelas (`best.pt`)
* Model custom YOLOv8n (`task: detect`) dengan 6 kelas: `{0: 'HIJAU', 1: 'L', 2: 'M', 3: 'S', 4: 'TUTUP', 5: 'XL'}`.
* Hasil evaluasi `rvm_yolov8n_v2` (96 epoch di RTX 4050, epoch terbaik 71): `val mAP50 = 0.9972`, `val mAP50-95 = 0.9529`, `test mAP50 = 0.971`, `test mAP50-95 = 0.928` (`TUTUP` Recall `1.000`).

### B. Asymmetric Thresholding *(Default di `app/config.py`, dapat diubah live di **Pengaturan ESP**)*
| Parameter | Default | Fungsi |
| :--- | :--- | :--- |
| `CONF_RAW` | `0.10` | Mengambil kandidat mentah untuk catatan diagnostik. |
| `CONF_CAP_MIN` | `0.25` | Sensitif menangkap `TUTUP` agar botol bertutup tidak lolos. |
| `CONF_GREEN_MIN` | `0.25` | Sensitif menangkap `HIJAU` agar botol hijau langsung ditolak. |
| `CONF_SIZE_MIN` | `0.30` | Ambang minimum kandidat kelas ukuran (`S`, `M`, `L`, `XL`). |
| `CONF_ACCEPT_MIN` | `0.80` | Ambang minimum sebelum mengeluarkan verdict `accept`. |

### C. Aturan Keputusan (`evaluasi_keputusan_rvm`)
1. **Deteksi Keberadaan (`no_bottle_detected`):** Jika tidak ada deteksi ukuran (`>= 0.30`), tutup (`>= 0.25`), maupun hijau (`>= 0.25`), hasil `reject`.
2. **Single-Bottle Enforcement (`multiple_bottles_detected`):** Setiap kategori kotak dideduplikasi dengan IoU (`0.40`). Jika jumlah botol `> 1`, hasil `reject`.
3. **Cap-First Rule (`cap_detected`):** Kelas `TUTUP` (`>= 0.25`) diperiksa sebelum hijau & ukuran. Jika terdeteksi, hasil dikunci ke `reject`, `has_cap: true`.
4. **Green-Reject Rule (`green_bottle_detected`):** Kelas `HIJAU` (`>= 0.25`) langsung ditolak (`reject`).
5. **Fail-Safe Confidence (`low_confidence_uncertain`):** Botol terbuka non-hijau hanya mendapat `accept` jika skor ukuran `>= 0.80` (`conf_accept_min`).

### D. Estimasi Dimensi Kasar & Koreksi Jari-Jari *(Eksperimental, Non-Keputusan)*
Menu **Pengaturan ESP** menyediakan estimasi opsional `~P × L cm` dari bounding box YOLO. **Fitur ini tidak memengaruhi `decision` maupun `bottle_size`** (keduanya tetap 100% dari `best.pt`).

```text
[Lensa Kamera]  <----------- Jarak Kamera (cm) ----------->  [Papan Hitam]
                                          (  ●  )
                                             ^ tengah botol
                                          |<--->| jari-jari (½ diameter)
```

1. **Jarak Efektif:** `d_efektif = max(1.0, cam_distance_cm - radius_cm)`
   - Default `cam_distance_cm = 25.0` (`0` = nonaktif).
   - Default jari-jari: `S = 2.9 cm`, `M = 3.3 cm`, `L = 3.7 cm`, `XL = 4.4 cm` (dapat diubah di **Pengaturan ESP**; isi `0` jika jarak diukur langsung ke tengah botol).
2. **Skala & Estimasi Ukuran:**
   - `W_frame_cm = 2 × d_efektif × tan(cam_fov_deg / 2)` (default OV2640: `56°`).
   - `cm_per_px = W_frame_cm / lebar_gambar_px`.
   - `est_length_cm = max(w_px, h_px) × cm_per_px`, `est_width_cm = min(w_px, h_px) × cm_per_px`.
3. **Output:** label bounding box, kolom **`Estimasi (cm)`** di **Riwayat Scan**, **Modal Snapshot** (`Ukuran Botol`, `Dimensi Panjang`, `Dimensi Lebar`, **`Log JSON`**), dan field `est_length_cm` / `est_width_cm` pada respons `POST /upload`.
4. **Keterbatasan:** karena bounding box YOLOv8 selalu tegak lurus (*axis-aligned*), botol miring diagonal memperbesar nilai `P × L`.

### E. Keamanan Endpoint & Tunnel
* **`RVM_API_KEY` Mandatory:** `POST /upload` dan `GET /api/esp/command` wajib mengirim header `X-API-Key` yang cocok dengan `.env`. Server menolak start jika `RVM_API_KEY` kosong.
* **Allowlist Cloudflare Tunnel (`restrict_public_tunnel`):** Request melalui proxy/Cloudflare (`cf-connecting-ip`, `cf-ray`, atau `x-forwarded-for`) **hanya** diizinkan mengakses `POST /upload` dan `GET /api/esp/command`. Semua route dashboard, `/static/*`, `/docs`, dan API internal lainnya otomatis mengembalikan **`404 Not Found`**, sementara akses lokal `http://127.0.0.1:8000` tetap normal penuh.

---

## 4. Mode Server (`dev` vs `prod`)

| Pengaturan | `RVM_ENV=dev` | `RVM_ENV=prod` (default) |
| :--- | :--- | :--- |
| **Auto-reload uvicorn** | Aktif (`reload=True`) | Nonaktif (`reload=False`, stabil) |
| **Cache static (`static/`)** | `no-store` | `public, max-age=3600` |
| **Swagger UI (`/docs`)** | Aktif | Aktif (`ENABLE_DOCS=true`) |
| **Port** | `8000` (terkunci) | `8000` (terkunci) |
| **Shutdown SSE** | Bersih ≤ 2 dtk (signal hook) | Bersih ≤ 2 dtk (signal hook) |

---

## 5. Spesifikasi API Utama

| Method | Path | Fungsi |
| :--- | :--- | :--- |
| `POST` | `/upload` | Menerima raw JPEG bytes (wajib `X-API-Key`), mengembalikan **JSON V2 (9 field)**; dukung `X-Preview: 1` |
| `GET` | `/api/esp/command` | Polling ESP32-CAM (wajib `X-API-Key`): mengembalikan `command` (`NONE`/`CAPTURE`/`PREVIEW`) & `flash_brightness` |
| `POST` | `/api/esp/trigger` | Jadwalkan `CAPTURE` (`?mode=capture`) atau `PREVIEW` (`?mode=preview`) dari dashboard |
| `GET` | `/api/events` | Stream **SSE** real-time (`connected`, `status`, `queue`, `preview`) |
| `GET` | `/` | Web Dashboard (`static/dashboard.html`) |
| `GET` | `/api/status` | Status terbaru, statistik sesi, `esp` (incl. `rssi`), & riwayat aktif |
| `DELETE` | `/api/history` / `/{scan_id}` | Kosongkan semua riwayat atau hapus 1 baris riwayat |
| `GET` | `/api/history/export` | Ekspor diagnostic log ke `.csv` (UTF-8 BOM) |
| `GET` | `/api/history/{scan_id}/image/{raw\|result}` | Snapshot foto asli atau hasil bbox |
| `GET/PUT` | `/api/settings` & `POST /reset` | Baca, simpan, dan reset `logs/ai_settings.json` secara live |
| `GET/POST/PATCH/DELETE` | `/api/queue*` & `/export` | Kelola antrean anotasi & unduh ZIP dataset YOLO |
| `GET` | `/api/network` | Deteksi IPv4 LAN, URL Cloudflare Tunnel, & snippet ESP32-CAM |
| `GET` | `/api/image/{raw\|result\|preview}` | Gambar terbaru ESP32-CAM & foto preview flash |

### Contoh Response JSON V2 (`POST /upload`)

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

Rincian semua kasus `reject_reason` tersedia di [dokumentasi/KONTRAK_API.md](dokumentasi/KONTRAK_API.md).

---

## 6. Cara Menjalankan

Panduan lengkap menjalankan server via `.venv`, generate **`RVM_API_KEY`**, CUDA GPU, & Jupyter Notebook tersedia di [dokumentasi/CARA_JALANKAN.md](dokumentasi/CARA_JALANKAN.md).
