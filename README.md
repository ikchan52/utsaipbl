# Lorenk Squad - RVM AI Inference Engine (RVM Aquahub)

Dokumentasi teknis proyek `pbl-aiengine` untuk arsitektur sistem **RVM Aquahub** (ESP32 Utama + ESP32-CAM + FastAPI modular `app/` + YOLOv8n 6-kelas `best.pt` + Web Dashboard DaisyUI + Antrean Anotasi Active Learning).

---

## 1. Gambaran Umum Sistem

Sistem terdiri dari 3 komponen utama yang bekerja berurutan:
1. **ESP32 Utama (`esp/main.ino`):** Mengendalikan motor drum, 4 limit switch (`V` standby/timbang, `L` potret, `B` buang, `C` cegat salah arah), sensor berat Load Cell (`HX711`), dan sensor Infrared (`IR_PIN 32`).
2. **ESP32-CAM (`esp/esp32cam.ino`):** Terhubung ke ESP32 Utama melalui UART (`Serial2` 115200 baud). Saat menerima perintah `CEK_BOTOL`, kamera mengambil hingga 5x foto dan mengirimkannya melalui HTTP `POST /upload` ke server FastAPI. Potret dinilai lolos jika server mengembalikan `"decision": "accept"` dan `"action": "open_gate"` minimal 3 dari 5 kali.
3. **FastAPI + YOLOv8n 6-kelas (`server.py` + `app/` + `static/`):** Menerima raw JPEG bytes dari ESP32-CAM atau Manual Check, menjalankan inferensi model tunggal `best.pt` (6 kelas: `HIJAU`, `L`, `M`, `S`, `TUTUP`, `XL`), membalas kontrak JSON 10 field ke ESP32-CAM, mengelola **Antrean Anotasi** (active learning + ekspor ZIP YOLO), serta menyajikan Web Dashboard 5-menu bertema **Deep Blue / Slate** (DaisyUI v4 bundled lokal, 100% offline-safe, default Light).

> **Arah Komunikasi:**
> Server FastAPI tidak menarik (*pull*) video/foto dari kamera dan ESP32-CAM tidak melakukan *open stream*. Pengiriman gambar bersifat *snapshot on-demand*: ESP32-CAM mengirim (`push`) foto ke `POST /upload` hanya ketika dipicu oleh sensor IR dan perintah UART `CEK_BOTOL` dari ESP32 Utama.

### Alur Kerja End-to-End

```mermaid
sequenceDiagram
    participant USER as Pengguna / Botol
    participant MCU as ESP32 Utama (esp/main.ino)
    participant CAM as ESP32-CAM (esp/esp32cam.ino)
    participant API as FastAPI Server (app/routers/upload.py)
    participant AI as YOLOv8n 6-kelas (best.pt)
    participant Q as Antrean Anotasi (queue_store.py)
    participant WEB as Web Dashboard (Browser)

    USER->>MCU: Masukkan botol di posisi V
    MCU->>MCU: Validasi berat HX711 (9.0 g - 50.0 g)
    MCU->>MCU: Putar drum V -> L & cek sensor IR (GPIO 32)
    MCU->>CAM: UART "CEK_BOTOL"
    CAM-->>MCU: UART "ACK_CEK" (mulai 5x potret AI)
    CAM->>API: HTTP POST /upload (Raw JPEG bytes)
    API->>AI: Inferensi best.pt & evaluasi_keputusan_rvm()
    AI-->>API: Keputusan gate, ukuran (S/M/L/XL), status tutup/hijau, & bbox
    API->>Q: Auto-queue jika toggle aktif (ESP32-CAM / Uncertain / HIJAU)
    API-->>CAM: JSON 10 field {timestamp, bottle_detected, bottle_count, bottle_size, has_cap, detection_type, decision, action, confidence, reject_reason}
    alt Minimal 3 dari 5 potret accept (open_gate)
        CAM-->>MCU: UART "HASIL:BOTOL"
        MCU->>MCU: Putar drum ke B (buang), tunggu 2.5 dtk, balik ke V
    else Ditolak (reject_gate)
        CAM-->>MCU: UART "HASIL:BUKAN"
        MCU->>MCU: Putar drum balik ke V (ambil kembali)
    end
    WEB->>API: Polling GET /api/status (tiap 1.5 dtk)
    API-->>WEB: Status terbaru, riwayat, badge antrean, & gambar hasil
```

