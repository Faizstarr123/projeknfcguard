/*
  NFCGuard - ESP32 (PIR + PN532 NFC + LED + buzzer)

  What it does:
    1. PIR sees movement for 2 seconds in a row  -> POST /api/motion
       (repeated every 5 seconds while the person is still there)
    2. A card is tapped                          -> POST /api/scan
    3. The backend answers with a "code". LED and buzzer react ONLY after a card scan:
         ok                     green LED, 1 short beep
         no_face                red LED,   1 long beep
         network problem        red LED,   3 short beeps
         any other failure      red LED,   2 short beeps

  Wiring (same as your tests):
    PN532 SDA = 21, SCL = 22 (I2C mode)   PIR OUT = 27
    Green LED = 26   Red LED = 33         Buzzer (MH-FMD, active LOW) = 25

  Libraries: Adafruit PN532 (already installed). WiFi and HTTPClient come with the ESP32 board package.
*/

#include <WiFi.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <Adafruit_PN532.h>

// ================= SETTINGS: CHANGE THESE =================
const char* WIFI_SSID     = "Wifi_Name";
const char* WIFI_PASSWORD = "Faiz****";

// IPv4 address of Laptop 2 (run "ipconfig" there). It can change when the hotspot restarts.
const char* SERVER_IP   = "10.165.185.249";
const int   SERVER_PORT = 5000;

// Same value as ESP32_API_KEY in the .env file of Laptop 2
const char* API_KEY = "My api key";
// ==========================================================

// Pins
const int PIN_SDA    = 21;
const int PIN_SCL    = 22;
const int PIN_PIR    = 27;
const int PIN_GREEN  = 26;
const int PIN_RED    = 33;
const int PIN_BUZZER = 25;  // LOW = sound, HIGH = silent

// Timing (milliseconds)
const unsigned long PIR_WARMUP_MS      = 20000;  // PIR gives false alarms just after power-on. Set 0 for quick tests.
const unsigned long PIR_CONFIRM_MS     = 2000;   // movement must last this long
const unsigned long MOTION_RESEND_MS   = 5000;   // while someone stays, tell the backend again
const unsigned long SCAN_COOLDOWN_MS   = 2500;   // ignore the card for a moment after a scan
const unsigned long WIFI_RETRY_MS      = 10000;

Adafruit_PN532 nfc(PIN_SDA, PIN_SCL);

bool pirActive = false;
bool pirConfirmed = false;
unsigned long pirStart = 0;
unsigned long lastMotionSent = 0;
unsigned long lastScanDone = 0;
unsigned long lastWifiTry = 0;

// ---------------------------------------------------------------
// LED and buzzer helpers
// ---------------------------------------------------------------

void beep(unsigned long ms) {
  digitalWrite(PIN_BUZZER, LOW);
  delay(ms);
  digitalWrite(PIN_BUZZER, HIGH);
}

void beepTimes(int times, unsigned long onMs, unsigned long offMs) {
  for (int i = 0; i < times; i++) {
    beep(onMs);
    if (i < times - 1) delay(offMs);
  }
}

void allOff() {
  digitalWrite(PIN_GREEN, LOW);
  digitalWrite(PIN_RED, LOW);
  digitalWrite(PIN_BUZZER, HIGH);
}

void blink(int pin, int times, unsigned long ms) {
  for (int i = 0; i < times; i++) {
    digitalWrite(pin, HIGH);
    delay(ms);
    digitalWrite(pin, LOW);
    delay(ms);
  }
}

// Shown only after a card scan
void showResult(const String& code) {
  allOff();
  if (code == "ok") {
    digitalWrite(PIN_GREEN, HIGH);
    beep(150);
    delay(850);
  } else if (code == "no_face") {
    digitalWrite(PIN_RED, HIGH);
    beep(700);
    delay(500);
  } else if (code == "network") {
    digitalWrite(PIN_RED, HIGH);
    beepTimes(3, 120, 120);
    delay(500);
  } else {
    digitalWrite(PIN_RED, HIGH);
    beepTimes(2, 150, 150);
    delay(700);
  }
  allOff();
}

// ---------------------------------------------------------------
// WiFi and HTTP
// ---------------------------------------------------------------

void connectWifi() {
  Serial.print("Connecting to WiFi: ");
  Serial.println(WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) {
    blink(PIN_RED, 1, 250);
  }

  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("WiFi connected. ESP32 IP: ");
    Serial.println(WiFi.localIP());
    blink(PIN_GREEN, 2, 150);
  } else {
    Serial.println("WiFi NOT connected yet. Will keep trying. (Is the hotspot on 2.4 GHz?)");
  }
}

void keepWifiAlive() {
  if (WiFi.status() == WL_CONNECTED) return;
  if (millis() - lastWifiTry < WIFI_RETRY_MS) return;
  lastWifiTry = millis();
  Serial.println("WiFi lost. Reconnecting...");
  WiFi.disconnect();
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
}

