// JoZoe RDKS 0.2 – OLED + CC1101 SPI ID + AP/STA WiFi + protected OTA + BLE status
// Passive TPMS reception and logging only. No RF transmissions or vehicle commands.
#include <Arduino.h>
#include "local_ap_secret.h"
#include <SPI.h>
#include <SD.h>
#include "JoRDKSSdBench.h"
#include <Wire.h>
#include <WiFi.h>
#include <WebServer.h>
#include <Preferences.h>
#include <ArduinoOTA.h>
#include <BLEDevice.h>
#include <BLEServer.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <ArduinoJson.h>
#include <rtl_433_ESP.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <cstring>
#include "JoRDKSFlightLog.h"
#include "JoRDKSPriority.h"
#include "JoRDKSMigration.h"
#if __has_include("local_rx12_migration.h")
#include "local_rx12_migration.h"
#include <mbedtls/sha256.h>
#endif


constexpr uint8_t PIN_OLED_SDA=10, PIN_OLED_SCL=0;
constexpr uint8_t PIN_CC_SCK=4, PIN_CC_MISO=5, PIN_CC_MOSI=6, PIN_CC_CS=7;
extern SPIClass newSPI; // same object as rtl_433_ESP / RadioLib
constexpr uint8_t PIN_SD_CS=20; // bench candidate; verify physical wiring first
static JoRDKSSdBench sdBench;
static bool sdEnabled=false; // loaded once; changes take effect after reboot
constexpr char AP_NAME[]="JoZoe-RDKS", AP_PASSWORD[]=JOZOE_AP_PASSWORD;
constexpr bool sameLiteral(const char* a,const char* b){
  return *a==*b&&(*a=='\0'||sameLiteral(a+1,b+1));
}
static_assert(sizeof(AP_PASSWORD)>=17 && sizeof(AP_PASSWORD)<=64,
              "Use a unique 16..63 character private AP password");
static_assert(!sameLiteral(AP_PASSWORD,"REPLACE_WITH_A_STRONG_UNIQUE_PASSWORD"),
              "Do not use the example AP password");
constexpr char BLE_SERVICE_UUID[]="bd0ff040-9644-42c6-921a-205c21f8b011";
constexpr char BLE_STATUS_UUID[]="bd0ff041-9644-42c6-921a-205c21f8b011";
Adafruit_SSD1306 oled(128,64,&Wire,-1);
WebServer web(80);
Preferences prefs;
BLECharacteristic* bleStatus=nullptr;
String homeSsid,homePass,otaPassword,formToken;
bool oledOK=false, apOK=false, ccOK=false, bleOK=false, otaRunning=false;
uint8_t ccPart=255, ccVersion=255;
bool restartPending=false;
uint32_t restartAt=0, redrawAt=0, bleAt=0, connectAt=0;
bool wifiAttempted=false;

// RX11: append-only flash flightlog; never auto-format on boot.
static JoRDKSFlightLog::Store flightStore("jrx12_sensor",JoRDKSPriority::kSensorSlots,JoRDKSPriority::kSensorSegment);
static JoRDKSFlightLog::Store diagStore("jrx12_diag",JoRDKSPriority::kDiagSlots,JoRDKSPriority::kDiagSegment);
static JoRDKSPriority::Gate sensorGate[]={JoRDKSPriority::Gate(JoRDKSPriority::kSensorIntervalMs),JoRDKSPriority::Gate(JoRDKSPriority::kSensorIntervalMs),JoRDKSPriority::Gate(JoRDKSPriority::kSensorIntervalMs),JoRDKSPriority::Gate(JoRDKSPriority::kSensorIntervalMs)};
static JoRDKSPriority::Gate rawGate(JoRDKSPriority::kRawIntervalMs), otherGate(JoRDKSPriority::kOtherIntervalMs);
static uint32_t rawLimited=0, otherLimited=0, sensorLimited=0, diagErrors=0, sensorInvalid=0, sensorHits[4]={};
static bool legacyBlocked=false, legacyExport=false;
static const char* migrationState="not_requested";
static void legacyPath(unsigned i,char* path,size_t n){
  snprintf(path,n,"/jrx11_%u.bin",i);
}
static File openLegacy(unsigned i){
  if(i>=4)return File();
  char path[32];legacyPath(i,path,sizeof(path));
  File f=SPIFFS.open(path,"r");
  if(f && f.isDirectory()){f.close();return File();}
  return f;
}
#ifdef JOZOE_RX12_VERIFIED_MIGRATION
static JoRDKSMigration::Check checkLegacy(unsigned i){
  char path[32];legacyPath(i,path,sizeof(path));
  if(!SPIFFS.exists(path))return JoRDKSMigration::Check::Missing;
  File f=openLegacy(i);
  if(!f || f.size()!=migrationSizes[i])return JoRDKSMigration::Check::Mismatch;
  mbedtls_sha256_context ctx;
  mbedtls_sha256_init(&ctx);
  int rc=mbedtls_sha256_starts(&ctx,0);
  uint8_t block[512],digest[32];
  size_t remaining=f.size();
  while(!rc && remaining){
    const size_t n=remaining<sizeof(block)?remaining:sizeof(block);
    if(f.readBytes(reinterpret_cast<char*>(block),n)!=n){rc=-1;break;}
    rc=mbedtls_sha256_update(&ctx,block,n);
    remaining-=n;
  }
  if(!rc)rc=mbedtls_sha256_finish(&ctx,digest);
  mbedtls_sha256_free(&ctx);f.close();
  if(rc || remaining || memcmp(digest,migrationHashes[i],32))return JoRDKSMigration::Check::Mismatch;
  return JoRDKSMigration::Check::Exact;
}
#endif
static bool initRX12(){
  if(!SPIFFS.begin(false,"/spiffs",4,"spiffs"))return false;
  bool hasLegacy=false, hasNew=false, unexpected=false;
  for(unsigned i=0;i<4;++i){
    char path[32];legacyPath(i,path,sizeof(path));
    if(SPIFFS.exists(path))hasLegacy=true;
  }
  legacyExport=hasLegacy;
  File root=SPIFFS.open("/","r");
  if(!root || !root.isDirectory())return false;
  for(File f=root.openNextFile();f;f=root.openNextFile()){
    const char* name=f.name();
    if(name && name[0]=='/')++name;
    bool ok=false;
    for(unsigned i=0;i<4;++i){
      char expected[32];legacyPath(i,expected,sizeof(expected));
      if(name && !strcmp(name,expected+1) && !f.isDirectory())ok=true;
    }
    for(unsigned i=0;i<5;++i){
      char expected[32];
      snprintf(expected,sizeof(expected),"jrx12_%s_%u.bin",i<3?"sensor":"diag",i<3?i:i-3);
      if(name && !strcmp(name,expected) && !f.isDirectory()){ok=true;hasNew=true;}
    }
    f.close();
    if(!ok){unexpected=true;break;}
  }
  root.close();
  if(unexpected || (hasLegacy && hasNew)){legacyBlocked=true;migrationState="inventory_blocked";return false;}
  if(SPIFFS.totalBytes()<JoRDKSPriority::kSensorSlots*JoRDKSPriority::kSensorSegment+
      JoRDKSPriority::kDiagSlots*JoRDKSPriority::kDiagSegment+16384){
    migrationState="capacity_blocked";return false;
  }
  if(hasLegacy){
#ifdef JOZOE_RX12_VERIFIED_MIGRATION
    auto result=JoRDKSMigration::migrate(checkLegacy,[](unsigned i){
      char path[32];legacyPath(i,path,sizeof(path));
      return SPIFFS.remove(path) && !SPIFFS.exists(path);
    });
    if(result!=JoRDKSMigration::Result::Done){
      legacyBlocked=true;migrationState="hash_or_remove_blocked";return false;
    }
    migrationState="verified_archived";legacyExport=false;
#else
    legacyBlocked=true;migrationState="read_only_legacy";return false;
#endif
  }
  uint32_t boot=esp_random(); if(!boot)boot=1;
  bool sensorOK=flightStore.begin(false,true,boot);
  // Diagnostic failure must not stop sensor acquisition.
  diagStore.begin(false,true,boot);
  return sensorOK;
}
static uint32_t flightDropped=0, pulseSkipped=0;
static constexpr size_t kPulseBytes=JoRDKSFlightLog::kMaxPayloadBytes;
struct PendingPulse {
  bool ready=false;
  uint16_t len=0;
  uint32_t atMs=0;
  uint8_t payload[kPulseBytes]{};
};
static PendingPulse pendingPulse;

