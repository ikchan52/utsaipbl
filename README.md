# Lorenk Squad - YOLO Diagnostic Tools (RVM Aquahub)

Dokumentasi teknis proyek `pbl-aiengine` untuk arsitektur sistem **RVM Aquahub** (ESP32 Utama + ESP32-CAM + FastAPI + YOLOv8 + Web Dashboard).

---

## 1. Gambaran Umum Sistem

Sistem terdiri dari 3 komponen utama yang bekerja berurutan:
1. **ESP32 Utama (`esp/main.ino`):** Mengendalikan motor drum, 4 limit switch (`V` standby/timbang, `L` potret, `B` buang, `C` cegat salah arah), sensor berat Load Cell (`HX711`), dan sensor Infrared (`IR_PIN 32`).
2. **ESP32-CAM (firmware terpisah):** Terhubung ke ESP32 Utama melalui UART (`Serial2` 115200 baud). Saat menerima perintah `CEK_BOTOL`, kamera mengambil hingga 5x foto dan mengirimkannya melalui HTTP `POST /upload` ke server FastAPI.
3. **FastAPI + YOLOv8 (`server.py` & `static/dashboard.html`):** Menerima raw JPEG bytes dari ESP32-CAM, menjalankan deteksi objek `yolov8n.pt` (COCO class `39` = `bottle`), membalas hasil JSON ke ESP32-CAM, serta menyajikan Web Dashboard untuk pemantauan real-time dan uji manual.

> **Arah Komunikasi:**
> Server FastAPI tidak menarik (*pull*) video/foto dari kamera dan ESP32-CAM tidak melakukan *open stream*. Pengiriman gambar bersifat *snapshot on-demand*: ESP32-CAM mengirim (`push`) foto ke `POST /upload` hanya ketika dipicu oleh sensor IR dan perintah UART `CEK_BOTOL` dari ESP32 Utama.

### Alur Kerja End-to-End

```mermaid
sequenceDiagram
    participant USER as Pengguna / Botol
    participant MCU as ESP32 Utama (esp/esp.ino)
    participant CAM as ESP32-CAM (UART + Wi-Fi)
    participant API as FastAPI Server (server.py)
    participant AI as YOLOv8n (yolov8n.pt)
    participant WEB as Web Dashboard (Browser)

    USER->>MCU: Masukkan botol di posisi V
    MCU->>MCU: Validasi berat HX711 (9.0 g - 50.0 g)
    MCU->>MCU: Putar drum V -> L & cek sensor IR (GPIO 32)
    MCU->>CAM: UART "CEK_BOTOL"
    CAM-->>MCU: UART "ACK_CEK" (mulai 5x potret AI)
    CAM->>API: HTTP POST /upload (Raw JPEG bytes)
    API->>AI: Inferensi YOLOv8n (conf >= 0.6, class 39)
    AI-->>API: Bounding box & confidence tertinggi
    API-->>CAM: JSON {status, is_bottle, confidence}
    alt Botol terkonfirmasi
        CAM-->>MCU: UART "HASIL:BOTOL"
        MCU->>MCU: Putar drum ke B (buang), tunggu 2.5 dtk, balik ke V
    else Bukan botol
        CAM-->>MCU: UART "HASIL:BUKAN"
        MCU->>MCU: Putar drum balik ke V (ambil kembali)
    end
    WEB->>API: Polling GET /api/status (tiap 1.5 dtk)
    API-->>WEB: Status terbaru, riwayat, & gambar hasil (/api/image/result)
```

---

## 2. Struktur Proyek