---

## 2. Struktur Proyek

```text
pbl-aiengine/
├── server.py                        # Entrypoint tipis FastAPI (mode dev/prod & locked port 8000)
├── .env.example                     # Template konfigurasi RVM_ENV & ENABLE_DOCS
├── best.pt                          # Model aktif YOLOv8n 6-kelas (HIJAU, L, M, S, TUTUP, XL)
├── app/
│   ├── config.py                    # Paths, threshold AI, mode dev/prod, & kebijakan cache static
│   ├── state.py                     # AppState, ScanStats, EspConnectionState, & thread locks
│   ├── services/
│   │   ├── inference.py             # Load best.pt, IoU dedup, evaluasi_keputusan_rvm(), gambar bbox
│   │   ├── logging_store.py         # diagnostic.jsonl, arsip snapshots, restore state, export CSV
│   │   ├── queue_store.py           # annotation_queue.json, queue_settings.json, & export ZIP YOLO
│   │   └── network.py               # Deteksi IPv4 LAN laptop & snippet esp32cam.ino
│   └── routers/
│       ├── upload.py                # POST /upload (kontrak 10 field JSON ESP32-CAM)
│       ├── dashboard.py             # GET /, GET /api/status, GET /api/image/{raw|result}
│       ├── history.py               # DELETE /api/history, export CSV, & snapshot images
│       ├── queue.py                 # /api/queue* & export ZIP
│       └── network.py               # GET /api/network
├── static/
│   ├── dashboard.html               # Halaman utama Web Dashboard (5 menu)
│   └── assets/
│       ├── css/
│       │   ├── tokens.css           # Design tokens Deep Blue / Slate & tema DaisyUI (Light/Dark)
│       │   └── dashboard.css        # Layout compact/adaptif, komponen UI, & responsif mobile
│       ├── js/
│       │   ├── main.js              # Collapsible sidebar, routing 5 menu, & polling /api/status
│       │   ├── core/
│       │   │   ├── theme-init.js    # Inisialisasi tema (default Light) & status sidebar
│       │   │   └── utils.js         # Helper DOM, clipboard, escape HTML, & formatter keputusan
│       │   └── modules/
│       │       ├── esp-telemetry.js # ESP Telemetry (koneksi ESP, live compare, & 5 potret terakhir)
│       │       ├── manual-check.js  # Uji gambar manual dengan kontrak JSON penuh
│       │       ├── history.js       # Riwayat Scan (filter, CSV, + Antrean, & modal snapshot)
│       │       ├── queue.js         # Antrean Anotasi (grid, toggle auto-queue, & ekspor ZIP)
│       │       └── network.js       # IP Laptop (deteksi IPv4 & snippet esp32cam.ino)
│       └── vendor/
│           └── daisyui.min.css      # DaisyUI v4.12.23 standalone (offline-safe, tanpa CDN)
├── esp/
│   ├── main.ino                     # Program ESP32 Utama (drum, HX711, IR, & UART kamera)
│   └── esp32cam.ino                 # Program ESP32-CAM (5x potret, HTTP POST /upload, parsing JSON)
├── uploads/                         # 1 foto raw terbaru dari ESP32-CAM
├── results/                         # 1 foto hasil bounding box terbaru dari ESP32-CAM
├── logs/
│   ├── diagnostic.jsonl             # Log persisten seluruh riwayat scan & error request
│   ├── annotation_queue.json        # Daftar antrean anotasi & koordinat pre-annotation YOLO
│   ├── queue_settings.json          # Preferensi toggle auto-queue persisten
│   └── snapshots/                   # Arsip snapshot foto raw & hasil bbox tiap scan_id
├── requirements.txt                 # Daftar dependensi Python (termasuk notebook)
├── dokumentasi/                     # Panduan menjalankan server & kontrak API
│   ├── CARA_JALANKAN.md             # Panduan server dev/prod, GPU, & Jupyter
│   └── KONTRAK_API.md               # Kontrak HTTP/JSON POST /upload & /api/esp/command
└── .venv/                           # Virtual environment Python 3.14.3 (PyTorch CUDA cu130)
```