#pragma pack(push, 1)
struct PulsePacketHeader {
  char tag[4]; // "PR01"
  uint16_t pulses;
  uint16_t encoding; // 1 = unsigned LEB128 of alternating pulse/gap samples
  uint32_t sampleRate;
  uint32_t durationUs;
  int16_t rssiDbm;
  uint16_t reserved;
  uint32_t shapeKey;
};
#pragma pack(pop)
static_assert(sizeof(PulsePacketHeader)==24, "Unexpected pulse header size");

static bool appendVarUInt(uint32_t value, uint8_t* out, size_t capacity,
                          size_t& cursor) {
  do {
    if(cursor>=capacity) return false;
    uint8_t b=(uint8_t)(value & 0x7FU);
    value >>= 7U;
    out[cursor++] = value ? (uint8_t)(b|0x80U) : b;
  } while(value);
  return true;
}

// Called only from rtl_433_ESP::loop(), NOT from an RF ISR. No flash writes here.
// Keep original integer sample counts to permit offline protocol redecoding.
extern "C" void jozoe_observe_full_raw(uint16_t count, const int* pulse,
     const int* gap, uint32_t sampleRate, int16_t rssi, uint32_t durationUs,
     uint32_t shapeKey) {
  if(!diagStore.ready() || !pulse || !gap) return;
  if(pendingPulse.ready || !rawGate.due(millis())) {++rawLimited;return;}
  if(count<17 || count>1200) {++pulseSkipped;return;}
  const uint32_t now=millis();
  static uint32_t recentKeys[32]{};
  static uint32_t recentAt[32]{};
  static uint8_t nextKey=0;
  for(unsigned i=0;i<32;++i) {
    if(recentKeys[i]==shapeKey && (uint32_t)(now-recentAt[i])<600000UL)
      return;
  }
  // The pinned CC1101 observer obtains pulse/gap durations from micros()
  // differences, not from an SDR sample clock. Zero in RX11 meant unset.
  const uint32_t rate=sampleRate?sampleRate:1000000UL;
  rawGate.accepted(now); // budget an attempt even if its payload is too large
  PulsePacketHeader hdr{{'P','R','0','1'},count,1,rate,durationUs,rssi,0,shapeKey};
  memcpy(pendingPulse.payload,&hdr,sizeof(hdr));
  size_t cursor=sizeof(hdr);
  for(uint16_t i=0;i<count;++i){
    if(pulse[i]<0 || gap[i]<0 ||
       !appendVarUInt((uint32_t)pulse[i],pendingPulse.payload,kPulseBytes,cursor) ||
       !appendVarUInt((uint32_t)gap[i],pendingPulse.payload,kPulseBytes,cursor)){
      ++pulseSkipped;
      return; // Reject whole signal, NEVER silently truncate it.
    }
  }
  if(cursor>JoRDKSPriority::kRawMax){++rawLimited;return;}
  pendingPulse.len=(uint16_t)cursor;
  pendingPulse.atMs=now;
  pendingPulse.ready=true;
  recentKeys[nextKey]=shapeKey;
  recentAt[nextKey]=now;
  nextKey=(nextKey+1)%32;
}


// Decoder callback runs in a separate task. Pass data to main loop by queue.
constexpr size_t RX_JSON_MAX=512;
struct RxFrame { char json[RX_JSON_MAX]; };
static QueueHandle_t rxQueue=nullptr;
static rtl_433_ESP rf;
static char decodeBuffer[1536];
static bool rfRunning=false, rfInitialized=false;
static bool otaUpdating=false, resumeRfAfterOta=false;
static uint32_t decodedTotal=0, tpmsTotal=0, renaultTotal=0, rxQueueDropped=0;
static uint32_t lastTpmsMillis=0;
static String recentTpms[5];
static uint8_t recentIndex=0, recentCount=0;

// Minimal RF fingerprints from actual nontrivial pulse trains, never sensor IDs.
struct RawEvent {
  uint32_t ms, durationUs, key;
  uint16_t pulses, meanOnUs, meanGapUs;
  int16_t rssi;
};
struct RawGroup {
  uint32_t key, count, lastMs;
  int16_t maxRssi;
};
static RawEvent recentRaw[12]{};
static RawGroup rawGroups[16]{};
static uint8_t rawNext=0, rawCount=0;
static uint32_t rawCaptured=0;

extern "C" void jozoe_observe_raw(uint16_t pulses, uint32_t durationUs,
    int16_t signalRssiDbm, uint16_t meanOnUs, uint16_t meanGapUs, uint32_t key) {
  // Called from rtl_433_ESP::loop() in the Arduino task, never from an ISR.
  const uint32_t now=millis();
  RawEvent& event=recentRaw[rawNext];
  event={now,durationUs,key,pulses,meanOnUs,meanGapUs,signalRssiDbm};
  rawNext=(rawNext+1)%12;
  if(rawCount<12) ++rawCount;
  ++rawCaptured;
  int slot=-1, freeSlot=-1, oldestSlot=0;
  uint32_t oldest=UINT32_MAX;
  for(int i=0;i<16;++i){
    if(rawGroups[i].count && rawGroups[i].key==key){slot=i;break;}
    if(!rawGroups[i].count && freeSlot<0) freeSlot=i;
    if(rawGroups[i].lastMs<oldest){oldest=rawGroups[i].lastMs;oldestSlot=i;}
  }
  if(slot<0) slot=freeSlot>=0?freeSlot:oldestSlot;
  RawGroup& g=rawGroups[slot];
  if(g.count==0 || g.key!=key) g={key,0,now,signalRssiDbm};
  ++g.count;
  g.lastMs=now;
  if(signalRssiDbm>g.maxRssi)g.maxRssi=signalRssiDbm;
}


