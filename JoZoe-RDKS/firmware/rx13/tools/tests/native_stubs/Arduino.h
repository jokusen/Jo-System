#pragma once
#include <cstdint>
#include <cstddef>
#include <cstdio>
inline uint32_t millis() { static uint32_t ms=0; return ++ms; }
