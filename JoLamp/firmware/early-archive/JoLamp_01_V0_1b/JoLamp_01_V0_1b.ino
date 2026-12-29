#ifndef JOLAMP_ARCHIVE_COMPILE_ONLY
#error "Historical archive: build with JOLAMP_ARCHIVE_COMPILE_ONLY for typechecking, not deployment"
#endif

/*
  JoStage / JoLamp V0.1b WLAN / OTA - ESP32-C3 / NeoPixel RGBW
  Open-source prototype (MIT) - no cloud; trusted local Wi-Fi only.
  Arduino IDE: ESP32 by Espressif Systems + Adafruit NeoPixel.
  LED data: GPIO4 -> 330-470 ohm -> first DIN (NO LEVEL SHIFTER).
  LED pixels need separate regulated 5V power + shared GND.
  3.3V GPIO data to 5V pixels is NOT guaranteed: short prototype-only test.
  Read README.md before wiring. Configure secrets.h locally; never share it.
*/
#include <Arduino.h>
#include <WiFi.h>
#include <ArduinoOTA.h>
#include <esp_ota_ops.h>
// Deliberately non-operational compile placeholders. No real credentials.
#define JOLAMP_WIFI_SSID "ARCHIVE-COMPILE-ONLY"
#define JOLAMP_WIFI_PASSWORD "ARCHIVE-COMPILE-ONLY"
#define JOLAMP_OTA_PASSWORD "ARCHIVE-COMPILE-ONLY-OTA"
#define JOLAMP_WEB_PASSWORD "ARCHIVE-COMPILE-ONLY-WEB"
static_assert(sizeof(JOLAMP_WIFI_SSID) > 1, "Set WiFi SSID locally");
static_assert(sizeof(JOLAMP_WIFI_PASSWORD) >= 9, "Set WiFi password locally");
static_assert(sizeof(JOLAMP_OTA_PASSWORD) >= 17, "Use an OTA password of at least 16 characters");
static_assert(sizeof(JOLAMP_WEB_PASSWORD) >= 17, "Use a separate web password of at least 16 characters");
#include <WebServer.h>
#include <Adafruit_NeoPixel.h>

// ---- Adjust these to the actual strip BEFORE the first run ----
constexpr uint8_t LED_PIN = 4;       // GPIO4 (avoid GPIO8/9: boot pins)
constexpr uint16_t PHYSICAL_LED_COUNT = 30; // adjust to actual connected strip length
constexpr uint16_t LED_COUNT = 12;   // TEST: only first 12 of uncut strip light up
constexpr uint8_t ROWS = 5;         // For future cylinder: LEDs per vertical strip
constexpr bool SNAKE_LAYOUT = false;// false = one uncut strip; true = zigzag cylinder
constexpr uint8_t MAX_BRIGHTNESS = 32; // conservative first test: ~12.5% max
constexpr uint32_t FRAME_INTERVAL_MS = 50;

// If your LEDs turn out to be RGB-only, change NEO_GRBW to NEO_GRB.
Adafruit_NeoPixel pixels(PHYSICAL_LED_COUNT, LED_PIN, NEO_GRBW + NEO_KHZ800);

// Local test access point. Change the password before using at events.
constexpr char HOSTNAME[] = "jolamp-01";
bool networkReady = false;
bool otaAvailable = false; // >= 8 characters
WebServer http(80);

enum Effect : uint8_t { OFF, DINNER, CANDLE, FLAME, FANTASY, RAINBOW, TEST_RGBW };
Effect activeEffect = OFF; // no lighting until the user requests it
uint8_t brightness = 16;
uint32_t lastFrame = 0;
String serialBuffer;

