#pragma once
#include <cstdint>
#include <string>
#include <vector>
inline std::vector<std::string> spiTrace;
constexpr int OUTPUT=1, INPUT_PULLUP=2, HIGH=1, LOW=0, MSBFIRST=1, SPI_MODE0=0;
inline void pinMode(int pin,int){spiTrace.push_back("mode:"+std::to_string(pin));}
inline void digitalWrite(int pin,int value){spiTrace.push_back("pin:"+std::to_string(pin)+":"+std::to_string(value));}
inline int digitalRead(int){return LOW;}
inline uint32_t micros(){static uint32_t n=0;return ++n;}
inline void delayMicroseconds(int){}
inline void delay(int){}
struct SPISettings {SPISettings(int,int,int){}};
struct SPIClass {
 std::string name; unsigned tx=0;
 SPIClass(const char* label="test"):name(label){}
 bool begin(int,int,int,int){spiTrace.push_back(name+".begin");return true;}
 void end(){spiTrace.push_back(name+".end");}
 void beginTransaction(SPISettings){tx=0;spiTrace.push_back(name+".probe");}
 void endTransaction(){}
 uint8_t transfer(uint8_t v){if(tx++==0){last=v;return 0;}return last==0xf0?0:20;}
 uint8_t last=0;
};
inline SPIClass SPI("SPI"),newSPI("newSPI");
