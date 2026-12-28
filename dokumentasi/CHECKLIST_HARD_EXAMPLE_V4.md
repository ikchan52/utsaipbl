# Checklist Hard Example V4 (18 Foto)

Daftar ini disusun dari kasus gagal nyata pada **evaluasi `TEST` split `v3`** dan **live stress test `#248–#295`**, siap dicentang satu per satu saat memotret di **`Training Photobooth`**.

> **Wajib sebelum mulai:**
> - Lampu eksternal baki **NYALA**
> - `roi_top_pct = 42%`
> - `flash_brightness = 255`
> - Potret lewat menu **`Training Photobooth`** (urutkan per botol agar *sticky form* langsung terpakai)

---

## 1. `Aqua 1500 ml` — Uncapped (`XL`, 6 foto)
*Memperbaiki `#275–#277` (polos tanpa label) & `#278–#280` (mepet tepi kiri).*

> Tag: `Nama = Aqua` · `Volume = 1500` · `Ukuran = XL` · **`Uncapped`**

- [ ] **Polos tanpa label** — horizontal **mulut kiri** (agak tengah)
- [ ] **Polos tanpa label** — horizontal **mulut kanan** (agak tengah)
- [ ] **Polos tanpa label** — horizontal **mepet tepi kiri**
- [ ] **Ada label** — horizontal **mepet tepi kiri** (ring biru dekat pinggir)
- [ ] **Ada label** — horizontal **mepet tepi kanan** (ring biru dekat pinggir)
- [ ] **Ada label** — horizontal **label diputar sedikit**

---

## 2. `Sprite 1000 ml` — Uncapped (`L`, 6 foto)
*Memperbaiki `#245–#247` & `#287–#289` (cincin segel hijau dikira `TUTUP`).*

> Tag: `Nama = Sprite` · `Volume = 1000` · `Ukuran = L` · **`Uncapped`**  
> *(Pastikan cincin segel hijau leher botol tetap terpasang & di Label Studio diberi label **`L`**, bukan `TUTUP`.)*

- [ ] Horizontal **mulut kiri**, sisi **barcode / `RECYCLE ME`**
- [ ] Horizontal **mulut kanan**, sisi **barcode / `RECYCLE ME`**
- [ ] Horizontal **mulut kiri**, sisi **logo Sprite**
- [ ] Horizontal **mulut kanan**, sisi **logo Sprite**
- [ ] Horizontal **mepet tepi kiri** (ring hijau dekat pinggir)
- [ ] Horizontal **label diputar miring/terbalik**

---

## 3. `Le Minerale 1500 ml` — Uncapped Penyok (`XL`, 3 foto)
*Memperbaiki `888ca2e3` & `a66f6520` pada `TEST` split `v3`.*

> Tag: `Nama = Le Minerale` · `Volume = 1500` · `Ukuran = XL` · **`Uncapped`**  
> *(Pastikan ring biru tetap terpasang & di Label Studio diberi label **`XL`**, bukan `TUTUP`.)*

- [ ] Penyok sedang/parah — horizontal **mulut kiri**
- [ ] Penyok sedang/parah — horizontal **mulut kanan**
- [ ] Penyok sedang/parah — horizontal **mepet tepi kiri**

---

## 4. `Coca-Cola 1000 ml` — Capped Tutup Hitam (`TUTUP`, 3 foto)
*Memperbaiki `93c1ac37` pada `TEST` split `v3` (tutup hitam di area bayangan).*

> Tag: `Nama = Coca-Cola` · `Volume = 1000` · `Ukuran = L` · **`Capped`**  
> *(Di Label Studio diberi label **`TUTUP`**.)*

- [ ] Tutup hitam — horizontal **mulut kanan** (area bayangan kanan)
- [ ] Tutup hitam — horizontal **mulut kiri**
- [ ] Tutup hitam — horizontal **label diputar sedikit**

---

## 5. Bonus Opsional — Non-Botol (`BG`, 3–5 foto)
*Agar model 100% tegas menolak kaleng/benda asing (`no_bottle_detected`).*

> Tag: centang **`Bukan Botol / Kosong (BG)`** · Di Label Studio: **Submit kosong tanpa kotak**.

- [ ] Kaleng minuman (posisi horizontal) #1
- [ ] Kaleng minuman (posisi horizontal) #2
- [ ] Kaleng minuman (dibalik / diputar) #3
- [ ] Benda asing lain (gelas plastik / kotak) #4 *(opsional)*
- [ ] Benda asing lain #5 *(opsional)*

---

## 6. Setelah Selesai
- [ ] Buka **`Antrean Anotasi`** → klik **`Ekspor ZIP`**.
- [ ] Anotasi foto baru di Label Studio → export **`YOLO with Images`**.
- [ ] Gabungkan ke `Dataset V3` → **`Dataset V4`**, lalu jalankan *fine-tune* **`v4`** di `train_local.ipynb`.