static void onRfMessage(char* json) {
  if(!json || !rxQueue) return;
  size_t n=strnlen(json, RX_JSON_MAX);
  if(n==0 || n>=RX_JSON_MAX) return;
  RxFrame data{};
  memcpy(data.json,json,n);
  data.json[n]=0;
  if(xQueueSend(rxQueue,&data,0)!=pdTRUE) ++rxQueueDropped;
}
static void serviceRfQueue() {
  if(!rxQueue) return;
  RxFrame frame;
  for(int i=0;i<3 && xQueueReceive(rxQueue,&frame,0)==pdTRUE;i++){
    JsonDocument decoded;
    auto err=deserializeJson(decoded,frame.json);
    if(err) continue;
    ++decodedTotal;
    String model=decoded["model"] | "";
    // Decoder library has ONLY the 18 explicit FSK TPMS protocols.
    // Some brands omit JSON field "type", so do not require "TPMS" here.
    if(model.length()==0) continue;
    ++tpmsTotal;
    if(model.indexOf("Renault")>=0) ++renaultTotal;
    lastTpmsMillis=millis();
    recentTpms[recentIndex]=String(frame.json);
    recentIndex=(recentIndex+1)%5;
    if(recentCount<5) ++recentCount;
    const int sensor=JoRDKSPriority::known(model.c_str(),decoded["id"] | "");
    const uint32_t now=millis();
    if(sensor>=0) {
      ++sensorHits[sensor];
      JoRDKSPriority::Sample sample{};
      if(!JoRDKSPriority::makeSample(sensor,decoded["pressure_kPa"] | NAN,
           decoded["temperature_C"] | NAN,decoded["rssi"] | NAN,decoded["flags"] | "",sample)) {
        ++sensorInvalid;
      } else if(!sensorGate[sensor].due(now)) ++sensorLimited;
      else if(flightStore.ready()){
        if(flightStore.append(JoRDKSFlightLog::Type::PrioritySample,&sample,sizeof(sample),now))
          { sensorGate[sensor].accepted(now); sdBench.append(flightStore.bootId(),sample,now); }
        else ++flightDropped;
      }
    } else if(diagStore.ready()) {
      // Preserve bounded samples of other labels; do not identify them as own wheels.
      if(!otherGate.due(now)) ++otherLimited;
      else if(diagStore.append(JoRDKSFlightLog::Type::Decoded,frame.json,strlen(frame.json),now))
        otherGate.accepted(now);
      else ++diagErrors;
    }
    // Only print CRC-checked frames as returned by the library, never fabricate a sensor ID.
    Serial.print(F("TPMS_DECODED: ")); Serial.println(frame.json);
  }
}
static String rxJson() {
  String data=R"JSON({"frequency_mhz":433.92,"modulation":"FSK","receiver_started":)JSON";
  data+=(rfRunning?"true":"false");
  data+=R"JSON(,"decoded_messages_total":)JSON"+String(decodedTotal);
  data+=R"JSON(,"tpms_messages_total":)JSON"+String(tpmsTotal);
  data+=R"JSON(,"renault_messages_total":)JSON"+String(renaultTotal);
  data+=R"JSON(,"decoder_protocols":18,"supported_mode":"433.92MHz_FSK_only")JSON";
  data+=R"JSON(,"queue_drops":)JSON"+String(rxQueueDropped);
  // Diagnostic data from rtl_433_ESP v0.5.1; counts reset after batches of 100.
  data+=R"JSON(,"rssi_dbm":)JSON"+String(rfRunning?rtl_433_ESP::currentRssi:0);
  data+=R"JSON(,"rssi_average_dbm":)JSON"+String(rfRunning?rtl_433_ESP::averageRssi:0);
  data+=R"JSON(,"rssi_trigger_dbm":)JSON"+String(rfRunning?rtl_433_ESP::rssiThreshold:0);
  data+=R"JSON(,"raw_signal_count_window":)JSON"+String(rfRunning?rtl_433_ESP::totalSignals:0);
  data+=R"JSON(,"unparsed_signal_count_window":)JSON"+String(rfRunning?rtl_433_ESP::unparsedSignals:0);
  data+=R"JSON(,"ignored_signal_count_window":)JSON"+String(rfRunning?rtl_433_ESP::ignoredSignals:0);
  data+=R"JSON(,"tpms_messages":[)JSON";
  for(unsigned int i=0;i<recentCount;++i){
    unsigned int index=(recentIndex+5-recentCount+i)%5;
    if(i) data+=",";
    data+=recentTpms[index];
  }
  data+="]}";
  return data;
}
static String rawPatternsJson(){
  // Labels are cautious: shape group != decoded packet or device identity.
  String s=R"JSON({"kind":"passive_rf_pattern_diagnostics","frequency_mhz":433.92,
"note":"Pulse patterns are not verified TPMS data or sensor IDs",
"accepted_trains_total":)JSON";
  s+=String(rawCaptured);
  s+=R"JSON(,"uptime_ms":)JSON"+String(millis());
  s+=R"JSON(,"groups":[)JSON";
  bool first=true;
  for(const RawGroup& g:rawGroups){
    if(g.count==0)continue;
    if(!first)s+=",";
    first=false;
    s+=R"JSON({"key":")JSON"+String(g.key,HEX);
    s+=R"JSON(","count":)JSON"+String(g.count);
    s+=R"JSON(,"max_rssi_dbm":)JSON"+String(g.maxRssi);
    s+=R"JSON(,"last_ms":)JSON"+String(g.lastMs)+"}";
  }
  s+=R"JSON(],"recent":[)JSON";
  for(int i=0;i<rawCount;++i){
    const int n=(rawNext+12-rawCount+i)%12;
    const RawEvent& e=recentRaw[n];
    if(i)s+=",";
    s+=R"JSON({"at_ms":)JSON"+String(e.ms);
    s+=R"JSON(,"duration_us":)JSON"+String(e.durationUs);
    s+=R"JSON(,"pulses":)JSON"+String(e.pulses);
    s+=R"JSON(,"avg_on_us":)JSON"+String(e.meanOnUs);
    s+=R"JSON(,"avg_gap_us":)JSON"+String(e.meanGapUs);
    s+=R"JSON(,"rssi_dbm":)JSON"+String(e.rssi);
    s+=R"JSON(,"shape_key":")JSON"+String(e.key,HEX)+"\"}";
  }
  s+="]}";
  return s;
}
static void startRf(){
  if(!ccOK){Serial.println(F("RF skipped: CC1101 not found"));return;}
  if(rfRunning || otaUpdating) return;
  if(rfInitialized){
    rtl_433_ESP::enableReceiver();
  } else {
    rxQueue=xQueueCreate(3,sizeof(RxFrame));
    if(!rxQueue){Serial.println(F("RF skipped: queue allocation failed"));return;}
    if(!sdEnabled) SPI.end(); // RX12 diagnostic release; RadioLib owns RF SPI.
    rf.setCallback(onRfMessage,decodeBuffer,sizeof(decodeBuffer));
    rtl_433_ESP::initReceiver(3,433.92f);
    // Explicitly arm GPIO interrupt and RSSI receiver loop (required by upstream example).
    rtl_433_ESP::enableReceiver();
    rfInitialized=true;
  }
  rfRunning=true;
  Serial.printf("RF_STARTED passive FSK 433.92; heap=%lu\\n", (unsigned long)ESP.getFreeHeap());
}
static void stopRf(){
  resumeRfAfterOta=false;
  if(rfInitialized) rtl_433_ESP::disableReceiver();
  rfRunning=false;
  Serial.printf("RF_STOPPED; heap=%lu\\n", (unsigned long)ESP.getFreeHeap());
}

