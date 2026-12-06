# Lorenk Squad - RVM AI Inference Engine (RVM Aquahub)

Dokumentasi teknis proyek `pbl-aiengine` untuk arsitektur sistem **RVM Aquahub** (ESP32 Utama + ESP32-CAM + FastAPI + YOLOv8n `best.pt` + Web Dashboard).

---

## 1. Gambaran Umum Sistem

Sistem terdiri dari 3 komponen utama yang bekerja berurutan:
1. **ESP32 Utama (`esp/main.ino`):** Mengendalikan motor drum, 4 limit switch (`V` standby/timbang, `L` potret, `B` buang, `C` cegat salah arah), sensor berat Load Cell (`HX711`), dan sensor Infrared (`IR_PIN 32`).
2. **ESP32-CAM (`esp/esp32cam.ino`):** Terhubung ke ESP32 Utama melalui UART (`Serial2` 115200 baud). Saat menerima perintah `CEK_BOTOL`, kamera mengambil hingga 5x foto dan mengirimkannya melalui HTTP `POST /upload` ke server FastAPI. Potret dinilai lolos jika server mengembalikan `"decision": "accept"` dan `"action": "open_gate"` minimal 3 dari 5 kali.
3. **FastAPI + YOLOv8n `best.pt` (`server.py` & `static/dashboard.html`):** Menerima raw JPEG bytes dari ESP32-CAM atau Manual Check, menjalankan inferensi model tunggal `best.pt` (5 kelas: `S`, `M`, `L`, `XL`, `TUTUP`), membalas kontrak JSON terstruktur ke ESP32-CAM, serta menyajikan Web Dashboard 4-menu untuk pemantauan real-time dan uji manual.

> **Arah Komunikasi:**
> Server FastAPI tidak menarik (*pull*) video/foto dari kamera dan ESP32-CAM tidak melakukan *open stream*. Pengiriman gambar bersifat *snapshot on-demand*: ESP32-CAM mengirim (`push`) foto ke `POST /upload` hanya ketika dipicu oleh sensor IR dan perintah UART `CEK_BOTOL` dari ESP32 Utama.

### Alur Kerja End-to-End

```mermaid
sequenceDiagram
    participant USER as Pengguna / Botol
    participant MCU as ESP32 Utama (esp/main.ino)
    participant CAM as ESP32-CAM (esp/esp32cam.ino)
    participant API as FastAPI Server (server.py)
    participant AI as YOLOv8n (best.pt)
    participant WEB as Web Dashboard (Browser)

    USER->>MCU: Masukkan botol di posisi V
    MCU->>MCU: Validasi berat HX711 (9.0 g - 50.0 g)
    MCU->>MCU: Putar drum V -> L & cek sensor IR (GPIO 32)
    MCU->>CAM: UART "CEK_BOTOL"
    CAM-->>MCU: UART "ACK_CEK" (mulai 5x potret AI)
    CAM->>API: HTTP POST /upload (Raw JPEG bytes)
    API->>AI: Inferensi best.pt & evaluasi_keputusan_rvm()
    AI-->>API: Keputusan gate, ukuran (S/M/L/XL), status tutup, & bbox
    API-->>CAM: JSON {timestamp, bottle_detected, bottle_count, bottle_size, has_cap, detection_type, decision, action, confidence, reject_reason}
    alt Minimal 3 dari 5 potret accept (open_gate)
        CAM-->>MCU: UART "HASIL:BOTOL"
        MCU->>MCU: Putar drum ke B (buang), tunggu 2.5 dtk, balik ke V
    else Ditolak (reject_gate)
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
├── server.py                        # Aplikasi FastAPI, inferensi best.pt, & endpoint dashboard
├── best.pt                          # Model YOLOv8n custom RVM (S, M, L, XL, TUTUP)
├── static/
│   ├── dashboard.html               # Halaman utama Web Dashboard
│   ├── css/
│   │   ├── tokens.css               # Design tokens (tema terang/gelap, warna, tipografi, spacing)
│   │   └── dashboard.css            # Layout, komponen UI, & responsif dashboard
│   └── js/
│       ├── theme-init.js            # Inisialisasi tema & status sidebar sebelum render pertama
│       ├── utils.js                 # Helper DOM, clipboard, escape HTML, & formatter RVM
│       ├── esp-telemetry.js         # ESP Telemetry (koneksi ESP, live compare, & 5 potret terakhir)
│       ├── manual-check.js          # Logika upload & uji manual gambar dengan kontrak JSON penuh
│       ├── network.js               # Check IP Laptop (deteksi IPv4 & snippet ESP32-CAM)
│       ├── history.js               # Riwayat Scan (filter sumber/decision/alasan, CSV, & modal)
│       └── main.js                  # Collapsible sidebar, routing 4 menu, & polling /api/status
├── esp/
│   ├── main.ino                     # Program ESP32 Utama (drum, HX711, IR, & UART kamera)
│   └── esp32cam.ino                 # Program ESP32-CAM (5x potret, HTTP POST /upload, parsing JSON)
├── uploads/
│   └── esp32cam_image.jpg           # Foto raw terbaru yang diterima server
├── results/
│   └── cek_esp32cam_image.jpg       # Foto hasil deteksi dengan bounding box berwarna
├── logs/
│   ├── diagnostic.jsonl             # Log persisten seluruh riwayat scan & error request
│   └── snapshots/                   # Arsip snapshot foto raw & hasil bounding box tiap scan_id
├── requirements.txt                 # Daftar dependensi Python
├── CARA_JALANKAN.md                 # Panduan menjalankan server, URL, & catatan .venv
├── .gitignore                       # Daftar file lokal yang diabaikan Git
└── .venv/                           # Virtual environment Python 3.14.3
```