// Returns the HTTP status code, or a negative number if the request failed.
int postJson(const char* path, const String& body, String& response, int connectTimeoutMs, int totalTimeoutMs) {
  if (WiFi.status() != WL_CONNECTED) return -1;

  WiFiClient client;
  HTTPClient http;
  String url = String("http://") + SERVER_IP + ":" + String(SERVER_PORT) + path;

  http.setConnectTimeout(connectTimeoutMs);
  http.setTimeout(totalTimeoutMs);
  if (!http.begin(client, url)) return -2;

  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-API-Key", API_KEY);

  int status = http.POST(body);
  if (status > 0) response = http.getString();
  http.end();
  return status;
}

// Finds the "code" value in {"code":"no_face","message":"...","ok":false}
String extractCode(const String& json) {
  int k = json.indexOf("\"code\"");
  if (k < 0) return "";
  int colon = json.indexOf(':', k);
  if (colon < 0) return "";
  int q1 = json.indexOf('"', colon + 1);
  if (q1 < 0) return "";
  int q2 = json.indexOf('"', q1 + 1);
  if (q2 < 0) return "";
  return json.substring(q1 + 1, q2);
}

String uidToHex(const uint8_t* uid, uint8_t length) {
  String s = "";
  for (uint8_t i = 0; i < length; i++) {
    if (uid[i] < 0x10) s += "0";
    s += String(uid[i], HEX);
  }
  s.toUpperCase();
  return s;
}

// ---------------------------------------------------------------
// PIR
// ---------------------------------------------------------------

void sendMotion() {
  String response;
  int status = postJson("/api/motion", "{}", response, 1500, 2000);
  Serial.print("Motion sent, HTTP ");
  Serial.println(status);
}

void handlePir() {
  unsigned long now = millis();
  if (now < PIR_WARMUP_MS) return;

  if (digitalRead(PIN_PIR) == HIGH) {
    if (!pirActive) {
      pirActive = true;
      pirConfirmed = false;
      pirStart = now;
    }
    if (!pirConfirmed && now - pirStart >= PIR_CONFIRM_MS) {
      pirConfirmed = true;
      Serial.println("Motion confirmed (2 seconds)");
      sendMotion();
      lastMotionSent = millis();
    } else if (pirConfirmed && now - lastMotionSent >= MOTION_RESEND_MS) {
      sendMotion();
      lastMotionSent = millis();
    }
  } else {
    pirActive = false;
    pirConfirmed = false;
  }
}

// ---------------------------------------------------------------
// NFC card
// ---------------------------------------------------------------

void handleCard() {
  if (millis() - lastScanDone < SCAN_COOLDOWN_MS) return;

  uint8_t uid[7] = { 0 };
  uint8_t uidLength = 0;
  if (!nfc.readPassiveTargetID(PN532_MIFARE_ISO14443A, uid, &uidLength, 100)) return;

  String uidHex = uidToHex(uid, uidLength);
  Serial.print("Card: ");
  Serial.println(uidHex);

  String body = String("{\"uid\":\"") + uidHex + "\"}";
  String response;
  int status = postJson("/api/scan", body, response, 3000, 5000);

  String code;
  if (status <= 0) {
    code = "network";
    Serial.print("Could not reach the backend. Code: ");
    Serial.println(status);
  } else {
    code = extractCode(response);
    if (code == "") code = "bad_response";
    Serial.print("Backend answered HTTP ");
    Serial.print(status);
    Serial.print(", code = ");
    Serial.println(code);
  }

  showResult(code);
  lastScanDone = millis();
}

// ---------------------------------------------------------------
// Arduino entry points
// ---------------------------------------------------------------

void setup() {
  Serial.begin(115200);

  pinMode(PIN_BUZZER, OUTPUT);
  digitalWrite(PIN_BUZZER, HIGH);  // silent
  pinMode(PIN_GREEN, OUTPUT);
  pinMode(PIN_RED, OUTPUT);
  pinMode(PIN_PIR, INPUT);
  allOff();

  Serial.println();
  Serial.println("NFCGuard ESP32 starting...");

  Wire.begin(PIN_SDA, PIN_SCL);
  nfc.begin();
  uint32_t version = nfc.getFirmwareVersion();
  if (!version) {
    Serial.println("PN532 not found. Check SDA/SCL/VCC/GND and the I2C switch. Restarting in 5 seconds...");
    blink(PIN_RED, 10, 250);
    ESP.restart();
  }
  Serial.print("PN532 firmware: 0x");
  Serial.println(version, HEX);
  nfc.SAMConfig();

  connectWifi();

  Serial.println("Ready. PIR warm-up takes 20 seconds, then tap a card.");
}

void loop() {
  keepWifiAlive();
  handlePir();
  handleCard();
}