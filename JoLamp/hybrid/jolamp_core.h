// SPDX-License-Identifier: EUPL-1.2
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>

namespace jolamp {
constexpr unsigned width=6, height=7, pixels=width*height, channels=11+4*pixels;
constexpr uint8_t testBrightnessCap=28;
constexpr uint32_t settleMs=30000, minWriteMs=60000, pixelTimeoutMs=2500;
enum class Mode : uint8_t { Local, Preset, Solid, Effect, Pixel };
inline Mode mode(uint8_t v) {
  return v==0 ? Mode::Local : v<64 ? Mode::Preset : v<128 ? Mode::Solid : v<192 ? Mode::Effect : Mode::Pixel;
}
inline uint8_t dim(uint8_t v) { return v>testBrightnessCap ? testBrightnessCap : v; }
inline bool presetAllowed(uint8_t v) { return v>=8 && v<=12; } // validated matrix preset range for first prototype
inline bool frameValid(const uint8_t* d, size_t n) {
  if (!d || n<channels) return false;
  const auto m=mode(d[1]);
  return (m!=Mode::Preset && m!=Mode::Effect) || presetAllowed(d[6]);
}
inline unsigned physicalIndex(unsigned x,unsigned y) { return x*height + (x%2 ? height-1-y : y); }
inline bool elapsed(uint32_t now,uint32_t since,uint32_t interval) {return uint32_t(now-since)>=interval;}
struct __attribute__((packed)) Snapshot {
  uint32_t magic=0x4a4c3031u;
  uint8_t program=0,brightness=0,fx=0,speed=0,intensity=0,palette=0,c1=0,c2=0,c3=0,options=0,opacity=255,segmentOn=1,mapping=0,cct=127;
  uint32_t colors[3]={0,0,0};
  uint32_t checksum=0;
};
inline uint32_t checksum(const Snapshot& s) {
  uint32_t h=2166136261u;
  const uint8_t* b=reinterpret_cast<const uint8_t*>(&s);
  for (size_t i=0;i<offsetof(Snapshot,checksum);++i) {h^=b[i];h*=16777619u;}
  return h;
}
inline void seal(Snapshot& s) {s.checksum=checksum(s);}
inline bool valid(const Snapshot& s,unsigned fxCount,unsigned palCount) {
  return s.magic==0x4a4c3031u && s.checksum==checksum(s) && s.fx<fxCount && s.palette<palCount && s.c3<=31 && s.segmentOn<=1 && s.mapping<=4 && s.brightness<=testBrightnessCap && (s.program==0 || presetAllowed(s.program));
}
inline bool same(const Snapshot& a,const Snapshot& b) {return memcmp(&a,&b,sizeof(Snapshot))==0;}
struct SaveGate {
  Snapshot observed{}, persisted{};
  bool seen=false, hasPersisted=false, written=false;
  uint32_t changedAt=0,lastWrite=0;
  void interrupt() {seen=false;}
  bool ready(const Snapshot& s,uint32_t now) {
    if (!seen || !same(observed,s)) {observed=s;seen=true;changedAt=now;return false;}
    if (hasPersisted && same(s,persisted)) return false;
    return elapsed(now,changedAt,settleMs) && (!written || elapsed(now,lastWrite,minWriteMs));
  }
  void result(const Snapshot& s,uint32_t now,bool ok) {
    written=true;lastWrite=now;
    if(ok){persisted=s;hasPersisted=true;}
  }
};
}
