#include "esp_camera.h"
#include <WiFi.h>
#include <HTTPClient.h>
#include "soc/soc.h"
#include "soc/rtc_cntl_reg.h"

// ================= KONFIGURASI WIFI & SERVER LAPTOP =================
const char* ssid       = "AquaHub";
const char* password   = "12345678";
String      serverName = "http://192.168.1.11:8000/upload";

// Parameter potret & voting AI
#define JUMLAH_POTRET     5      // jumlah potret valid per pengecekan botol
#define MIN_LOLOS_BOTOL   3      // minimal potret berkeputusan accept agar lolos (>= 3 dari 5)
#define HTTP_TIMEOUT_MS   8000   // batas tunggu respons server RVM sebelum ulang kirim

// Pin flash & kamera AI-Thinker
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

String ekstrakNilaiJsonString(const String& json, const char* key, const char* fallback) {
  String quotedKey = String("\"") + key + "\"";
  int keyPos = json.indexOf(quotedKey);
  if (keyPos == -1) return String(fallback);

  int colonPos = json.indexOf(':', keyPos + quotedKey.length());
  if (colonPos == -1) return String(fallback);

  int start = colonPos + 1;
  while (start < (int)json.length() && (json[start] == ' ' || json[start] == '\t')) {
    start++;
  }
  if (start >= (int)json.length()) return String(fallback);

  if (json.startsWith("null", start)) {
    return String(fallback);
  }
  if (json[start] == '"') {
    int endQuote = json.indexOf('"', start + 1);
    if (endQuote > start) {
      return json.substring(start + 1, endQuote);
    }
  }
  return String(fallback);
}

// Auto-reconnect WiFi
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

// Ambil 1 potret dan retry sampai server memberi kontrak JSON RVM yang valid
bool kirimSatuPotretSampaiSukses(int nomorPotret) {
  while (true) {
    pastikanWiFi();

    // Buang 2 frame lama di buffer kamera agar foto selalu terbaru
    camera_fb_t * dummy_fb = esp_camera_fb_get();
    if (dummy_fb) esp_camera_fb_return(dummy_fb);
    dummy_fb = esp_camera_fb_get();
    if (dummy_fb) esp_camera_fb_return(dummy_fb);

    digitalWrite(FLASH_GPIO_NUM, HIGH);
    delay(450);

    camera_fb_t * fb = esp_camera_fb_get();
    digitalWrite(FLASH_GPIO_NUM, LOW);

    if (!fb) {
      Serial.println("STATUS:GAGAL_CAPTURE_ULANG");
      delay(500);
      continue;
    }

    HTTPClient http;
    http.setTimeout(HTTP_TIMEOUT_MS);
    http.begin(serverName);
    http.addHeader("Content-Type", "image/jpeg");
    http.addHeader("X-Device-Name", "ESP32-CAM-RVM");

    int httpResponseCode = http.POST(fb->buf, fb->len);
    esp_camera_fb_return(fb); // bebaskan PSRAM segera

    if (httpResponseCode == 200) {
      String payload = http.getString();
      http.end();

      // Validasi field wajib kontrak JSON RVM ("action" dan "decision")
      if (payload.indexOf("\"action\"") != -1 && payload.indexOf("\"decision\"") != -1) {
        String decision = ekstrakNilaiJsonString(payload, "decision", "reject");
        String action = ekstrakNilaiJsonString(payload, "action", "reject_gate");
        String bottleSize = ekstrakNilaiJsonString(payload, "bottle_size", "-");
        String rejectReason = ekstrakNilaiJsonString(payload, "reject_reason", "none");

        bool openGate = (decision == "accept" && action == "open_gate");

        Serial.printf(
          "STATUS:POTRET_%d_%s_SIZE_%s_REASON_%s\n",
          nomorPotret,
          openGate ? "ACCEPT" : "REJECT",
          bottleSize.c_str(),
          rejectReason.c_str()
        );
        return openGate;
      } else {
        Serial.println("STATUS:RESPON_SERVER_INVALID_RETRY");
      }
    } else {
      Serial.printf("STATUS:SERVER_TIMEOUT_ERR_%d_RETRY\n", httpResponseCode);
      http.end();
    }

    delay(1000);
  }
}

// ================= EKSEKUSI 5X POTRET & VOTING =================
void jalankanValidasi5Potret() {
  // Beri tahu ESP32 utama bahwa perintah diterima agar berhenti retry UART
  Serial.println("ACK_CEK");

  int jumlahTerdeteksiBotol = 0;

  for (int i = 1; i <= JUMLAH_POTRET; i++) {
    bool hasilPotret = kirimSatuPotretSampaiSukses(i);
    if (hasilPotret) {
      jumlahTerdeteksiBotol++;
    }
    if (i < JUMLAH_POTRET) {
      delay(300); // jeda singkat antar jepretan agar LED & tegangan stabil
    }
  }

  Serial.printf("STATUS:SKOR_%d_DARI_%d\n", jumlahTerdeteksiBotol, JUMLAH_POTRET);

  // Kirim keputusan final ke ESP32 utama
  if (jumlahTerdeteksiBotol >= MIN_LOLOS_BOTOL) {
    Serial.println("HASIL:BOTOL");
  } else {
    Serial.println("HASIL:BUKAN");
  }
}

void setup() {
  // Cegah false brownout reset saat WiFi TX + Flash aktif bersamaan
  WRITE_PERI_REG(RTC_CNTL_BROWN_OUT_REG, 0);

  Serial.begin(115200);
  Serial.setTimeout(50);

  pinMode(FLASH_GPIO_NUM, OUTPUT);
  digitalWrite(FLASH_GPIO_NUM, LOW);

  camera_config_t config;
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

  if (psramFound()) {
    config.frame_size   = FRAMESIZE_SVGA; // 800x600
    config.jpeg_quality = 10;
    config.fb_count     = 2;
  } else {
    config.frame_size   = FRAMESIZE_CIF;
    config.jpeg_quality = 12;
    config.fb_count     = 1;
  }

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("STATUS:KAMERA_GAGAL_0x%x\n", err);
    return;
  }

  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false); // matikan WiFi power-saving agar latensi POST instan
  WiFi.begin(ssid, password);
  pastikanWiFi();

  Serial.println("STATUS:CAM_SIAP");
}

void loop() {
  // Jaga koneksi WiFi tetap hidup saat standby
  if (WiFi.status() != WL_CONNECTED) {
    pastikanWiFi();
  }

  // Dengarkan perintah dari ESP32 Utama ("CEK_BOTOL") atau tes manual ("1")
  if (Serial.available() > 0) {
    String command = Serial.readStringUntil('\n');
    command.trim();

    if (command == "CEK_BOTOL" || command == "1") {
      jalankanValidasi5Potret();

      // Buang perintah duplikat yang mungkin sempat masuk selama proses 5x potret
      while (Serial.available() > 0) {
        Serial.read();
      }
    }
  }
}