const char PAGE[] PROGMEM = R"HTML(
<!doctype html><html lang="de"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta charset="utf-8"><title>JoLamp V0.1b WLAN/OTA</title>
<style>
body{margin:0;background:#141923;color:#f3f4f6;font:16px system-ui,sans-serif}
main{max-width:540px;margin:30px auto;padding:18px}
h1{margin-bottom:3px}p{color:#aeb7c7}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:22px 0}
button{background:#293449;color:#fff;border:1px solid #52627a;border-radius:12px;padding:17px 8px;font:inherit;cursor:pointer}
button:active{background:#486080}.box{background:#202938;padding:17px;border-radius:14px}
input{width:100%;accent-color:#e99a56}small{color:#abb6c9}
</style><main><h1>JoLamp V0.1b · JoLamp-01</h1><p>Lokale Steuerung – kein Internet notwendig</p>
<div class="grid">
<button onclick="mode('flame')">🔥 Flamme</button>
<button onclick="mode('fantasy')">✨ Bunte Flamme</button>
<button onclick="mode('candle')">🕯️ Kerzenlicht</button>
<button onclick="mode('dinner')">☀️ Dinner</button>
<button onclick="mode('rainbow')">🌈 Regenbogen</button>
<button onclick="mode('test')">🔬 RGBW-Test</button>
<button onclick="mode('off')">Aus</button>
</div><div class="box"><label for="level">Helligkeit: <b id="v">16</b> von 32</label>
<input id="level" type="range" min="0" max="32" value="16" onchange="setLevel(this.value)" oninput="document.getElementById('v').textContent=this.value">
<p id="status">Verbinde ...</p><small>JoStage-Schnittstelle: /api/status, /api/mode, /api/brightness</small></div>
<script>
async function mode(name){try{await fetch('/api/mode?name='+encodeURIComponent(name));await refresh()}catch(e){showError()}}
async function setLevel(n){try{await fetch('/api/brightness?value='+Number(n));await refresh()}catch(e){showError()}}
function showError(){document.getElementById('status').textContent='Controller nicht erreichbar'}
async function refresh(){try{let s=await(await fetch('/api/status')).json();
 document.getElementById('status').textContent='Effekt: '+s.mode+' · Pixel: '+s.pixels+' · IP: '+s.ip;
 document.getElementById('level').value=s.brightness;document.getElementById('v').textContent=s.brightness}
 catch(e){showError()}}
refresh();
</script></main></html>
)HTML";

uint8_t clamp8(int v) { return (uint8_t)constrain(v, 0, 255); }

const char *effectName(Effect e) {
  switch (e) {
    case OFF: return "off";
    case DINNER: return "dinner";
    case CANDLE: return "candle";
    case FLAME: return "flame";
    case FANTASY: return "fantasy";
    case RAINBOW: return "rainbow";
    case TEST_RGBW: return "test";
    default: return "unknown";
  }
}

bool selectEffect(String s) {
  s.toLowerCase(); s.trim();
  if      (s == "off") activeEffect = OFF;
  else if (s == "dinner") activeEffect = DINNER;
  else if (s == "candle") activeEffect = CANDLE;
  else if (s == "flame") activeEffect = FLAME;
  else if (s == "fantasy") activeEffect = FANTASY;
  else if (s == "rainbow") activeEffect = RAINBOW;
  else if (s == "test") activeEffect = TEST_RGBW;
  else return false;
  return true;
}

// For 6 strips x 5 LEDs later: connect strips in one serial chain,
// turning every second strip around so its DIN is next to the previous DO.
uint16_t logicalToPhysical(uint16_t column, uint16_t height) {
  if (SNAKE_LAYOUT && (column % 2 == 1)) height = ROWS - 1 - height;
  return column * ROWS + height;
}

void drawFlame(bool fantasy) {
  const uint16_t columnCount = (LED_COUNT + ROWS - 1) / ROWS;
  for (uint16_t c = 0; c < columnCount; ++c) {
    const int wave = random(-34, 35);
    for (uint8_t y = 0; y < ROWS; ++y) {
      const uint16_t index = logicalToPhysical(c, y);
      if (index >= LED_COUNT) continue;
      int heat = constrain(225 - 30 * y + wave + random(-35, 36), 0, 255);
      if (fantasy) {
        // Purple -> blue -> cyan, with moving intensity.
        pixels.setPixelColor(index, pixels.Color(
          clamp8((heat - 35) * 2 / 3),
          clamp8((heat - 140) * 2),
          clamp8(heat), 0));
      } else {
        // Red -> orange -> pale flame tips. Slight dedicated white channel.
        pixels.setPixelColor(index, pixels.Color(
          clamp8(heat + 35),
          clamp8((heat - 35) * 3 / 4),
          clamp8((heat - 210) / 5),
          clamp8((heat - 205) / 6)));
      }
    }
  }
}

void drawFrame() {
  pixels.clear(); // all physical LEDs, including inactive tail
  switch (activeEffect) {
    case OFF:
      pixels.clear();
      break;
    case DINNER:
      // The W channel is deliberately used (RGBW strip test).
      pixels.fill(pixels.Color(15, 7, 0, 210), 0, LED_COUNT);
      break;
    case CANDLE: {
      int flicker = random(-22, 23);
      for (uint16_t i = 0; i < LED_COUNT; ++i) {
        int v = flicker + random(-8, 9);
        pixels.setPixelColor(i, pixels.Color(
          clamp8(215 + v), clamp8(83 + v / 2), 0, clamp8(27 + v / 4)));
      }
      break;
    }
    case FLAME: drawFlame(false); break;
    case FANTASY: drawFlame(true); break;
    case RAINBOW: {
      uint32_t shift = (millis() * 18UL) & 65535UL;
      for (uint16_t i = 0; i < LED_COUNT; ++i) {
        uint16_t hue = shift + (uint32_t)i * 65536UL / LED_COUNT;
        pixels.setPixelColor(i, pixels.ColorHSV(hue, 230, 240));
      }
      break;
    }
    case TEST_RGBW: {
      pixels.clear();
      const uint16_t index = (millis() / 150UL) % LED_COUNT;
      const uint8_t phase = (millis() / (150UL * LED_COUNT)) % 4;
      uint8_t r = 0, g = 0, b = 0, w = 0;
      if (phase == 0) r = 255;
      if (phase == 1) g = 255;
      if (phase == 2) b = 255;
      if (phase == 3) w = 255;
      pixels.setPixelColor(index, pixels.Color(r, g, b, w));
      break;
    }
  }
  pixels.show();
}

void statusResponse() {
  String json = "{\"version\":\"0.1b-wlan-ota\",\"mode\":\"";
  json += effectName(activeEffect);
  json += "\",\"pixels\":" + String(LED_COUNT);
  json += ",\"brightness\":" + String(brightness);
  json += ",\"max_brightness\":" + String(MAX_BRIGHTNESS);
  json += ",\"layout\":\"" + String(SNAKE_LAYOUT ? "snake" : "linear") + "\"";
  json += ",\"ip\":\"" + WiFi.localIP().toString() + "\"";
  json += ",\"hostname\":\"jolamp-01\"";
  json += String(",\"ota_partition_available\":") + (otaAvailable ? "true" : "false") + "}";
  http.send(200, "application/json; charset=utf-8", json);
}

bool authorize() {
  if (http.authenticate("jolamp", JOLAMP_WEB_PASSWORD)) return true;
  http.requestAuthentication();
  return false;
}

void registerRoutes() {
  http.on("/", HTTP_GET, []() { if (!authorize()) return; http.send_P(200, "text/html; charset=utf-8", PAGE); });
  http.on("/api/status", HTTP_GET, []() { if (authorize()) statusResponse(); });
  http.on("/api/mode", HTTP_GET, []() {
    if (!authorize()) return;
    if (!http.hasArg("name") || !selectEffect(http.arg("name"))) {
      http.send(400, "text/plain", "Unbekannter Effekt"); return;
    }
    statusResponse();
  });
  http.on("/api/brightness", HTTP_GET, []() {
    if (!authorize()) return;
    if (!http.hasArg("value")) { http.send(400, "text/plain", "Wert fehlt"); return; }
    String value = http.arg("value");
    if (value.length() == 0 || value.length() > 3) {
      http.send(400, "text/plain", "Ungültige Helligkeit"); return;
    }
    for (size_t i = 0; i < value.length(); ++i) {
      if (!isDigit(value[i])) { http.send(400, "text/plain", "Nur Zahlen erlaubt"); return; }
    }
    brightness = (uint8_t)constrain(value.toInt(), 0, (int)MAX_BRIGHTNESS);
    pixels.setBrightness(brightness);
    statusResponse();
  });
  http.onNotFound([](){ http.send(404, "text/plain", "Nicht gefunden"); });
}

void handleSerial() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      serialBuffer.trim();
      if (serialBuffer.length()) {
        if (serialBuffer.startsWith("b ")) {
          brightness = (uint8_t)constrain(serialBuffer.substring(2).toInt(), 0, (int)MAX_BRIGHTNESS);
          pixels.setBrightness(brightness);
        } else if (!selectEffect(serialBuffer)) {
          Serial.println("Unbekannter Befehl. Effekte: off dinner candle flame fantasy rainbow test | b 0..32");
        }
        Serial.printf("Effekt=%s, Helligkeit=%u\n", effectName(activeEffect), brightness);
      }
      serialBuffer = "";
    } else if (serialBuffer.length() < 40) serialBuffer += c;
  }
}

void historical_setup() {
  Serial.begin(115200);
  delay(250);
  pixels.begin();
  pixels.setBrightness(brightness);
  pixels.clear();
  pixels.show(); // Never start with full brightness.

  WiFi.setHostname(HOSTNAME);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(JOLAMP_WIFI_SSID, JOLAMP_WIFI_PASSWORD);
  registerRoutes();
  otaAvailable = esp_ota_get_next_update_partition(nullptr) != nullptr;
  ArduinoOTA.setHostname(HOSTNAME);
  ArduinoOTA.setPort(3232);
  ArduinoOTA.setPassword(JOLAMP_OTA_PASSWORD);
  ArduinoOTA.onStart([]() {
    activeEffect = OFF;
    pixels.clear(); pixels.show();
    Serial.println("OTA started: LEDs off");
  });
  ArduinoOTA.onError([](ota_error_t error) {
    activeEffect = OFF;
    pixels.clear(); pixels.show();
    Serial.printf("OTA error %u: LEDs off\n", (unsigned)error);
  });
  ArduinoOTA.onEnd([]() { Serial.println("OTA finished"); });
  randomSeed(micros());
  Serial.println("JoLamp-01 V0.1b started. WiFi connecting; USB recovery retained.");
  if (!otaAvailable) Serial.println("OTA disabled: no alternate application partition");
  Serial.println("Serial: flame, fantasy, candle, dinner, rainbow, test, off, b 0..32");
}

void historical_loop() {
  const bool connected = WiFi.status() == WL_CONNECTED;
  if (connected && !networkReady) {
    http.begin();
    if (otaAvailable) ArduinoOTA.begin();
    networkReady = true;
    Serial.printf("Host: %s | IP: %s | MAC: %s\n", HOSTNAME,
                  WiFi.localIP().toString().c_str(), WiFi.macAddress().c_str());
  } else if (!connected && networkReady) {
    networkReady = false;
    http.stop();
    if (otaAvailable) ArduinoOTA.end();
    activeEffect = OFF;
    pixels.clear(); pixels.show();
    Serial.println("WiFi lost: LEDs off");
  }
  if (networkReady) {
    if (otaAvailable) ArduinoOTA.handle();
    http.handleClient();
  }
  handleSerial();
  uint32_t now = millis();
  if ((uint32_t)(now - lastFrame) >= FRAME_INTERVAL_MS) {
    lastFrame = now;
    drawFrame();
  }
}

// Public historical archive entry points: no I/O, no LED output, no WLAN/OTA.
void setup() {}
void loop() { delay(1000); }
