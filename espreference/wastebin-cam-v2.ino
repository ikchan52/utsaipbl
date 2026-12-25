#include "esp_camera.h"
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include "soc/soc.h"
#include "soc/rtc_cntl_reg.h"

// ================= KONFIGURASI WIFI & SERVER LAPTOP =================
const char* ssid       = "AquaHub";
const char* password   = "12345678";
String      serverName = "https://wastebin-api.ikchandra.com/upload"; // LAN (http://) atau Cloudflare Tunnel (https://.../upload)
const char* apiKey     = ""; // Opsional: samakan dengan RVM_API_KEY di .env (kosongkan jika nonaktif)

// ================= PARAMETER POTRET, VOTING & RETRY =================
#define JUMLAH_POTRET     3      // jumlah potret per pengecekan botol
#define MIN_LOLOS_BOTOL   2      // minimal potret ACCEPT agar lolos (>= 2 dari 3)
#define HTTP_TIMEOUT_MS   12000  // batas tunggu respons server (ms, aman untuk HTTPS/tunnel)
#define MAX_RETRY         5      // batas retry per potret agar alat tidak hang
#define COMMAND_POLL_MS   2000   // interval cek perintah tombol photobooth dari dashboard
#define DEFAULT_FLASH_PWM 60     // default brightness flash LED (0-255, disinkronkan dari web)

int flashBrightness = DEFAULT_FLASH_PWM;

// ================= PIN FLASH & KAMERA AI-THINKER =================
#define FLASH_GPIO_NUM    4

#define PWDN_GPIO_NUM     32
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM      0
#define SIOD_GPIO_NUM     26
#define SIOC_GPIO_NUM     27
#define Y9_GPIO_NUM       35
#define Y8_GPIO_NUM       34
#define Y7_GPIO_NUM       39
#define Y6_GPIO_NUM       36
#define Y5_GPIO_NUM       21
#define Y4_GPIO_NUM       19
#define Y3_GPIO_NUM       18
#define Y2_GPIO_NUM        5
#define VSYNC_GPIO_NUM    25
#define HREF_GPIO_NUM     23
#define PCLK_GPIO_NUM     22

bool cameraReady = false;
unsigned long lastCommandPoll = 0;

struct PotretResult {
  bool   ok;
  bool   accepted;
  String decision;
  String action;
  String bottleSize;
  String rejectReason;
  float  confidence;
};

// ================= HELPER PARSER JSON RINGAN (TANPA LIBRARY TAMBAHAN) =================
String extractJsonStringField(const String& json, const char* key) {
  String needle = "\"";
  needle += key;
  needle += "\"";

  int keyIdx = json.indexOf(needle);
  if (keyIdx == -1) return "";

  int colonIdx = json.indexOf(':', keyIdx + needle.length());
  if (colonIdx == -1) return "";

  int i = colonIdx + 1;
  while (i < (int)json.length() &&
         (json[i] == ' ' || json[i] == '\t' || json[i] == '\r' || json[i] == '\n')) {
    i++;
  }
  if (i >= (int)json.length()) return "";

  if (json.startsWith("null", i)) {
    return "";
  }
  if (json[i] != '"') {
    return "";
  }

  int start = i + 1;
  int end = json.indexOf('"', start);
  if (end == -1) return "";
  return json.substring(start, end);
}

float extractJsonFloatField(const String& json, const char* key) {
  String needle = "\"";
  needle += key;
  needle += "\"";

  int keyIdx = json.indexOf(needle);
  if (keyIdx == -1) return 0.0f;

  int colonIdx = json.indexOf(':', keyIdx + needle.length());
  if (colonIdx == -1) return 0.0f;

  int i = colonIdx + 1;
  while (i < (int)json.length() &&
         (json[i] == ' ' || json[i] == '\t' || json[i] == '\r' || json[i] == '\n')) {
    i++;
  }

  int end = i;
  while (end < (int)json.length() &&
         ((json[end] >= '0' && json[end] <= '9') || json[end] == '.' || json[end] == '-')) {
    end++;
  }
  if (end == i) return 0.0f;
  return json.substring(i, end).toFloat();
}

