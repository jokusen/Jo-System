#pragma once
#include <Arduino.h>
#include <SD.h>
#include "JoRDKSFlightLog.h"
#include "JoRDKSPriority.h"
// Opt-in bench mirror. RX12 flash stays authoritative. No auto-format, removal,
// overwrite, retries, or card hot-swap. Only valid priority samples mirrored.
class JoRDKSSdBench {
  bool ready_=false, created_=false;
  uint32_t count_=0, errors_=0, maxMs_=0, boot_=0;
  size_t size_=0;
  char path_[40]{};
 public:
  void mount(uint8_t cs,SPIClass& bus){
    ready_=SD.begin(cs,bus,1000000,"/sd",2,false);
    if(!ready_)++errors_;
  }
  void append(uint32_t boot,const JoRDKSPriority::Sample& sample,uint32_t at){
    if(!ready_)return;
    const uint32_t start=millis();
    bool ok=writeRecord(boot,sample,at);
    uint32_t elapsed=millis()-start;
    if(elapsed>maxMs_)maxMs_=elapsed;
    if(!ok){++errors_;ready_=false;} // stop at first torn/failed write
    else ++count_;
  }
  String status()const{
    return ",\"sd_ready\":"+String(ready_?"true":"false")+
      ",\"sd_samples\":"+String(count_)+",\"sd_errors\":"+String(errors_)+
      ",\"sd_max_write_ms\":"+String(maxMs_);
  }
 private:
  bool writeRecord(uint32_t boot,const JoRDKSPriority::Sample& sample,uint32_t at){
    using namespace JoRDKSFlightLog;
    if(!boot)return false;
    if(!created_){
      snprintf(path_,sizeof(path_),"/rx13-s-%08lx.bin",(unsigned long)boot);
      if(SD.exists(path_))return false;
      File f=SD.open(path_,FILE_APPEND);
      if(!f || f.isDirectory() || f.size()!=0)return false;
      SegmentHeader sh{kSegmentMagic,1,0};
      sh.crc32=crc32(reinterpret_cast<const uint8_t*>(&sh),8);
      size_t n=f.write(reinterpret_cast<const uint8_t*>(&sh),sizeof(sh));
      f.flush();
      bool ok=n==sizeof(sh) && !f.getWriteError() && f.size()==sizeof(sh);
      f.close();
      if(!ok)return false;
      created_=true; boot_=boot; size_=sizeof(sh);
    }
    if(boot_!=boot)return false;
    File f=SD.open(path_,FILE_APPEND);
    if(!f || f.isDirectory() || f.size()!=size_)return false;
    RecordHeader h{kRecordMagic,kVersion,static_cast<uint8_t>(Type::PrioritySample),
      static_cast<uint16_t>(sizeof(sample)),boot,at,
      crc32(reinterpret_cast<const uint8_t*>(&sample),sizeof(sample))};
    const size_t a=f.write(reinterpret_cast<const uint8_t*>(&h),sizeof(h));
    const size_t b=a==sizeof(h)?f.write(reinterpret_cast<const uint8_t*>(&sample),sizeof(sample)):0;
    f.flush();
    const size_t expected=size_+sizeof(h)+sizeof(sample);
    const bool ok=a==sizeof(h)&&b==sizeof(sample)&&!f.getWriteError()&&f.size()==expected;
    f.close();
    if(ok)size_=expected;
    return ok;
  }
};