---

## 3. Arsitektur RVM Inference Engine (`server.py`)

### A. Model Tunggal (`best.pt`)
* **Model AI (`best.pt`):** Model custom YOLOv8n (`task: detect`) dengan 5 kelas spesifik:
  * `S`, `M`, `L`, `XL` (botol terbuka berdasarkan ukuran).
  * `TUTUP` (tutup botol yang masih terpasang).

### B. Asymmetric Thresholding
| Parameter | Nilai | Fungsi |
| :--- | :--- | :--- |
| `CONF_RAW` | `0.10` | Mengambil seluruh kandidat mentah untuk catatan diagnostik. |
| `CONF_CAP_MIN` | `0.25` | Sensitif menangkap `TUTUP` agar botol bertutup tetap ditolak. |
| `CONF_SIZE_MIN` | `0.30` | Ambang minimum kandidat kelas ukuran (`S`, `M`, `L`, `XL`). |
| `CONF_ACCEPT_MIN` | `0.85` | Ambang minimum sebelum mengeluarkan perintah `open_gate`. |

### C. Aturan Keputusan (`evaluasi_keputusan_rvm`)
1. **Deteksi Keberadaan (`no_bottle_detected`):** Jika tidak ada deteksi ukuran (`>= 0.30`) maupun tutup (`>= 0.25`), hasil `reject` (`reject_gate`).
2. **Single-Bottle Enforcement (`multiple_bottles_detected`):** Deteksi ukuran dan tutup masing-masing dideduplikasi memakai IoU (`0.40`) agar satu botol fisik tidak terhitung ganda lintas kelas. Jumlah botol dihitung `max(len(size_boxes), len(cap_boxes))`. Jika `> 1` botol fisik, hasil `reject`.
3. **Cap-First Rule (`cap_detected`):** Kelas `TUTUP` (`>= 0.25`) diperiksa sebelum ukuran. Jika terdeteksi, keputusan dikunci ke `reject`, `has_cap: true`, `confidence` diisi skor `TUTUP` tertinggi, dan `bottle_size` diisi label ukuran terbaik bila ikut terdeteksi oleh `best.pt` (atau `null` jika tidak terbaca).
4. **Fail-Safe Confidence (`low_confidence_uncertain`):** Botol terbuka (`has_cap: false`) hanya mendapat `accept` (`open_gate`) jika skor kelas ukuran mencapai `>= 0.85`. Di bawah `0.85`, keputusan dikunci ke `reject`.

---

## 4. Spesifikasi API

| Method | Path | Fungsi |
| :--- | :--- | :--- |
| `POST` | `/upload` | Menerima raw JPEG bytes dari ESP32-CAM atau Manual Check, mengembalikan kontrak JSON 10 field |
| `GET` | `/` | Menyajikan halaman Web Dashboard (`static/dashboard.html`) |
| `GET` | `/api/status` | Mengembalikan status terbaru, `scan_id`, `inference_ms`, statistik sesi, dan riwayat aktif |
| `DELETE` | `/api/history` | Mengosongkan daftar riwayat & statistik di dashboard (arsip `logs/` tetap tersimpan) |
| `GET` | `/api/history/export` | Mengekspor diagnostic log ke file `.csv` (UTF-8 BOM) |
| `GET` | `/api/history/{scan_id}/image/raw` | Mengirim snapshot foto asli untuk `scan_id` tertentu (`Cache-Control: no-store`) |
| `GET` | `/api/history/{scan_id}/image/result` | Mengirim snapshot hasil bounding box untuk `scan_id` tertentu (`Cache-Control: no-store`) |
| `GET` | `/api/network` | Mendeteksi IPv4 laptop, port aktif, dan menghasilkan snippet `serverName` untuk `esp/esp32cam.ino` |
| `GET` | `/api/image/result` | Mengirim gambar hasil bounding box terbaru (`Cache-Control: no-store`) |
| `GET` | `/api/image/raw` | Mengirim gambar mentah terbaru sebelum dianotasi (`Cache-Control: no-store`) |
| `GET` | `/docs` | Swagger UI bawaan FastAPI |

### Detail Kontrak JSON `POST /upload`

```json
{
  "timestamp": "2026-12-07T02:11:00Z",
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
- **Alasan penolakan (`reject_reason`):** `"no_bottle_detected"`, `"multiple_bottles_detected"`, `"cap_detected"`, `"low_confidence_uncertain"`, atau `null` jika `decision == "accept"`.
- **Respons jika payload kosong / bukan gambar valid:** HTTP `400 Bad Request`.

---

## 5. Cara Menjalankan Server & Web

Server dikunci pada port `8000` (`SERVER_PORT = 8000`) agar selalu sinkron dengan konfigurasi ESP32-CAM dan Web Dashboard.

1. Jalankan server FastAPI dari folder root proyek:
   ```powershell
   .\.venv\Scripts\python.exe server.py
   ```
   Atau melalui `uvicorn`:
   ```powershell
   .\.venv\Scripts\uvicorn.exe server:app --host 0.0.0.0 --port 8000
   ```
2. Buka Web Dashboard di browser: `http://127.0.0.1:8000`
3. Buka dokumentasi API interaktif (Swagger UI): `http://127.0.0.1:8000/docs`

Panduan lengkap perintah run, uji cepat `curl.exe`, serta setup `.venv` tersedia di [CARA_JALANKAN.md](CARA_JALANKAN.md).
