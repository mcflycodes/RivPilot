#pragma once

#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "openpilot/cereal/gen/cpp/car.capnp.h"
#include "openpilot/cereal/messaging/messaging.h"
#include "common/params.h"
#include "common/swaglog.h"
#include "common/timing.h"
#include "selfdrive/pandad/panda.h"
#include "selfdrive/pandad/rivian_keepalive.h"

// RivPilot: puts RivianKeepalive (rivian_keepalive.h) into pandad's sendcan thread.
//
// Only ever on for a Rivian on the xnor angle harness, where openpilot's frames replace the stock ACM's.
// For every other car, and with NO_RIVIAN_KEEPALIVE set, send() returns false and pandad sends the message
// itself exactly as before.
class RivianSendcan {
public:
  explicit RivianSendcan(SubSocket *subscriber) : subscriber(subscriber) {}

  void reset() {
    if (on) subscriber->setTimeout(IDLE_TIMEOUT_MS);
    on = false;
    car_checks = 0;
    last_car_check_ns = 0;
    last_sendcan_ns = 0;
    keepalive = RivianKeepalive();
  }

  // sendcan timed out
  void on_quiet(Panda *panda) {
    if (!on) return;

    const uint64_t now = nanos_since_boot();
    if (now - last_sendcan_ns > NEW_DRIVE_NS) {
      // sendcan is gone (offroad or card restarted), start over on the next drive
      reset();
      return;
    }

    const auto frames = keepalive.fill(now);
    if (!frames.empty()) {
      MessageBuilder msg;
      auto out = msg.initEvent().initSendcan(frames.size());
      for (size_t i = 0; i < frames.size(); ++i) {
        out[i].setAddress(frames[i].addr);
        out[i].setSrc(frames[i].bus);
        out[i].setDat(kj::arrayPtr(frames[i].dat, frames[i].len));
      }
      panda->can_send(out.asReader());
    }
  }

  // A fresh sendcan message. Returns true if it was sent here, false if pandad should send it unchanged.
  bool send(Panda *panda, const capnp::List<cereal::CanData>::Reader &frames, uint64_t sent_ns, bool valid) {
    const uint64_t now = nanos_since_boot();
    if (now - last_sendcan_ns > NEW_DRIVE_NS) {
      reset();  // new drive
    }
    // CarParams is written before card starts sending: look it up in the first few seconds of each drive
    if (allowed && !on && car_checks < 10 && (now - last_car_check_ns > 1000000000ULL)) {
      last_car_check_ns = now;
      car_checks++;
      if (angle_harness()) {
        on = true;
        subscriber->setTimeout(KEEPALIVE_TIMEOUT_MS);
        LOGW("rivian sendcan keepalive on");
      }
    }
    last_sendcan_ns = now;
    if (!on) return false;

    if (frames.size() == 0) {
      reset();
      return true;
    }
    if (now - sent_ns >= RivianKeepalive::STALE_NS) {
      keepalive.stop();
      return true;
    }

    if (!keepalive.needs_rewrite()) {
      // nothing has been filled yet: remember the control frames and pass the message through untouched
      for (const auto &f : frames) {
        const auto dat = f.getDat();
        uint8_t buf[8];
        if (dat.size() <= sizeof(buf)) {
          memcpy(buf, dat.begin(), dat.size());
          keepalive.on_frame(f.getAddress(), f.getSrc(), buf, dat.size(), now);
        }
      }
      panda->can_send(frames);
    } else {
      // a fill moved the counters on: shift the counters of the control frames to match
      MessageBuilder out_msg;
      auto out = out_msg.initEvent().initSendcan(frames.size());
      for (size_t i = 0; i < frames.size(); ++i) {
        const auto dat = frames[i].getDat();
        out[i].setAddress(frames[i].getAddress());
        out[i].setSrc(frames[i].getSrc());
        uint8_t buf[8];
        if (dat.size() <= sizeof(buf)) {
          memcpy(buf, dat.begin(), dat.size());
          keepalive.on_frame(frames[i].getAddress(), frames[i].getSrc(), buf, dat.size(), now);
          out[i].setDat(kj::arrayPtr(buf, dat.size()));
        } else {
          out[i].setDat(dat);
        }
      }
      panda->can_send(out.asReader());
    }

    const int filled = keepalive.on_real_message(now);
    if (!valid) keepalive.stop();
    if (filled > 0) {
      LOGE("rivian sendcan keepalive: filled %d frames, sendcan gap %.1f ms", filled, keepalive.last_gap() / 1e6);
    }
    return true;
  }

private:
  static constexpr int IDLE_TIMEOUT_MS = 100;  // pandad's own sendcan timeout
  static constexpr int KEEPALIVE_TIMEOUT_MS = 2;
  static constexpr uint64_t NEW_DRIVE_NS = 2000000000ULL;
  static constexpr uint32_t RIVIAN_FLAG_ANGLE_HARNESS = 2;  // opendbc RivianFlags.ANGLE_HARNESS

  // true if the car openpilot is controlling is a Rivian on the angle harness
  bool angle_harness() {
    std::string cp_bytes = params.get("CarParams");
    if (cp_bytes.empty()) return false;

    AlignedBuffer aligned_buf;
    capnp::FlatArrayMessageReader cmsg(aligned_buf.align(cp_bytes.data(), cp_bytes.size()));
    const auto CP = cmsg.getRoot<cereal::CarParams>();
    return !CP.getPassive() && !CP.getDashcamOnly() && CP.getBrand() == kj::StringPtr("rivian") &&
           (CP.getFlags() & RIVIAN_FLAG_ANGLE_HARNESS) != 0;
  }

  SubSocket *subscriber;
  Params params;
  RivianKeepalive keepalive;
  const bool allowed = getenv("NO_RIVIAN_KEEPALIVE") == nullptr;
  bool on = false;
  uint64_t last_sendcan_ns = 0;
  uint64_t last_car_check_ns = 0;
  int car_checks = 0;
};
