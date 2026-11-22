# PBL AI Engine — Backend Deteksi Botol (ESP32-CAM + FastAPI + YOLOv8)

Dokumentasi ini disusun berdasarkan analisis langsung terhadap source code dan environment proyek `pbl-aiengine` untuk memudahkan pemahaman arsitektur, alur kerja, endpoint API, serta persiapan evaluasi/UTS.

---

## 1. Gambaran Umum Sistem

**PBL AI Engine** adalah layanan backend berbasis **FastAPI** yang menerima gambar dari perangkat **ESP32-CAM**, melakukan deteksi objek menggunakan model **YOLOv8 (`yolov8n.pt`)**, menyimpan gambar hasil anotasi menggunakan **OpenCV**, dan mengembalikan hasil deteksi dalam format **JSON**.

> **Catatan Penting Mengenai Arah Komunikasi (Push vs Pull):**
> Berdasarkan implementasi pada `server.py`, server FastAPI **tidak menarik (pull)** gambar dari ESP32-CAM. Sebaliknya, **ESP32-CAM yang mengirimkan (push)** data gambar melalui HTTP `POST` ke endpoint `/upload` pada server FastAPI.

### Alur Kerja End-to-End

```mermaid
sequenceDiagram
    participant ESP as ESP32-CAM (Client)
    participant API as FastAPI Server (/upload)
    participant FS as Penyimpanan Lokal (uploads/ & results/)
    participant AI as YOLOv8n (yolov8n.pt)

    ESP->>API: HTTP POST /upload (Raw JPEG bytes)
    API->>FS: Simpan bytes ke uploads/esp32cam_image.jpg
    API->>AI: Jalankan inferensi (conf >= 0.6)
    AI-->>API: Daftar bounding box & confidence score
    API->>FS: Simpan visualisasi box ke results/cek_esp32cam_image.jpg
    API->>API: Cek apakah ada class ID 39 (COCO: bottle)
    API-->>ESP: JSON Response (status, is_bottle, confidence)
```

---

## 2. Struktur Proyek

```text
pbl-aiengine/
├── server.py                        # Aplikasi utama FastAPI & logika inferensi YOLOv8
├── yolov8n.pt                       # Bobot model pretrained YOLOv8 Nano (COCO 80 kelas)
├── uploads/
│   └── esp32cam_image.jpg           # Gambar raw terbaru yang dikirim oleh ESP32-CAM
├── results/
│   └── cek_esp32cam_image.jpg       # Gambar hasil deteksi lengkap dengan bounding box
└── .venv/                           # Virtual environment Python 3.14.3
```

---

## 3. Tech Stack & Environment

Berdasarkan inspeksi virtual environment (`.venv/`):

| Komponen | Paket / Versi | Fungsi dalam Proyek |
| :--- | :--- | :--- |
| Bahasa | Python `3.14.3` | Runtime backend |
| Web Framework | `fastapi` (`0.165.0`), `starlette` (`1.10.0`) | Menyediakan REST API endpoint `/upload` |
| Object Detection | `ultralytics` (`8.4.215`), `torch` (`2.15.0`) | Memuat dan menjalankan model `yolov8n.pt` |
| Image Processing | `opencv-python` (`5.1.0.95`) | Menyimpan gambar hasil anotasi ke disk (`cv2.imwrite`) |

> **Catatan Environment:** Paket `uvicorn` belum terpasang di `.venv` saat ini. Jika ingin menjalankan server dengan `uvicorn`, pasang terlebih dahulu menggunakan `pip install uvicorn`.

---

## 4. Penjelasan Detail `server.py`

### A. Inisialisasi & Konfigurasi Awal (Baris 1–13)
- **`app = FastAPI()`**: Membuat instance aplikasi web FastAPI.
- **`os.makedirs("uploads", exist_ok=True)` & `os.makedirs("results", exist_ok=True)`**: Memastikan folder input dan output tersedia sebelum server menerima request.
- **`model = YOLO('yolov8n.pt')`**: Model YOLOv8 Nano dimuat **satu kali** saat aplikasi start (level modul). Ini mencegah model dimuat ulang di setiap request sehingga waktu respons lebih cepat.

### B. Penerimaan Gambar dari ESP32-CAM (Baris 15–23)
- Endpoint **`@app.post("/upload")`** menggunakan `request: Request` untuk membaca body request secara mentah:
  ```python
  body = await request.body()
  ```
- Artinya, pengirim (ESP32-CAM) mengirimkan **raw binary JPEG bytes** langsung di HTTP request body, bukan format `multipart/form-data` (form upload file biasa).
- Bytes langsung ditulis ke `uploads/esp32cam_image.jpg` (menimpa file sebelumnya).

