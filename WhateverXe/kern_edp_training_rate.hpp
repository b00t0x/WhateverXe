// Compatibility between the donor's 8b/10b clock model and eDP's DPCD rate table.
#ifndef KERN_EDP_TRAINING_RATE_HPP
#define KERN_EDP_TRAINING_RATE_HPP

#include "kern_xelp_call_target.hpp"

namespace EDPTrainingRate {

constexpr uint32_t receiverCaps = 0x000;
constexpr uint32_t extendedReceiverCaps = 0x2200;
constexpr uint32_t edpRevision = 0x700;
constexpr uint32_t supportedLinkRates = 0x010;
constexpr uint32_t linkBWSet = 0x100;
constexpr uint32_t laneCountSet = 0x101;
constexpr uint32_t linkRateSet = 0x115;
constexpr uint8_t rateSelectMask = 0x7;
constexpr unsigned rateSlots = 8;

// The donor's per-port object fields are separate from DPCD addresses.
namespace NativePort {
constexpr uint32_t capsStart = 0x0c;
constexpr uint32_t capsSize = 0x108;
constexpr uint32_t dscSupport = 0x105;
constexpr uint32_t maxRateCode = 0x0f;
constexpr uint32_t clockUsesPlan = 0x114;
constexpr uint32_t capsValid = 0x115;
constexpr uint32_t enhancedFraming = 0x11a;
constexpr uint32_t plannedLanes = 0x124;
constexpr uint32_t plannedRateCode = 0x128;
}

inline bool validLanes(unsigned lanes) { return lanes == 1 || lanes == 2 || lanes == 4; }

struct Capabilities {
    uint8_t revision {}, maxLinkRate {}, maxLanes {}, extended {};
    bool read {};
    void capture(const uint8_t *bytes) {
        revision = bytes[0];
        maxLinkRate = bytes[1];
        maxLanes = bytes[2] & 0x1f;
        extended = bytes[14] & 0x80;
        read = true;
    }
    bool tableOnly() const {
        return read && revision >= 0x10 && revision != 0xff && maxLinkRate == 0;
    }
};

struct RateTable {
    uint8_t bytes[2 * rateSlots] {};

    uint32_t lineKbitPerSecond(unsigned slot) const {
        return (uint32_t(bytes[2 * slot + 1]) << 8 | bytes[2 * slot]) * 200U;
    }
    int slotFor(uint32_t donorCode) const {
        // Native SST lane and PLL programming accept these codes. At
        // 3.24 Gbit/s WEX delegates signal levels to the donor.
        if (donorCode != 0x06 && donorCode != 0x0a && donorCode != 0x0c && donorCode != 0x14 && donorCode != 0x1e)
            return -1;
        for (unsigned slot = 0; slot < rateSlots; ++slot) {
            const auto lineKbit = lineKbitPerSecond(slot);
            if (!lineKbit)
                break;
            if (lineKbit == donorCode * 270000U)
                return static_cast<int>(slot);
        }
        return -1;
    }
    uint8_t highestCode(uint8_t ceiling) const {
        constexpr uint8_t codes[] {0x1e, 0x14, 0x0c, 0x0a, 0x06};
        for (auto code : codes)
            if (code <= ceiling && slotFor(code) >= 0)
                return code;
        return 0;
    }
};

struct NativeCall {
    uint32_t offset;
    uint8_t arguments[10]; // mov imm32, %esi; mov imm32, %ecx
    uintptr_t returnAddress(uintptr_t image, uintptr_t target) const {
        const auto bytes = reinterpret_cast<const uint8_t *>(image + offset);
        if (memcmp(bytes, arguments, sizeof(arguments)))
            return 0;
        const auto call = bytes + sizeof(arguments);
        const auto site = reinterpret_cast<uintptr_t>(call);
        return XELPCall::targets(call, 5, site, target) ? site + 5 : 0;
    }
};

constexpr NativeCall extendedCapsCall {0x1df5f, {0xbe,0x00,0x22,0,0,0xb9,16,0,0,0}};
constexpr NativeCall edpRevisionCall {0x1e01f, {0xbe,0x00,0x07,0,0,0xb9,1,0,0,0}};
constexpr uint32_t normalTrainingEntry = 0x1ba02;
constexpr uint8_t normalTrainingFrame[] {0x55,0x48,0x89,0xe5,0x41,0x57,0x41,0x56,0x41,0x55,0x41,0x54,0x53,0x48,0x83,0xec,0x48};
constexpr NativeCall trainingWrites[] {
    {0x1bc20, {0xbe,0x00,0x01,0,0,0xb9,2,0,0,0}},
    {0x1c81f, {0xbe,0x00,0x01,0,0,0xb9,2,0,0,0}},
};

struct WriteOutcome {
    uintptr_t next;
    uint64_t result;
};

}
#endif
