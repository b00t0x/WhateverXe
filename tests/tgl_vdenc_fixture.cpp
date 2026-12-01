#include "kern_tgl_vdenc.hpp"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <optional>
#include <vector>

using mach_vm_address_t = uintptr_t;
using EndStream = uintptr_t (*)(void *, void *);
#define FunctionCast(function, address) reinterpret_cast<decltype(&function)>(address)

namespace {
constexpr char mediaEndSymbol[] = "__ZN24IGAccelVideoContextMedia16endCommandStreamER24IOAccelCommandStreamInfo";
constexpr char probeSymbol[] = "__ZN16IntelAccelerator5probeEP9IOServicePi";
constexpr size_t kextIndex = 17;
constexpr size_t mediaEndOffset = 0x40d62;
constexpr size_t baseEndOffset = 0x775f2;
constexpr size_t probeOffset = 0x238e2;

struct IORegistryEntry {
    std::optional<bool> mediaReady, noAccelReady;

    static IORegistryEntry *getRegistryRoot() {
        static IORegistryEntry registry;
        return &registry;
    }

    void setProperty(const char *key, bool value) {
        if (!std::strcmp(key, "TGLVDEncReady")) {
            assert(!mediaReady.has_value());
            mediaReady = value;
        } else {
            assert(!std::strcmp(key, "WhateverXeNoAccelGuardReady") && !noAccelReady.has_value());
            noAccelReady = value;
        }
    }
};

struct KernelPatcher {
    const uintptr_t image;
    const size_t imageSize;
    bool failLookup = false, failRoute = false, schedulerReady = true, error = false;
    bool prepared = false, finished = false, dsiPrepared = false;
    unsigned mediaLookups = 0, mediaRoutes = 0, probeRoutes = 0;
    std::optional<bool> mediaReadyAtFinish;
    EndStream mediaRoute = nullptr;
    uintptr_t probeRoute = 0;

    void clearError() { error = false; }

    template<class T>
    T solveSymbol(size_t index, const char *name, uintptr_t base, size_t size) {
        checkImage(index, base, size);
        if (!std::strcmp(name, mediaEndSymbol)) {
            assert(prepared && !finished);
            ++mediaLookups;
            error = failLookup;
            return failLookup ? 0 : base + mediaEndOffset;
        }
        assert(!std::strcmp(name, probeSymbol) && !prepared && !finished);
        return base + probeOffset;
    }

    struct RouteRequest {
        const char *symbol;
        uintptr_t to;
        uintptr_t *original;

        template<class T>
        RouteRequest(const char *symbol, T replacement)
            : symbol(symbol), to(reinterpret_cast<uintptr_t>(replacement)), original(nullptr) {}

        template<class T>
        RouteRequest(const char *symbol, T replacement, uintptr_t &delegate)
            : symbol(symbol), to(reinterpret_cast<uintptr_t>(replacement)), original(&delegate) {}
    };

    bool routeMultiple(size_t index, RouteRequest *route, size_t count, uintptr_t base, size_t size);

    void checkImage(size_t index, uintptr_t base, size_t size) const {
        assert(index == kextIndex && base == image && size == imageSize);
    }
};

struct XE {
    bool adlnDetected = false, tglAcceleratorRequested = true, dsiBackingHooksReady = false;
    uintptr_t orgTGLAcceleratorProbe = 0;

    struct TGLAcceleratorPreparation;
    bool processTGLAccelerator(KernelPatcher &, size_t, mach_vm_address_t, size_t);
    void prepareTGLAccelerator(KernelPatcher &, size_t, mach_vm_address_t, size_t, TGLAcceleratorPreparation &);
    bool finishTGLAccelerator(KernelPatcher &, size_t, mach_vm_address_t, size_t, const TGLAcceleratorPreparation &);

    bool processDSIBackingHooks(KernelPatcher &patcher, size_t index, uintptr_t base, size_t size) {
        patcher.checkImage(index, base, size);
        assert(!patcher.prepared);
        return patcher.dsiPrepared = true;
    }

