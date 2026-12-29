"""Execute real main.cpp RF startup functions against traced GPIO/SPI boundaries.
Catches unintended SD bus/GPIO access and missing RX12 diagnostic release.
"""
import pathlib, subprocess, tempfile, unittest
from source_fixture import copy_headers
ROOT=pathlib.Path(__file__).resolve().parents[2]
def function(source, signature):
    start=source.index(signature)
    opening=source.index("{",start)
    depth=1
    end=opening+1
    while depth:
        depth += (source[end]=="{") - (source[end]=="}")
        end += 1
    return source[start:end]
class OptionalSdTest(unittest.TestCase):
    def run_cpp(self, code):
        with tempfile.TemporaryDirectory() as d:
            src=pathlib.Path(d)/"test.cpp"; exe=pathlib.Path(d)/"test"
            src.write_text(code)
            headers=copy_headers(pathlib.Path(d)/"public_headers")
            result=subprocess.run(["g++","-std=c++17","-Wall","-Wextra","-Werror",
                "-I"+str(ROOT/"tools/tests/native_stubs"),"-I"+str(headers),str(src),"-o",str(exe)],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            result=subprocess.run([str(exe)],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
    def test_disabled_start_keeps_rx12_spi_and_never_touches_sd(self):
        source=(ROOT/"src/main.cpp").read_text()
        code=r'''#include "JoRDKSSdBench.h"
#include <cassert>
#include <algorithm>
#define F(x) x
constexpr int PIN_CC_SCK=4,PIN_CC_MISO=5,PIN_CC_MOSI=6,PIN_CC_CS=7,PIN_SD_CS=20;
JoRDKSSdBench sdBench;
bool sdEnabled=false,ccOK=false,rfRunning=false,rfInitialized=false,otaUpdating=false;
uint8_t ccPart=255,ccVersion=255;
struct {template<class... T> void printf(T...){} void println(const char*){}} Serial;
struct {unsigned getFreeHeap(){return 80000;}} ESP;
struct RxFrame{char b;};
void* rxQueue=nullptr; char decodeBuffer[8];
void onRfMessage(){}
void* xQueueCreate(int,size_t){return (void*)1;}
struct {template<class... T> void setCallback(T...){}} rf;
struct rtl_433_ESP{
 static void initReceiver(int,float){spiTrace.push_back("RF.init");newSPI.begin(4,5,6,7);}
 static void enableReceiver(){spiTrace.push_back("RF.enable");}
};
'''
        code += "\n".join(function(source,s) for s in ["uint8_t readCCReg(","void checkCC(","static void startRf("])
        code += r'''
int main(){
 checkCC(); assert(ccOK); startRf();
 const std::vector<std::string> expected={"mode:7","pin:7:1","mode:5","SPI.begin","SPI.probe","pin:7:0","pin:7:1","SPI.probe","pin:7:0","pin:7:1","SPI.end","RF.init","newSPI.begin","RF.enable"};
 assert(spiTrace==expected);
 assert(SD.beginCalls==0 && SD.existsCalls==0 && SD.openCalls==0);
 sdEnabled=true; rfRunning=false;rfInitialized=false;spiTrace.clear(); SD.available=false;
 checkCC();assert(ccOK);startRf();
 assert(SD.beginCalls==1);
 assert(std::find(spiTrace.begin(),spiTrace.end(),"SPI.end")==spiTrace.end());
 assert(std::find(spiTrace.begin(),spiTrace.end(),"mode:20")!=spiTrace.end());
 assert(sdBench.status().find("\"sd_ready\":false")!=std::string::npos);
}
'''
        self.run_cpp(code)
    def test_local_configuration_is_explicit_checked_and_reboot_only(self):
        source=(ROOT/'src/main.cpp').read_text()
        code=r'''#include "JoRDKSSdBench.h"
#include <cassert>
#include <map>
bool sdEnabled=false,restartPending=false,privateAP=false;
uint32_t restartAt=0;
String formToken="valid";
struct {
 uint8_t value=0; bool missing=true,fail=false;unsigned puts=0;
 uint8_t getUChar(const char*,uint8_t fallback){return missing?fallback:value;}
 size_t putUChar(const char*,uint8_t v){++puts;if(fail)return 0;value=v;missing=false;return 1;}
} prefs;
struct {std::map<std::string,String> args;String arg(const char* key){return args[key];}} web;
int response=0;
bool fromPrivateAP(){return privateAP;}
void sendNoStore(int code,const char*,const String&){response=code;}
'''
        code+='\n'.join(function(source,s) for s in ['void loadSdSetting(', 'void saveSdSettings('])
        code+=r'''
int main(){
 loadSdSetting();assert(!sdEnabled);
 prefs.missing=false;prefs.value=2;loadSdSetting();assert(!sdEnabled);
 web.args["sd_mode"]="1";web.args["token"]="valid";
 saveSdSettings();assert(response==403 && prefs.puts==0 && !restartPending);
 privateAP=true;web.args["token"]="bad";
 saveSdSettings();assert(response==403 && prefs.puts==0);
 web.args["token"]="valid";
 for(const char* bad:{"","true","2","01"}){
 web.args["sd_mode"]=bad;saveSdSettings();assert(response==400 && prefs.puts==0 && !restartPending);
 }
 web.args["sd_mode"]="1";prefs.fail=true;
 saveSdSettings();assert(response==500 && !restartPending && !sdEnabled);
 prefs.fail=false;saveSdSettings();
 assert(response==200 && prefs.value==1 && restartPending && !sdEnabled);
 loadSdSetting();assert(sdEnabled);
 restartPending=false;web.args["sd_mode"]="0";saveSdSettings();
 assert(response==200 && prefs.value==0 && restartPending && sdEnabled);
 loadSdSetting();assert(!sdEnabled);
}
'''
        self.run_cpp(code)
