"""Regression cases for actual RF OTA callbacks and web settings validation."""
import unittest
import test_optional_sd as native
from test_optional_sd import ROOT, function

class OtaSettingsTest(unittest.TestCase):
    run_cpp = native.OptionalSdTest.run_cpp

    def test_ota_failure_restores_only_previous_receiver(self):
        source=(ROOT/'src/main.cpp').read_text()
        code=r'''#include "JoRDKSSdBench.h"
#include <cassert>
#include <functional>
#define F(x) x
bool ccOK=true,sdEnabled=false,rfRunning=true,rfInitialized=true,otaRunning=false;
[[maybe_unused]] bool otaUpdating=false,resumeRfAfterOta=false;
bool actualRf=true;
unsigned enables=0,disables=0;
String otaPassword="synthetic-local-test";
struct {template<class... T> void printf(T...){} void println(const char*){}} Serial;
struct {unsigned getFreeHeap(){return 80000;}} ESP;
struct RxFrame{char b;};
void* rxQueue=nullptr; char decodeBuffer[8];
void onRfMessage(){}
void* xQueueCreate(int,size_t){return (void*)1;}
struct {template<class... T> void setCallback(T...){}} rf;
struct rtl_433_ESP {
 static void initReceiver(int,float){}
 static void enableReceiver(){actualRf=true;++enables;}
 static void disableReceiver(){actualRf=false;++disables;}
};
constexpr int WL_CONNECTED=3;
struct {int status(){return WL_CONNECTED;}} WiFi;
using ota_error_t=unsigned;
struct {
 std::function<void()> started,ended;
 std::function<void(ota_error_t)> failed;
 void setHostname(const char*){} void setPassword(const char*){}
 void onStart(std::function<void()> fn){started=fn;}
 void onEnd(std::function<void()> fn){ended=fn;}
 void onError(std::function<void(ota_error_t)> fn){failed=fn;}
 void begin(){}
} ArduinoOTA;
'''
        code+='\n'.join(function(source,s) for s in ['static void startRf(', 'static void stopRf(', 'void beginOTA('])
        code+=r'''
int main(){
 beginOTA();assert(otaRunning);
 ArduinoOTA.failed(0);assert(rfRunning && actualRf && enables==0 && disables==0);
 ArduinoOTA.started();assert(!rfRunning && !actualRf);
 startRf();assert(!rfRunning && !actualRf);
 ArduinoOTA.failed(1);assert(rfRunning && actualRf && enables==1);
 ArduinoOTA.failed(1);assert(enables==1);
 stopRf();ArduinoOTA.started();ArduinoOTA.failed(1);
 assert(!rfRunning && !actualRf && enables==1);
 startRf();ArduinoOTA.started();stopRf();ArduinoOTA.failed(1);
 assert(!rfRunning && !actualRf && enables==2);
 startRf();ArduinoOTA.started();ArduinoOTA.ended();
 assert(!rfRunning && !actualRf);
 startRf();assert(!rfRunning && !actualRf);
}
'''
        self.run_cpp(code)

    def test_settings_validate_all_fields_before_persisting(self):
        source=(ROOT/'src/main.cpp').read_text()
        code=r'''#include <cassert>
#include <map>
#include <string>
#include <cstdint>
struct String:std::string {
 using std::string::string;
 void trim(){const auto pos=find_first_not_of(" \t\r\n");if(pos==npos){clear();return;}
 erase(find_last_not_of(" \t\r\n")+1);erase(0,pos);}
};
bool restartPending=false,privateAP=false;
uint32_t restartAt=0;
uint32_t millis(){return 123;}
String formToken="valid";
struct {
 std::map<std::string,String> values;
 unsigned puts=0;std::string fail;
 size_t putString(const char* key,const String& v){++puts;if(fail==key)return 0;values[key]=v;return v.length();}
} prefs;
struct {std::map<std::string,String> args;String arg(const char* key){return args[key];}} web;
int response=0;
bool fromPrivateAP(){return privateAP;}
void sendNoStore(int code,const char*,const String&){response=code;}
'''
        code+=function(source,'void saveSettings(')
        code+=r'''
int main(){
 web.args={{"token","valid"},{"ssid"," synthetic "},{"wifipass","fake-local-wifi"},{"otapass","short"}};
 saveSettings();assert(response==403 && prefs.puts==0);
 privateAP=true;web.args["token"]="bad";saveSettings();assert(response==403 && prefs.puts==0);
 web.args["token"]="valid";
 saveSettings();assert(response==400 && prefs.puts==0 && !restartPending);
 web.args["otapass"]="synthetic-local-test";web.args["wifipass"]="short";
 saveSettings();assert(response==400 && prefs.puts==0 && !restartPending);
 web.args["wifipass"]="fake-local-wifi";prefs.fail="wifi_ssid";
 saveSettings();assert(response==500 && !restartPending);
 prefs.fail="ota_pass";
 saveSettings();assert(response==500 && !restartPending);
 prefs.fail="";
 saveSettings();assert(response==200 && restartPending && restartAt==123);
 assert(prefs.values["wifi_ssid"]=="synthetic" && prefs.values["wifi_pass"]=="fake-local-wifi" && prefs.values["ota_pass"]=="synthetic-local-test");
}
'''
        self.run_cpp(code)