### C. Inferensi AI & Filter Kelas Botol (Baris 28–45)
- **`results = model(file_path, conf=0.6)`**: Menjalankan deteksi objek dengan **confidence threshold `0.6` (60%)**. Objek dengan keyakinan di bawah 60% otomatis disaring.
- **`r.plot()` & `cv2.imwrite(result_path, im_array)`**: Menggambar seluruh bounding box yang terdeteksi (meskipun bukan botol) dan menyimpannya ke `results/cek_esp32cam_image.jpg`.
- **Logika Pengecekan Botol (`cls == 39`)**:
  - Pada dataset **COCO** (standar `yolov8n.pt`), **Class ID `39`** adalah **`bottle`**.
  - Kode mencari deteksi dengan `cls == 39` dan mengambil nilai `confidence` paling tinggi jika terdapat lebih dari satu botol dalam satu frame (`conf > highest_conf`).
  - Jika ditemukan, `detected_item` diset menjadi `"Botol Plastik"`.

### D. Respons ke Client (Baris 48–51)
- Mengembalikan JSON dengan field `status`, `is_bottle`, dan `confidence`.

---

## 5. Spesifikasi API

### `POST /upload`

Menerima raw bytes gambar JPEG, memproses deteksi objek, dan mengembalikan status apakah botol terdeteksi.

- **URL:** `/upload`
- **Method:** `POST`
- **Request Body:** Raw binary image (`.jpg` / JPEG bytes)

#### Contoh Respons — Botol Terdeteksi (`conf >= 0.6`)
```json
{
  "status": "success",
  "is_bottle": true,
  "confidence": 0.8745123147964478
}
```

#### Contoh Respons — Botol Tidak Terdeteksi
```json
{
  "status": "failed",
  "is_bottle": false,
  "confidence": 0.0
}
```

#### Contoh Pengujian Tanpa ESP32-CAM (Menggunakan `curl`)
Anda bisa menguji endpoint ini langsung dari laptop/PC menggunakan file gambar sampel yang sudah ada:

```powershell
curl.exe -X POST "http://127.0.0.1:8000/upload" --data-binary "@uploads/esp32cam_image.jpg" -H "Content-Type: image/jpeg"
```

---

## 6. Cara Menjalankan Server

1. Aktifkan virtual environment di root proyek:
   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```
2. Pastikan `uvicorn` tersedia (pasang jika belum ada):
   ```powershell
   pip install uvicorn
   ```
3. Jalankan server FastAPI agar dapat diakses oleh ESP32-CAM di jaringan lokal (LAN/Wi-Fi yang sama):
   ```powershell
   uvicorn server:app --host 0.0.0.0 --port 8000 --reload
   ```
   - `--host 0.0.0.0` wajib dipakai agar ESP32-CAM bisa mengakses server lewat IP lokal laptop/PC (bukan hanya `127.0.0.1`).
   - Dokumentasi interaktif bawaan FastAPI (Swagger UI) dapat dibuka di browser: `http://127.0.0.1:8000/docs`.

---

## 7. Analisis Teknis, Temuan Sampel, & Keterbatasan (Bahan Persiapan UTS)

Berikut adalah beberapa poin kritis yang sangat berguna jika ditanyakan saat presentasi atau UTS:

1. **Observasi dari Data Sampel (`uploads/` & `results/`)**
   - Foto sampel `uploads/esp32cam_image.jpg` berisi objek kaleng minuman di atas meja.
   - Hasil pada `results/cek_esp32cam_image.jpg` mendeteksi `chair` (0.77) di latar belakang, sementara kalengnya **tidak terdeteksi** sebagai `bottle` (`cls == 39`).
   - Hal ini menunjukkan bahwa model bawaan (`yolov8n.pt` pretrained COCO) hanya mengenali kategori umum `bottle`, bukan spesifik membedakan material (plastik vs kaleng/kaca).

2. **Overwrite File Tunggal (`esp32cam_image.jpg`)**
   - Setiap request menimpa file yang sama di `uploads/` dan `results/`. Jika ada dua request bersamaan (*concurrent*), data bisa tertimpa (*race condition*), dan tidak ada riwayat/logging gambar per waktu.
   - *Solusi pengembangan:* Gunakan timestamp atau UUID pada nama file, atau proses gambar langsung dari memory (`cv2.imdecode` / `PIL.Image`) tanpa harus selalu menyimpan ke disk.

3. **Operasi Synchronous di Dalam `async def`**
   - Fungsi `receive_image` memakai `async def`, tetapi pemanggilan `model(file_path)` dan `cv2.imwrite(...)` bersifat *blocking*. Jika hanya melayani satu ESP32-CAM hal ini masih aman, tetapi untuk multi-kamera sebaiknya gunakan fungsi `def` biasa (agar dijalankan FastAPI di threadpool) atau `run_in_threadpool`.

4. **Belum Ada Validasi Payload**
   - Jika ESP32-CAM mengirim body kosong atau gambar korup, `model(file_path)` berpotensi memunculkan error HTTP `500 Internal Server Error`. Perlu pengecekan `if not body:` atau validasi decode gambar terlebih dahulu.

5. **Kesesuaian Label `"Botol Plastik"` vs Class COCO `39`**
   - Model `yolov8n.pt` melabeli semua jenis botol (plastik, kaca, tumbler) sebagai class `39` (`bottle`). Jika target proyek harus membedakan botol plastik dengan objek lain secara akurat, langkah lanjutannya adalah melatih model custom (*custom dataset training*) dengan YOLOv8.
