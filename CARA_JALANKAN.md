# Panduan Menghidupkan Server, Web Dashboard, & Training Lokal

Daftar perintah siap pakai untuk menjalankan backend FastAPI modular (`server.py` + `app/`), Web Dashboard DaisyUI (`static/`), serta notebook training lokal di GPU NVIDIA (repo terpisah `..\pbl-aiengine-training`).

---

## 1. Perintah Menyalakan Server + Web

> **Catatan:** Jalankan semua perintah dari folder root proyek (`pbl-aiengine`). Server FastAPI melayani API (`POST /upload`, `/api/*`, `/docs`) sekaligus halaman Web Dashboard (`GET /`).

### Opsi A - Mode `prod` (Default, Paling Stabil untuk Demo / RVM Asli)
Auto-reload mati, aset `static/` di-cache ringan (`public, max-age=3600`), Swagger `/docs` tetap aktif, port dikunci di `8000`:

```powershell
.\.venv\Scripts\python.exe server.py
```

Atau langsung lewat `uvicorn`:

```powershell
.\.venv\Scripts\uvicorn.exe server:app --host 0.0.0.0 --port 8000
```

### Opsi B - Mode `dev` (Auto-Reload saat Edit Kode)
`RVM_ENV=dev` mengaktifkan auto-reload, header `Cache-Control: no-store` untuk file `static/`, dan log terminal verbose:

```powershell
$env:RVM_ENV="dev"; .\.venv\Scripts\python.exe server.py
```

Atau lewat `uvicorn` dengan `--reload`:

```powershell
$env:RVM_ENV="dev"; .\.venv\Scripts\uvicorn.exe server:app --host 0.0.0.0 --port 8000 --reload
```

### Opsi C - Jika Hanya Tes Lokal di Laptop (Tanpa ESP32-CAM)
```powershell
.\.venv\Scripts\uvicorn.exe server:app --port 8000
```

---

## 2. Alamat yang Dibuka Setelah Server Menyala

| Tujuan | Alamat / URL |
| :--- | :--- |
| **Web Dashboard (5 Menu)** | `http://127.0.0.1:8000` |
| **Swagger UI (Dokumentasi API)** | `http://127.0.0.1:8000/docs` |
| **Status JSON & Info Mode (`env`)** | `http://127.0.0.1:8000/api/status` |
| **Antrean Anotasi API** | `http://127.0.0.1:8000/api/queue` |
| **Target Upload dari ESP32-CAM** | `http://<IP_LAPTOP>:8000/upload` |

> **Cek IP Laptop untuk ESP32-CAM:** Buka menu **IP Laptop** langsung di dashboard, atau jalankan `ipconfig` di PowerShell dan ambil nilai **IPv4 Address** pada jaringan Wi-Fi yang sama dengan ESP32-CAM.

---

## 3. Cara Menghentikan Server

Tekan **`Ctrl + C`** di terminal tempat server sedang berjalan.

---

## 4. Menjalankan Retraining Lokal di GPU (Jupyter Notebook)

Environment `.venv` sudah memakai PyTorch CUDA (`torch 2.14.1+cu130` & `torchvision 0.29.1+cu130`) sehingga bisa langsung memanfaatkan GPU NVIDIA (mis. **RTX 4050 Laptop GPU**).

1. Pastikan driver NVIDIA & CUDA terdeteksi:
   ```powershell
   .\.venv\Scripts\python.exe -c "import torch; print(torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU')"
   ```
2. Buka notebook training lokal dari repo terpisah `pbl-aiengine-training` memakai `.venv` proyek ini:
   ```powershell
   .\.venv\Scripts\jupyter.exe notebook "..\pbl-aiengine-training\notebooks\local\train_local.ipynb"
   ```
