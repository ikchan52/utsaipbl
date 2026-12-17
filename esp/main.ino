#include <HX711.h>
#include <Preferences.h>   // simpan faktor kalibrasi & offset di flash (NVS)

// ================= KONFIGURASI PIN AMAN ESP32 =================
#define RELAY_PIN     26  // Pin kontrol relay (GPIO 26 aman)
#define SW_STANDBY    13  // Limit Switch 1 (Posisi V)
#define SW_POTRET     14  // Limit Switch 2 (Posisi L)
#define SW_BUANG      27  // Limit Switch 3 (Posisi Buang)
#define SW_CEGAT      33  // Limit Switch 4 (Cegat salah arah antara V dan B - COM & NO)
#define HX711_DT      22
#define HX711_SCK     23

// --- PIN SENSOR INFRARED & UART ESP32-CAM ---
#define IR_PIN        32  // Sensor Infrared di posisi L (Active LOW)
#define CAM_RX_PIN    4   // Terhubung ke pin U0T / TX ESP32-CAM
#define CAM_TX_PIN    5   // Terhubung ke pin U0R / RX ESP32-CAM

// ================= LOGIKA RELAY, SWITCH & IR =================
#define RELAY_ON      HIGH
#define RELAY_OFF     LOW
#define SWITCH_TEKAN  LOW   // INPUT_PULLUP (COM ke GND, NO ke GPIO -> tekan = LOW)
#define IR_TERDETEKSI LOW   // Sensor IR Active LOW saat objek terdeteksi

// ================= PARAMETER GERAK (ms) =================
#define JEDA_BALIK_MS     2500   // jeda wajib setelah dinamo mati sebelum boleh jalan lagi
#define DROP_MS           2500   // tunggu botol jatuh di posisi Buang
#define DEBOUNCE_MS       20     // debounce switch agar respon cepat
#define TIMEOUT_MS        20000  // batas maksimum 1x percobaan gerak (pengaman)
#define MAX_COBA          6      // maksimum percobaan start per perintah gerak
#define LEPAS_MS          2200   // switch ujung (L/B) harus lepas dalam waktu ini
#define COOLDOWN_MS       3000   // setelah dinamo berhenti: input & botol baru ditolak selama ini

// ================= PARAMETER IR & KAMERA AI =================
#define IR_DEBOUNCE_MS    100    // objek harus stabil di depan IR 100ms sebelum trigger kamera
#define TIMEOUT_IR_MS     10000  // pengaman: jika di L tapi IR tidak kena dalam 10 dtk -> tolak ke V
#define CAM_RETRY_CMD_MS  2000   // kirim ulang "CEK_BOTOL" tiap 2 dtk jika belum dapat ACK_CEK

// ================= PARAMETER LOAD CELL =================
#define JUMLAH_SAMPEL        10      // jendela rata-rata (HX711 10 SPS = ~1 dtk)
#define SETTLE_MS            2000    // tunggu getaran/pantulan reda; harus >= JUMLAH_SAMPEL x 100 ms
#define TOLERANSI_STABIL_G   1.0f    // selisih max-min jendela (gram) agar berat dianggap stabil
#define TOLERANSI_STABIL_RAW 300     // idem dalam hitungan raw (untuk tare/kalibrasi)
#define MIN_SINYAL_RAW       2000    // beban kalibrasi minimal menghasilkan segini hitungan
#define FAKTOR_DEFAULT       510.0f  // estimasi awal dari uji botol 16g (ditimpa otomatis saat 'cal')

// ================= PARAMETER VERDICT BERAT (gram) =================
#define AMBANG_KOSONG_G      3.0f    // |berat| <= 3.0g dianggap sekat kosong
#define AMBANG_ADA_BENDA_G   5.0f    // berat > 5.0g memicu deteksi botol masuk
#define BERAT_MIN_G          9.0f    // margin aman untuk botol teringan (Pure Life 350ml = 11g)
#define BERAT_MAX_G          50.0f   // margin aman untuk botol kosong terberat (Sprite 1L = 35g)
#define TIMEOUT_STABIL_MS    8000    // berat tidak stabil selama ini = ditolak (bergoyang / ada cairan?)
#define TIMEOUT_AMBIL_MS     20000   // botol ditolak tidak diambil -> paksa buang

// ================= STATE =================
enum Posisi     { POS_V, POS_L, POS_B, POS_TIDAK_TAHU };
enum StatusDrum { DIAM, JEDA, GERAK, TUNGGU_DROP };            // state motor
enum Sesi {                                                    // state alur botol
  SESI_BUTUH_KAL,     // belum kalibrasi / tare, ketik 'kal'
  SESI_KALIBRASI,     // mode kalibrasi (alur botol dimatikan)
  SESI_HOMING,        // menuju V setelah ERROR
  SESI_PENDINGIN,     // baru sampai V, tunggu COOLDOWN_MS
  SESI_SIAP,          // V kosong, menunggu botol
  SESI_STABILISASI,   // benda terdeteksi, tunggu berat stabil
  SESI_TOLAK_V,       // ditolak di V, tunggu diambil user
  SESI_KE_L,          // drum V -> L
  SESI_CEK_IR,        // di L, menunggu sensor Infrared mendeteksi botol
  SESI_TUNGGU_CAM,    // IR kena, menunggu ESP32-CAM selesai 5x potret AI
  SESI_KEPUTUSAN,     // di L (khusus mode paksa buang / override manual)
  SESI_KE_B,          // drum L -> V -> C -> B -> (otomatis) C -> V
  SESI_KE_V_TOLAK,    // drum L -> V (botol ditolak)
  SESI_ERROR          // gagal gerak / stop, ketik 'v' untuk homing
};

