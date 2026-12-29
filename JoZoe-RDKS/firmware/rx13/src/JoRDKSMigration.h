#pragma once
#include <stdint.h>
#include <stddef.h>
namespace JoRDKSMigration {
enum class Check { Missing, Exact, Mismatch };
enum class Result { Empty, Done, Blocked, RemoveError };
// Caller must first verify filesystem inventory and capacity. Only these four
// named files can be removed, and every remaining file must match its archive.
template<class Inspect,class Remove>
Result migrate(Inspect inspect,Remove remove){
  bool present[4]={};
  bool any=false;
  for(unsigned i=0;i<4;++i){
    const Check check=inspect(i);
    if(check==Check::Mismatch)return Result::Blocked;
    present[i]=check==Check::Exact;
    any|=present[i];
  }
  if(!any)return Result::Empty;
  for(unsigned i=0;i<4;++i)
    if(present[i] && !remove(i))return Result::RemoveError;
  return Result::Done;
}
}