3. Di browser, jalankan **`Run → Run All Cells`** (Cell 1 → 5).
   - Sumber dataset: `..\pbl-aiengine-training\datasets\raw\` (`images/`, `labels/`, `classes.txt`)
   - Output split: `..\pbl-aiengine-training\datasets\split_v2\` (otomatis dibuat)
   - Output model: `..\pbl-aiengine-training\runs\rvm_yolov8n_v2\weights\best.pt`
   - Setelah lolos evaluasi, salin `best.pt` tersebut ke root `pbl-aiengine\best.pt` lalu restart server.

---

## 5. Uji Cepat Tanpa ESP32-CAM (Opsional)

Tes endpoint `POST /upload` lewat terminal menggunakan gambar di folder `uploads/`:

```powershell
curl.exe -X POST "http://127.0.0.1:8000/upload" --data-binary "@uploads/esp32cam_image.jpg" -H "Content-Type: image/jpeg"
```

---

## 6. Integrasi Opsional Label Studio (`.env`)

File `.env` (sudah masuk `.gitignore`) dibaca **otomatis oleh `app/config.py`**, sehingga peringatan editor seperti `python.terminal.useEnvFile` aman diabaikan. Untuk mengaktifkan tombol **`Push Label Studio`** di menu **Antrean Anotasi**, isi 3 baris berikut di `.env` lalu restart server:

```env
LABEL_STUDIO_URL=http://localhost:8080
LABEL_STUDIO_PROJECT_ID=angka_project_id_kamu
LABEL_STUDIO_API_TOKEN=token_dari_account_settings
LABEL_STUDIO_FROM_NAME=label
LABEL_STUDIO_TO_NAME=image
```

*(Selama belum diisi, tombol **`Ekspor ZIP`** tetap bisa dipakai normal secara offline.)*

---

## 7. Lokasi Virtual Environment (`.venv`) & Pindah Platform

| Item | Lokasi / Nilai |
| :--- | :--- |
| **Direktori `.venv` proyek** | `C:\Users\user\PycharmProject\pbl-aiengine\.venv` |
| **Python `.venv`** | `.\.venv\Scripts\python.exe` (`Python 3.14.3`) |
| **Executable lain** | `.\.venv\Scripts\uvicorn.exe`, `.\.venv\Scripts\pip.exe`, `.\.venv\Scripts\jupyter.exe` |
| **Aktivasi di PowerShell** | `.\.venv\Scripts\Activate.ps1` |

### Jika Pindah Laptop atau OS (Linux / macOS)
Jangan salin folder `.venv` langsung. Buat ulang di perangkat baru:

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
# Opsional untuk training GPU NVIDIA (CUDA 13.0):
.\.venv\Scripts\pip.exe install --upgrade --force-reinstall torch torchvision --index-url https://download.pytorch.org/whl/cu130
```

**Linux / macOS:**
```bash
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
./.venv/bin/uvicorn server:app --host 0.0.0.0 --port 8000
```

---

## 8. Menjalankan dengan Docker Compose (Alternatif Tanpa `.venv`)

Cocok untuk menjalankan server + dashboard + `best.pt` 6-kelas di laptop lain tanpa perlu install Python atau `.venv` (menggunakan **PyTorch CPU** agar image tetap ringan).

### A. Build & Jalankan Langsung
```powershell
docker compose up --build -d
```
Lalu buka `http://127.0.0.1:8000` (Swagger UI tetap aktif di `http://127.0.0.1:8000/docs`).

Untuk menghentikan container:
```powershell
docker compose down
```

### B. Kirim Image "Matang" (Offline via `.tar`)
```powershell
# Di laptop pembuat:
docker compose build
docker save -o rvm-aiengine.tar rvm-aiengine:latest

# Di laptop teman (letakkan rvm-aiengine.tar + docker-compose.yml di 1 folder):
docker load -i rvm-aiengine.tar
docker compose up -d
```

> **Catatan:** Di dalam container Docker, folder `./uploads`, `./results`, dan `./logs` otomatis di-mount sebagai volume persisten. Menu **IP Laptop** akan membaca IP bridge container (`172.x.x.x`), jadi untuk ESP32-CAM tetap gunakan IPv4 Wi-Fi laptop (`ipconfig`) pada port `8000`.

---

## 9. Troubleshooting Singkat

- **Perubahan CSS/JS belum muncul di mode `prod`:** Mode `prod` memakai cache `max-age=3600`. Tekan **`Ctrl + F5`** (hard refresh) di browser, atau jalankan server dengan `$env:RVM_ENV="dev"`.
- **Port `8000` sudah dipakai aplikasi lain:** Cek dan hentikan proses yang memakai port `8000` (`netstat -ano | findstr :8000`, lalu `taskkill /PID <PID> /F`).
- **Model `best.pt` baru belum terbaca:** Restart server (`Ctrl + C`, lalu jalankan ulang) dan cek `http://127.0.0.1:8000/api/status` → pastikan `"classes"` berisi `"HIJAU"`.
- **Dashboard error `Server tidak merespons`:** Pastikan membuka `http://127.0.0.1:8000`, bukan lewat *Open in Browser* PyCharm (`localhost:63342`) atau membuka file `.html` langsung (`file://`).
- **ESP32-CAM tidak bisa terhubung ke laptop:** Pastikan memakai `--host 0.0.0.0` (atau jalankan `python server.py`) dan izinkan Python/port `8000` pada Windows Firewall.
- **Task Manager menampilkan GPU `0%` saat training:** Grafik default Task Manager memantau engine `3D`, sedangkan PyTorch CUDA berjalan di engine `CUDA` / `Compute`. Ganti dropdown grafik GPU ke `CUDA` atau cek lewat `nvidia-smi`.