---

## 3. Arsitektur RVM Inference Engine (`app/services/inference.py`)

### A. Model Tunggal 6 Kelas (`best.pt`)
* **Model AI (`best.pt`):** Model custom YOLOv8n (`task: detect`) dengan 6 kelas terurut alfabetis:
  * `{0: 'HIJAU', 1: 'L', 2: 'M', 3: 'S', 4: 'TUTUP', 5: 'XL'}`
  * Seluruh kotak melabeli seluruh badan botol (termasuk `TUTUP` dan `HIJAU`).
  * Hasil evaluasi model `rvm_yolov8n_v2` (96 epoch di RTX 4050, epoch terbaik 71): `val mAP50 = 0.9972`, `val mAP50-95 = 0.9529`, `test mAP50 = 0.971`, `test mAP50-95 = 0.928` (`TUTUP` Recall `1.000`).

### B. Asymmetric Thresholding
| Parameter | Nilai | Fungsi |
| :--- | :--- | :--- |
| `CONF_RAW` | `0.10` | Mengambil seluruh kandidat mentah untuk catatan diagnostik. |
| `CONF_CAP_MIN` | `0.25` | Sensitif menangkap `TUTUP` agar botol bertutup tetap ditolak. |
| `CONF_GREEN_MIN` | `0.25` | Sensitif menangkap `HIJAU` agar botol hijau langsung ditolak. |
| `CONF_SIZE_MIN` | `0.30` | Ambang minimum kandidat kelas ukuran (`S`, `M`, `L`, `XL`). |
| `CONF_ACCEPT_MIN` | `0.80` | Ambang minimum sebelum mengeluarkan perintah `open_gate`. |

### C. Aturan Keputusan (`evaluasi_keputusan_rvm`)
1. **Deteksi Keberadaan (`no_bottle_detected`):** Jika tidak ada deteksi ukuran (`>= 0.30`), tutup (`>= 0.25`), maupun hijau (`>= 0.25`), hasil `reject` (`reject_gate`).
2. **Single-Bottle Enforcement (`multiple_bottles_detected`):** Setiap kategori kotak dideduplikasi dengan IoU (`0.40`). Jumlah botol dihitung `max(len(size_boxes), len(cap_boxes), len(green_boxes))`. Jika `> 1`, hasil `reject`.
3. **Cap-First Rule (`cap_detected`):** Kelas `TUTUP` (`>= 0.25`) diperiksa sebelum hijau & ukuran. Jika terdeteksi, keputusan dikunci ke `reject`, `has_cap: true`, dan `confidence` diisi skor `TUTUP` tertinggi.
4. **Green-Reject Rule (`green_bottle_detected`):** Kelas `HIJAU` (`>= 0.25`) langsung ditolak (`reject`, `reject_gate`) dengan `confidence` dari skor `HIJAU` tertinggi.
5. **Fail-Safe Confidence (`low_confidence_uncertain`):** Botol terbuka non-hijau hanya mendapat `accept` (`open_gate`) jika skor kelas ukuran mencapai `>= 0.80`. Di bawah `0.80`, keputusan dikunci ke `reject`.

### D. Estimasi Dimensi Kasar & Koreksi Jari-Jari *(Eksperimental, Non-Keputusan)*
Menu **Pengaturan** menyediakan fitur opsional untuk menghitung taksiran kasar panjang × lebar botol (`~P × L cm`) dari bounding box YOLO. **Fitur ini tidak memengaruhi keputusan `accept`/`reject` maupun klasifikasi `S/M/L/XL`** (keduanya tetap 100% ditentukan oleh `best.pt`).

```text
[Lensa Kamera]  <----------- Jarak Kamera (cm) ----------->  [Papan Hitam]
                                          (  ●  )
                                             ^ tengah botol
                                          |<--->| jari-jari (½ diameter)
```

