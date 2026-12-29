#pragma once
#include "FS.h"
#include <filesystem>
#include <string>
struct FakeSpiffs {
  std::filesystem::path root;
  bool available=true;
  bool virtualMissingDirs=false;
  bool begin(bool allowFormat=false, const char* = "/spiffs", unsigned = 4, const char* = "spiffs"){
    if(!available&&!allowFormat)return false;
    if(!available&&allowFormat){std::filesystem::remove_all(root);available=true;}
    std::filesystem::create_directories(root);return true;
  }
  File open(const char* name,const char* mode){
    if(!available)return File();
    auto path=root / std::string(name+1);
    if(virtualMissingDirs && std::string(mode)=="r" && !std::filesystem::exists(path)) return File::virtualDirectory();
    return File(path,mode);
  }
  bool exists(const char* name){return std::filesystem::exists(root / std::string(name+1));}
  bool remove(const char* name){return std::filesystem::remove(root / std::string(name+1));}
};
extern FakeSpiffs SPIFFS;
