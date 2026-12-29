#pragma once
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <memory>
#include <string>
// Fault injection at filesystem boundary; defaults preserve normal behavior.
inline long fileWriteBudget=-1;
inline bool fileFlushFailure=false;
class File {
  struct Inner {
    std::filesystem::path path;
    std::ifstream in;
    std::ofstream out;
    bool isRead;
    bool valid;
    bool writeError=false;
    Inner(const std::filesystem::path& p, const char* m)
      :path(p),isRead(std::string(m)=="r"),valid(false){
      if(isRead){ in.open(p,std::ios::binary);valid=in.is_open(); }
      else {out.open(p,std::ios::binary|std::ios::out|
        (std::string(m)=="a"?std::ios::app:std::ios::trunc));valid=out.is_open();}
    }
  };
  std::shared_ptr<Inner> p_;
  bool virtualDir_=false;
public:
  File()=default;
  static File virtualDirectory(){File f; f.virtualDir_=true; return f;}
  bool isDirectory() const {return virtualDir_;}
  File(std::filesystem::path f,const char* m):p_(std::make_shared<Inner>(f,m)){}
  explicit operator bool() const {return virtualDir_||(p_&&p_->valid);}
  size_t size() const {return p_&&p_->valid?std::filesystem::file_size(p_->path):0;}
  size_t readBytes(char* dst,size_t n){
    if(!*this || !p_->isRead)return 0;
    p_->in.read(dst,n);return (size_t)p_->in.gcount();
  }
  size_t write(const uint8_t* src,size_t n){
    if(!*this || p_->isRead)return 0;
    if(fileWriteBudget>=0 && n>(size_t)fileWriteBudget)n=(size_t)fileWriteBudget;
    p_->out.write((const char*)src,n);
    if(fileWriteBudget>=0)fileWriteBudget-=n;
    return p_->out?n:0;
  }
  bool seek(size_t offset){
    if(!*this || !p_->isRead)return false;
    p_->in.clear();p_->in.seekg(offset);return bool(p_->in);
  }
  int getWriteError() const { return p_ && !p_->isRead && (!p_->out || p_->writeError) ? 1:0; }
  void flush(){if(*this && !p_->isRead){p_->out.flush();if(fileFlushFailure)p_->writeError=true;}}
  void close(){if(virtualDir_){virtualDir_=false;return;}if(*this){if(p_->isRead)p_->in.close();else p_->out.close();p_->valid=false;}}
};
