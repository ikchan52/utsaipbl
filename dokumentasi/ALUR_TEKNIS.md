# Alur Teknis End-to-End — RVM Aquahub

Dokumen ini merangkum arsitektur dan pembagian tugas antar komponen **RVM Aquahub** agar sinkron antara tim hardware, AI Engine, dan Backend.

---

## 1. Flowchart Keputusan (AND Gate Berurutan)

Sistem tidak memakai rumus penengah (rata-rata / *weighted score*). Keputusan penerimaan botol bersifat deterministik (**semua syarat wajib lolos**):

```text
ACCEPT  jika:  (5g <= Berat <= 50g)  AND  (Objek IR/Ultrasonik ADA)  AND  (AI == "accept")
REJECT  selain kondisi di atas
```

```mermaid
flowchart TD
    A["User masukkan botol di posisi V"] --> B["ESP32 Utama: baca Load Cell HX711"]
    B -->|"< 5 g atau > 50 g"| R1["TOLAK di V (user ambil kembali, 0 poin)"]
    B -->|"5 g <= berat <= 50 g"| C["Putar drum V -> L"]
    C --> D["ESP32 Utama: cek IR / Ultrasonik"]
    D -->|"Tidak ada objek / timeout"| R2["Putar balik L -> V (TOLAK, 0 poin)"]
    D -->|"Objek ADA"| E["UART: kirim CEK_BOTOL ke ESP32-CAM"]
    E --> F["ESP32-CAM: jepret 3x (SVGA 800x600)"]
    F --> G["HTTPS POST /upload + X-API-Key"]
    G --> H["AI Engine (best.pt): S/M/L/XL, TUTUP, HIJAU, >1 botol"]
    H --> I["Respons JSON (decision, action, bottle_size, confidence, ...)"]
    I --> J{"Voting >= 2 dari 3 accept?"}
    J -->|"TIDAK"| K1["UART: HASIL:BUKAN"]
    J -->|"Error jaringan / API"| K2["UART: HASIL:ERROR"]
    J -->|"YA"| K3["UART: HASIL:BOTOL"]
    K1 --> R2
    K2 --> R2
    K3 --> L["ESP32 Utama: putar L -> B (buang) lalu balik V"]
    L --> M["POST /api/mesin/point/deposit (mac, weight_gram, ref)"]
    M --> N["Backend: cek sesi user + hitung poin + simpan DB"]
```

---

## 2. Pembagian Tugas Tiap Komponen

| Komponen | Tugas Utama | Data yang Diproses | Bukan Tugasnya |
| :--- | :--- | :--- | :--- |
| **ESP32 Utama** (`wastebin.txt`) | Mekanik drum, limit switch `L/V/B`, saring berat `HX711`, cek `IR`, kirim setoran ke BE | Berat (`5–50 g`), status IR, sinyal UART | Deteksi visual / AI |
| **ESP32-CAM** (`wastebin-cam-v2.ino`) | Ambil 3 foto, kirim ke AI Engine, voting `>= 2/3`, balas UART ke ESP32 Utama | Raw JPEG `800×600`, header `X-API-Key` | Timbang berat / hitung poin |
| **AI Engine** (`pbl-aiengine`) | Validasi visual botol plastik (`S/M/L/XL`, `TUTUP`, `HIJAU`, `>1 botol`, `conf >= 80%`) | Piksel gambar (`best.pt`) | Dataset berat / rumus poin |
| **Backend** (`pbl5b2-be-main`) | Validasi sesi user, anti-duplikat `ref`, hitung poin BSU, simpan ke DB | `mac_address`, `weight_gram`, `ref` *(+ opsional `bottle_size`)* | Inferensi gambar langsung |

---

## 3. Mapping Kategori Ukuran ke Volume (Opsional di BE)

Model AI `best.pt` tidak membaca angka `mL` pada label, melainkan mengklasifikasikan bentuk & proporsi botol ke 4 kelas ukuran. Jika BE ingin menampilkan estimasi volume:

| Output `bottle_size` | Estimasi Volume | Contoh Botol |
| :--- | :--- | :--- |
| `S` | `~330 – 350 mL` | Aqua 330 mL, Pucuk Harum |
| `M` | `~500 – 600 mL` | Aqua 600 mL, Le Minerale 600 mL, Vit, Mizone |
| `L` | `~750 – 1.000 mL` | Botol 750 mL – 1 L |
| `XL` | `~1.500 mL` | Aqua 1.5 L, Le Minerale 1.5 L |

---

## 4. Checklist Integrasi Sebelum Demo

1. **ESP32 Utama (`wastebin.txt`):**
   - Tambahkan handler `HASIL:ERROR` + timeout pada `SESI_TUNGGU_CAM` agar drum tidak macet di posisi `L`.
   - Ganti `SERVER_BASE` dari URL ngrok lama ke URL server BE aktif.
2. **ESP32-CAM (`wastebin-cam-v2.ino`):**
   - Isi `apiKey` sama persis dengan `RVM_API_KEY` di `.env` AI Engine, lalu upload ulang.
   - *(Jangan commit file `.ino` yang sudah berisi key asli.)*
3. **Backend (`pbl5b2-be-main`):**
   - Pastikan `PORT` di `.env` BE **bukan `8000`** bila berjalan di laptop yang sama dengan AI Engine.
   - Sepakati 1 rumus poin final (`berat_kg × harga_user` atau tier flat `10/25/50`).
4. **AI Engine (`pbl-aiengine`):**
   - Sudah siap produksi (`RVM_API_KEY` mandatory, tunnel allowlist, default `CONF_ACCEPT_MIN = 0.80`).
   - Tinggal *fine-tune* `best.pt` setelah 100+ foto asli dari baki terkumpul.
