#include <JoRDKSFlightLog.h>
#include <JoRDKSBlankProvision.h>
#include <JoRDKSPriority.h>
#include <JoRDKSMigration.h>
#include <cstring>
#include <array>
#include <cassert>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <vector>
FakeSpiffs SPIFFS;
namespace fs=std::filesystem;
using JoRDKSFlightLog::Store;
using JoRDKSFlightLog::Type;
static fs::path slot(int n){return SPIFFS.root/("jrx11_"+std::to_string(n)+".bin");}
static int countFiles(){int n=0;for(int i=0;i<4;++i)n+=fs::exists(slot(i));return n;}
static fs::path testRoot;
static void fresh(const char* name){
  SPIFFS.root=testRoot/name;
  assert(fs::create_directory(SPIFFS.root));
  SPIFFS.available=true;
}
int main(int argc,char** argv) {
  assert(argc==2);testRoot=argv[1];assert(fs::is_directory(testRoot));
  using namespace JoRDKSBlankProvision;
  auto blankRead=[](size_t,uint8_t* b,size_t n){std::memset(b,0xff,n);return true;};
  assert(verifiedErased(kOffset,kSize,blankRead));
  assert(!verifiedErased(kOffset+1,kSize,blankRead));
  assert(!verifiedErased(kOffset,kSize-1,blankRead));
  assert(!verifiedErased(kOffset,kSize,[](size_t off,uint8_t* b,size_t n){std::memset(b,0xff,n);if(off+n==kSize)b[n-1]=0;return true;}));
  assert(!verifiedErased(kOffset,kSize,[](size_t,uint8_t*,size_t){return false;}));
  fresh("provision");
  SPIFFS.available=false;
  Store noFormatting;
  assert(!noFormatting.begin(false));
  assert(countFiles()==0);
  assert(noFormatting.begin(true));
  assert(noFormatting.generation()==1);
  assert(countFiles()==1);

  fresh("blank_formatted");
  SPIFFS.virtualMissingDirs=true;
  Store blank;
  assert(!blank.begin(false)); // mounted filesystem must stay untouched
  assert(countFiles()==0);
  assert(blank.begin(false,true));  // explicitly confirmed empty mounted FS, virtual missing dirs
  assert(!blank.openSlot(1));
  SPIFFS.virtualMissingDirs=false;
  assert(countFiles()==1);

  fresh("corrupt_only");
  {std::ofstream f(slot(0),std::ios::binary); f << "CORRUPT"; }
  Store corruptOnly;
  assert(!corruptOnly.begin(false));
  assert(!corruptOnly.begin(true));
  assert(!corruptOnly.begin(false,true));
  assert(countFiles()==1);
  assert(fs::file_size(slot(0))==7);

  fresh("reboot");
  Store initial;
  assert(initial.begin(true));
  std::array<uint8_t,128> payload{};
  for(unsigned i=0;i<50;++i){
    payload[0]=(uint8_t)i;
    assert(initial.append(Type::Decoded,payload.data(),payload.size()));
  }
  auto before=fs::file_size(slot(0));
  Store afterBoot;
  assert(afterBoot.begin(false));
  assert(afterBoot.generation()==1);
  assert(countFiles()==1);
  assert(fs::file_size(slot(0))==before);
  assert(afterBoot.append(Type::Observation,payload.data(),20));
  Store again;
  assert(again.begin(false));
  assert(again.generation()==1);
  assert(countFiles()==1);
  assert(fs::file_size(slot(0))==before+40);

  fresh("torn");
  Store ok;
  assert(ok.begin(true));
  assert(ok.append(Type::Decoded,payload.data(),40));
  auto firstSize=fs::file_size(slot(0));
  { std::ofstream f(slot(0),std::ios::binary|std::ios::app);f.write("BROKEN",6); }
  Store recovered;
  assert(recovered.begin(false));
  assert(recovered.generation()==2);
  assert(countFiles()==2);
  assert(fs::file_size(slot(0))==firstSize+6);

  fresh("badcrc");
  Store good;
  assert(good.begin(true));
  assert(good.append(Type::Decoded,payload.data(),40));
  {std::fstream f(slot(0),std::ios::binary|std::ios::in|std::ios::out);
   f.seekp(12+20+8); char value=1; f.write(&value,1);}
  Store afterCorrupt;
  assert(afterCorrupt.begin(false));
  assert(afterCorrupt.generation()==2);
  assert(countFiles()==2);

  fresh("rotation");
  Store ring;
  assert(ring.begin(true));
  std::vector<uint8_t> large(10000,0x35);
  for(int i=0;i<30;++i)
    assert(ring.append(Type::PulseTrain,large.data(),large.size()));
  assert(ring.generation()==5);
  assert(countFiles()==4);
  for(int i=0;i<4;++i)
    assert(fs::file_size(slot(i))<=JoRDKSFlightLog::kSegmentBytes);
  Store afterRotation;
  assert(afterRotation.begin(false));
  assert(afterRotation.generation()==5);
  assert(countFiles()==4);
  fresh("rx12_dual_ring");
  using namespace JoRDKSPriority;
  Store sensors("jrx12_sensor",kSensorSlots,kSensorSegment,123);
  Store diag("jrx12_diag",kDiagSlots,kDiagSegment,123);
  assert(sensors.begin(false,true)&&diag.begin(false,true));
  assert(sensors.bootId()==diag.bootId());
  assert(known("Renault-0435R","010101")==0);
  assert(known("Ford","010101")==-1);
  assert(known("Renault-0435R","010101c0")==-1);
  Sample sample{};
  assert(makeSample(0,245.33333f,13,-65,"c0",sample));
  assert(sample.pressureCentiKpa==24533&&sample.temperatureCentiC==1300&&sample.rssiDbm==-65);
  assert(!makeSample(0,NAN,13,-65,"c0",sample));
  assert(!makeSample(0,245,13,-65,"xyz",sample));
  Gate gate(kSensorIntervalMs);
  assert(gate.due(0));gate.accepted(0);assert(!gate.due(59999));assert(gate.due(60000));
  Gate wrap(100);wrap.accepted(UINT32_MAX-49);assert(!wrap.due(20));assert(wrap.due(50));
  std::vector<uint8_t> noise(kRawMax,0x55);
  // 16-hour worst-case budget, four sensors each minute, diagnostic flood.
  for(uint32_t minute=0;minute<16*60;++minute){
    for(int id=0;id<4;++id){
      assert(makeSample(id,240,10,-70,"c0",sample));
      assert(sensors.append(Type::PrioritySample,&sample,sizeof(sample),minute*60000));
    }
    for(unsigned j=0;j<4;++j)
      assert(diag.append(Type::PulseTrain,noise.data(),noise.size(),minute*60000+j*15000));
  }
  assert(sensors.generation()==2);
  assert(sensors.totalBytes()==16*60*4*32+24);
  assert(diag.generation()>100&&diag.totalBytes()<=kDiagSlots*kDiagSegment);
  auto sensorBytes=sensors.totalBytes();
  Store sensorsReboot("jrx12_sensor",kSensorSlots,kSensorSegment,456);
  assert(sensorsReboot.begin(false)&&sensorsReboot.totalBytes()==sensorBytes);
  assert(sensorsReboot.generation()==2&&sensorsReboot.bootId()==456);
  using namespace JoRDKSMigration;
  Check state[4]={Check::Exact,Check::Exact,Check::Exact,Check::Mismatch};
  unsigned removed=0;
  auto inspect=[&](unsigned i){return state[i];};
  auto remove=[&](unsigned i){++removed;state[i]=Check::Missing;return true;};
  assert(migrate(inspect,remove)==Result::Blocked&&removed==0);
  state[3]=Check::Exact;
  assert(migrate(inspect,remove)==Result::Done&&removed==4);
  assert(migrate(inspect,remove)==Result::Empty&&removed==4);
  state[1]=Check::Exact;state[2]=Check::Exact;
  assert(migrate(inspect,[&](unsigned i){return i==1?remove(i):false;})==Result::RemoveError);
  assert(state[2]==Check::Exact);
  assert(migrate(inspect,remove)==Result::Done);
  std::cout<<"PASS native SPIFFS: provisioning-guard, stable reboot, "
              "torn-tail, bad-CRC, bounded-ring\n";
}