Posisi     posisiSekarang = POS_TIDAK_TAHU;
Posisi     posisiTarget   = POS_TIDAK_TAHU;
Posisi     posisiAsal     = POS_TIDAK_TAHU;  // posisi saat gerakan dimulai
StatusDrum statusSekarang = DIAM;
Sesi       sesi           = SESI_BUTUH_KAL;

unsigned long waktuMulaiGerak     = 0;
unsigned long waktuBerhenti       = 0;  // kapan dinamo terakhir dimatikan
unsigned long waktuDrop           = 0;  // kapan mulai tunggu botol jatuh
unsigned long waktuKena           = 0;  // awal switch target terbaca kena (debounce)
unsigned long waktuSalah          = 0;  // debounce deteksi salah arah
unsigned long waktuBalikV         = 0;  // debounce sentuh SW_V saat balik dari SW_C
unsigned long waktuLepasV         = 0;  // kapan SW_V dilepas saat berangkat menuju L
unsigned long durasiVkeC          = 1500; // waktu tempuh aktual SW_V -> SW_C saat salah arah
unsigned long waktuBenda          = 0;  // kapan benda terdeteksi di V
unsigned long waktuTolak          = 0;  // kapan botol ditolak & menunggu diambil
unsigned long waktuMulaiIR        = 0;  // kapan mulai menunggu deteksi IR di L
unsigned long waktuDebounceIR     = 0;  // debounce pembacaan sensor IR
unsigned long waktuKirimCam       = 0;  // kapan terakhir kirim "CEK_BOTOL" ke ESP32-CAM
unsigned long lastReadTime        = 0;
byte          percobaan           = 0;  // percobaan start ke-berapa untuk gerakan ini
bool          paksaBuang          = false;  // botol tidak diambil -> skip validasi L, langsung buang
bool          camAckDiterima      = false;  // true setelah ESP32-CAM membalas "ACK_CEK"
bool          sedangBalikKeV      = false;  // true setelah V->L salah arah ke SW_C & sedang balik ke SW_V
bool          arahL_Valid         = false;  // true setelah kembali menyentuh SW_V & lanjut ke SW_L
bool          buangAwalAktif      = false;  // status SW_BUANG saat relay mulai menyala
String        uartCamBuffer       = "";     // penampung baris masuk dari Serial2 (ESP32-CAM)

// ================= LOAD CELL =================
HX711       scale;
Preferences prefs;

const Posisi POS_TIMBANG = POS_V;       // berat divalidasi di V SEBELUM drum bergerak

float calibration_factor = FAKTOR_DEFAULT;  // hitungan raw per gram
bool  hxOK        = false;   // HX711 terdeteksi saat boot
bool  sudahKal    = false;   // faktor kalibrasi valid
bool  sudahTare   = false;   // offset (nol) valid
bool  bootOK      = false;   // offset sudah diverifikasi cocok dengan sekat kosong
bool  sudahRetare = false;   // nol-kan otomatis sudah dilakukan di siklus ini
unsigned long waktuRetare = 0;       // kapan terakhir auto-tare saat idle
const unsigned long INTERVAL_RETARE_MS = 60000; // re-tare tiap 60 detik saat idle
const float MAX_DRIFT_BOOT_G = 10.0f;           // batas drift wajar saat baru nyala
float bufRaw[JUMLAH_SAMPEL]; // jendela sampel (raw - offset)
byte  idxBuf = 0, jmlBuf = 0;
unsigned long waktuSampel = 0;  // kapan sampel terakhir masuk (deteksi data basi)

// Forward declarations
void keputusanAcc();
void keputusanTolak();

// ================= PEMBACA SWITCH & IR =================
bool cekStandby() { return digitalRead(SW_STANDBY) == SWITCH_TEKAN; }
bool cekPotret()  { return digitalRead(SW_POTRET)  == SWITCH_TEKAN; }
bool cekBuang()   { return digitalRead(SW_BUANG)   == SWITCH_TEKAN; }
bool cekCegat()   { return digitalRead(SW_CEGAT)   == SWITCH_TEKAN; }
bool cekIR()      { return digitalRead(IR_PIN)     == IR_TERDETEKSI; }

const __FlashStringHelper* namaPosisi(Posisi p) {
  switch (p) {
    case POS_V: return F("V (Standby)");
    case POS_L: return F("L (Potret)");
    case POS_B: return F("B (Buang)");
    default:    return F("TIDAK DIKETAHUI");
  }
}

const __FlashStringHelper* namaMotor(StatusDrum s) {
  switch (s) {
    case DIAM:        return F("DIAM");
    case JEDA:        return F("JEDA");
    case GERAK:       return F("GERAK");
    default:          return F("TUNGGU DROP");
  }
}

const __FlashStringHelper* namaSesi(Sesi s) {
  switch (s) {
    case SESI_BUTUH_KAL:   return F("BUTUH KAL/TARE");
    case SESI_KALIBRASI:   return F("MODE KALIBRASI");
    case SESI_HOMING:      return F("HOMING");
    case SESI_PENDINGIN:   return F("PENDINGIN");
    case SESI_SIAP:        return F("SIAP (tunggu botol)");
    case SESI_STABILISASI: return F("TUNGGU BERAT STABIL");
    case SESI_TOLAK_V:     return F("DITOLAK (tunggu diambil)");
    case SESI_KE_L:        return F("MENUJU L");
    case SESI_CEK_IR:      return F("CEK SENSOR IR (L)");
    case SESI_TUNGGU_CAM:  return F("POTRET AI 5X (L)");
    case SESI_KEPUTUSAN:   return F("TUNGGU ACC/TOLAK");
    case SESI_KE_B:        return F("MENUJU B / BUANG");
    case SESI_KE_V_TOLAK:  return F("KEMBALI KE V (ditolak)");
    default:               return F("ERROR");
  }
}

