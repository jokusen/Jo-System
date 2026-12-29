#pragma once
// RX11 flightlog. Bounded SPIFFS ring; never format automatically.
// "Append-only" within current segment; rotate to the next slot only when
// full or the previous segment contains a torn/corrupt tail.
#include <Arduino.h>
#include <FS.h>
#include <SPIFFS.h>
#include <esp_system.h>

namespace JoRDKSFlightLog {

static constexpr uint32_t kSegmentMagic = 0x3147534aUL;  // JSG1
static constexpr uint32_t kRecordMagic = 0x314c524aUL;   // JRL1
static constexpr uint8_t kVersion = 1;
static constexpr size_t kSlots = 4;
static constexpr size_t kSegmentBytes = 64u * 1024u;
static constexpr size_t kMaxPayloadBytes = 12288u;

enum class Type : uint8_t {
  Decoded = 1, PulseTrain = 2, Observation = 3, PrioritySample = 4
};

#pragma pack(push, 1)
struct SegmentHeader {
  uint32_t magic;
  uint32_t generation;
  uint32_t crc32;
};
struct RecordHeader {
  uint32_t magic;
  uint8_t version;
  uint8_t type;
  uint16_t payloadBytes;
  uint32_t bootId;
  uint32_t millisSinceBoot;
  uint32_t crc32;
};
#pragma pack(pop)
static_assert(sizeof(SegmentHeader) == 12, "Invalid segment header layout");
static_assert(sizeof(RecordHeader) == 20, "Invalid record header layout");

inline uint32_t crc32Update(uint32_t state, const uint8_t* data, size_t size) {
  for (size_t i = 0; i < size; ++i) {
    state ^= data[i];
    for (uint8_t bit = 0; bit < 8; ++bit)
      state = (state >> 1) ^ ((state & 1u) ? 0xEDB88320u : 0u);
  }
  return state;
}
inline uint32_t crc32(const uint8_t* data, size_t size) {
  return ~crc32Update(0xffffffffu, data, size);
}

class Store {
 public:
  explicit Store(const char* prefix="jrx11",uint8_t slots=kSlots,size_t limit=kSegmentBytes,
                 uint32_t boot=0):prefix_(prefix),slots_(slots),limit_(limit),fixedBoot_(boot){}
  bool begin(bool allowFirstFormat = false, bool allowEmptyMounted = false, uint32_t sharedBoot=0) {
    ready_ = false;
    bootId_ = sharedBoot?sharedBoot:(fixedBoot_?fixedBoot_:esp_random());
    beginStage_=1;
    if(!slots_ || slots_>kSlots || limit_>kSegmentBytes || limit_<sizeof(SegmentHeader)+sizeof(RecordHeader)+1) return false;
    if (!SPIFFS.begin(allowFirstFormat, "/spiffs", 4, "spiffs")) return false;
    beginStage_=2;
    bool found = false;
    bool anySlotFile = false;
    uint32_t newestGeneration = 0;
    uint8_t newestSlot = 0;
    size_t newestSize = 0;
    for (uint8_t slot = 0; slot < slots_; ++slot) {
      char path[32];
      pathFor(slot, path, sizeof(path));
      File f = SPIFFS.open(path, "r");
      if (!f) continue;
      // Arduino ESP32 3.3.12 may return a virtual directory for absent files.
      if (f.isDirectory()) { f.close(); continue; }
      anySlotFile = true;
      SegmentHeader h{};
      const bool valid = f.size() >= sizeof(h) &&
          f.readBytes(reinterpret_cast<char*>(&h), sizeof(h)) == sizeof(h) &&
          h.magic == kSegmentMagic &&
          h.crc32 == crc32(reinterpret_cast<const uint8_t*>(&h), 8u);
      const size_t size = f.size();
      f.close();
      if (valid && (!found || h.generation > newestGeneration)) {
        found = true;
        newestGeneration = h.generation;
        newestSlot = slot;
        newestSize = size;
      }
    }
    if (found) {
      char path[32];
      pathFor(newestSlot, path, sizeof(path));
      File f = SPIFFS.open(path, "r");
      const bool canResume = f && newestSize < limit_ &&
                             recordsValid(f, newestSize);
      if (f) f.close();
      if (canResume) {
        // IMPORTANT: do not consume a fresh segment on every reboot.
        // Earlier records and the current segment survive power cycling.
        slot_ = newestSlot;
        generation_ = newestGeneration;
        segmentBytes_ = newestSize;
        beginStage_=5;
        ready_ = true;
        return true;
      }
      // Never append after a torn tail. Preserve it in the previous slot
      // for offline recovery, and start a new generation.
    }
    // Do not create files in a mounted but not-yet-provisioned partition.
    // If files exist but no valid segment header was found, do not destroy
    // potentially recoverable evidence, even during explicit provisioning.
    if (!found && (!(allowFirstFormat || allowEmptyMounted) || anySlotFile)) return false;
    beginStage_=3;
    if (!startSegment(found ? (newestSlot + 1u) % slots_ : 0u,
                      found ? newestGeneration + 1u : 1u))
      return false;
    beginStage_=5;
    ready_ = true;
    return true;
  }

