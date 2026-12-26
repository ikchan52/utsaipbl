# Panduan Cropping ROI, Pengambilan Dataset 1x, dan Fine-Tuning

Dokumen ini merangkum cara kerja fitur **Crop Atas Frame ESP32-CAM (`roi_top_pct`)**, prosedur pengambilan foto dataset 1x jepret tanpa re-flash firmware, serta alur anotasi dan fine-tuning ulang `best.pt` untuk RVM Aquahub.

---

## 1. Latar Belakang Masalah

Pada pengujian langsung di baki RVM (scan `#175` hingga `#190`):
- Karena **tutup RVM transparan**, gorden di bagian atas frame masuk ke kamera dan terus terdeteksi sebagai botol **`XL` palsu (`58.5% – 71.8%`)**.
- Ketika area atas ditutup kertas/karton pucat, pergeseran *auto white balance* `OV2640` membuat kertas atas dan dinding kanan sedikit kehijauan sehingga model lama salah mendeteksi **`HIJAU` (`33.6% – 81.3%`)**.
- Botol **Pocari Sweat tanpa tutup** yang masih menyisakan **cincin segel putih** terdeteksi sebagai **`TUTUP` (`35.6% – 80.9%`)**.

Solusi paling praktis tanpa membongkar atau menempel tutup RVM adalah memotong bagian atas frame di sisi **software (backend)** khusus untuk sumber `ESP32-CAM`.

---

## 2. Cara Kerja & Mekanisme Cropping (`roi_top_pct`)

Pengaturan tidak di-hardcode, melainkan disimpan di **`logs/ai_settings.json`** sehingga bisa diatur langsung melalui menu **`Pengaturan ESP`**.

| Field | Default | Rentang | Fungsi |
|---|---:|---:|---|
| `roi_top_pct` | `0` | `0 – 60` | Persentase bagian **atas** frame `ESP32-CAM` yang dipotong sebelum masuk preview, antrean, atau inferensi |

### Alur Pemrosesan di `POST /upload`

```mermaid
flowchart TD
    A["Request POST /upload"] --> B{"Deteksi source"}
    B -->|"Manual Check"| C["Gambar utuh (tanpa crop)"]
    B -->|"ESP32-CAM"| D["Baca roi_top_pct dari logs/ai_settings.json"]
    D --> E{"roi_top_pct > 0?"}
    E -->|"Tidak"| F["Gunakan frame asli (mis. 800x600)"]
    E -->|"Ya"| G["Hitung top_px = round(height * roi_top_pct / 100)<br/>(sisa tinggi minimal 64 px)"]
    G --> H["Potong image[top_px:, :, :] & encode ulang JPEG q=92"]
    H --> I{"Header X-Preview: 1?"}
    F --> I
    C --> J["Jalankan run_inference()"]
    I -->|"Ya"| K["Simpan ke results/preview_esp32cam.jpg<br/>& kirim SSE preview"]
    I -->|"Tidak"| J
```

### Detail Teknis & Pengaman
- **File terkait:**
  - `app/services/ai_settings.py` — default & clamp `roi_top_pct` (`0–60`).
  - `app/routers/settings.py` — validasi `AiSettingsPayload` (`PUT /api/settings`).
  - `app/routers/upload.py` — eksekusi crop khusus `source == "ESP32-CAM"`.
  - `static/dashboard.html` & `static/assets/js/modules/settings.js` — slider **`Crop Atas Frame ESP32-CAM (%)`**.
- **Contoh hitungan pada `SVGA 800×600`:**
  - `roi_top_pct = 38` → `top_px = 228` → hasil akhir **`800×372`**.
  - `roi_top_pct = 40` → `top_px = 240` → hasil akhir **`800×360`**.