void bacaPosisiDariSwitch() {
  if (cekStandby())     posisiSekarang = POS_V;
  else if (cekPotret()) posisiSekarang = POS_L;
  else if (cekBuang())  posisiSekarang = POS_B;
  else                  posisiSekarang = POS_TIDAK_TAHU;
}

bool transisiValid(Posisi dari, Posisi ke) {
  return (dari == POS_V && ke == POS_L) ||
         (dari == POS_L && (ke == POS_V || ke == POS_B)) ||
         (dari == POS_B && ke == POS_V);
}

bool targetKena() {
  bool raw = false;
  switch (posisiTarget) {
    case POS_V: raw = cekStandby(); break;
    case POS_L: raw = cekPotret();  break;
    case POS_B: raw = cekBuang();   break;
    default: break;
  }
  if (!raw) { waktuKena = 0; return false; }
  if (waktuKena == 0) waktuKena = millis();
  return (millis() - waktuKena >= DEBOUNCE_MS);
}

// ================= KONTROL DINAMO =================
bool cooldownLewat() { return millis() - waktuBerhenti >= COOLDOWN_MS; }

void infoCooldown() {
  Serial.print(F(">> [DITOLAK] Terkunci (cooldown), coba lagi "));
  Serial.print((COOLDOWN_MS - (millis() - waktuBerhenti)) / 1000.0, 1);
  Serial.println(F(" dtk lagi."));
}

void matikanDinamo() {
  digitalWrite(RELAY_PIN, RELAY_OFF);
  waktuBerhenti = millis();
}

void mulaiGerak(Posisi tujuan) {
  posisiTarget   = tujuan;
  posisiAsal     = posisiSekarang;
  waktuKena      = 0;
  waktuBalikV    = 0;
  waktuLepasV    = 0;
  percobaan      = 1;
  sedangBalikKeV = false;
  arahL_Valid    = false;
  buangAwalAktif = false;
  statusSekarang = JEDA;
  Serial.print(F("\n>> [JEDA] Menunggu dinamo siap, tujuan: "));
  Serial.println(namaPosisi(tujuan));
}

bool perintahGerak(Posisi tujuan) {
  if (statusSekarang != DIAM) {
    Serial.println(F(">> [DITOLAK] Dinamo masih sibuk, tunggu sampai DIAM."));
    return false;
  }
  if (!cooldownLewat()) { infoCooldown(); return false; }
  if (posisiSekarang == POS_TIDAK_TAHU) {
    if (tujuan != POS_V) {
      Serial.println(F(">> [DITOLAK] Posisi belum diketahui, homing ke V dulu."));
      return false;
    }
  } else if (!transisiValid(posisiSekarang, tujuan)) {
    Serial.print(F(">> [DITOLAK] Tidak boleh dari "));
    Serial.print(namaPosisi(posisiSekarang));
    Serial.print(F(" ke "));
    Serial.println(namaPosisi(tujuan));
    return false;
  }
  mulaiGerak(tujuan);
  return true;
}

// Deteksi salah arah (dinamo TCL 1 relay, arah awal acak 50/50)
// Susunan fisik: [ SW_L ] <---> [ SW_V ] <---> [ SW_C ] <---> [ SW_B ]
bool salahArah() {
  unsigned long sekarang = millis();

  // Jalur V -> L dengan proteksi SW_CEGAT (Switch 4)
  if (posisiAsal == POS_V && posisiTarget == POS_L) {
    if (!sedangBalikKeV) {
      // Setelah kembali ke SW_V dan arah ke SW_L terkonfirmasi, abaikan SW_C
      if (arahL_Valid) return false;

      // Catat momen drum meninggalkan SW_V untuk menghitung waktu tempuh V -> C
      if (cekStandby()) {
        waktuLepasV = sekarang;
      } else if (waktuLepasV == 0) {
        waktuLepasV = waktuMulaiGerak;
      }

      // Jika dari SW_V malah bergerak ke kanan menuju SW_C / SW_B -> potong daya!
      if (cekCegat() || cekBuang()) {
        if (waktuSalah == 0) waktuSalah = sekarang;
        if (sekarang - waktuSalah >= DEBOUNCE_MS) {
          sedangBalikKeV = true;
          durasiVkeC     = sekarang - waktuLepasV;
          Serial.print(F(">> [CEGAT SW_C] Salah arah ("));
          Serial.print(durasiVkeC);
          Serial.println(F(" ms), potong daya untuk balik ke SW_V..."));
          return true;
        }
      } else {
        waktuSalah = 0;
      }
      return false;

    } else {
      // === FASE BALIK: Dari SW_C kembali menyentuh SW_V lalu langsung lanjut ke SW_L ===

      // 1. Jika kembali menyentuh SW_V -> kunci arah ke SW_L dan terus jalan tanpa berhenti!
      if (cekStandby()) {
        if (waktuBalikV == 0) waktuBalikV = sekarang;
        if (sekarang - waktuBalikV >= DEBOUNCE_MS) {
          sedangBalikKeV = false;
          arahL_Valid    = true;
          waktuSalah     = 0;
          waktuBalikV    = 0;
          Serial.println(F(">> [BALIK V] Sudah di SW_V, lanjut menuju SW_L..."));
          return false;
        }
        return false;
      } else {
        waktuBalikV = 0;
      }

      // 2. Pengaman keras jika sampai menyentuh SW_B (artinya retry berputar ke arah B lagi)
      if (!buangAwalAktif && cekBuang()) {
        if (waktuSalah == 0) waktuSalah = sekarang;
        if (sekarang - waktuSalah >= DEBOUNCE_MS) {
          Serial.println(F(">> [CEGAT SW_B] Menyentuh SW_B, potong daya & balik arah!"));
          return true;
        }
        return false;
      } else {
        waktuSalah = 0;
      }

      // 3. Batas waktu kepulangan berdasarkan durasi aktual V -> C (+600 ms toleransi start)
      //    Jika retry berputar ke arah B lagi, daya diputus SEBELUM sempat lewat SW_B!
      unsigned long batasPulang = constrain(durasiVkeC + 600UL, 1100UL, 4500UL);
      if (sekarang - waktuMulaiGerak >= batasPulang) {
        Serial.println(F(">> [CEGAT BALIK] Belum sampai SW_V (retry masih ke arah B), potong daya!"));
        return true;
      }
      return false;
    }
  }

  // Homing dari posisi tidak diketahui ke V: jika kena SW_BUANG berarti menjauh dari V
  if (posisiAsal == POS_TIDAK_TAHU && posisiTarget == POS_V) {
    if (!cekBuang()) { waktuSalah = 0; return false; }
    if (waktuSalah == 0) waktuSalah = sekarang;
    return (sekarang - waktuSalah >= DEBOUNCE_MS);
  }

  // Start dari ujung (L/B): switch asal masih ON setelah LEPAS_MS = mentok stoper
  if (sekarang - waktuMulaiGerak >= LEPAS_MS) {
    if (posisiAsal == POS_L) return cekPotret();
    if (posisiAsal == POS_B) return cekBuang();
  }
  return false;
}

