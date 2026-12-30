// SPDX-License-Identifier: EUPL-1.2-or-later
#pragma once
#include "jolamp_core.h"

namespace jolamp_v02 {
constexpr uint32_t leaseMs=2500;
constexpr uint8_t fireMode=160, fireMarker=0xa2;
enum class Decision { Ignore, Dark, Apply };
enum class State { Local, LockedDark, Armed };
struct FireParameters {uint8_t height,wind,spread;};
inline bool extendedFire(const uint8_t* d,size_t n) {
  return d && n>=jolamp::channels && d[1]==fireMode && d[14]==fireMarker &&
    jolamp::presetAllowed(d[6]) && d[9]<72;
}
inline FireParameters fireParameters(const uint8_t* d) {
  return {d[11],d[12],uint8_t((uint16_t(d[13])*31u+127u)/255u)};
}
// Pure state machine. Operator calls are LOCAL, never inferred from Art-Net.
// The production adapter must invalidate the receive queue and cancel pending
// preset requests on epoch change. Epoch is a local metadata tag, not wire auth.
struct Gate {
  State state=State::LockedDark;
  uint64_t epoch=1;
  uint32_t last=0;
  bool haveFrame=false;
  void lock() { if(state!=State::LockedDark) ++epoch;state=State::LockedDark;haveFrame=false; }
  void local() {++epoch;state=State::Local;haveFrame=false;}
  void arm(uint32_t now) {++epoch;state=State::Armed;last=now;haveFrame=false;}
  bool mayPersist() const {return state==State::Local;}
  Decision tick(uint32_t now,bool configurationOK=true) {
    if(!configurationOK || (state==State::Armed && jolamp::elapsed(now,last,leaseMs))) lock();
    return state==State::LockedDark?Decision::Dark:Decision::Ignore;
  }
  Decision receive(const uint8_t* d,size_t n,uint32_t now,uint64_t capturedEpoch,bool configurationOK=true) {
    tick(now,configurationOK);
    // Complete zero-dimmer frames dominate all mode/preset values.
    if(d && n>=jolamp::channels && d[0]==0){lock();return Decision::Dark;}
    if(state==State::LockedDark) return Decision::Dark;
    if(state!=State::Armed || capturedEpoch!=epoch || !jolamp::frameValid(d,n)) return Decision::Ignore;
    // Local is not a network release command in managed operation.
    if(d[1]==0) {lock();return Decision::Dark;}
    if(d[1]==fireMode && !extendedFire(d,n)) return Decision::Ignore;
    last=now;haveFrame=true;return Decision::Apply;
  }
  bool permitPendingPreset(uint64_t requestEpoch) const {
    return state==State::Armed && haveFrame && requestEpoch==epoch;
  }
};
// Zero frames cannot be overwritten by later positive frames before loop polls.
// This class is not thread safe by itself; use the existing WLED critical section.
struct Inbox {
  uint8_t frame[jolamp::channels]={};
  bool ready=false, dark=false;
  uint64_t epoch=0;
  void clear(){ready=false;dark=false;}
  bool offer(const uint8_t* d,size_t n,uint64_t e){
    if(!d || n<jolamp::channels) return false;
    if(d[0]==0){dark=true;ready=true;memset(frame,0,sizeof(frame));epoch=e;return true;}
    if(dark || !jolamp::frameValid(d,n))return false;
    memcpy(frame,d,sizeof(frame));ready=true;epoch=e;return true;
  }
  bool take(uint8_t* out,uint64_t& e){
    if(!out || !ready)return false;
    memcpy(out,frame,sizeof(frame));e=epoch;clear();return true;
  }
};
}
