#include "JoRDKSSdBench.h"
#include <cassert>
#include <filesystem>
#include <iostream>
using namespace JoRDKSFlightLog;
int main(int argc,char** argv){
 assert(argc==2); SD.root=argv[1];
 SPIClass bus;
 JoRDKSPriority::Sample sample{};
 assert(JoRDKSPriority::makeSample(0,240.f,12.f,-75.f,"c0",sample));
 SD.available=false;
 JoRDKSSdBench absent; absent.mount(20,bus); absent.append(1,sample,10);
 assert(absent.status().find("\"sd_ready\":false")!=std::string::npos);
 assert(!SD.exists("/rx13-s-00000001.bin"));
 SD.available=true;
 JoRDKSSdBench good; good.mount(20,bus); good.append(1,sample,10); good.append(1,sample,80);
 auto path=SD.root/"rx13-s-00000001.bin";
 assert(std::filesystem::file_size(path)==12+2*32);
 File f(path,"r"); SegmentHeader sh{}; RecordHeader h{}; JoRDKSPriority::Sample r{};
 assert(f.readBytes((char*)&sh,sizeof(sh))==sizeof(sh));
 assert(sh.magic==kSegmentMagic && sh.crc32==crc32((const uint8_t*)&sh,8));
 for(uint32_t t:{10u,80u}){
 assert(f.readBytes((char*)&h,sizeof(h))==sizeof(h));
 assert(f.readBytes((char*)&r,sizeof(r))==sizeof(r));
 assert(h.magic==kRecordMagic && h.bootId==1 && h.millisSinceBoot==t && h.payloadBytes==sizeof(r));
 assert(h.crc32==crc32((const uint8_t*)&r,sizeof(r)));
 }
 f.close();
 JoRDKSSdBench collision; collision.mount(20,bus); collision.append(1,sample,99);
 assert(collision.status().find("\"sd_ready\":false")!=std::string::npos);
 assert(std::filesystem::file_size(path)==76);
 SD.failOpen=true; good.append(1,sample,100);
 assert(good.status().find("\"sd_ready\":false")!=std::string::npos);
 SD.failOpen=false; good.append(1,sample,200);
 assert(std::filesystem::file_size(path)==76);
 // Full-card and short writes at segment header, record header and payload.
 for(long budget:{0L,5L,12L,20L,37L}){
   auto sub=std::filesystem::path(argv[1])/("fault-"+std::to_string(budget));
   std::filesystem::create_directory(sub); SD.root=sub;
   fileWriteBudget=budget;
   JoRDKSSdBench broken;broken.mount(20,bus);broken.append(2,sample,10);
   assert(broken.status().find("\"sd_ready\":false")!=std::string::npos);
   assert(broken.status().find("\"sd_errors\":1")!=std::string::npos);
   const auto before=std::filesystem::file_size(sub/"rx13-s-00000002.bin");
   const unsigned calls=SD.openCalls;
   fileWriteBudget=-1; broken.append(2,sample,20);
   assert(SD.openCalls==calls);
   assert(std::filesystem::file_size(sub/"rx13-s-00000002.bin")==before);
 }
 // A flush/write error on an established file stops all subsequent SD access.
 auto sub=std::filesystem::path(argv[1])/"flush-fault";
 std::filesystem::create_directory(sub);SD.root=sub;
 JoRDKSSdBench flush;flush.mount(20,bus);flush.append(3,sample,10);
 fileFlushFailure=true;flush.append(3,sample,20);fileFlushFailure=false;
 assert(flush.status().find("\"sd_ready\":false")!=std::string::npos);
 const unsigned calls=SD.openCalls;flush.append(3,sample,30);assert(SD.openCalls==calls);
 // Truncated boot-collision evidence is never overwritten or repaired.
 SD.root=argv[1];auto partial=SD.root/"rx13-s-00000004.bin";
 {std::ofstream f(partial,std::ios::binary);f<<"torn";}
 JoRDKSSdBench torn;torn.mount(20,bus);torn.append(4,sample,10);
 assert(std::filesystem::file_size(partial)==4);
 assert(torn.status().find("\"sd_ready\":false")!=std::string::npos);
 std::cout<<"PASS native SD bench: no format, valid CRC, collision, missing card, failure stops writes\n";
}