void gagalGerak(const __FlashStringHelper* alasan) {
  matikanDinamo();
  Serial.println(alasan);
  if (percobaan < MAX_COBA) {
    percobaan++;
    waktuKena      = 0;
    waktuBalikV    = 0;
    statusSekarang = JEDA;
    Serial.print(F(">> [RETRY] Balik arah ke-"));
    Serial.print(percobaan);
    Serial.print(F("/"));
    Serial.println(MAX_COBA);
  } else {
    statusSekarang = DIAM;
    bacaPosisiDariSwitch();
    Serial.println(F(">> [GAGAL] Batas percobaan tercapai, cek mekanik/switch!"));
  }
}

void stopTotal() {
  bool aktif = (statusSekarang != DIAM) || (sesi == SESI_CEK_IR) || (sesi == SESI_TUNGGU_CAM);
  matikanDinamo();
  statusSekarang = DIAM;
  bacaPosisiDariSwitch();
  Serial.println(F("\n>> [STOP] Dinamo dimatikan."));
  if (aktif) {
    sesi = SESI_ERROR;
    Serial.println(F("   Alur dihentikan. Ketik 'v' untuk homing."));
  }
}

// ================= LOAD CELL: SAMPLING & VALIDASI =================
void bacaSampelHX() {
  if (!hxOK || !scale.is_ready()) return;
  bufRaw[idxBuf] = scale.get_value(1);
  idxBuf = (idxBuf + 1) % JUMLAH_SAMPEL;
  if (jmlBuf < JUMLAH_SAMPEL) jmlBuf++;
  waktuSampel = millis();
}

void resetBuffer() { idxBuf = 0; jmlBuf = 0; }

bool statistikBuffer(float &rata, float &selisih) {
  if (!hxOK || jmlBuf < JUMLAH_SAMPEL) return false;
  if (millis() - waktuSampel > 500) return false;
  float mn = bufRaw[0], mx = bufRaw[0], jml = 0;
  for (byte i = 0; i < JUMLAH_SAMPEL; i++) {
    if (bufRaw[i] < mn) mn = bufRaw[i];
    if (bufRaw[i] > mx) mx = bufRaw[i];
    jml += bufRaw[i];
  }
  rata    = jml / JUMLAH_SAMPEL;
  selisih = mx - mn;
  return true;
}

bool bacaBeratG(float &g, float &selisihG) {
  float rata, selisih;
  if (!statistikBuffer(rata, selisih)) return false;
  g        = rata / calibration_factor;
  selisihG = selisih / fabs(calibration_factor);
  return true;
}

void tareDariBuffer(float rataRaw, bool simpan) {
  long offsetBaru = scale.get_offset() + (long)rataRaw;
  scale.set_offset(offsetBaru);
  sudahTare = true;
  resetBuffer();
  if (simpan) {
    prefs.begin("rvm", false);
    prefs.putLong("off", offsetBaru);
    prefs.end();
  }
}

bool siapTimbang() {
  if (!hxOK) {
    Serial.println(F(">> [DITOLAK] HX711 tidak terdeteksi, cek DT/SCK/VCC/GND."));
    return false;
  }
  if (statusSekarang != DIAM || posisiSekarang != POS_TIMBANG) {
    Serial.print(F(">> [DITOLAK] Drum harus DIAM di posisi "));
    Serial.println(namaPosisi(POS_TIMBANG));
    return false;
  }
  if (millis() - waktuBerhenti < SETTLE_MS) {
    Serial.println(F(">> [DITOLAK] Getaran belum reda, ulangi sebentar lagi."));
    return false;
  }
  return true;
}

