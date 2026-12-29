#pragma once
#include <stdint.h>
#include <stddef.h>
namespace JoRDKSBlankProvision {
constexpr size_t kOffset = 0x390000u, kSize = 0x70000u;
// Never authorize a format on a nonblank partition, size mismatch or read error.
template<class Reader> bool verifiedErased(size_t address, size_t size, Reader read) {
  if(address != kOffset || size != kSize) return false;
  uint8_t block[512];
  for(size_t off=0; off<size; off+=sizeof(block)) {
    if(!read(off,block,sizeof(block))) return false;
    for(auto byte:block) if(byte!=0xff) return false;
  }
  return true;
}
}