int indexUkuran(const String& size) {
  if (size == "S")  return 0;
  if (size == "M")  return 1;
  if (size == "L")  return 2;
  if (size == "XL") return 3;
  return -1;
}

const char* namaUkuran(int idx) {
  switch (idx) {
    case 0: return "S";
    case 1: return "M";
    case 2: return "L";
    case 3: return "XL";
    default: return "-";
  }
}

// ================= AUTO-RECONNECT WIFI =================
void pastikanWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;

  Serial.println("STATUS:WIFI_TERPUTUS_RECONNECT");
  WiFi.disconnect(true);
  delay(200);
  WiFi.begin(ssid, password);

  unsigned long mulai = millis();
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    if (millis() - mulai >= 8000) {
      Serial.println("STATUS:ULANG_KONEKSI_WIFI");
      WiFi.disconnect(true);
      delay(200);
      WiFi.begin(ssid, password);
      mulai = millis();
    }
  }
  Serial.println("STATUS:WIFI_TERKONEKSI");
}

// ================= AMBIL 1 POTRET & RETRY TERBATAS =================
PotretResult kirimSatuPotret(int nomorPotret) {
  PotretResult res = {false, false, "", "", "", "", 0.0f};

  for (int percobaan = 1; percobaan <= MAX_RETRY; percobaan++) {
    pastikanWiFi();

    // 1. Flush buffer: buang 2 frame lama di memori kamera
    camera_fb_t* dummy_fb = esp_camera_fb_get();
    if (dummy_fb) esp_camera_fb_return(dummy_fb);
    dummy_fb = esp_camera_fb_get();
    if (dummy_fb) esp_camera_fb_return(dummy_fb);

    // 2. Nyalakan flash dengan brightness PWM sesaat sebelum jepret
    analogWrite(FLASH_GPIO_NUM, flashBrightness);
    delay(450);

    // 3. Ambil foto real-time lalu langsung matikan flash
    camera_fb_t* fb = esp_camera_fb_get();
    analogWrite(FLASH_GPIO_NUM, 0);

    if (!fb) {
      Serial.printf("STATUS:POTRET_%d_GAGAL_CAPTURE_%d/%d\n", nomorPotret, percobaan, MAX_RETRY);
      delay(500);
      continue;
    }

    // 4. Kirim ke FastAPI server pbl-aiengine (mendukung HTTP LAN & HTTPS Cloudflare Tunnel)
    HTTPClient http;
    WiFiClientSecure secureClient;
    bool isHttps = serverName.startsWith("https://");

    http.setConnectTimeout(HTTP_TIMEOUT_MS);
    http.setTimeout(HTTP_TIMEOUT_MS);
    if (isHttps) {
      secureClient.setInsecure(); // enkripsi TLS aktif; skip validasi CA agar tahan rotasi cert
      secureClient.setHandshakeTimeout(10);
      http.begin(secureClient, serverName);
    } else {
      http.begin(serverName);
    }
    http.addHeader("Content-Type", "image/jpeg");
    http.addHeader("X-Device-Name", "ESP32-CAM-RVM");
    http.addHeader("X-ESP-RSSI", String(WiFi.RSSI()));
    if (strlen(apiKey) > 0) {
      http.addHeader("X-API-Key", apiKey);
    }

    int httpResponseCode = http.POST(fb->buf, fb->len);
    esp_camera_fb_return(fb); // bebaskan PSRAM segera

    if (httpResponseCode == 200) {
      String payload = http.getString();
      http.end();

      // Validasi kontrak 10-field pbl-aiengine ("decision" & "action")
      String decision = extractJsonStringField(payload, "decision");
      String action   = extractJsonStringField(payload, "action");

      if (decision.length() > 0 && action.length() > 0) {
        res.ok           = true;
        res.decision     = decision;
        res.action       = action;
        res.bottleSize   = extractJsonStringField(payload, "bottle_size");
        res.rejectReason = extractJsonStringField(payload, "reject_reason");
        res.confidence   = extractJsonFloatField(payload, "confidence");
        res.accepted     = (decision == "accept" && action == "open_gate");

        int confPct = (int)(res.confidence * 100.0f + 0.5f);
        if (res.accepted) {
          Serial.printf("STATUS:POTRET_%d_ACCEPT_%s_%d%%\n",
                        nomorPotret,
                        res.bottleSize.length() > 0 ? res.bottleSize.c_str() : "-",
                        confPct);
        } else {
          Serial.printf("STATUS:POTRET_%d_REJECT_%s_%d%%\n",
                        nomorPotret,
                        res.rejectReason.length() > 0 ? res.rejectReason.c_str() : "unknown",
                        confPct);
        }
        return res;
      }

      Serial.printf("STATUS:POTRET_%d_RESPON_INVALID_%d/%d\n", nomorPotret, percobaan, MAX_RETRY);
    } else {
      Serial.printf("STATUS:POTRET_%d_HTTP_ERR_%d_%d/%d (%s)\n",
                    nomorPotret, httpResponseCode, percobaan, MAX_RETRY,
                    http.errorToString(httpResponseCode).c_str());
      if (isHttps && httpResponseCode < 0) {
        char tlsErr[128] = {0};
        int errCode = secureClient.lastError(tlsErr, sizeof(tlsErr));
        if (errCode != 0) {
          Serial.printf("STATUS:TLS_ERR_%d_%s\n", errCode, tlsErr);
        }
      }
      http.end();
    }

    delay(1000);
  }

  return res;
}