bool ambilRataStabilRaw(float &rata) {
  float selisih;
  if (!statistikBuffer(rata, selisih)) {
    Serial.println(F(">> [BELUM SIAP] Sampel belum penuh, ulangi 1-2 dtk lagi."));
    return false;
  }
  if (selisih > TOLERANSI_STABIL_RAW) {
    Serial.print(F(">> [TIDAK STABIL] Selisih sampel = "));
    Serial.print(selisih, 0);
    Serial.println(F(". Tunggu diam / cek kabel & dudukan."));
    return false;
  }
  return true;
}

// ================= LOAD CELL: PERINTAH KALIBRASI =================
void cekTimbangan() {
  float rata, selisih;
  if (!statistikBuffer(rata, selisih)) {
    Serial.println(F(">> [CEK] HX711 belum siap / sampel belum penuh / data basi."));
    return;
  }
  Serial.print(F(">> [CEK] raw="));   Serial.print(rata, 0);
  Serial.print(F(" | selisih="));     Serial.print(selisih, 0);
  Serial.print(F(" | gram="));        Serial.print(rata / calibration_factor, 1);
  Serial.print(F(" | tare="));        Serial.print(sudahTare ? F("sudah") : F("BELUM"));
  Serial.print(F(" | kal="));         Serial.print(sudahKal ? F("sudah") : F("BELUM"));
  Serial.print(F(" | faktor="));      Serial.println(calibration_factor, 2);
}

void masukKalibrasi() {
  bool sesiOK = (sesi == SESI_BUTUH_KAL || sesi == SESI_PENDINGIN || sesi == SESI_SIAP);
  if (!sesiOK || statusSekarang != DIAM || posisiSekarang != POS_V) {
    Serial.println(F(">> [DITOLAK] Mode kalibrasi hanya saat drum DIAM di V dan belum ada proses botol."));
    return;
  }
  sesi = SESI_KALIBRASI;
  Serial.println(F(">> [KALIBRASI] Alur botol dimatikan. Langkah: kosongkan sekat -> 'tare'"));
  Serial.println(F("   -> taruh beban referensi -> 'cal <gram>' -> angkat beban -> 'selesai'"));
}

void tareManual() {
  if (sesi != SESI_KALIBRASI) {
    Serial.println(F(">> [DITOLAK] Tare manual hanya di mode kalibrasi (ketik 'kal')."));
    return;
  }
  if (!siapTimbang()) return;
  float rata;
  if (!ambilRataStabilRaw(rata)) return;
  tareDariBuffer(rata, true);
  bootOK = true;
  Serial.println(F(">> [TARE] Nol tersimpan. Tunggu 2 dtk lalu 'cek', gram harus ~0."));
}

void kalibrasiTimbangan(float gramRef) {
  if (sesi != SESI_KALIBRASI) {
    Serial.println(F(">> [DITOLAK] Kalibrasi hanya di mode kalibrasi (ketik 'kal')."));
    return;
  }
  if (!siapTimbang()) return;
  if (!sudahTare) {
    Serial.println(F(">> [DITOLAK] Tare dulu (sekat kosong) sebelum kalibrasi."));
    return;
  }
  if (gramRef <= 0) {
    Serial.println(F(">> [DITOLAK] Format: cal <gram>, contoh: cal 100"));
    return;
  }
  float rata;
  if (!ambilRataStabilRaw(rata)) return;
  if (fabs(rata) < MIN_SINYAL_RAW) {
    Serial.println(F(">> [DITOLAK] Sinyal terlalu kecil: beban belum ditaruh / kabel bermasalah."));
    return;
  }
  calibration_factor = rata / gramRef;
  scale.set_scale(calibration_factor);
  prefs.begin("rvm", false);
  prefs.putFloat("cal", calibration_factor);
  prefs.end();
  sudahKal = true;
  resetBuffer();
  Serial.print(F(">> [KALIBRASI] Faktor = "));
  Serial.print(calibration_factor, 3);
  Serial.println(F(" (tersimpan). Angkat beban, 'cek' harus ~0 g, lalu 'selesai'."));
}

void keluarKalibrasi() {
  if (sesi != SESI_KALIBRASI) return;
  if (!sudahTare || !sudahKal) {
    Serial.println(F(">> [DITOLAK] Selesaikan 'tare' (kosong) dan 'cal <gram>' dulu."));
    return;
  }
  float g, selG;
  if (bacaBeratG(g, selG) && fabs(g) > AMBANG_KOSONG_G) {
    Serial.print(F(">> [DITOLAK] Angkat beban dulu! Timbangan masih terbaca "));
    Serial.print(g, 1);
    Serial.println(F(" g."));
    return;
  }
  sudahRetare = false;
  sesi = SESI_PENDINGIN;
  Serial.println(F(">> [KALIBRASI] Selesai. Sekat kosong terverifikasi, alur botol aktif."));
}

// ================= KOMUNIKASI UART ESP32-CAM =================
void kirimPerintahKamera() {
  while (Serial2.available() > 0) {
    Serial2.read();
  }
  uartCamBuffer = "";
  Serial2.println(F("CEK_BOTOL"));
  waktuKirimCam = millis();
  Serial.println(F(">> [UART -> CAM] Mengirim perintah: CEK_BOTOL"));
}

