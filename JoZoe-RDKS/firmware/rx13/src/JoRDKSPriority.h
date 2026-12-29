#pragma once
#include <stdint.h>
#include <stddef.h>
#include <math.h>
#include <string.h>
// The operator's real sensor IDs must never be committed.
#if __has_include("local_sensor_ids.h")
#include "local_sensor_ids.h"
#endif
namespace JoRDKSPriority {
#ifdef JOZOE_SENSOR_IDS
constexpr uint32_t ids[]={JOZOE_SENSOR_IDS};
#else
constexpr uint32_t ids[]={0u,0u,0u,0u};
#endif
static_assert(sizeof(ids)/sizeof(ids[0])==4,"Exactly four sensor IDs required");
constexpr bool configured(){
  for(unsigned i=0;i<4;++i){
    if(ids[i]==0u||ids[i]>0xffffffu)return false;
    for(unsigned j=0;j<i;++j)if(ids[i]==ids[j])return false;
  }
  return true;
}
#ifdef JOZOE_SENSOR_IDS
static_assert(configured(),"Use four distinct nonzero 24-bit sensor IDs");
#endif
constexpr uint32_t kSensorIntervalMs=60000, kRawIntervalMs=15000, kOtherIntervalMs=30000;
constexpr size_t kSensorSlots=3, kSensorSegment=65536, kDiagSlots=2, kDiagSegment=24576;
constexpr size_t kRawMax=1024;
static_assert(kSensorSlots*kSensorSegment+kDiagSlots*kDiagSegment<=256*1024,"flash budget");
#pragma pack(push,1)
struct Sample {
  uint32_t id;
  uint16_t pressureCentiKpa;
  int16_t temperatureCentiC;
  int16_t rssiDbm;
  uint8_t flags;
  uint8_t version;
};
#pragma pack(pop)
static_assert(sizeof(Sample)==12,"wire format");
inline int known(const char* model,const char* id) {
  if(!configured() || !model || !id || strcmp(model,"Renault-0435R") || strlen(id)!=6) return -1;
  uint32_t value=0;
  for(unsigned i=0;i<6;++i) {
    char c=id[i]; unsigned n;
    if(c>='0'&&c<='9') n=c-'0';
    else if(c>='a'&&c<='f') n=c-'a'+10;
    else if(c>='A'&&c<='F') n=c-'A'+10;
    else return -1;
    value=(value<<4)|n;
  }
  for(unsigned i=0;i<4;++i) if(ids[i]==value) return (int)i;
  return -1;
}
inline bool makeSample(int sensor,float p,float t,float r,const char* flags,Sample& out) {
  if(!configured()||sensor<0||sensor>=4||!isfinite(p)||!isfinite(t)||!isfinite(r)||
      p<0||p>655.35f||t<-100||t>200||r<-150||r>20||!flags||strlen(flags)!=2) return false;
  unsigned f=0;
  for(unsigned i=0;i<2;++i){
    char c=flags[i]; unsigned n;
    if(c>='0'&&c<='9')n=c-'0';else if(c>='a'&&c<='f')n=c-'a'+10;
    else if(c>='A'&&c<='F')n=c-'A'+10;else return false;
    f=(f<<4)|n;
  }
  out={ids[sensor],(uint16_t)lroundf(p*100),(int16_t)lroundf(t*100),(int16_t)lroundf(r),(uint8_t)f,1};
  return true;
}
class Gate {
 public:
  explicit Gate(uint32_t interval):interval_(interval){}
  bool due(uint32_t now) const {return !seen_||(uint32_t)(now-last_)>=interval_;}
  void accepted(uint32_t now){seen_=true;last_=now;}
 private:
  uint32_t interval_,last_=0; bool seen_=false;
};
}