    static void *wrapTGLAcceleratorProbe(void *, void *, int *) {
        assert(false && "The no-acceleration probe is outside this fixture");
        return nullptr;
    }
};

#include "production.inc"

bool KernelPatcher::routeMultiple(size_t index, RouteRequest *route, size_t count, uintptr_t base, size_t size) {
    checkImage(index, base, size);
    assert(count == 1 && !error);
    const auto &registry = *IORegistryEntry::getRegistryRoot();
    if (!std::strcmp(route->symbol, mediaEndSymbol)) {
        assert(prepared && !finished && mediaLookups == 1 && !registry.mediaReady.has_value());
        assert(!route->original && tglVDEncBaseEnd == base + baseEndOffset);
        ++mediaRoutes;
        error = failRoute;
        if (!failRoute)
            mediaRoute = reinterpret_cast<EndStream>(route->to);
    } else {
        assert(!std::strcmp(route->symbol, probeSymbol));
        assert(!prepared && !finished && !registry.noAccelReady.has_value() && route->original);
        ++probeRoutes;
        error = failRoute;
        if (!failRoute) {
            probeRoute = route->to;
            *route->original = base + probeOffset;
        }
    }
    return !failRoute;
}

void XE::prepareTGLAccelerator(KernelPatcher &patcher, size_t index, uintptr_t base, size_t size,
                               TGLAcceleratorPreparation &prepared) {
    patcher.checkImage(index, base, size);
    assert(!patcher.prepared && !patcher.finished && patcher.dsiPrepared == adlnDetected);
    patcher.prepared = true;
    prepared = {};
    prepared.pushWaitReady = patcher.schedulerReady;
}

bool XE::finishTGLAccelerator(KernelPatcher &patcher, size_t index, uintptr_t base, size_t size,
                              const TGLAcceleratorPreparation &prepared) {
    patcher.checkImage(index, base, size);
    assert(patcher.prepared && !patcher.finished && prepared.pushWaitReady == patcher.schedulerReady);
    patcher.finished = true;
    patcher.mediaReadyAtFinish = IORegistryEntry::getRegistryRoot()->mediaReady;
    return true;
}

struct Stream {
    static constexpr unsigned legacyWords = 2 + 6 + 37 + 4 + 4 + 2;
    static constexpr unsigned reservedWords = legacyWords * 7 + 4;
    static constexpr uint32_t words = reservedWords + (reservedWords & 1 ? 3 : 2);
    static constexpr uint32_t byteOffset = 32;

    uint32_t storage[words + 32] {};
    uint8_t info[64] {};

