#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <vector>

// Rivian: short keep-alive for openpilot's 100 Hz control frames.
//
// Fill only short gaps in the replacement steering, status and cruise streams.
// Preserve cancellation, but never extend an ACC request with a synthetic stalk
// press. Every frame still passes the Panda TX checks. After filling, adjust
// counters on subsequent real frames so the sequence remains continuous.

struct KeepaliveFrame {
  uint32_t addr;
  uint8_t bus;
  uint8_t len;
  uint8_t dat[8];
};

class RivianKeepalive {
public:
  static constexpr uint64_t GAP_NS = 25000000ULL;     // sendcan is 10 ms; start filling after 25 ms of silence
  static constexpr uint64_t PERIOD_NS = 10000000ULL;  // then one frame every 10 ms
  static constexpr int MAX_FILL_FRAMES = 15;          // ~150 ms, then let the car fault as before
  static constexpr uint64_t STALE_NS = 50000000ULL;   // only repeat messages that were part of the live stream
  static constexpr uint8_t COUNTER_MOD = 15;          // counters run 0-14

  static uint8_t checksum(const uint8_t *dat, size_t len, uint8_t xor_out) {
    uint8_t crc = 0;
    for (size_t i = 1; i < len; i++) {
      crc ^= dat[i];
      for (int b = 0; b < 8; b++) {
        crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ 0x1D) : (uint8_t)(crc << 1);
      }
    }
    return crc ^ xor_out;
  }

  // true once a fill has shifted any counter, i.e. real frames now need rewriting
  bool needs_rewrite() const {
    for (const auto &s : slots) {
      if (s.offset != 0) return true;
    }
    return false;
  }

  // Call for every frame of a real sendcan message. Remembers tracked frames and, if a previous fill
  // shifted that message's counter, rewrites counter and checksum in place. Returns true if dat changed.
  bool on_frame(uint32_t addr, uint8_t bus, uint8_t *dat, size_t len, uint64_t now_ns) {
    Slot *s = find(addr, bus);
    if (s == nullptr || len != s->len) return false;

    const bool limited = addr == 0x110 && limit_angle(dat, now_ns);
    memcpy(s->last, dat, len);
    s->last_ns = now_ns;

    if (!limited && s->offset == 0) return false;
    apply(*s, dat);
    return true;
  }

  // Call after a real sendcan message was handled. Returns how many fills the gap before it needed.
  int on_real_message(uint64_t now_ns) {
    int filled = fills_in_gap;
    last_gap_ns = (filled > 0) ? (now_ns - last_real_ns) : 0;
    fills_in_gap = 0;
    last_real_ns = now_ns;
    return filled;
  }

  uint64_t last_gap() const { return last_gap_ns; }

  // Forget commands immediately while retaining offsets for the next live message.
  void stop() {
    last_real_ns = 0;
    fills_in_gap = 0;
    for (auto &s : slots) s.last_ns = 0;
  }

  // Call while sendcan is quiet. Returns the frames to send now, empty if no fill is due.
  std::vector<KeepaliveFrame> fill(uint64_t now_ns) {
    std::vector<KeepaliveFrame> out;
    if (last_real_ns == 0 || fills_in_gap >= MAX_FILL_FRAMES) return out;

    if (now_ns - last_real_ns >= GAP_NS + MAX_FILL_FRAMES * PERIOD_NS) {
      stop();
      return out;
    }

    const uint64_t due_ns = (fills_in_gap == 0) ? (last_real_ns + GAP_NS) : (last_fill_ns + PERIOD_NS);
    if (now_ns < due_ns) return out;

    for (auto &s : slots) {
      // skip messages card wasn't sending right before the gap
      if (s.last_ns == 0 || s.last_ns + STALE_NS < last_real_ns) continue;

      s.offset = (s.offset + 1) % COUNTER_MOD;

      KeepaliveFrame &f = out.emplace_back();
      f.addr = s.addr;
      f.bus = s.bus;
      f.len = s.len;
      memcpy(f.dat, s.last, s.len);
      // A gap may preserve idle or cancel, never extend an ACC engagement gesture.
      if (s.addr == 0x162 && (f.dat[7] & 7U) > 1U) f.dat[7] &= 0xf8U;
      apply(s, f.dat);
    }

    if (!out.empty()) {
      fills_in_gap++;
      // stay on a 10 ms grid when polled a little late, so the poll interval doesn't stretch the period
      last_fill_ns = (now_ns - due_ns < PERIOD_NS) ? due_ns : now_ns;
    }
    return out;
  }

private:
  struct Slot {
    uint32_t addr;
    uint8_t bus;
    uint8_t len;
    uint8_t xor_out;
    uint8_t offset = 0;    // fill frames sent so far, mod 15
    uint8_t last[8] = {};  // last real frame, as card sent it
    uint64_t last_ns = 0;
  };

  // all are sent by card at 100 Hz: checksum in byte 0, counter (0-14) in the low nibble of byte 1
  std::array<Slot, 5> slots = {{
    {0x100, 0, 8, 0x5F},  // ACM_Status
    {0x110, 0, 8, 0x41},  // ACM_SteeringControl
    {0x120, 0, 8, 0x63},  // ACM_lkaHbaCmd
    {0x160, 0, 5, 0x12},  // ACM_longitudinalRequest
    {0x162, 2, 8, 0xD1},  // VDM_AdasSts, the VDM's status relayed to the stock ACM
  }};

  uint64_t last_real_ns = 0;
  uint64_t last_fill_ns = 0;
  uint64_t last_gap_ns = 0;
  int fills_in_gap = 0;

  Slot *find(uint32_t addr, uint8_t bus) {
    for (auto &s : slots) {
      if (s.addr == addr && s.bus == bus) return &s;
    }
    return nullptr;
  }

  // Card can run on time while pandad stalls. Charge actual sends against
  // the same 20 ms bucket as rivian.h. Identical fills cost no movement.
  uint64_t angle_us = 0;
  int credit_us = 0;
  int last_angle = -1;
  int last_target = -1;

  bool limit_angle(uint8_t *dat, uint64_t now_ns) {
    const uint64_t now_us = now_ns / 1000;
    credit_us = std::min(20000, credit_us + static_cast<int>(std::min<uint64_t>(20000, now_us - angle_us)));
    angle_us = now_us;
    const int target = (dat[2] << 7) | (dat[3] >> 1);
    int sent = target;
    if ((dat[1] & 0x30) && last_angle >= 0) {
      // Never catch up faster than card's speed-dependent slew. Allow a
      // single count to converge when the requested angle stops moving.
      const int step = std::min({25, credit_us / 400, std::max(1, std::abs(target - last_target))});
      sent = std::clamp(target, last_angle - step, last_angle + step);
      credit_us -= 400 * std::abs(sent - last_angle);
    }
    last_target = target;
    last_angle = sent;
    if (sent == target) return false;
    dat[2] = sent >> 7;
    dat[3] = ((sent & 0x7f) << 1) | (dat[3] & 1);
    return true;
  }

  static void apply(const Slot &s, uint8_t *dat) {
    const uint8_t counter = (uint8_t)(((dat[1] & 0x0F) + s.offset) % COUNTER_MOD);
    dat[1] = (dat[1] & 0xF0) | counter;
    dat[0] = checksum(dat, s.len, s.xor_out);
  }
};