1. **Jarak Efektif:** `d_efektif = max(1.0, cam_distance_cm - radius_cm)`
   - `cam_distance_cm` = jarak tegak lurus dari ujung lensa ke papan hitam di belakang botol (default `25.0 cm`; `0` = fitur nonaktif).
   - `radius_cm` = kompensasi setengah diameter (jari-jari) botol sesuai kelas hasil `best.pt` (`S = 2.9`, `M = 3.3`, `L = 3.7`, `XL = 4.4 cm`, dapat diubah manual di menu **Pengaturan** atau diisi `0` bila jarak diukur langsung ke tengah botol).
2. **Skala & Estimasi Ukuran:**
   - `W_frame_cm = 2 × d_efektif × tan(FOV_horizontal / 2)` (default OV2640: `56°`).
   - `cm_per_px = W_frame_cm / lebar_gambar_px`.
   - `est_length_cm = max(w_px, h_px) × cm_per_px`, `est_width_cm = min(w_px, h_px) × cm_per_px`.
3. **Output:** muncul pada label bounding box, kolom **`Estimasi (cm)`** di **Riwayat Scan**, **Modal Snapshot** (`Ukuran Botol`, `Dimensi Panjang`, `Dimensi Lebar`, serta **`Log JSON`**), dan field opsional `est_length_cm` / `est_width_cm` pada respons `POST /upload`.
4. **Keterbatasan:** angka bersifat **taksiran kasar**. Karena bounding box YOLOv8 selalu tegak lurus (*axis-aligned*), botol yang miring diagonal akan memperbesar nilai kotak `P × L`.

### E. Keamanan Endpoint & Tunnel
* **`RVM_API_KEY` Mandatory:** `POST /upload` dan `GET /api/esp/command` wajib mengirim header `X-API-Key` yang cocok dengan `.env`. Server menolak start jika `RVM_API_KEY` kosong.
* **Allowlist Cloudflare Tunnel (`restrict_public_tunnel`):** Request yang masuk melalui proxy/Cloudflare (`cf-connecting-ip`, `cf-ray`, atau `x-forwarded-for`) **hanya** diizinkan mengakses `POST /upload` dan `GET /api/esp/command`. Semua route dashboard, `/static/*`, `/docs`, dan API internal lainnya otomatis mengembalikan **`404 Not Found`**, sementara akses lokal `http://127.0.0.1:8000` tetap normal penuh.

---

## 4. Mode Server (`dev` vs `prod`)

Server dikontrol melalui environment variable `RVM_ENV` (template di [`.env.example`](.env.example)):

| Pengaturan | `RVM_ENV=dev` | `RVM_ENV=prod` (default) |
| :--- | :--- | :--- |
| **Auto-reload uvicorn** | Aktif (`reload=True`) | Nonaktif (`reload=False`, stabil) |
| **Cache static (`static/`)** | `no-store` | `public, max-age=3600` |
| **Swagger UI (`/docs`, `/redoc`)** | Aktif | Aktif (`ENABLE_DOCS=true`) |
| **Log terminal** | Verbose | Ringkas |
| **Port** | `8000` (terkunci) | `8000` (terkunci) |

---

## 5. Spesifikasi API

