#include "kern_xe.hpp"

extern "C" mach_vm_address_t fixtureLookup(size_t, const char *);
extern "C" bool fixtureRoute(size_t, const char *, mach_vm_address_t, mach_vm_address_t *,
                             mach_vm_address_t, size_t, size_t);

static XE accelerator {};

KernelPatcher::Error KernelPatcher::getError() { return code; }
void KernelPatcher::clearError() { code = Error::NoError; }

mach_vm_address_t KernelPatcher::solveSymbol(size_t index, const char *symbol) {
    const auto result = fixtureLookup(index, symbol);
    code = result ? Error::NoError : Error::NoSymbolFound;
    return result;
}

bool KernelPatcher::routeMultiple(size_t index, RouteRequest *requests, size_t count,
                                  mach_vm_address_t base, size_t size, bool, bool) {
    for (size_t i = 0; i < count; ++i) {
        auto &request = requests[i];
        if (!fixtureRoute(index, request.symbol, request.to, request.org, base, size, count)) {
            code = Error::Unsupported;
            return false;
        }
    }
    return true;
}

bool KernelPatcher::routeMultipleShort(size_t index, RouteRequest *requests, size_t count,
                                       mach_vm_address_t base, size_t size, bool kernel, bool force) {
    return routeMultiple(index, requests, count, base, size, kernel, force);
}

extern "C" int fixtureAccelerator(size_t index, mach_vm_address_t base, size_t size,
                                  bool requested, bool adln) {
    KernelPatcher patcher {};
    accelerator = {};
    accelerator.adlnDetected = adln;
    accelerator.tglAcceleratorRequested = requested;
    XE::callbackXE = &accelerator;
    const bool result = accelerator.processTGLAccelerator(patcher, index, base, size);
    return patcher.getError() == KernelPatcher::Error::NoError ? result : -1;
}

template<typename Setter>
static size_t registrySlot(Setter setter) {
    // Decode the SDK's x86_64 virtual member pointer to place the recorder in
    // the correct slot of the otherwise unused registry object.
    struct { uintptr_t offset; intptr_t adjustment; } member;
    static_assert(sizeof(member) == sizeof(setter));
    memcpy(&member, &setter, sizeof(member));
    if (member.adjustment || !member.offset || (member.offset - 1) % sizeof(uintptr_t))
        return SIZE_MAX;
    return (member.offset - 1) / sizeof(uintptr_t);
}

extern "C" size_t fixtureRegistrySlot(bool number) {
    using BooleanSetter = bool (IORegistryEntry::*)(const char *, bool);
    using NumberSetter = bool (IORegistryEntry::*)(const char *, unsigned long long, unsigned);
    return number ? registrySlot(static_cast<NumberSetter>(&IORegistryEntry::setProperty))
                  : registrySlot(static_cast<BooleanSetter>(&IORegistryEntry::setProperty));
}
