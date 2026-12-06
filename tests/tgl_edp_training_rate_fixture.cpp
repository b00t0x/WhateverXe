#include "kern_xe.hpp"

extern "C" mach_vm_address_t fixtureLookup(size_t, const char *);
extern "C" bool fixtureRoute(size_t, const char *, mach_vm_address_t, mach_vm_address_t *,
                             mach_vm_address_t, size_t, size_t, bool);

static XE xe {};
static KernelPatcher::KextInfo framebuffer {};

KernelPatcher::Error KernelPatcher::getError() { return code; }
void KernelPatcher::clearError() { code = Error::NoError; }

mach_vm_address_t KernelPatcher::solveSymbol(size_t index, const char *symbol) {
    const auto result = fixtureLookup(index, symbol);
    code = result ? Error::NoError : Error::NoSymbolFound;
    return result;
}

static bool fixtureRoutes(size_t index, KernelPatcher::RouteRequest *requests, size_t count,
                          mach_vm_address_t base, size_t size, bool shortOnly) {
    for (size_t i = 0; i < count; ++i) {
        auto &request = requests[i];
        if (!fixtureRoute(index, request.symbol, request.to, request.org, base, size, count, shortOnly))
            return false;
    }
    return true;
}

bool KernelPatcher::routeMultiple(size_t index, RouteRequest *requests, size_t count,
                                  mach_vm_address_t base, size_t size, bool, bool) {
    const bool routed = fixtureRoutes(index,requests,count,base,size,false);
    code = routed ? Error::NoError : Error::Unsupported;
    return routed;
}

bool KernelPatcher::routeMultipleShort(size_t index, RouteRequest *requests, size_t count,
                                       mach_vm_address_t base, size_t size, bool, bool) {
    const bool routed = fixtureRoutes(index,requests,count,base,size,true);
    code = routed ? Error::NoError : Error::Unsupported;
    return routed;
}

void KernelPatcher::applyLookupPatch(const LookupPatch *, uint8_t *, size_t) {
    code = Error::Unsupported;
}

void KernelPatcher::applyLookupPatch(const LookupPatch *) {
    code = Error::Unsupported;
}

#ifndef FRAMEBUFFER_REPLAY_ROUTE_BLOCK
extern "C" bool fixtureWriteBlock(mach_vm_address_t,const uint8_t *,size_t);
mach_vm_address_t KernelPatcher::routeBlock(mach_vm_address_t address, const uint8_t *bytes,
                                           size_t size, bool, bool) {
    const bool written = fixtureWriteBlock(address,bytes,size);
    code = written ? Error::NoError : Error::Unsupported;
    return written ? address : 0;
}
#endif

extern "C" bool fixtureInstallTrainingRate(size_t index, mach_vm_address_t base, size_t size,
                                            void *controller, uint32_t panelMask) {
    KernelPatcher patcher {};
    xe = {};
    framebuffer.loadIndex = index;
    xe.currentFramebuffer = &framebuffer;
    xe.tglRequested = xe.tglActive = true;
    xe.xeProfile.family = XELP::Family::TigerLake;
    xe.tglObservationController = controller;
    xe.firmwarePorts.status = XELP::VBT::Status::Valid;
    xe.firmwarePorts.present = 3;
    for (unsigned ddi=0; ddi<2; ++ddi)
        xe.firmwarePorts.port[ddi].type = (panelMask & (1U << ddi)) ? 0x1004 : 0x14;
    XE::callbackXE = &xe;
    if (!xe.processKextFull(patcher,index,base,size))
        return false;
#ifdef TRAINING_RATE_BASELINE
    return false;
#else
    return xe.tglTrainingRateReady;
#endif
}

extern "C" size_t fixturePropertySlot(bool number) {
    using Boolean = bool (IORegistryEntry::*)(const char *, bool);
    using Number = bool (IORegistryEntry::*)(const char *, unsigned long long, unsigned);
    uintptr_t member[2];
    if (number) {
        const auto method = static_cast<Number>(&IORegistryEntry::setProperty);
        memcpy(member,&method,sizeof(member));
    } else {
        const auto method = static_cast<Boolean>(&IORegistryEntry::setProperty);
        memcpy(member,&method,sizeof(member));
    }
    return (member[0]-1)/sizeof(uintptr_t);
}