void prosesPesanKamera(String msg) {
  msg.trim();
  if (msg.length() == 0) return;

  if (msg == "ACK_CEK") {
    if (sesi == SESI_TUNGGU_CAM && !camAckDiterima) {
      camAckDiterima = true;
      Serial.println(F(">> [CAM -> ESP32] Perintah diterima! Memulai 5x potret AI..."));
    }
  } else if (msg.startsWith("STATUS:")) {
    Serial.print(F(">> [CAM] "));
    Serial.println(msg.substring(7));
  } else if (msg == "HASIL:BOTOL") {
    if (sesi == SESI_TUNGGU_CAM) {
      Serial.println(F(">> [VERDICT AI] LOLOS! Terkonfirmasi Botol Plastik."));
      keputusanAcc();
    }
  } else if (msg == "HASIL:BUKAN") {
    if (sesi == SESI_TUNGGU_CAM) {
      Serial.println(F(">> [VERDICT AI] DITOLAK! Bukan botol plastik, kembalikan ke V."));
      keputusanTolak();
    }
  }
}

void bacaUartCam() {
  while (Serial2.available() > 0) {
    char c = (char)Serial2.read();
    if (c == '\n') {
      prosesPesanKamera(uartCamBuffer);
      uartCamBuffer = "";
    } else if (c != '\r') {
      if (uartCamBuffer.length() < 120) {
        uartCamBuffer += c;
      } else {
        uartCamBuffer = "";
      }
    }
  }
}

// ================= ALUR SESI BOTOL =================
void gagalSesi(const __FlashStringHelper* alasan) {
  Serial.print(F(">> [ERROR] "));
  Serial.println(alasan);
  Serial.println(F("   Cek stoper/mekanik. Ketik 'v' untuk homing."));
  sesi = SESI_ERROR;
}

void tolakDiV(const __FlashStringHelper* alasan) {
  Serial.print(F(">> [TOLAK] Botol ditolak: "));
  Serial.println(alasan);
  Serial.println(F("   Silakan ambil kembali botol Anda."));
  sesi       = SESI_TOLAK_V;
  waktuTolak = millis();
}

void verdictBerat(float g) {
  Serial.print(F(">> [BERAT] "));
  Serial.print(g, 1);
  Serial.println(F(" g (stabil)"));
  if (g < BERAT_MIN_G) {
    tolakDiV(F("terlalu ringan"));
  } else if (g > BERAT_MAX_G) {
    tolakDiV(F("terlalu berat (ada isi / benda asing?)"));
  } else {
    Serial.println(F(">> [LOLOS] Berat OK, drum bergerak ke L."));
    sesi = SESI_KE_L;
    mulaiGerak(POS_L);
  }
}

void keputusanAcc() {
  Serial.println(F(">> [ACC] Lanjut buang ke B (melewati V & C), lalu otomatis balik ke V."));
  sesi = SESI_KE_B;
  mulaiGerak(POS_B);
}

void keputusanTolak() {
  Serial.println(F(">> [TOLAK] Botol dikembalikan ke V."));
  sesi = SESI_KE_V_TOLAK;
  mulaiGerak(POS_V);
}

bool bolehKeputusan() {
  bool diPosisiL = (sesi == SESI_KEPUTUSAN || sesi == SESI_CEK_IR || sesi == SESI_TUNGGU_CAM);
  if (!diPosisiL) {
    Serial.println(F(">> [DITOLAK] Tidak ada botol yang menunggu keputusan di L."));
    return false;
  }
  if (paksaBuang) {
    Serial.println(F(">> [DITOLAK] Mode paksa buang, input diabaikan."));
    return false;
  }
  if (!cooldownLewat()) { infoCooldown(); return false; }
  return true;
}

void perintahAcc()   { if (bolehKeputusan()) keputusanAcc(); }
void perintahTolak() { if (bolehKeputusan()) keputusanTolak(); }

void perintahHoming() {
  if (sesi != SESI_ERROR) {
    Serial.println(F(">> [DITOLAK] Homing hanya dipakai saat ERROR."));
    return;
  }
  if (statusSekarang != DIAM) {
    Serial.println(F(">> [DITOLAK] Dinamo masih sibuk."));
    return;
  }
  bacaPosisiDariSwitch();
  if (posisiSekarang == POS_V) {
    sesi = SESI_PENDINGIN;
    Serial.println(F(">> [HOMING] Sudah di V."));
    return;
  }
  if (perintahGerak(POS_V)) sesi = SESI_HOMING;
}