// ================= EKSEKUSI 3X POTRET & VOTING (MIN 2 ACCEPT) =================
void jalankanValidasiPotret() {
  // Beri tahu ESP32 utama bahwa perintah diterima agar berhenti retry UART
  Serial.println("ACK_CEK");

  if (!cameraReady) {
    Serial.println("STATUS:KAMERA_BELUM_SIAP");
    Serial.println("HASIL:ERROR");
    return;
  }

  int jumlahAccept = 0;
  int jumlahGagalServer = 0;
  int countUkuran[4] = {0, 0, 0, 0};

  for (int i = 1; i <= JUMLAH_POTRET; i++) {
    PotretResult hasil = kirimSatuPotret(i);

    if (!hasil.ok) {
      jumlahGagalServer++;
    } else if (hasil.accepted) {
      jumlahAccept++;
      int idx = indexUkuran(hasil.bottleSize);
      if (idx >= 0) countUkuran[idx]++;
    }

    if (i < JUMLAH_POTRET) {
      delay(300); // jeda singkat antar jepretan agar LED & tegangan stabil
    }
  }

  // Cari ukuran terbanyak untuk log diagnostik Serial
  int topUkuranIdx = -1;
  int topUkuranCnt = 0;
  for (int k = 0; k < 4; k++) {
    if (countUkuran[k] > topUkuranCnt) {
      topUkuranCnt = countUkuran[k];
      topUkuranIdx = k;
    }
  }

  Serial.printf("STATUS:SKOR_%d_DARI_%d_ERR_%d_SIZE_%s\n",
                jumlahAccept, JUMLAH_POTRET, jumlahGagalServer, namaUkuran(topUkuranIdx));

  // Output UART Opsi A (backward-compatible 100% dengan ESP32 utama)
  if (jumlahAccept >= MIN_LOLOS_BOTOL) {
    Serial.println("HASIL:BOTOL");
  } else if (jumlahGagalServer > 0 && (jumlahAccept + jumlahGagalServer) >= MIN_LOLOS_BOTOL) {
    // Hindari salah menolak botol saat server sempat tidak merespons
    Serial.println("HASIL:ERROR");
  } else {
    Serial.println("HASIL:BUKAN");
  }
}

