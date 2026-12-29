#pragma once
#include "FS.h"
#include <cassert>
#include <string>
#include "SPI.h"
class String : public std::string {
 public:
  using std::string::string;
  String(uint32_t n):std::string(std::to_string(n)){}
  String(const std::string& s):std::string(s){}
};
#define FILE_APPEND "a"
struct FakeSD {
 std::filesystem::path root;
 bool available=true, failOpen=false;
 unsigned beginCalls=0, existsCalls=0, openCalls=0;
 bool begin(uint8_t,SPIClass&,uint32_t,const char*,uint8_t,bool format){
   ++beginCalls; assert(!format); return available;
 }
 bool exists(const char* path){++existsCalls; return std::filesystem::exists(root/(path+1));}
 File open(const char* path,const char* mode){++openCalls; return failOpen?File():File(root/(path+1),mode);}
};
inline FakeSD SD;