- **Konsistensi gambar:** karena frame yang sudah di-crop langsung di-encode ulang (`JPEG quality = 92`), foto di **Preview**, **Antrean Anotasi**, dan **Snapshot Riwayat Scan** **identik** dengan frame yang masuk ke YOLOv8n.
- **Tidak memengaruhi `Manual Check`:** foto dari HP/upload manual tetap utuh tanpa dipotong.
- **Estimasi dimensi horizontal tetap aman:** lebar gambar (`800 px`) dan sudut pandang horizontal (`cam_fov_deg`) tidak berubah karena pemotongan hanya dilakukan secara vertikal dari atas.
- **Syarat fisik:** dudukan `ESP32-CAM` harus dikunci stabil agar batas crop tidak bergeser memotong bagian atas botol.

---

## 3. Dampak terhadap Dataset *Open Testing* Sebelumnya

Memotong area atas pada foto baki **tidak merusak** dataset *open testing* lama dan **aman dicampur** saat fine-tuning:

1. **Tidak membuat botol gepeng:** YOLOv8n melakukan *letterbox resize* ke `640×640` (menjaga rasio aspek asli botol, menambah padding abu-abu di sisi yang kurang).
2. **Proporsi botol lebih mirip *open testing*:** setelah gorden atas dibuang, botol mendominasi frame sehingga komposisinya lebih selaras dengan foto botol *open testing*.
3. **Aturan split evaluasi:**
   - Dataset *open testing* lama tetap dimasukkan ke **`train`** agar variasi merek, bentuk, `HIJAU`, dan `TUTUP` tetap kaya.
   - Foto **baki hasil crop** digunakan sebagai **`test` split utama** agar metrik mAP, Precision, dan Recall mencerminkan performa nyata mesin RVM.

---

## 4. Prosedur Pengambilan Dataset 1x Jepret (Tanpa Re-flash)

Dashboard memanfaatkan jalur **`Preview 1x Foto`** (`X-Preview: 1`) yang sudah ada di firmware `espreference/wastebin-cam-v2.ino`, sehingga **tidak perlu re-flash ESP32-CAM**.

### Persiapan Awal
1. Restart server (`python server.py`) lalu lakukan hard refresh di browser (`Ctrl+F5`).
2. Pastikan **`Live ESP Cam`** menunjukkan status **`Siap`**.
3. Buka **`Pengaturan ESP`**, atur **`Crop Atas Frame ESP32-CAM (%)`** (mulai dari **`38%–40%`**), lalu klik **`Simpan Pengaturan`**.
4. Pastikan juga **`Flash Brightness`** dan posisi kamera sudah dikunci tetap.

### Sesi Potret Cepat
1. Buka **`Live ESP Cam`**, taruh botol **`XL` (1.5 L)** di baki untuk uji batas atas crop.
2. Klik **`Preview 1x Foto`** dan pastikan masih ada ruang hitam tipis di atas botol `XL` (tidak terpotong).
3. Jika sudah pas:
   - **Mode cepat:** centang **`Auto-simpan tiap preview`**. Setiap kali mengganti posisi/botol lalu klik **`Preview Ulang`**, foto otomatis tersimpan ke **Antrean Anotasi** (tanpa duplikat 3x, tanpa masuk Riwayat Scan, dan tanpa mengirim `HASIL:BOTOL/BUKAN` ke ESP32 Utama).
   - **Mode selektif:** biarkan checkbox tidak dicentang, lalu klik **`Simpan ke Antrean`** hanya untuk foto yang bagus.
4. Pantau badge **`N tersimpan`** sampai target selesai.

> Secara teknis, tombol simpan dan auto-simpan memanggil `POST /api/queue/from-preview` di `app/routers/queue.py`, yang mengalokasikan `scan_id = max(state.scan_id, max_queue_id) + 1` agar tidak bentrok walaupun server sempat direstart.