String buildCommandUrl() {
  String url = serverName;
  if (url.endsWith("/upload")) {
    url = url.substring(0, url.length() - 7);
  }
  if (url.endsWith("/")) {
    url = url.substring(0, url.length() - 1);
  }
  return url + "/api/esp/command";
}

// ================= MODE PREVIEW 1X FOTO (TANPA VOTING / TANPA UART HASIL) =================
void kirimPreviewFoto() {
  // Flush buffer kamera agar frame yang diambil benar-benar terbaru
  camera_fb_t* dummy_fb = esp_camera_fb_get();
  if (dummy_fb) esp_camera_fb_return(dummy_fb);
  dummy_fb = esp_camera_fb_get();
  if (dummy_fb) esp_camera_fb_return(dummy_fb);

  analogWrite(FLASH_GPIO_NUM, flashBrightness);
  delay(450);
  camera_fb_t* fb = esp_camera_fb_get();
  analogWrite(FLASH_GPIO_NUM, 0);

  if (!fb) {
    Serial.println("STATUS:PREVIEW_GAGAL_CAPTURE");
    return;
  }

  HTTPClient http;
  WiFiClientSecure secureClient;
  bool isHttps = serverName.startsWith("https://");

  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);
  if (isHttps) {
    secureClient.setInsecure();
    secureClient.setHandshakeTimeout(10);
    http.begin(secureClient, serverName);
  } else {
    http.begin(serverName);
  }
  http.addHeader("Content-Type", "image/jpeg");
  http.addHeader("X-Device-Name", "ESP32-CAM-RVM");
  http.addHeader("X-ESP-RSSI", String(WiFi.RSSI()));
  http.addHeader("X-Preview", "1");
  if (strlen(apiKey) > 0) {
    http.addHeader("X-API-Key", apiKey);
  }

  int code = http.POST(fb->buf, fb->len);
  esp_camera_fb_return(fb);
  http.end();
  Serial.printf("STATUS:PREVIEW_HTTP_%d_PWM_%d\n", code, flashBrightness);
}

// ================= POLLING PERINTAH TOMBOL PHOTOBOOTH DARI WEB =================
void cekPerintahServer() {
  if (WiFi.status() != WL_CONNECTED) return;

  String cmdUrl = buildCommandUrl();
  HTTPClient http;
  WiFiClientSecure secureClient;
  bool isHttps = cmdUrl.startsWith("https://");

  http.setReuse(false);
  http.setConnectTimeout(8000);
  http.setTimeout(8000);
  if (isHttps) {
    secureClient.setInsecure();
    secureClient.setHandshakeTimeout(10);
    http.begin(secureClient, cmdUrl);
  } else {
    http.begin(cmdUrl);
  }
  http.addHeader("X-Device-Name", "ESP32-CAM-RVM");
  http.addHeader("X-ESP-RSSI", String(WiFi.RSSI()));
  if (strlen(apiKey) > 0) {
    http.addHeader("X-API-Key", apiKey);
  }

  int code = http.GET();
  if (code == 200) {
    String payload = http.getString();
    http.end();

    String cmd = extractJsonStringField(payload, "command");
    int serverFlash = (int)extractJsonFloatField(payload, "flash_brightness");
    if (payload.indexOf("\"flash_brightness\"") >= 0 && serverFlash >= 0 && serverFlash <= 255) {
      flashBrightness = serverFlash;
    }

    if (cmd == "CAPTURE") {
      Serial.println("STATUS:TRIGGER_WEB_CAPTURE");
      jalankanValidasiPotret();

      // Buang sisa input Serial duplikat bila ada
      while (Serial.available() > 0) {
        Serial.read();
      }
    } else if (cmd == "PREVIEW") {
      Serial.printf("STATUS:TRIGGER_WEB_PREVIEW_PWM_%d\n", flashBrightness);
      kirimPreviewFoto();
    }
  } else {
    Serial.printf("STATUS:POLL_ERR_%d (%s)\n", code, http.errorToString(code).c_str());
    if (isHttps && code < 0) {
      char tlsErr[128] = {0};
      int errCode = secureClient.lastError(tlsErr, sizeof(tlsErr));
      if (errCode != 0) {
        Serial.printf("STATUS:POLL_TLS_ERR_%d_%s\n", errCode, tlsErr);
      }
    }
    http.end();
  }
}