    Stream() {
        auto commands = storage + byteOffset / sizeof(uint32_t);
        commands[0] = 0x70800000;
        commands[1] = 2;
        commands[2] = 0x70810004;
        commands[4] = 1279 << 4;
        commands[5] = 0x48000003;
        commands[8] = 0x70840023;
        commands[45] = 0x70870002;
        commands[47] = 45;
        commands[49] = 0x12000002;
        commands[50] = 0x128a0;
        commands[51] = 0xabcde018;
        commands[52] = 0x12345678;
        commands[reservedWords - 4] = 0x185631;
        commands[reservedWords - 3] = legacyWords;
        commands[reservedWords - 1] = 0x185632;
        const uintptr_t base = reinterpret_cast<uintptr_t>(storage);
        const uint32_t capacityBytes = sizeof storage;
        std::memcpy(info + 8, &base, 8);
        std::memcpy(info + 0x10, &capacityBytes, 4);
        std::memcpy(info + 0x30, &byteOffset, 4);
        std::memcpy(info + 0x34, &words, 4);
        info[0x3c] = 1;
    }
};

constexpr uintptr_t nativeResult = 0xfedcba9876543210ULL;
struct NativeSubmission {
    Stream &stream;
    bool converted;
    unsigned calls = 0;
};

uintptr_t nativeEnd(void *context, void *streamInfo) {
    auto &submission = *static_cast<NativeSubmission *>(context);
    assert(streamInfo == submission.stream.info && ++submission.calls == 1);
    const auto info = submission.stream.info;
    uint32_t offset, count;
    std::memcpy(&offset, info + 0x30, 4);
    std::memcpy(&count, info + 0x34, 4);
    auto words = submission.stream.storage + offset / sizeof(uint32_t);
    assert(words[0] == (submission.converted ? 0x70800004 : 0x70800000));
    bool stored = false;
    for (unsigned at = 0; at < count;) {
        const unsigned length = TGLVDEnc::packetWords(words[at]);
        assert(length && length <= count - at);
        if ((words[at] & 0xff800000U) == 0x12000000) {
            assert(words[at] == (submission.converted ? 0x12080002U : 0x12000002U));
            assert(words[at + 1] == (submission.converted ? 0x8a0U : 0x128a0U));
            assert(words[at + 2] == 0xabcde018 && words[at + 3] == 0x12345678);
            stored = true;
        }
        at += length;
    }
    assert(!count || stored);
    offset += count * sizeof(uint32_t);
    std::memcpy(info + 0x30, &offset, 4);
    std::memset(info + 0x34, 0, 8);
    return nativeResult;
}

void checkWrapper(EndStream route) {
    // The installer already selected the exact native address. Model the
    // submission at that boundary and invoke the callback delivered to Lilu.
    const auto delegate = tglVDEncBaseEnd;
    tglVDEncBaseEnd = reinterpret_cast<uintptr_t>(nativeEnd);
    enum class StreamVariant { LegacyMarked, NotFinalized, MissingMarker, InsufficientCapacity, Empty };
    for (const auto variant : {StreamVariant::LegacyMarked, StreamVariant::NotFinalized,
                               StreamVariant::MissingMarker, StreamVariant::InsufficientCapacity,
                               StreamVariant::Empty}) {
        Stream stream;
        uint32_t count = Stream::words;
        if (variant == StreamVariant::NotFinalized) stream.info[0x3c] = 0;
        if (variant == StreamVariant::MissingMarker)
            stream.storage[Stream::byteOffset / sizeof(uint32_t) + Stream::reservedWords - 4] = 0;
        if (variant == StreamVariant::InsufficientCapacity) {
            const uint32_t capacityBytes = count * sizeof(uint32_t);
            std::memcpy(stream.info + 0x10, &capacityBytes, 4);
        }
        if (variant == StreamVariant::Empty) {
            count = 0;
            std::memcpy(stream.info + 0x34, &count, 4);
        }
        NativeSubmission submission {stream, variant == StreamVariant::LegacyMarked};
        assert(route(&submission, stream.info) == nativeResult && submission.calls == 1);
        uint32_t after, remaining;
        std::memcpy(&after, stream.info + 0x30, 4);
        std::memcpy(&remaining, stream.info + 0x34, 4);
        assert(after == Stream::byteOffset + count * sizeof(uint32_t) && remaining == 0);
    }
    tglVDEncBaseEnd = delegate;
}

enum class Result { Routed, LookupFailed, ImageRejected, RouteFailed };

void checkMedia(uintptr_t base, size_t size, Result expected, bool adlnDetected = false, bool schedulerReady = true) {
    auto &registry = *IORegistryEntry::getRegistryRoot();
    registry = {};
    tglVDEncBaseEnd = 0;
    KernelPatcher patcher {base, size};
    patcher.failRoute = expected == Result::RouteFailed;
    patcher.failLookup = expected == Result::LookupFailed;
    patcher.schedulerReady = schedulerReady;
    XE xe;
    xe.adlnDetected = adlnDetected;
    // VDEnc is optional; its readiness does not decide the entry result.
    assert(xe.processTGLAccelerator(patcher, kextIndex, base, size));
    if (expected == Result::Routed)
        assert(patcher.mediaRoute && "Missing VDEnc Media route from accelerator initialization");
    else
        assert(!patcher.mediaRoute);
    assert(registry.mediaReady == (expected == Result::Routed));
    assert(patcher.mediaReadyAtFinish == registry.mediaReady);
    assert(patcher.mediaLookups == 1 && patcher.finished && !patcher.error && !patcher.probeRoutes);
    assert(!registry.noAccelReady.has_value() && xe.dsiBackingHooksReady == xe.adlnDetected);

    const bool attemptedRoute = expected == Result::Routed || expected == Result::RouteFailed;
    assert(patcher.mediaRoutes == static_cast<unsigned>(attemptedRoute));
    assert(tglVDEncBaseEnd == (attemptedRoute ? base + baseEndOffset : 0));
    if (patcher.mediaRoute)
        checkWrapper(patcher.mediaRoute);
}

void checkNoAcceleration(uintptr_t base, size_t size, bool failRoute) {
    auto &registry = *IORegistryEntry::getRegistryRoot();
    registry = {};
    XE xe;
    xe.tglAcceleratorRequested = false;
    KernelPatcher patcher {base, size};
    patcher.failRoute = failRoute;
    assert(xe.processTGLAccelerator(patcher, kextIndex, base, size) == !failRoute);
    assert(patcher.probeRoutes == 1 && registry.noAccelReady == !failRoute);
    assert(patcher.probeRoute == (failRoute ? 0 : reinterpret_cast<uintptr_t>(XE::wrapTGLAcceleratorProbe)));
    assert(xe.orgTGLAcceleratorProbe == (failRoute ? 0 : base + probeOffset));
    assert(!patcher.mediaLookups && !patcher.mediaRoutes && !registry.mediaReady.has_value());
    assert(!patcher.prepared && !patcher.finished && !patcher.error);
}
}