| Method | Path | Fungsi |
| :--- | :--- | :--- |
| `POST` | `/upload` | Menerima raw JPEG bytes dari ESP32-CAM atau Manual Check, mengembalikan kontrak JSON 10 field |
| `GET` | `/` | Menyajikan Web Dashboard (`static/dashboard.html`) |
| `GET` | `/api/status` | Status terbaru, `env`, `scan_id`, `queue_pending_count`, statistik sesi, & riwayat aktif |
| `DELETE` | `/api/history` | Mengosongkan daftar riwayat & statistik dashboard (arsip `logs/` tetap tersimpan) |
| `GET` | `/api/history/export` | Mengekspor diagnostic log ke file `.csv` (UTF-8 BOM) |
| `GET` | `/api/history/{scan_id}/image/raw` | Snapshot foto asli untuk `scan_id` tertentu |
| `GET` | `/api/history/{scan_id}/image/result` | Snapshot hasil bounding box untuk `scan_id` tertentu |
| `GET` | `/api/queue` | Daftar antrean anotasi, ringkasan status, & settings |
| `PUT` | `/api/queue/settings` | Simpan toggle `auto_queue_esp`, `auto_queue_uncertain`, `auto_queue_green` |
| `POST` | `/api/queue/{scan_id}` | Tambahkan foto scan secara manual ke antrean (`pending`) |
| `PATCH` | `/api/queue/{scan_id}` | Ubah status item antrean (`pending` / `skipped` / `exported`) atau tag botol |
| `DELETE` | `/api/queue/{scan_id}` | Keluarkan item dari antrean (foto asli di `logs/snapshots/` tetap aman) |
| `GET` | `/api/queue/export` | Unduh ZIP item `pending` (`images/`, opsional `labels/*.txt` YOLO, `classes.txt`) |
| `GET` | `/api/network` | Deteksi IPv4 laptop, port aktif, & snippet `serverName` untuk `esp/esp32cam.ino` |
| `GET` | `/api/image/result` | Gambar hasil bounding box terbaru dari ESP32-CAM |
| `GET` | `/api/image/raw` | Gambar mentah terbaru dari ESP32-CAM |
| `GET` | `/docs` | Swagger UI (aktif di mode `dev` maupun `prod`) |

### Detail Kontrak JSON `POST /upload`

```json
{
  "timestamp": "2026-12-23T14:15:00Z",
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

- **Nilai `detection_type`:** `"best.pt"` jika botol terdeteksi, atau `"none"` jika tidak ada botol terdeteksi.
- **Alasan penolakan (`reject_reason`):** `"no_bottle_detected"`, `"multiple_bottles_detected"`, `"cap_detected"`, `"green_bottle_detected"`, `"low_confidence_uncertain"`, atau `null` jika `decision == "accept"`.
- **Respons jika payload kosong / bukan gambar valid:** HTTP `400 Bad Request`.

---

## 6. Fitur Antrean Anotasi (Active Learning)

Untuk terus menambah dataset asli dari dalam baki RVM:
1. Foto yang masuk dari `ESP32-CAM`, kasus `low_confidence_uncertain`, atau `HIJAU` otomatis masuk ke menu **Antrean Anotasi** (bisa di-on/off lewat 3 toggle di halaman tersebut).
2. Kamu juga bisa menambahkan atau membatalkan foto manual kapan saja lewat tombol **`+ Antrean` / `Batal Antre`** di tabel **Riwayat Scan** dan di dalam **Modal Snapshot** (mirip *shopping bag*).
3. Di menu **Antrean Anotasi**, gunakan **`Lewati`**, **`Batal`**, atau **`Undo (#scan_id)`** untuk menyaring foto buram/duplikat.
4. Centang **Sertakan label `.txt`** bila ingin file label YOLO ikut disertakan, lalu klik **`Ekspor ZIP`** *(offline-safe)* dan import gambar dari folder `images/` secara manual ke Label Studio.
5. Setelah merapikan label di Label Studio, export ke folder terpisah `..\pbl-aiengine-training\datasets\raw\`, jalankan ulang `..\pbl-aiengine-training\notebooks\local\train_local.ipynb` di GPU RTX 4050, lalu salin `best.pt` terbaik ke root `pbl-aiengine\best.pt`.

> **Catatan Repo Terpisah:** Dataset, notebook, bobot backup, dan hasil eksperimen disimpan di repo terpisah `C:\Users\user\PycharmProject\pbl-aiengine-training` agar repo aplikasi/backend `pbl-aiengine` tetap ramping.

---

## 7. Cara Menjalankan

Panduan lengkap mode `prod` / `dev`, Jupyter Notebook, CUDA GPU, uji cepat `curl.exe`, serta setup `.venv` tersedia di [dokumentasi/CARA_JALANKAN.md](dokumentasi/CARA_JALANKAN.md). Kontrak HTTP/JSON ada di [dokumentasi/KONTRAK_API.md](dokumentasi/KONTRAK_API.md).