void setup() {
  // Cegah false brownout reset saat WiFi TX + Flash aktif bersamaan
  WRITE_PERI_REG(RTC_CNTL_BROWN_OUT_REG, 0);

  Serial.begin(115200);
  Serial.setTimeout(50);

  pinMode(FLASH_GPIO_NUM, OUTPUT);
  analogWrite(FLASH_GPIO_NUM, 0);

  camera_config_t config = {};
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer   = LEDC_TIMER_0;
  config.pin_d0       = Y2_GPIO_NUM;
  config.pin_d1       = Y3_GPIO_NUM;
  config.pin_d2       = Y4_GPIO_NUM;
  config.pin_d3       = Y5_GPIO_NUM;
  config.pin_d4       = Y6_GPIO_NUM;
  config.pin_d5       = Y7_GPIO_NUM;
  config.pin_d6       = Y8_GPIO_NUM;
  config.pin_d7       = Y9_GPIO_NUM;
  config.pin_xclk     = XCLK_GPIO_NUM;
  config.pin_pclk     = PCLK_GPIO_NUM;
  config.pin_vsync    = VSYNC_GPIO_NUM;
  config.pin_href     = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn     = PWDN_GPIO_NUM;
  config.pin_reset    = RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;

  bool hasPsram = psramFound();
  if (hasPsram) {
    config.frame_size   = FRAMESIZE_SVGA; // 800x600
    config.jpeg_quality = 10;
    config.fb_count     = 1;
    config.fb_location  = CAMERA_FB_IN_PSRAM;
    config.grab_mode    = CAMERA_GRAB_LATEST;
  } else {
    config.frame_size   = FRAMESIZE_QVGA; // fallback aman di DRAM internal
    config.jpeg_quality = 15;
    config.fb_count     = 1;
    config.fb_location  = CAMERA_FB_IN_DRAM;
    config.grab_mode    = CAMERA_GRAB_WHEN_EMPTY;
  }

  Serial.printf("STATUS:PSRAM_%s_FREE_HEAP_%u\n", hasPsram ? "OK" : "NONE", ESP.getFreeHeap());

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("STATUS:KAMERA_GAGAL_0x%x\n", err);
    cameraReady = false;
    return;
  }
  cameraReady = true;

  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false); // matikan WiFi power-saving agar latensi POST instan
  WiFi.begin(ssid, password);
  pastikanWiFi();

  Serial.printf("STATUS:NET_IP_%s_DNS_%s\n",
                WiFi.localIP().toString().c_str(),
                WiFi.dnsIP().toString().c_str());
  Serial.printf("STATUS:TARGET_%s\n", serverName.c_str());
  Serial.println("STATUS:CAM_SIAP");
}

void loop() {
  if (!cameraReady) {
    delay(500);
    return;
  }

  // Jaga koneksi WiFi tetap hidup saat standby
  if (WiFi.status() != WL_CONNECTED) {
    pastikanWiFi();
  }

  // Cek tombol photobooth dari dashboard web (interval COMMAND_POLL_MS)
  if (millis() - lastCommandPoll >= COMMAND_POLL_MS) {
    lastCommandPoll = millis();
    cekPerintahServer();
  }

  // Dengarkan perintah dari ESP32 Utama ("CEK_BOTOL") atau tes manual ("1")
  if (Serial.available() > 0) {
    String command = Serial.readStringUntil('\n');
    command.trim();

    if (command == "CEK_BOTOL" || command == "1") {
      jalankanValidasiPotret();

      // Buang perintah duplikat yang sempat masuk selama proses 3x potret
      while (Serial.available() > 0) {
        Serial.read();
      }
    }
  }
}