uint8_t readCCReg(uint8_t address){
  SPIClass& bus=sdEnabled?newSPI:SPI;
  bus.beginTransaction(SPISettings(1000000,MSBFIRST,SPI_MODE0));
  digitalWrite(PIN_CC_CS,LOW);
  uint32_t began=micros();
  while(digitalRead(PIN_CC_MISO)==HIGH && (micros()-began)<2000) { delayMicroseconds(5); }
  if(digitalRead(PIN_CC_MISO)==HIGH){
    digitalWrite(PIN_CC_CS,HIGH);
    bus.endTransaction();
    return 0xFF;
  }
  bus.transfer(address | 0xC0); // status registers: read + burst bit
  uint8_t value=bus.transfer(0);
  digitalWrite(PIN_CC_CS,HIGH);
  bus.endTransaction();
  return value;
}
void checkCC(){
  pinMode(PIN_CC_CS,OUTPUT);
  digitalWrite(PIN_CC_CS,HIGH);
  pinMode(PIN_CC_MISO,INPUT_PULLUP);
  if(sdEnabled){
    pinMode(PIN_SD_CS,OUTPUT);
    digitalWrite(PIN_SD_CS,HIGH);
    if(!newSPI.begin(PIN_CC_SCK,PIN_CC_MISO,PIN_CC_MOSI,PIN_CC_CS))return;
    // Opt-in bench mode only. No format, hot-swap or automatic retry.
    sdBench.mount(PIN_SD_CS,newSPI);
  } else {
    SPI.begin(PIN_CC_SCK,PIN_CC_MISO,PIN_CC_MOSI,PIN_CC_CS);
  }
  delay(30);
  ccPart=readCCReg(0x30);
  ccVersion=readCCReg(0x31);
  ccOK=(ccPart==0x00 && ccVersion!=0 && ccVersion!=0xFF);
  Serial.printf("CC1101: %s part=0x%02X version=0x%02X\n",ccOK?"OK":"NOT DETECTED",ccPart,ccVersion);
}
String statusCompact(){
  return String("OLED:")+(oledOK?"1":"0")+" CC:"+(ccOK?"1":"0")+" W:"+(WiFi.status()==WL_CONNECTED?"1":"0");
}
String jsonStatus(){
  String s="{\"name\":\"JoZoe-RDKS\",\"mode\":\"passive-rx-debug\",\"rf_enabled\":";
  s+=(rfRunning?"true":"false");
  s+=",\"rx_decoded_total\":"+String(decodedTotal);
  s+=",\"rx_renault_total\":"+String(renaultTotal);
  s+=",\"rx_tpms_total\":"+String(tpmsTotal);
  s+=",\"decoder_protocols\":18";
  s+=",\"pattern_trains_total\":"+String(rawCaptured);
  s+=",\"rx_queue_drops\":"+String(rxQueueDropped);
  s+=",\"sd_enabled\":"+String(sdEnabled?"true":"false");
  s+=sdBench.status();
  s+=",\"flightlog_ready\":"+String(flightStore.ready()?"true":"false");
  s+=",\"flightlog_bytes\":"+String(flightStore.ready()?flightStore.totalBytes():0);
  s+=",\"flightlog_generation\":"+String(flightStore.generation());
  s+=",\"flightlog_begin_stage\":"+String(flightStore.beginStage());
  s+=",\"flightlog_diag_ready\":"+String(diagStore.ready()?"true":"false");
  s+=",\"flightlog_diag_bytes\":"+String(diagStore.totalBytes());
  s+=",\"flightlog_diag_generation\":"+String(diagStore.generation());
  s+=",\"flightlog_legacy_blocked\":"+String(legacyBlocked?"true":"false");
  s+=",\"flightlog_migration\":\""+String(migrationState)+"\"";
  s+=",\"flightlog_fs_total\":"+String(SPIFFS.totalBytes());
  s+=",\"flightlog_fs_used\":"+String(SPIFFS.usedBytes());
  s+=",\"flightlog_raw_limited\":"+String(rawLimited);
  s+=",\"flightlog_other_limited\":"+String(otherLimited);
  s+=",\"flightlog_sensor_limited\":"+String(sensorLimited);
  s+=",\"flightlog_sensor_invalid\":"+String(sensorInvalid);
  s+=",\"flightlog_diag_errors\":"+String(diagErrors);
  s+=",\"flightlog_sensor_hits\":["+String(sensorHits[0])+","+String(sensorHits[1])+","+String(sensorHits[2])+","+String(sensorHits[3])+"]";

  s+=",\"flightlog_records_boot\":"+String(flightStore.recordsThisBoot());
  s+=",\"flightlog_write_errors\":"+String(flightDropped);
  s+=",\"flightlog_raw_skipped\":"+String(pulseSkipped);
  s+=",\"heap_free_bytes\":"+String(ESP.getFreeHeap());
  s+=",\"oled_ok\":"+String(oledOK?"true":"false");
  s+=",\"cc1101_ok\":"+String(ccOK?"true":"false");
  s+=",\"cc_part\":"+String(ccPart);
  s+=",\"cc_version\":"+String(ccVersion);
  s+=",\"ble_ok\":"+String(bleOK?"true":"false");
  s+=",\"ap_ok\":"+String(apOK?"true":"false");
  s+=",\"station_connected\":"+String(WiFi.status()==WL_CONNECTED?"true":"false");
  s+=",\"station_ip\":\""+String(WiFi.status()==WL_CONNECTED?WiFi.localIP().toString():"")+"\"";
  s+=",\"ota_ready\":"+String(otaRunning && WiFi.status()==WL_CONNECTED?"true":"false");
#ifdef JOZOE_RX12_VERIFIED_MIGRATION
  s+=",\"ota_test_id\":\"OTA-20261202-RX12-MIGRATION\"";
#else
  s+=",\"ota_test_id\":\"RX13-PUBLIC-SOURCE-CANDIDATE\"";
#endif
  s+=",\"uptime_seconds\":"+String(millis()/1000)+"}";
  return s;
}
void drawScreen(){
  if(!oledOK) return;
  oled.clearDisplay(); oled.setTextColor(SSD1306_WHITE);
  oled.setTextSize(1); oled.setCursor(0,0);
  oled.println(F("JoZoe RDKS RX13"));
  oled.println(F("---------------------"));
  oled.print(F("OLED: OK   CC: ")); oled.println(ccOK?"OK":"FEHLT");
  oled.print(F("BLE: ")); oled.println(bleOK?"OK":"PAUSE");
  oled.print(F("Heim-WLAN: ")); oled.println(WiFi.status()==WL_CONNECTED?"OK":"AUS");
  oled.print(F("OTA: ")); oled.println(otaRunning?"BEREIT":"AUS");
  oled.print(F("RF: ")); oled.print(rfRunning?"FSK":"AUS");
  oled.print(F(" TPMS:")); oled.println(tpmsTotal);
  oled.display();
}
void startBLE(){
  if(!BLEDevice::init("JoZoe RDKS")) { Serial.println(F("BLE init failed")); return; }
  BLEServer* server=BLEDevice::createServer();
  BLEService* service=server->createService(BLE_SERVICE_UUID);
  bleStatus=service->createCharacteristic(BLE_STATUS_UUID,
                   BLECharacteristic::PROPERTY_READ | BLECharacteristic::PROPERTY_NOTIFY);
  bleStatus->setValue(statusCompact());
  service->start();
  BLEAdvertising* advertising=BLEDevice::getAdvertising();
  advertising->addServiceUUID(BLE_SERVICE_UUID);
  advertising->start();
  bleOK=true;
  Serial.println(F("BLE advertisement: JoZoe RDKS"));
}
void beginStation(){
  if(homeSsid.length()==0) return;
  WiFi.begin(homeSsid.c_str(),homePass.c_str());
  wifiAttempted=true;
  connectAt=millis();
  Serial.println(F("Connecting to saved home WiFi (SSID and password not logged)"));
}
void beginOTA(){
  if(otaRunning || otaPassword.length()<16 || WiFi.status()!=WL_CONNECTED) return;
  ArduinoOTA.setHostname("jozoe-rdks");
  ArduinoOTA.setPassword(otaPassword.c_str());
  ArduinoOTA.onStart([](){
    otaUpdating=true;
    resumeRfAfterOta=rfRunning;
    if(rfRunning){rtl_433_ESP::disableReceiver();rfRunning=false;}
    Serial.println(F("OTA update started; receiver paused"));
  });
  ArduinoOTA.onEnd([](){resumeRfAfterOta=false;Serial.println(F("OTA update done"));});
  ArduinoOTA.onError([](ota_error_t code){
    Serial.printf("OTA error %u\n", (unsigned)code);
    if(otaUpdating){
      otaUpdating=false;
      const bool resume=resumeRfAfterOta;
      resumeRfAfterOta=false;
      if(resume) startRf();
    }
  });
  ArduinoOTA.begin();
  otaRunning=true;
  Serial.println(F("Protected OTA armed on connected WiFi"));
}
bool fromPrivateAP(){
  // Administrative settings are not exposed on the household WLAN interface.
  return web.client().localIP()==WiFi.softAPIP();
}
void sendNoStore(int code,const char* type,const String& body){
  web.sendHeader("Cache-Control","no-store");
  web.send(code,type,body);
}

