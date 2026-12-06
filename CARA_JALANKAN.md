# Panduan Menghidupkan Server & Web Dashboard

Daftar perintah siap pakai untuk menyalakan backend FastAPI + halaman Web Dashboard (`server.py` + `static/dashboard.html`).

---

## 1. Perintah Menyalakan Server + Web

> **Catatan:** Jalankan perintah dari folder root proyek (`pbl-aiengine`). Server FastAPI akan langsung melayani API (`POST /upload`) sekaligus halaman web (`GET /`).

### Opsi A - Mode Normal (Paling Stabil untuk Demo / UTS)
Server sudah dikunci di port `8000` (`SERVER_PORT = 8000`). Jalankan langsung dengan Python `.venv` atau `uvicorn`:

```powershell
.\.venv\Scripts\python.exe server.py
```

Atau menggunakan `uvicorn`:

```powershell
.\.venv\Scripts\uvicorn.exe server:app --host 0.0.0.0 --port 8000
```

Atau jika `.venv` di terminal PyCharm sudah aktif (ada tulisan `(.venv)` di kiri baris terminal):

```powershell
uvicorn server:app --host 0.0.0.0 --port 8000
```

### Opsi B - Mode Development (Auto-Reload saat Edit Kode)
Mirip `php artisan serve`, server otomatis restart kalau Anda mengubah `server.py`:

```powershell
.\.venv\Scripts\uvicorn.exe server:app --host 0.0.0.0 --port 8000 --reload
```

### Opsi C - Jika Hanya Tes Lokal di Laptop (Tanpa ESP32-CAM)
```powershell
.\.venv\Scripts\uvicorn.exe server:app --port 8000
```

---

## 2. Alamat yang Dibuka Setelah Server Menyala

| Tujuan | Alamat / URL |
| :--- | :--- |
| **Web Dashboard Monitoring** | `http://127.0.0.1:8000` |
| **Swagger UI (Dokumentasi API)** | `http://127.0.0.1:8000/docs` |
| **Status JSON (Polling Dashboard)** | `http://127.0.0.1:8000/api/status` |
| **Target Upload dari ESP32-CAM** | `http://<IP_LAPTOP>:8000/upload` |

### Cek IP Laptop untuk ESP32-CAM
Jalankan perintah berikut di PowerShell / CMD, lalu ambil angka pada bagian **IPv4 Address** (di jaringan Wi-Fi yang sama dengan ESP32-CAM):

```powershell
ipconfig
```

---

## 3. Cara Menghentikan Server

Tekan **`Ctrl + C`** di terminal tempat server sedang berjalan.

---

## 4. Uji Cepat Tanpa ESP32-CAM (Opsional)

Jika ingin mengetes endpoint `POST /upload` lewat terminal menggunakan gambar di folder `uploads/`:

```powershell
curl.exe -X POST "http://127.0.0.1:8000/upload" --data-binary "@uploads/esp32cam_image.jpg" -H "Content-Type: image/jpeg"
```

---

## 5. Lokasi Virtual Environment (`.venv`) & Catatan Pindah Platform

Detail environment Python proyek ini (berdasarkan `.venv/pyvenv.cfg`):

| Item | Lokasi / Nilai |
| :--- | :--- |
| **Direktori `.venv` proyek** | `C:\Users\user\PycharmProject\pbl-aiengine\.venv` (relatif: `.venv\`) |
| **Executable Python `.venv`** | `C:\Users\user\PycharmProject\pbl-aiengine\.venv\Scripts\python.exe` |
| **Executable `uvicorn` & `pip`** | `.\.venv\Scripts\uvicorn.exe` dan `.\.venv\Scripts\pip.exe` |
| **Python induk (base system)** | `C:\Users\user\AppData\Local\Python\pythoncore-3.14-64\python.exe` (`Python 3.14.3`) |
| **Cara aktivasi di PowerShell** | `.\.venv\Scripts\Activate.ps1` |

### Jika Pindah Laptop atau Pindah OS (Linux / macOS)
Folder `.venv` bersifat lokal terhadap OS dan path Windows, jadi **jangan disalin langsung** ke mesin/OS lain. Buat ulang `.venv` di perangkat baru dari folder root proyek lalu pasang paket dari `requirements.txt`:

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

**Linux / macOS:**
```bash
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
./.venv/bin/uvicorn server:app --host 0.0.0.0 --port 8000
```

---

## 6. Troubleshooting Singkat

- **Port `8000` sudah dipakai aplikasi lain:** Karena port server dikunci di `8000` agar sesuai dengan ESP32-CAM, cek dan hentikan proses yang memakai port `8000` melalui PowerShell (`netstat -ano | findstr :8000`, lalu `taskkill /PID <PID> /F`).
- **Dashboard error `Koneksi Terputus`:** Pastikan Anda membuka `http://127.0.0.1:8000`, **bukan** lewat *Open in Browser* PyCharm (`localhost:63342`) atau membuka file `.html` langsung (`file://`).
- **ESP32-CAM tidak bisa terhubung ke laptop:** Pastikan memakai `--host 0.0.0.0` (atau jalankan `python server.py`) dan izinkan Python/port `8000` pada Windows Firewall.
- **Jika muncul error `uvicorn` tidak ditemukan:** Pasang ulang di `.venv`:
  ```powershell
  .\.venv\Scripts\pip.exe install -r requirements.txt
  ```
