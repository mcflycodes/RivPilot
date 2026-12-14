// Compile the real PandaSafety against a recording Panda. Python decodes card's
// Cap'n Proto blobs and supplies the reader fields, so no generated headers,
// native Params store, USB device or running daemons are needed.
#include <array>
#include <cstdint>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace cereal {
struct PandaState { enum class PandaType { RED_PANDA, TRES, CUATRO }; };

struct CarParams {
  enum class SafetyModel : uint16_t { ELM327 = 3, NO_OUTPUT = 19, RIVIAN = 33 };
  struct SafetyConfig {
    uint16_t model, primary;
    SafetyModel getSafetyModel() const { return static_cast<SafetyModel>(model); }
    uint16_t getSafetyParam() const { return primary; }
  };
  struct Reader {
    SafetyConfig config{};
    uint16_t alternative = 0;
    explicit Reader(const std::string &data) {
      std::istringstream input(data);
      if (!(input >> config.model >> config.primary >> alternative)) throw std::invalid_argument("CarParams");
    }
    auto getSafetyConfigs() const { return std::array{config}; }
    uint16_t getAlternativeExperience() const { return alternative; }
  };
};

struct CarParamsSP {
  struct Reader {
    uint16_t sp;
    explicit Reader(const std::string &data) : sp(std::stoi(data)) {}
    uint16_t getSafetyParam() const { return sp; }
  };
};
}

struct AlignedBuffer {
  std::string align(const char *data, size_t size) { return {data, size}; }
};

namespace capnp {
struct FlatArrayMessageReader {
  std::string data;
  explicit FlatArrayMessageReader(std::string data) : data(data) {}
  template<class T> auto getRoot() { return typename T::Reader(data); }
};
}

struct Params {
  static inline std::string cp, sp;
  static inline bool firmware_done = false, ready = false;
  bool getBool(const std::string &key) {
    return (key == "FirmwareQueryDone" && firmware_done) || (key == "ControlsReady" && ready);
  }
  void putBool(const std::string &, bool) {}
  std::string get(const std::string &key) {
    if (key == "CarParams") return cp;
    if (key == "CarParamsSP") return sp;
    throw std::invalid_argument(key);
  }
};

struct Panda {
  void set_alternative_experience(uint16_t alternative, uint16_t sp) {
    std::cout << "alternative " << alternative << " " << sp << "\n";
  }
  void set_safety_model(cereal::CarParams::SafetyModel model, uint16_t primary) {
    std::cout << "model " << static_cast<uint16_t>(model) << " " << primary << "\n";
  }
};

#define LOGW(...) ((void)0)
#include "selfdrive/pandad/panda_safety.cc"

int main() {
  std::getline(std::cin, Params::cp);
  std::getline(std::cin, Params::sp);
  Panda panda;
  PandaSafety safety(&panda);

  // Exercise each prerequisite independently with both parameter blobs already present.
  Params::ready = true;
  safety.configureSafetyMode(true);
  std::cout << "firmware done\n";
  Params::firmware_done = true;
  Params::ready = false;
  safety.configureSafetyMode(true);
  std::cout << "ready\n";
  Params::ready = true;
  safety.configureSafetyMode(true);
  std::cout << "repeat\n";
  safety.configureSafetyMode(true);
}