void prosesSesi(unsigned long sekarang) {
  float g = 0, selG = 0;
  bool beratOK = bacaBeratG(g, selG);
  bool stabil  = beratOK && (selG <= TOLERANSI_STABIL_G);

  switch (sesi) {
    case SESI_HOMING:
      if (statusSekarang == DIAM) {
        if (posisiSekarang == POS_V) {
          sesi = SESI_PENDINGIN;
          Serial.println(F(">> [HOMING] Sampai di V."));
        } else {
          gagalSesi(F("Homing gagal"));
        }
      }
      break;

    case SESI_PENDINGIN:
      if (statusSekarang == DIAM && posisiSekarang == POS_V && cooldownLewat()) {
        sesi        = SESI_SIAP;
        sudahRetare = false;
      }
      break;

    case SESI_SIAP:
      if (!beratOK) break;
      if (stabil && fabs(g) <= AMBANG_KOSONG_G) {
        if (!sudahRetare || (sekarang - waktuRetare >= INTERVAL_RETARE_MS)) {
          tareDariBuffer(g * calibration_factor, false);
          sudahRetare = true;
          bootOK      = true;
          waktuRetare = sekarang;
          Serial.println(F(">> [SIAP] Sekat kosong & di-nol-kan. Silakan masukkan botol."));
        }
      } else if (!bootOK) {
        if (stabil && fabs(g) <= MAX_DRIFT_BOOT_G) {
          tareDariBuffer(g * calibration_factor, false);
          sudahRetare = true;
          bootOK      = true;
          waktuRetare = sekarang;
          Serial.println(F(">> [BOOT] Drift ringan di-nol-kan otomatis. Mesin siap."));
        } else if (stabil) {
          Serial.print(F(">> [PERINGATAN] Beban awal terlalu besar ("));
          Serial.print(g, 1);
          Serial.println(F(" g). Kosongkan sekat, lalu 'kal' -> 'tare' -> 'selesai'."));
          sesi = SESI_BUTUH_KAL;
        }
      } else if (g > AMBANG_ADA_BENDA_G) {
        waktuBenda = sekarang;
        sesi       = SESI_STABILISASI;
        Serial.println(F(">> [DETEKSI] Benda masuk, menunggu berat stabil..."));
      }
      break;

    case SESI_STABILISASI:
      if (sekarang - waktuBenda < SETTLE_MS) break;
      if (stabil && fabs(g) <= AMBANG_KOSONG_G) {
        sesi        = SESI_SIAP;
        sudahRetare = false;
        Serial.println(F(">> [BATAL] Benda diambil kembali."));
      } else if (stabil) {
        verdictBerat(g);
      } else if (sekarang - waktuBenda >= TIMEOUT_STABIL_MS) {
        tolakDiV(F("berat tidak stabil (bergoyang / ada cairan?)"));
      }
      break;

    case SESI_TOLAK_V:
      if (!cooldownLewat()) break;
      if (stabil && fabs(g) <= AMBANG_KOSONG_G) {
        Serial.println(F(">> [OK] Botol sudah diambil user."));
        sesi        = SESI_SIAP;
        sudahRetare = false;
      } else if (sekarang - waktuTolak >= TIMEOUT_AMBIL_MS) {
        Serial.println(F(">> [PAKSA BUANG] Tidak diambil, buang ke tong (skip validasi L)."));
        paksaBuang = true;
        sesi       = SESI_KE_L;
        mulaiGerak(POS_L);
      }
      break;

    case SESI_KE_L:
      if (statusSekarang == DIAM) {
        if (posisiSekarang == POS_L) {
          if (paksaBuang) {
            sesi = SESI_KEPUTUSAN;
            Serial.println(F(">> [L] Mode paksa buang, lanjut otomatis setelah lock."));
          } else {
            sesi            = SESI_CEK_IR;
            waktuMulaiIR    = sekarang;
            waktuDebounceIR = 0;
            Serial.println(F(">> [L] Sampai di posisi potret. Menunggu sensor Infrared..."));
          }
        } else {
          gagalSesi(F("Gagal sampai di L"));
        }
      }
      break;

    case SESI_CEK_IR:
      if (!cooldownLewat()) break;

      if (cekIR()) {
        if (waktuDebounceIR == 0) waktuDebounceIR = sekarang;
        if (sekarang - waktuDebounceIR >= IR_DEBOUNCE_MS) {
          Serial.println(F(">> [IR] Objek terdeteksi di depan kamera!"));
          camAckDiterima = false;
          sesi           = SESI_TUNGGU_CAM;
          kirimPerintahKamera();
        }
      } else {
        waktuDebounceIR = 0;
        if (sekarang - waktuMulaiIR >= TIMEOUT_IR_MS) {
          Serial.println(F(">> [IR TIMEOUT] Objek tidak terdeteksi di L, kembalikan ke V."));
          keputusanTolak();
        }
      }
      break;

    case SESI_TUNGGU_CAM:
      if (!camAckDiterima && (sekarang - waktuKirimCam >= CAM_RETRY_CMD_MS)) {
        Serial.println(F(">> [RETRY UART] Belum ada balasan dari ESP32-CAM, kirim ulang..."));
        kirimPerintahKamera();
      }
      break;

    case SESI_KEPUTUSAN:
      if (paksaBuang && cooldownLewat()) keputusanAcc();
      break;

    case SESI_KE_B:
      if (statusSekarang == DIAM) {
        if (posisiSekarang == POS_V) {
          paksaBuang = false;
          sesi       = SESI_PENDINGIN;
          Serial.println(F(">> [SELESAI] Botol dibuang, drum kembali di V."));
        } else {
          gagalSesi(F("Gagal buang / kembali ke V"));
        }
      }
      break;

    case SESI_KE_V_TOLAK:
      if (statusSekarang == DIAM) {
        if (posisiSekarang == POS_V) {
          sesi       = SESI_TOLAK_V;
          waktuTolak = sekarang;
          Serial.println(F(">> [DITOLAK] Botol ada di V. Silakan ambil lewat pintu."));
        } else {
          gagalSesi(F("Gagal kembali ke V"));
        }
      }
      break;

    default: break;
  }
}