```text
pbl-aiengine/
├── server.py                        # Aplikasi FastAPI, inferensi YOLOv8, & endpoint dashboard
├── static/
│   ├── dashboard.html               # Halaman utama Web Dashboard
│   ├── css/
│   │   ├── tokens.css               # Design tokens (tema terang/gelap, warna, tipografi, spacing)
│   │   └── dashboard.css            # Layout, komponen UI, & responsif dashboard
│   └── js/
│       ├── theme-init.js            # Inisialisasi tema & status sidebar sebelum render pertama
│       ├── utils.js                 # Helper DOM, clipboard, & escape HTML
│       ├── summary.js               # Summary Menu (KPI engine, ESP, rasio, & 5 aktivitas terakhir)
│       ├── esp-telemetry.js         # ESP Telemetry (koneksi ESP, live compare, & 5 potret terakhir)
│       ├── manual-check.js          # Logika upload & uji manual gambar
│       ├── network.js               # Check IP Laptop (deteksi IPv4 & snippet ESP32-CAM)
│       ├── history.js               # Riwayat Scan (filter sumber/status, ekspor CSV, & modal snapshot)
│       └── main.js                  # Collapsible sidebar, routing 5 menu, & polling /api/status
├── esp/
│   └── esp.ino                      # Program ESP32 Utama (RVM drum, HX711, IR, & UART kamera)
├── yolov8n.pt                       # Bobot model pretrained YOLOv8 Nano (COCO 80 kelas)
├── uploads/
│   └── esp32cam_image.jpg           # Foto raw terbaru yang diterima server
├── results/
│   └── cek_esp32cam_image.jpg       # Foto hasil deteksi lengkap dengan bounding box
├── logs/
│   ├── diagnostic.jsonl             # Log persisten seluruh riwayat scan & error request
│   └── snapshots/                   # Arsip snapshot foto raw & hasil bounding box tiap scan_id
├── requirements.txt                 # Daftar dependensi Python
├── CARA_JALANKAN.md                 # Panduan menjalankan server, URL, & catatan .venv
├── .gitignore                       # Daftar file lokal yang diabaikan Git
└── .venv/                           # Virtual environment Python 3.14.3
```

---

## 3. Tech Stack & Environment

| Komponen | Paket / Versi | Fungsi dalam Proyek |
| :--- | :--- | :--- |
| Bahasa Backend | Python `3.14.3` | Runtime backend |
| Web & ASGI Server | `fastapi` (`0.165.0`), `uvicorn` (`0.54.0`) | Menyediakan REST API & menyajikan halaman web |
| Object Detection | `ultralytics` (`8.4.215`), `torch` (`2.15.0`) | Memuat dan menjalankan model `yolov8n.pt` |
| Image Processing | `opencv-python` (`5.1.0.95`), `numpy` (`2.5.5`) | Decode bytes gambar & simpan anotasi bounding box |
| Firmware Controller | Arduino ESP32 (`HX711`, `Preferences`) | Kontrol mekanik drum, timbangan, IR, & UART ESP32-CAM |

---

## 4. Penjelasan Alur Teknis

### A. Backend AI (`server.py`)
- **Lifespan & Model Lock:** `yolov8n.pt` dimuat sekali saat server start melalui `lifespan` dan `get_model()` sehingga tidak dimuat ulang di tiap request.
- **Penerimaan Payload (`POST /upload`):** Membaca raw binary JPEG bytes dari `await request.body()`, memvalidasi bahwa payload tidak kosong dan valid saat di-decode oleh `cv2.imdecode` (payload korup/kosong dicatat ke log sebagai error `400`), lalu menjalankan inferensi AI terlebih dahulu di RAM dan menyimpan kedua gambar serta log secara berurutan setelah YOLO selesai.
- **Filter Kelas Botol (`cls == 39`):** Pada dataset COCO standar `yolov8n.pt`, Class ID `39` adalah `bottle`. Keputusan lulus & visualisasi bounding box tetap menggunakan `conf >= 0.6` (`CONFIDENCE_THRESHOLD`), sementara rentang `0.25..0.59` atau objek lain dicatat sebagai catatan diagnostik.
- **Log Persisten & Snapshot:** Setiap scan memperbarui `scan_id` monotonik, `stats` (termasuk `error_count`), `logs/diagnostic.jsonl`, dan pasangan snapshot permanen di `logs/snapshots/`. State aktif dipulihkan kembali saat server start.