void sendHome(){
  String html=R"HTML(<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>JoZoe RDKS</title><style>
body{background:#0b1522;color:#ecf4ff;font:16px system-ui;max-width:720px;margin:30px auto;padding:16px}
section{background:#162638;border:1px solid #2d4056;border-radius:17px;padding:21px;margin:15px 0}
h1{font-size:1.6rem;margin:8px 0}p{line-height:1.5}a{color:#88d7ff}
small{color:#acc4d5}code{white-space:pre-wrap}
</style><h1>JoZoe RDKS</h1>
<section><h2>Markenoffener RDKS-Empfang RX13</h2><p>Passiver Empfang auf 433,92 MHz FSK, 18 RDKS-Protokolle. Keine Fahrzeugbefehle. Andere Frequenzen und OOK sind derzeit nicht aktiv.</p>
<p><a href="/live">Live-Anzeige oeffnen</a> | <a href="/status">Geraetestatus (JSON)</a> | <a href="/rx">Empfangsdaten (JSON)</a> | <a href="/patterns">Unbekannte Funksignale</a></p>
<p><small>Bluetooth ist waehrend des RX-Tests aus Speicherschutzgruenden pausiert. WLAN/OTA bleiben aktiv.</small></p></section>)HTML";
  if(fromPrivateAP()){
    html+=R"HTML(<section><h2>Heimnetz und Updates einrichten</h2>
<p>Nur über den WLAN-Hotspot JoZoe-RDKS erreichbar. Das Haus-WLAN muss 2,4 GHz unterstützen.</p>
<form action="/setup" method="post">
<label>Haus-WLAN-Name (SSID)<br><input name="ssid" maxlength="32" autocomplete="off"></label><br><br>
<label>Haus-WLAN-Passwort<br><input name="wifipass" type="password" minlength="8" maxlength="63" autocomplete="off"></label><br><br>
<label>Neues OTA-Passwort (mindestens 16 Zeichen)<br><input name="otapass" type="password" minlength="16" maxlength="80" autocomplete="new-password"></label>
<p><small>Leere Felder behalten die bisherigen Einstellungen. Passwoerter werden nicht angezeigt.</small></p>
<input type="hidden" name="token" value=")HTML";
    html+=formToken;
    html+=R"HTML("><button type="submit">Einstellungen speichern</button>
</form><p><small>Nach dem Speichern startet das Geraet neu. OTA-Updates sind nur im Heimnetz mit eigenem Passwort aktiv.</small></p></section>)HTML";
  }
  html+="<section><h2>Speicher</h2><p>Interner RX12-Speicher bleibt aktiv. SD: "+String(sdEnabled?"eingeschaltet (Kartenzustand im Geraetestatus)":"ausgeschaltet")+".</p>";
  if(fromPrivateAP()){
    html+=R"HTML(<p>SD ist optional. Der Betrieb mit Karte ist noch nicht physisch geprueft. Vor Aktivierung CS-Pin GPIO20, 3,3-V-Versorgung und Verdrahtung pruefen; Umbau nur stromlos.</p><form action="/setup-sd" method="post"><label>SD-Modus nach Neustart <select name="sd_mode">)HTML";
    html+="<option value='0'"+String(sdEnabled?"":" selected")+">Aus (Normalbetrieb ohne SD)</option>";
    html+="<option value='1'"+String(sdEnabled?" selected":"")+">Ein (ungepruefter SD-Benchbetrieb)</option>";
    html+=R"HTML(</select></label><input type="hidden" name="token" value=")HTML";
    html+=formToken;
    html+=R"HTML("><button type="submit">SD-Modus speichern und neu starten</button></form>)HTML";
  }
  html+="</section>";
  if(legacyBlocked) html+="<section>RX11-Dateien vorhanden. Migration gesperrt; keine Daten geloescht.</section>";
  html+=R"HTML(<section><small>USB bleibt als Wiederherstellungsweg; OTA-Updates sind passwortgeschuetzt. Die empfangenen Sensordaten sind im lokalen WLAN lesbar.</small></section></html>)HTML";
  sendNoStore(200,"text/html; charset=utf-8",html);
}
void saveSettings(){
  if(!fromPrivateAP()){sendNoStore(403,"text/plain","Einstellungen nur ueber den JoZoe-Hotspot");return;}
  if(web.arg("token")!=formToken){sendNoStore(403,"text/plain","Token ungueltig");return;}
  String ssid=web.arg("ssid"),pass=web.arg("wifipass"),ota=web.arg("otapass");
  ssid.trim();
  const bool changeWifi=ssid.length()>0, changeOta=ota.length()>0;
  if(changeWifi){
    if(ssid.length()>32 || pass.length()<8 || pass.length()>63){
      sendNoStore(400,"text/plain","Haus-WLAN: SSID max. 32 Zeichen; Passwort 8 bis 63 Zeichen.");
      return;
    }
  } else if(pass.length()){
    sendNoStore(400,"text/plain","Bitte WLAN-Name mit angeben.");
    return;
  }
  if(changeOta){
    if(ota.length()<16 || ota.length()>80){
      sendNoStore(400,"text/plain","OTA-Passwort muss 16 bis 80 Zeichen haben.");
      return;
    }
  }
  if(!changeWifi && !changeOta){
    sendNoStore(400,"text/plain","Keine neuen Einstellungen eingegeben.");
    return;
  }
  // Validate the entire request before any write. Preferences writes are
  // separate commits; a storage failure must not report success or reboot.
  if((changeWifi && (prefs.putString("wifi_ssid",ssid)!=ssid.length() ||
                      prefs.putString("wifi_pass",pass)!=pass.length())) ||
     (changeOta && prefs.putString("ota_pass",ota)!=ota.length())){
    sendNoStore(500,"text/plain","Einstellungen nicht vollstaendig gespeichert; bitte erneut speichern.");
    return;
  }
  sendNoStore(200,"text/html; charset=utf-8",
    "<html lang='de'><meta name='viewport' content='width=device-width'><h2>Gespeichert</h2><p>JoZoe startet jetzt neu. Bitte wieder mit dem Hotspot verbinden.</p></html>");
  restartPending=true;
  restartAt=millis();
}
void loadSdSetting(){
  // Only the explicit value 1 enables hardware; missing/invalid data stays off.
  sdEnabled=prefs.getUChar("sd_mode",0)==1;
}
void saveSdSettings(){
  if(!fromPrivateAP()){sendNoStore(403,"text/plain","Einstellungen nur ueber den JoZoe-Hotspot");return;}
  if(web.arg("token")!=formToken){sendNoStore(403,"text/plain","Token ungueltig");return;}
  String mode=web.arg("sd_mode");
  if(mode!="0" && mode!="1"){sendNoStore(400,"text/plain","SD-Modus muss 0 oder 1 sein.");return;}
  if(prefs.putUChar("sd_mode",mode=="1"?1:0)!=1){
    sendNoStore(500,"text/plain","SD-Einstellung konnte nicht gespeichert werden.");return;
  }
  // Do not change sdEnabled or any bus state while RF is running.
  sendNoStore(200,"text/plain","SD-Modus gespeichert. JoZoe startet jetzt neu.");
  restartPending=true;
  restartAt=millis();
}
void setup(){
  Serial.begin(115200);
  delay(700);
  Serial.println(F("JoZoe RDKS 0.2 – diagnostic; no RF transmit; no vehicle access"));
  Wire.begin(PIN_OLED_SDA,PIN_OLED_SCL);
  Wire.setClock(100000);
  Wire.beginTransmission(0x3C);
  if(Wire.endTransmission()==0)
    oledOK=oled.begin(SSD1306_SWITCHCAPVCC,0x3C,false,false);
  Serial.println(oledOK?F("OLED: OK"):F("OLED: NOT DETECTED"));
  prefs.begin("jozoe",false);
  loadSdSetting();
  checkCC();
  homeSsid=prefs.getString("wifi_ssid","");
  homePass=prefs.getString("wifi_pass","");
  otaPassword=prefs.getString("ota_pass","");
  formToken=String(esp_random(),HEX)+String(esp_random(),HEX);
  WiFi.onEvent([](WiFiEvent_t event, WiFiEventInfo_t info) {
    if(event==ARDUINO_EVENT_WIFI_STA_DISCONNECTED) {
      Serial.printf("WIFI_DISCONNECT_REASON=%u\n", (unsigned)info.wifi_sta_disconnected.reason);
    } else if(event==ARDUINO_EVENT_WIFI_STA_GOT_IP) {
      Serial.print("WIFI_GOT_IP="); Serial.println(WiFi.localIP());
    }
  });
  WiFi.mode(WIFI_AP_STA);
  apOK=WiFi.softAP(AP_NAME,AP_PASSWORD,6,false,2);
  Serial.print(F("AP started: ")); Serial.println(apOK?"YES":"NO");
  Serial.print(F("AP address: ")); Serial.println(WiFi.softAPIP());
  beginStation();
  // Existing SPIFFS is mounted without formatting on failure.
  bool mounted=initRX12();
  Serial.printf("FLIGHTLOG_MOUNT=%s\\n", mounted?"OK":"NEEDS_PROVISION");
  web.on("/",HTTP_GET,sendHome);
  web.on("/setup-sd",HTTP_POST,saveSdSettings);
  web.on("/status",HTTP_GET,[](){sendNoStore(200,"application/json; charset=utf-8",jsonStatus());});
  web.on("/rx",HTTP_GET,[](){sendNoStore(200,"application/json; charset=utf-8",rxJson());});
  web.on("/signals",HTTP_GET,[](){sendNoStore(200,"application/json; charset=utf-8",rawPatternsJson());});
  // Read-only LAN export. Segment files are never removed by downloading.
  web.on("/flightlog/manifest",HTTP_GET,[](){
    if(!legacyExport && !flightStore.ready() && !diagStore.ready()){sendNoStore(503,"application/json","{\"error\":\"not_initialized\"}");return;}
    String s=legacyExport?"{\"format\":\"jrx11-v1\",\"slots\":[":"{\"format\":\"jrx12-v1\",\"slots\":[";
    bool first=true;
    for(int i=0;i<(legacyExport?4:5);++i){
      auto& store=i<3?flightStore:diagStore;
      int local=i<3?i:i-3;
      File f=legacyExport?openLegacy(i):store.openSlot(local);
      if(!f)continue;
      JoRDKSFlightLog::SegmentHeader h{};
      bool ok=f.size()>=sizeof(h) &&
           f.readBytes(reinterpret_cast<char*>(&h),sizeof(h))==sizeof(h) &&
           h.magic==JoRDKSFlightLog::kSegmentMagic &&
           h.crc32==JoRDKSFlightLog::crc32(reinterpret_cast<const uint8_t*>(&h),8u);
      size_t n=f.size();
      f.close();
      if(!ok)continue;
      if(!first)s+=",";
      first=false;
      s+="{\"slot\":"+String(i)+",\"generation\":"+String(h.generation)+",\"size\":"+String(n)+"}";
    }
    s+="],\"boot_id\":\""+String(flightStore.bootId(),HEX)+"\"";
    s+=",\"uptime_ms\":"+String(millis())+"}";
    sendNoStore(200,"application/json",s);
  });
  web.on("/flightlog/slot",HTTP_GET,[](){
    String arg=web.arg("i");
    if(arg.length()!=1 || arg[0]<'0' || arg[0]>'4') {
      sendNoStore(400,"text/plain","slot must be 0..4");return;
    }
    // Demand the version and size from the manifest. This makes a download
    // a fixed, complete snapshot even if this segment grows between GETs.
    String gen=web.arg("generation");
    String len=web.arg("size");
    uint8_t i=(uint8_t)(arg[0]-'0');
    File f=legacyExport?openLegacy(i):(i<3?flightStore.openSlot(i):diagStore.openSlot(i-3));
    if(!f){sendNoStore(404,"text/plain","slot unavailable");return;}
    JoRDKSFlightLog::SegmentHeader hdr{};
    const bool valid=f.size()>=sizeof(hdr) &&
        f.readBytes(reinterpret_cast<char*>(&hdr),sizeof(hdr))==sizeof(hdr) &&
        hdr.magic==JoRDKSFlightLog::kSegmentMagic &&
        hdr.crc32==JoRDKSFlightLog::crc32(
            reinterpret_cast<const uint8_t*>(&hdr),8u);
    const size_t want=static_cast<size_t>(len.toInt());
    if(!valid || gen!=String(hdr.generation) ||
       len!=String(want) || want<sizeof(hdr) || want>65536u ||
       want>f.size()) {
      f.close();
      sendNoStore(409,"text/plain","segment changed; fetch manifest again");
      return;
    }
    if(!f.seek(0)) {
      f.close();sendNoStore(500,"text/plain","unable to seek");return;
    }
    web.sendHeader("Cache-Control","no-store");
    web.setContentLength(want);
    web.send(200,"application/octet-stream","");
    auto client=web.client();
    uint8_t block[512];
    size_t remaining=want;
    while(remaining) {
      const size_t take=remaining<sizeof(block)?remaining:sizeof(block);
      if(f.readBytes(reinterpret_cast<char*>(block),take)!=take ||
         client.write(block,take)!=take) break;
      remaining-=take;
    }
    f.close();
  });
  web.on("/flightlog/provision",HTTP_POST,[](){
    sendNoStore(423,"text/plain","RX12 migration requires verified archive; no format endpoint");
  });
  web.on("/patterns",HTTP_GET,[](){
    web.send(200,"text/html; charset=utf-8",R"PATTERN(<!doctype html><html lang="de"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>JoZoe Funk-Fingerabdruecke</title>
<style>
body{background:#0b1522;color:#eaf2ff;font:15px system-ui;max-width:920px;margin:20px auto;padding:12px}
a{color:#8ad6ff}h1{font-size:1.5rem}
.card{background:#17293d;border:1px solid #31455b;border-radius:14px;padding:18px;margin:12px 0}
.muted{color:#a7bccd}table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;border-bottom:1px solid #3a4d5d;padding:9px}
code{font:12px monospace;color:#a7e4ff}button{background:#235372;color:#fff;padding:10px;border:0;border-radius:8px}
</style>
<h1>JoZoe RX8 – Unbekannte Funksignale</h1>
<p><a href="/live">RDKS Live</a> · <a href="/signals">JSON-Messdaten</a></p>
<div class="card"><b id="summary">Lese Funksignale ...</b>
<p class="muted">Die Musterkennung beschreibt nur eine ungefaehre Pulsform. Sie identifiziert weder Marke noch Sensor-ID. Auch Stoerimpulse koennen erscheinen.</p></div>
<div class="card"><h2>Wiederkehrende Muster</h2><table><thead><tr><th>Muster</th><th>Anzahl</th><th>Staerkstes Signal</th><th>Letztes Auftreten</th></tr></thead><tbody id="groups"></tbody></table></div>
<div class="card"><h2>Letzte laengeren Signalfolgen</h2><table><thead><tr><th>Signalstaerke</th><th>Dauer</th><th>Impulse</th><th>Ø An/Aus</th><th>Muster</th></tr></thead><tbody id="events"></tbody></table></div>
<script>
const groupBody=document.getElementById('groups'), eventBody=document.getElementById('events'), sum=document.getElementById('summary');
function row(tbody,values) {const tr=document.createElement('tr');for(const v of values){const td=document.createElement('td');td.textContent=String(v);tr.appendChild(td)}tbody.appendChild(tr)}
async function tick(){
 try{
  const r=await fetch('/signals',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);
  const s=await r.json();
  sum.textContent='Auswertbare Rohsignalfolgen seit Neustart: '+s.accepted_trains_total;
  groupBody.replaceChildren();eventBody.replaceChildren();
  for(const g of [...s.groups].sort((a,b)=>b.count-a.count)){
    row(groupBody,[g.key,g.count,g.max_rssi_dbm+' dBm',Math.round((s.uptime_ms-g.last_ms)/1000)+' s her']);
  }
  for(const e of [...s.recent].reverse()){
    row(eventBody,[e.rssi_dbm+' dBm',(e.duration_us/1000).toFixed(1)+' ms',e.pulses,
      e.avg_on_us+' / '+e.avg_gap_us+' µs',e.shape_key]);
  }
  if(!s.recent.length)row(eventBody,['Noch keine passenden laengeren Signalfolgen.','','','','']);
 }catch(e){sum.textContent='Abfrage fehlgeschlagen: '+e.message}
}
tick();setInterval(tick,2500);
</script></html>)PATTERN");
  });
  web.on("/live",HTTP_GET,[](){web.send(200,"text/html; charset=utf-8",R"JOZOE(<!doctype html>
<html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>JoZoe - RDKS Live</title><style>
:root{color-scheme:dark}
body{font:16px system-ui;margin:0;padding:20px;background:#0b1421;color:#e8f2ff;max-width:850px;margin-inline:auto}
a{color:#8ddcff}h1{font-size:1.7rem}.muted{color:#9fb2c7}
.box{background:#16263a;border:1px solid #31465e;border-radius:16px;padding:18px;margin:14px 0}
#entries{display:grid;gap:10px}
.item{background:#1d344c;border-radius:12px;padding:14px}
strong{font-weight:650}#state{font-weight:600}.up{color:#a3ecbc}.down{color:#ffc17d}
</style><h1>JoZoe RDKS <small class="muted">RX8 · FSK Multi</small></h1>
<p><a href="/">Zurueck zur Uebersicht</a></p>
<div class="box"><div id="state">Verbinde...</div><p id="summary" class="muted">433,92 MHz / FSK</p></div>
<div class="box"><h2>Erkannte RDKS-Sensoren aller unterstuetzten Marken</h2><div id="entries"><p class="muted">Noch keine Telegramme empfangen.</p></div></div>
<p class="muted">Nur tatsaechlich dekodierte RDKS-Telegramme. Modellname ist das erkannte Protokoll, nicht zwingend die Automarke. Keine Fahrzeugprogrammierung.
Stehende Raeder senden unter Umstaenden laengere Zeit nicht.</p>
<script>
const state=document.getElementById('state'),sum=document.getElementById('summary'),entries=document.getElementById('entries');
function p(parent,label,value){const node=document.createElement('p');node.textContent=label+value;parent.appendChild(node);}
async function update(){
  try{
    const r=await fetch('/rx',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);
    const d=await r.json();
    state.textContent=d.receiver_started?'Empfaenger aktiv':'Empfaenger pausiert';
    state.className=d.receiver_started?'up':'down';
    sum.textContent='433,92 MHz FSK | RSSI: '+d.rssi_dbm+' dBm | Ausloeseschwelle: '+d.rssi_trigger_dbm+
    ' dBm | Rohsignale (kurzes Fenster): '+d.raw_signal_count_window+
    ' | Nicht dekodierbar: '+d.unparsed_signal_count_window+
    ' | Dekodierte RDKS: '+d.tpms_messages_total+
    ' | Pufferverluste: '+d.queue_drops;
    entries.replaceChildren();
    if(!d.tpms_messages?.length){p(entries,'','Noch keine Telegramme empfangen.');return}
    for(const t of [...d.tpms_messages].reverse()){
      const item=document.createElement('div');item.className='item';
      const title=document.createElement('strong');title.textContent=(t.model||'RDKS')+' / Sensor '+String(t.id??t.sensor_id??'?');item.appendChild(title);
      const pressure=t.pressure_kPa!=null
        ?t.pressure_kPa+' kPa'
        :(t.pressure_PSI!=null?t.pressure_PSI+' PSI'
          :(t.pressure_bar!=null?t.pressure_bar+' bar':'nicht vorhanden'));
      p(item,'Druck: ',pressure);
      p(item,'Temperatur: ',t.temperature_C==null?'nicht vorhanden':t.temperature_C+' °C');
      entries.appendChild(item);
    }
  }catch(e){state.textContent='Verbindung unterbrochen: '+e.message;state.className='down'}
}
update();setInterval(update,2500);
</script></html>)JOZOE");});
  web.on("/setup",HTTP_POST,saveSettings);
  web.onNotFound([](){sendNoStore(404,"text/plain","Not found");});
  web.begin();
  // BLE intentionally deferred during receiver RAM isolation.
  // The previous combined BLE+WiFi+RF test dropped from 45k to below 2k heap.
  Serial.printf("BLE_DEFERRED_FOR_RF_MEMORY; free_heap=%lu\n",(unsigned long)ESP.getFreeHeap());
  // Validated RX3: ~107 kB heap and HTTP 200 while RF active (BLE paused).
  startRf();
  drawScreen(); // One initial OLED update. Quiet afterward unless actual state changes.
}
void loop(){
  web.handleClient();
  serviceRfQueue();
  while(Serial.available()){
    const char command=(char)Serial.read();
    if(command=='R') startRf();
    else if(command=='S') stopRf();
    else if(command=='H') Serial.printf("FREE_HEAP=%lu MIN_FREE=%lu\\n",
      (unsigned long)ESP.getFreeHeap(), (unsigned long)ESP.getMinFreeHeap());
  }
  static uint32_t lastRfStep=0;
  if(rfRunning && millis()-lastRfStep>=40UL){
    lastRfStep=millis();
    rf.loop();
  }
  // Move flash IO outside RF capture callback and only after decoder servicing.
  if(pendingPulse.ready){
    if(diagStore.ready()){
      if(!diagStore.append(JoRDKSFlightLog::Type::PulseTrain,
          pendingPulse.payload,pendingPulse.len,pendingPulse.atMs)) ++diagErrors;
    }
    pendingPulse.ready=false;
  }
  static unsigned long lastNetworkReport=0;
  if(millis()-lastNetworkReport>10000UL){
    lastNetworkReport=millis();
    Serial.printf("STA status=%d saved_ssid=%s OTA_password_set=%s IP=%s\\n", (int)WiFi.status(), homeSsid.length()?"yes":"no", otaPassword.length()>=16?"yes":"no", WiFi.status()==WL_CONNECTED?WiFi.localIP().toString().c_str():"none");
  }

  if(WiFi.status()==WL_CONNECTED){
    beginOTA();
    if(otaRunning) ArduinoOTA.handle();
  } else if(homeSsid.length() && wifiAttempted && millis()-connectAt>30000UL){
    WiFi.disconnect();
    beginStation();
  }
  if(bleStatus && millis()-bleAt>5000UL){
    bleAt=millis();
    bleStatus->setValue(statusCompact());
    bleStatus->notify();
  }
  // The A/B/A study showed exactly 24 spurious pulse trains with periodic
  // 1.5s OLED redraw, zero without redraw, and 24 when redraw was restored.
  // Therefore keep OLED static during listening; show confirmed messages
  // or a user-triggered receiver on/off transition without regular I2C noise.
  static uint32_t displayedTpmsCount=0;
  static bool displayedRfRunning=true;
  if(tpmsTotal!=displayedTpmsCount || rfRunning!=displayedRfRunning){
    displayedTpmsCount=tpmsTotal;
    displayedRfRunning=rfRunning;
    drawScreen();
  }
  if(restartPending && millis()-restartAt>1500UL) ESP.restart();
  delay(5);
}