  bool append(Type type, const void* payload, size_t length,
              uint32_t atMs = millis()) {
    if (!ready_ || !payload || length == 0 || length > kMaxPayloadBytes)
      return false;
    const size_t required = sizeof(RecordHeader) + length;
    if (required+sizeof(SegmentHeader)>limit_) return false;
    if (segmentBytes_ + required > limit_) {
      if (!startSegment((slot_ + 1u) % slots_, generation_ + 1u)) {
        ready_ = false;
        return false;
      }
    }
    RecordHeader h{};
    h.magic = kRecordMagic;
    h.version = kVersion;
    h.type = static_cast<uint8_t>(type);
    h.payloadBytes = static_cast<uint16_t>(length);
    h.bootId = bootId_;
    h.millisSinceBoot = atMs;
    h.crc32 = crc32(static_cast<const uint8_t*>(payload), length);
    char path[32];
    pathFor(slot_, path, sizeof(path));
    File f = SPIFFS.open(path, "a");
    if (!f) { ready_ = false; return false; }
    const size_t a = f.write(reinterpret_cast<const uint8_t*>(&h), sizeof(h));
    const size_t b = (a == sizeof(h))
        ? f.write(static_cast<const uint8_t*>(payload), length) : 0;
    f.flush();
    f.close();
    if (a != sizeof(h) || b != length) {
      ready_ = false;  // Prevent writes behind a possibly partial record.
      return false;
    }
    segmentBytes_ += required;
    ++recordsThisBoot_;
    return true;
  }

  bool ready() const { return ready_; }
  uint8_t beginStage() const { return beginStage_; }
  uint32_t bootId() const { return bootId_; }
  uint32_t generation() const { return generation_; }
  uint8_t slotCount() const {return slots_;}
  size_t recordsThisBoot() const { return recordsThisBoot_; }

  size_t totalBytes() const {
    size_t total = 0;
    for (uint8_t slot = 0; slot < slots_; ++slot) {
      File f = openSlot(slot);
      if (f) { total += f.size(); f.close(); }
    }
    return total;
  }

  File openSlot(uint8_t slot) const {
    if (!ready_ || slot >= slots_) return File();
    char path[32];
    pathFor(slot, path, sizeof(path));
    File f=SPIFFS.open(path, "r");
    if (f && f.isDirectory()) { f.close(); return File(); }
    return f;
  }

 private:
  void pathFor(uint8_t slot, char* out, size_t capacity) const {
    snprintf(out, capacity, "/%s_%u.bin", prefix_, static_cast<unsigned>(slot));
  }

  bool recordsValid(File& f, size_t size) {
    if (size < sizeof(SegmentHeader) || size > limit_ ||
        !f.seek(sizeof(SegmentHeader))) return false;
    size_t offset = sizeof(SegmentHeader);
    uint8_t chunk[256];
    while (offset < size) {
      RecordHeader h{};
      if (size - offset < sizeof(h) ||
          f.readBytes(reinterpret_cast<char*>(&h), sizeof(h)) != sizeof(h))
        return false;
      offset += sizeof(h);
      if (h.magic != kRecordMagic || h.version != kVersion ||
          h.type < static_cast<uint8_t>(Type::Decoded) ||
          h.type > static_cast<uint8_t>(Type::PrioritySample) ||
          h.payloadBytes == 0 || h.payloadBytes > kMaxPayloadBytes ||
          static_cast<size_t>(h.payloadBytes) > size - offset)
        return false;
      uint32_t state = 0xffffffffu;
      size_t remaining = h.payloadBytes;
      while (remaining) {
        const size_t n = remaining < sizeof(chunk) ? remaining : sizeof(chunk);
        if (f.readBytes(reinterpret_cast<char*>(chunk), n) != n)
          return false;
        state = crc32Update(state, chunk, n);
        remaining -= n;
      }
      if (~state != h.crc32) return false;
      offset += h.payloadBytes;
    }
    return offset == size;
  }

  bool startSegment(uint8_t slot, uint32_t generation) {
    char path[32];
    pathFor(slot, path, sizeof(path));
    if (SPIFFS.exists(path) && !SPIFFS.remove(path)) return false;
    File f = SPIFFS.open(path, "w");
    if (!f) return false;
    SegmentHeader h{};
    h.magic = kSegmentMagic;
    h.generation = generation;
    h.crc32 = crc32(reinterpret_cast<const uint8_t*>(&h), 8u);
    const bool ok = f.write(reinterpret_cast<const uint8_t*>(&h), sizeof(h)) == sizeof(h);
    f.flush();
    f.close();
    if (ok) {
      slot_ = slot;
      generation_ = generation;
      segmentBytes_ = sizeof(h);
    }
    return ok;
  }

  const char* prefix_;
  uint8_t slots_;
  size_t limit_;
  uint32_t fixedBoot_;
  uint32_t bootId_ = 0;
  uint32_t generation_ = 0;
  size_t segmentBytes_ = 0;
  size_t recordsThisBoot_ = 0;
  uint8_t slot_ = 0;
  bool ready_ = false;
  uint8_t beginStage_=0;
};
}  // namespace JoRDKSFlightLog