// ================= SETUP =================
void setup() {
  pinMode(RELAY_PIN, OUTPUT);
  digitalWrite(RELAY_PIN, RELAY_OFF);

  pinMode(SW_STANDBY, INPUT_PULLUP);
  pinMode(SW_POTRET,  INPUT_PULLUP);
  pinMode(SW_BUANG,   INPUT_PULLUP);
  pinMode(SW_CEGAT,   INPUT_PULLUP);
  pinMode(IR_PIN,     INPUT_PULLUP);

  Serial.begin(115200);
  Serial.setTimeout(30);

  Serial2.begin(115200, SERIAL_8N1, CAM_RX_PIN, CAM_TX_PIN);

  bacaPosisiDariSwitch();

  prefs.begin("rvm", false);
  float kal = prefs.getFloat("cal", 0);
  long  off = prefs.getLong("off", 0);
  prefs.end();
  sudahKal = (kal != 0 && !isnan(kal));
  if (sudahKal) calibration_factor = kal;

  scale.begin(HX711_DT, HX711_SCK);
  hxOK = scale.wait_ready_timeout(1000);
  if (hxOK) {
    scale.set_scale(calibration_factor);
    if (off != 0) { scale.set_offset(off); sudahTare = true; }
  }

  Serial.println(F("\n=== RVM AQUAHUB: 4-SWITCH + TIMBANGAN (V) + IR & AI CAM (L) ==="));
  Serial.println(F("Perintah: acc | tolak | v (homing saat ERROR) | stop | cek"));
  Serial.println(F("Kalibrasi: kal -> tare -> cal <gram> -> selesai"));
  Serial.println(hxOK ? F("HX711: OK") : F("HX711: TIDAK TERDETEKSI (cek wiring)"));
  Serial.print(F("Posisi awal: "));
  Serial.println(namaPosisi(posisiSekarang));

  if (posisiSekarang != POS_V) {
    sesi = SESI_ERROR;
    Serial.println(F("Posisi awal bukan V. Ketik 'v' untuk homing."));
  } else if (hxOK && sudahKal && sudahTare) {
    sesi = SESI_PENDINGIN;
  } else {
    sesi = SESI_BUTUH_KAL;
    Serial.println(F("Belum kalibrasi / tare. Ketik 'kal' untuk mulai."));
  }
}

// ================= LOOP =================
void loop() {
  unsigned long sekarang = millis();

  bacaSampelHX();
  bacaUartCam();

  // --- STATE MACHINE DINAMO ---
  switch (statusSekarang) {
    case JEDA:
      if (sekarang - waktuBerhenti >= JEDA_BALIK_MS) {
        digitalWrite(RELAY_PIN, RELAY_ON);
        waktuMulaiGerak = sekarang;
        waktuSalah      = 0;
        waktuBalikV     = 0;
        buangAwalAktif  = cekBuang();
        statusSekarang  = GERAK;
        Serial.print(F(">> [GERAK] Muter menuju "));
        Serial.println(namaPosisi(posisiTarget));
      }
      break;

    case GERAK:
      if (targetKena()) {
        matikanDinamo();
        posisiSekarang = posisiTarget;
        Serial.print(F(">> [SAMPAI] Limit switch "));
        Serial.print(namaPosisi(posisiSekarang));
        Serial.println(F(" kena! Berhenti."));
        if (posisiSekarang == POS_B) {
          statusSekarang = TUNGGU_DROP;
          waktuDrop      = sekarang;
        } else {
          statusSekarang = DIAM;
        }
      }
      else if (salahArah()) {
        gagalGerak(F(">> [SALAH ARAH] Balik arah menuju SW_V..."));
      }
      else if (sekarang - waktuMulaiGerak >= TIMEOUT_MS) {
        gagalGerak(F(">> [TIMEOUT] Switch tujuan tidak kena!"));
      }
      break;

    case TUNGGU_DROP:
      if (sekarang - waktuDrop >= DROP_MS) {
        Serial.println(F(">> [AUTO] Botol sudah jatuh, balik melewati SW_C menuju SW_V."));
        mulaiGerak(POS_V);
      }
      break;

    default: break;
  }

  // --- STATE MACHINE ALUR BOTOL ---
  prosesSesi(sekarang);

  // --- BACA PERINTAH SERIAL ---
  if (Serial.available() > 0) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    cmd.toLowerCase();

    if (cmd == "acc")                       perintahAcc();
    else if (cmd == "tolak")                perintahTolak();
    else if (cmd == "v")                    perintahHoming();
    else if (cmd == "stop" || cmd == "off") stopTotal();
    else if (cmd == "cek")                  cekTimbangan();
    else if (cmd == "kal")                  masukKalibrasi();
    else if (cmd == "tare")                 tareManual();
    else if (cmd == "selesai")              keluarKalibrasi();
    else if (cmd.startsWith("cal "))        kalibrasiTimbangan(cmd.substring(4).toFloat());
    else if (cmd.length() > 0)              Serial.println(F(">> [?] Perintah tidak dikenal."));
  }

  // --- MONITORING TIAP 500ms ---
  if (sekarang - lastReadTime >= 500) {
    lastReadTime = sekarang;
    Serial.print(F("SW_V: "));   Serial.print(cekStandby() ? F("[ON] ") : F("off  "));
    Serial.print(F("| SW_L: "));  Serial.print(cekPotret()  ? F("[ON] ") : F("off  "));
    Serial.print(F("| SW_C: "));  Serial.print(cekCegat()   ? F("[ON] ") : F("off  "));
    Serial.print(F("| SW_B: "));  Serial.print(cekBuang()   ? F("[ON] ") : F("off  "));
    Serial.print(F("| IR: "));    Serial.print(cekIR()      ? F("[ADA] ") : F("---   "));
    Serial.print(F("| Pos: "));   Serial.print(namaPosisi(posisiSekarang));
    Serial.print(F(" | Motor: ")); Serial.print(namaMotor(statusSekarang));
    Serial.print(F(" | Sesi: ")); Serial.print(namaSesi(sesi));
    float gm, selGm;
    if (bacaBeratG(gm, selGm)) {
      Serial.print(F(" | Berat: "));
      Serial.print(gm, 1);
      Serial.println(selGm <= TOLERANSI_STABIL_G ? F(" g (stabil)") : F(" g (goyang)"));
    } else {
      Serial.println(F(" | Berat: --"));
    }
  }
}