extern "C" void checkRegistration(uintptr_t base, size_t size) {
    for (const bool adlnDetected : {false, true})
        for (const bool schedulerReady : {false, true})
            checkMedia(base, size, Result::Routed, adlnDetected, schedulerReady);
    checkMedia(base, size, Result::RouteFailed);
    checkMedia(base, size, Result::LookupFailed);
    checkMedia(base, 0x7795e, Result::ImageRejected);
    checkMedia(base, 0xdae7f, Result::ImageRejected);
    checkNoAcceleration(base, size, false);
    checkNoAcceleration(base, size, true);
    std::puts("PASS accelerator entry: Media route/readiness, optional failure, no-acceleration guard and routed wrapper");
    std::fflush(stdout);
}

extern "C" void checkRejectedImage(uintptr_t base, size_t size) {
    checkMedia(base, size, Result::ImageRejected);
}

int main() {
    // Minimal CPU image transcribed from the pinned donor. Fixed-driver mode
    // uses the actual image, its relocated vtable and the original thin tails.
    std::vector<uint8_t> image(0xdae80);
    const uint8_t mediaTail[] {0x55,0x48,0x89,0xe5,0x48,0x8d,0x05,0xc3,0x96,0x09,0,0x5d,0xff,0xa0,0x48,0x0a,0,0};
    const uint8_t baseHead[] {0x55,0x48,0x89,0xe5,0x41,0x57,0x41,0x56,0x41,0x55,0x41,0x54,0x53,0x50,0x49,0x89,0xf6,0x49,0x89,0xfd};
    const uint8_t segment[] {0x41,0x8b,0x5e,0x30,0x89,0xd8,0x83,0xe0,0xfc,0x49,0x03,0x46,0x08};
    const uint8_t count[] {0x41,0x8b,0x46,0x34,0x83,0xc0,0xfe,0x89,0x41,0x30};
    const uint8_t probe[] {0x55,0x48,0x89,0xe5,0x41,0x57,0x41,0x56,0x41,0x55,0x41,0x54,0x53,0x48,0x83,0xec,0x28};
    const uintptr_t base = reinterpret_cast<uintptr_t>(image.data());
    const uintptr_t baseEnd = base + baseEndOffset;
    std::memcpy(image.data() + mediaEndOffset, mediaTail, sizeof mediaTail);
    std::memcpy(image.data() + baseEndOffset, baseHead, sizeof baseHead);
    std::memcpy(image.data() + 0x7771d, segment, sizeof segment);
    std::memcpy(image.data() + 0x77751, count, sizeof count);
    std::memcpy(image.data() + 0xdae78, &baseEnd, sizeof baseEnd);
    std::memcpy(image.data() + probeOffset, probe, sizeof probe);
    checkRegistration(base, image.size());
}