### B. Controller Utama (`esp/main.ino`)
- **Validasi Fisik di Posisi `V`:** Load cell `HX711` memastikan berat benda stabil antara `9.0 g` (`BERAT_MIN_G`) hingga `50.0 g` (`BERAT_MAX_G`) sebelum drum boleh bergerak ke posisi potret (`L`).
- **Proteksi Salah Arah (`SW_CEGAT`):** Jika arah putar dinamo menyimpang menuju `SW_C`/`SW_B`, daya relay diputus dan diulang hingga maksimal `6` percobaan (`MAX_COBA`).
- **Protokol UART (`Serial2` RX=GPIO 4, TX=GPIO 5, 115200 baud):**
  - ESP32 Utama -> ESP32-CAM: `CEK_BOTOL` (diulang tiap 2 detik sampai menerima `ACK_CEK`).
  - ESP32-CAM -> ESP32 Utama: `ACK_CEK`, `STATUS:...` (opsional log), `HASIL:BOTOL` (lanjut buang ke `B`), atau `HASIL:BUKAN` (kembalikan ke `V`).

---

## 5. Spesifikasi API

| Method | Path | Fungsi |
| :--- | :--- | :--- |
| `POST` | `/upload` | Menerima raw JPEG bytes dari ESP32-CAM atau Manual Check, mengembalikan `{status, is_bottle, confidence}` |
| `GET` | `/` | Menyajikan halaman Web Dashboard (`static/dashboard.html`) |
| `GET` | `/api/status` | Mengembalikan status deteksi terbaru, `scan_id`, `inference_ms`, statistik sesi, dan riwayat diagnostic log aktif |
| `DELETE` | `/api/history` | Mengosongkan daftar riwayat & statistik di dashboard dengan marker clear (arsip `logs/` tetap tersimpan) |
| `GET` | `/api/history/export` | Mengekspor diagnostic log ke file `.csv` (UTF-8 BOM, siap buka di Excel) |
| `GET` | `/api/history/{scan_id}/image/raw` | Mengirim snapshot foto asli untuk `scan_id` tertentu (`Cache-Control: no-store`) |
| `GET` | `/api/history/{scan_id}/image/result` | Mengirim snapshot hasil bounding box untuk `scan_id` tertentu (`Cache-Control: no-store`) |
| `GET` | `/api/network` | Mendeteksi IPv4 laptop, port aktif, dan menghasilkan URL `/upload` serta snippet `serverName` untuk ESP32-CAM |
| `GET` | `/api/image/result` | Mengirim gambar hasil bounding box terbaru (`Cache-Control: no-store`) |
| `GET` | `/api/image/raw` | Mengirim gambar mentah terbaru sebelum dianotasi (`Cache-Control: no-store`) |
| `GET` | `/docs` | Swagger UI bawaan FastAPI untuk inspeksi API interaktif |

### Detail `POST /upload`

- **Request Body:** Raw binary image (`.jpg` / JPEG bytes)
- **Respons jika botol terdeteksi (`conf >= 0.6`):**
  ```json
  {
    "status": "success",
    "is_bottle": true,
    "confidence": 0.8745
  }
  ```
- **Respons jika tidak terdeteksi:**
  ```json
  {
    "status": "failed",
    "is_bottle": false,
    "confidence": 0.0
  }
  ```
- **Respons jika payload kosong / bukan gambar valid:** HTTP `400 Bad Request`

---

## 6. Cara Menjalankan Server & Web

1. Jalankan server FastAPI dari folder root proyek:
   ```powershell
   .\.venv\Scripts\uvicorn.exe server:app --host 0.0.0.0 --port 8000
   ```
2. Buka Web Dashboard di browser: `http://127.0.0.1:8000`
3. Buka dokumentasi API interaktif (Swagger UI): `http://127.0.0.1:8000/docs`

Panduan lengkap perintah run, uji cepat `curl.exe`, serta setup `.venv` saat pindah laptop/OS tersedia di [CARA_JALANKAN.md](CARA_JALANKAN.md).