### Target Komposisi Dataset Baki
- **~156 foto botol** (26 variasi × 3 gaya posisi × *capped*/*uncapped*).
  - **Wajib:** untuk botol *uncapped*, biarkan **cincin segel leher tetap terpasang** (khususnya Pocari ring putih & Aqua ring biru) agar model belajar membedakan cincin segel tipis vs tutup penuh.
- **15–20 foto botol `HIJAU`** (Sprite, Mizone, Frestea, dll.) — penting karena di dataset lama kelas `HIJAU` hanya memiliki 10 kotak.
- **5–10 foto `BG` (baki kosong)** dalam kondisi pencahayaan final — sangat penting untuk menekan halusinasi `HIJAU` pada dinding samping.

### Ekspor ZIP
1. Buka menu **`Antrean Anotasi`**.
2. Opsional: isi tag (`bottle_name`, `volume_ml`, ukuran, `HIJAU`, `TUTUP`, atau `BG`) untuk penamaan file otomatis.
3. Klik **`Ekspor ZIP`**.

---

## 5. Prosedur Anotasi & Fine-Tuning `best.pt`

### Anotasi di Label Studio
1. Impor seluruh gambar hasil ekspor ZIP (sudah ter-crop sesuai `roi_top_pct`).
2. Gambar **1 bounding box penuh** untuk seluruh botol (dari dasar sampai ujung tutup jika *capped*).
3. Gunakan aturan prioritas kelas yang konsisten:
   - **`HIJAU`** > **`TUTUP`** > **`Ukuran` (`S` / `M` / `L` / `XL`)**.
   - Untuk foto **`BG` (baki kosong)**, biarkan **tanpa kotak** (file label `.txt` kosong).
4. Pastikan botol **uncapped dengan cincin segel** diberi label **ukuran botolnya (`S`/`M`/`L`/`XL`)**, **bukan** `TUTUP`.

### Penggabungan & Split Dataset
1. Backup file model saat ini (`best.pt`) sebelum memulai eksperimen baru.
2. Gabungkan dataset baki hasil anotasi dengan dataset *open testing* lama di repo training (`pbl-aiengine-training/datasets/raw/`).
3. Atur split dengan disiplin:
   - `train`: *open testing* lama + mayoritas foto baki ter-crop (+ seluruh `BG` baki).
   - `val`: campuran kecil foto baki ter-crop.
   - `test`: **khusus foto baki ter-crop** (jangan campur dengan *open testing* agar metrik valid untuk produksi).

### Rekomendasi Augmentasi Saat Training
Fine-tune langsung dari `best.pt` sebelumnya (bukan dari nol) dengan parameter augmentasi yang aman untuk kelas botol:
- **Ditingkatkan ringan:** `hsv_v=0.5–0.55`, `fliplr=0.5`, `degrees=5–8`, `translate=0.1`, `erasing=0.2`, `close_mosaic=10`, `cache=True`.
- **Dijaga rendah:** `hsv_h=0.01–0.015` (menjaga pembedaan warna **`HIJAU`**) dan `scale=0.2–0.3` (menjaga batas ukuran **`S/M/L/XL`**).

### Deploy & Uji Ulang
1. Ganti `best.pt` dengan bobot baru hasil fine-tune.
2. Pastikan nilai `roi_top_pct` di **`Pengaturan ESP`** tetap sama dengan nilai saat pengambilan dataset.
3. Jalankan uji langsung di baki dengan 3 kasus wajib:
   - Aqua/Pocari **bertutup** → harus `reject` (`cap_detected`).
   - Aqua/Pocari **tanpa tutup (cincin segel masih ada)** → harus **`accept`** dengan ukuran benar.
   - Botol **`HIJAU`** → harus `reject` (`green_bottle_detected`).
   - **Baki kosong** → harus `reject` (`no_bottle_detected`).

---

## 6. Checklist Detail Pengambilan Foto Per Botol

Daftar di bawah diambil langsung dari **26 variasi botol** di dataset (`pbl-aiengine-training/datasets/raw/images/`), disusun per botol seperti *shopping list* agar mudah dicentang satu per satu saat memotret.

### 6.0 Persiapan Sebelum Mulai
- [ ] `roi_top_pct` & `flash_brightness` sudah dikunci di **`Pengaturan ESP`**.
- [ ] Dudukan `ESP32-CAM` tidak goyang/geser.
- [ ] Uji 1 botol **`XL` (1500 ml)** lewat **`Preview 1x Foto`** → masih ada ruang hitam tipis di atas botol.
- [ ] Centang **`Auto-simpan tiap preview`** di **`Live ESP Cam`**.

> **Catatan wajib:** untuk semua foto **Uncapped**, biarkan **cincin segel leher tetap terpasang** (ring biru/putih/merah jangan dilepas).

---

### 6.1 Kelas `S` (10 Botol × 6 Foto = 60 Foto)

#### 1. `AdemSari` 350 ml
- [v ] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [ v] Horizontal Capped putar label sedikit
- [v ] Horizontal Uncapped mulut ke kiri
- [ v] Horizontal Uncapped mulut ke kanan
- [ v] Horizontal Uncapped putar label sedikit

#### 2. `AlangSari` 300 ml
- [ v] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [ v] Horizontal Capped putar label sedikit
- [v ] Horizontal Uncapped mulut ke kiri
- [ v] Horizontal Uncapped mulut ke kanan
- [v ] Horizontal Uncapped putar label sedikit

#### 3. `Aqua` 330 ml
- [v ] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [v ] Horizontal Capped putar label sedikit
- [v ] Horizontal Uncapped mulut ke kiri
- [v ] Horizontal Uncapped mulut ke kanan
- [v ] Horizontal Uncapped putar label sedikit

#### 4. `Coca-Cola` 250 ml
- [v ] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [ v] Horizontal Capped putar label sedikit
- [ v] Horizontal Uncapped mulut ke kiri
- [ v] Horizontal Uncapped mulut ke kanan
- [v ] Horizontal Uncapped putar label sedikit

#### 5. `Coca-Cola` 390 ml
- [v ] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [v ] Horizontal Capped putar label sedikit
- [v ] Horizontal Uncapped mulut ke kiri
- [ v] Horizontal Uncapped mulut ke kanan
- [ v] Horizontal Uncapped putar label sedikit

#### 6. `Crystalline` 330 ml
- [ ] Horizontal Capped mulut ke kiri
- [ ] Horizontal Capped mulut ke kanan
- [ ] Horizontal Capped putar label sedikit
- [v ] Horizontal Uncapped mulut ke kiri
- [v ] Horizontal Uncapped mulut ke kanan
- [ v] Horizontal Uncapped putar label sedikit

#### 7. `LeMinerale` 330 ml
- [v ] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [ v] Horizontal Capped putar label sedikit
- [ v] Horizontal Uncapped mulut ke kiri
- [ v ] Horizontal Uncapped mulut ke kanan
- [ v ] Horizontal Uncapped putar label sedikit

#### 8. `PocariSweat` 350 ml
- [ v] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [v ] Horizontal Capped putar label sedikit
- [v ] Horizontal Uncapped mulut ke kiri
- [ v] Horizontal Uncapped mulut ke kanan
- [v ] Horizontal Uncapped putar label sedikit

#### 9. `Prima` 330 ml
- [v ] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [ v] Horizontal Capped putar label sedikit
- [ v] Horizontal Uncapped mulut ke kiri
- [v ] Horizontal Uncapped mulut ke kanan
- [v ] Horizontal Uncapped putar label sedikit

#### 10. `TehPucukHarum` 350 ml
- [v ] Horizontal Capped mulut ke kiri
- [v ] Horizontal Capped mulut ke kanan
- [ v] Horizontal Capped putar label sedikit
- [v ] Horizontal Uncapped mulut ke kiri
- [v ] Horizontal Uncapped mulut ke kanan
- [ v] Horizontal Uncapped putar label sedikit

---

### 6.2 Kelas `M` (8 Botol × 6 Foto = 48 Foto)

#### 11. `Aqua` 600 ml
- [v ] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [ v] Horizontal Capped putar label sedikit
- [ v] Horizontal Uncapped mulut ke kiri
- [ v] Horizontal Uncapped mulut ke kanan
- [v ] Horizontal Uncapped putar label sedikit

#### 12. `Cleo` 550 ml
- [ v] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [ v] Horizontal Capped putar label sedikit
- [ v] Horizontal Uncapped mulut ke kiri
- [v ] Horizontal Uncapped mulut ke kanan
- [v ] Horizontal Uncapped putar label sedikit

#### 13. `Crystalline` 600 ml
- [ v] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [ v] Horizontal Capped putar label sedikit
- [ v] Horizontal Uncapped mulut ke kiri
- [ v] Horizontal Uncapped mulut ke kanan
- [ v] Horizontal Uncapped putar label sedikit

#### 14. `Mizone` 500 ml
- [ v] Horizontal Capped mulut ke kiri
- [v ] Horizontal Capped mulut ke kanan
- [v ] Horizontal Capped putar label sedikit
- [v ] Horizontal Uncapped mulut ke kiri
- [ v] Horizontal Uncapped mulut ke kanan
- [v ] Horizontal Uncapped putar label sedikit

#### 15. `PocariSweat` 500 ml
- [v ] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [v ] Horizontal Capped putar label sedikit
- [v ] Horizontal Uncapped mulut ke kiri
- [v ] Horizontal Uncapped mulut ke kanan
- [ v] Horizontal Uncapped putar label sedikit

#### 16. `Prima` 600 ml
- [v ] Horizontal Capped mulut ke kiri
- [v ] Horizontal Capped mulut ke kanan
- [ ] Horizontal Capped putar label sedikit
- [ v] Horizontal Uncapped mulut ke kiri
- [v ] Horizontal Uncapped mulut ke kanan
- [ v] Horizontal Uncapped putar label sedikit

#### 17. `TehBotolSosro` 450 ml
- [ ] Horizontal Capped mulut ke kiri
- [ ] Horizontal Capped mulut ke kanan
- [ ] Horizontal Capped putar label sedikit
- [v ] Horizontal Uncapped mulut ke kiri
- [ v] Horizontal Uncapped mulut ke kanan
- [v ] Horizontal Uncapped putar label sedikit

#### 18. `UC1000Orange` 500 ml
- [ v] Horizontal Capped mulut ke kiri
- [v ] Horizontal Capped mulut ke kanan
- [ v] Horizontal Capped putar label sedikit
- [ v] Horizontal Uncapped mulut ke kiri
- [v ] Horizontal Uncapped mulut ke kanan
- [v ] Horizontal Uncapped putar label sedikit

---

### 6.3 Kelas `L` (4 Botol × 6 Foto = 24 Foto)

#### 19. `Aqua` 750 ml
- [v ] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [ v] Horizontal Capped putar label sedikit
- [v ] Horizontal Uncapped mulut ke kiri
- [v ] Horizontal Uncapped mulut ke kanan
- [ v] Horizontal Uncapped putar label sedikit

#### 20. `Coca-Cola` 1000 ml
- [ v] Horizontal Capped mulut ke kiri
- [v ] Horizontal Capped mulut ke kanan
- [v ] Horizontal Capped putar label sedikit
- [ v] Horizontal Uncapped mulut ke kiri
- [v ] Horizontal Uncapped mulut ke kanan
- [ v] Horizontal Uncapped putar label sedikit

#### 21. `PocariSweat` 900 ml
- [v ] Horizontal Capped mulut ke kiri
- [v ] Horizontal Capped mulut ke kanan
- [v ] Horizontal Capped putar label sedikit
- [v ] Horizontal Uncapped mulut ke kiri
- [v ] Horizontal Uncapped mulut ke kanan
- [v ] Horizontal Uncapped putar label sedikit

#### 22. `Sprite` 1000 ml *(jika hijau → anotasi `HIJAU`)*
- [v ] Horizontal Capped mulut ke kiri
- [v ] Horizontal Capped mulut ke kanan
- [ v] Horizontal Capped putar label sedikit
- [ v] Horizontal Uncapped mulut ke kiri
- [ v] Horizontal Uncapped mulut ke kanan
- [ v] Horizontal Uncapped putar label sedikit

---

### 6.4 Kelas `XL` (4 Botol × 6 Foto = 24 Foto)

#### 23. `Aqua` 1500 ml
- [ v] Horizontal Capped mulut ke kiri
- [ v] Horizontal Capped mulut ke kanan
- [v ] Horizontal Capped putar label sedikit
- [ v] Horizontal Uncapped mulut ke kiri
- [ v] Horizontal Uncapped mulut ke kanan
- [ v] Horizontal Uncapped putar label sedikit

#### 24. `Crystalline` 1500 ml
- [v ] Horizontal Capped mulut ke kiri
- [v ] Horizontal Capped mulut ke kanan
- [v ] Horizontal Capped putar label sedikit
- [v ] Horizontal Uncapped mulut ke kiri
- [v ] Horizontal Uncapped mulut ke kanan
- [v ] Horizontal Uncapped putar label sedikit

#### 25. `LeMinerale` 1500 ml
- [v ] Horizontal Capped mulut ke kiri
- [v ] Horizontal Capped mulut ke kanan
- [v ] Horizontal Capped putar label sedikit
- [ v] Horizontal Uncapped mulut ke kiri
- [v ] Horizontal Uncapped mulut ke kanan
- [v ] Horizontal Uncapped putar label sedikit

#### 26. `Prima` 1500 ml
- [ ] Horizontal Capped mulut ke kiri
- [ ] Horizontal Capped mulut ke kanan
- [ ] Horizontal Capped putar label sedikit
- [ ] Horizontal Uncapped mulut ke kiri
- [ ] Horizontal Uncapped mulut ke kanan
- [ ] Horizontal Uncapped putar label sedikit

---

### 6.5 Tambahan Botol `HIJAU` (18 Foto)
> Di Label Studio, **semua diberi label `HIJAU`** meskipun bertutup.

#### Hijau #1 (contoh: Sprite / Mizone hijau / Frestea)
- [ ] Horizontal Capped mulut ke kiri
- [ ] Horizontal Capped mulut ke kanan
- [ ] Horizontal Capped putar label sedikit
- [ ] Horizontal Uncapped mulut ke kiri
- [ ] Horizontal Uncapped mulut ke kanan
- [ ] Horizontal Uncapped putar label sedikit

#### Hijau #2
- [ ] Horizontal Capped mulut ke kiri
- [ ] Horizontal Capped mulut ke kanan
- [ ] Horizontal Capped putar label sedikit
- [ ] Horizontal Uncapped mulut ke kiri
- [ ] Horizontal Uncapped mulut ke kanan
- [ ] Horizontal Uncapped putar label sedikit

#### Hijau #3
- [ ] Horizontal Capped mulut ke kiri
- [ ] Horizontal Capped mulut ke kanan
- [ ] Horizontal Capped putar label sedikit
- [ ] Horizontal Uncapped mulut ke kiri
- [ ] Horizontal Uncapped mulut ke kanan
- [ ] Horizontal Uncapped putar label sedikit

---

### 6.6 `BG` / Baki Kosong (5–10 Foto)
> Tanpa botol, tanpa tangan. Di Label Studio, **biarkan kosong (tidak ada bounding box)**.

- [ ] `BG` #1 — Pencahayaan normal
- [ ] `BG` #2 — Pencahayaan normal (ulangi)
- [ ] `BG` #3 — Cahaya ruangan sedikit lebih terang
- [ ] `BG` #4 — Cahaya ruangan sedikit lebih redup
- [ ] `BG` #5 — Tutup RVM dibuka lalu ditutup ulang
- [ ] `BG` #6 — Opsional tambahan
- [ ] `BG` #7 — Opsional tambahan
- [ ] `BG` #8 — Opsional tambahan
- [ ] `BG` #9 — Opsional tambahan
- [ ] `BG` #10 — Opsional tambahan

---

### 6.7 Penutup Sesi
- [ ] Cek badge **`N tersimpan`** di `Live ESP Cam` (target ~179–184 foto).
- [ ] Buka **`Antrean Anotasi`** → klik **`Ekspor ZIP`**.
- [ ] Backup `logs/ai_settings.json` agar nilai `roi_top_pct` & `flash_brightness` tercatat.

