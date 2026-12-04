#include "kern_xe.hpp"

extern "C" mach_vm_address_t fixtureLookup(size_t, const char *);
extern "C" bool fixtureRoute(size_t, const char *, mach_vm_address_t, mach_vm_address_t *,
                             mach_vm_address_t, size_t, size_t);

static XE xe {};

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

extern "C" bool fixtureInstallTrainingRate(size_t index, mach_vm_address_t base, size_t size,
                                            void *controller, uint32_t panelMask) {
    KernelPatcher patcher {};
    xe = {};
    xe.tglActive = true;
    xe.xeProfile.family = XELP::Family::TigerLake;
    xe.tglObservationController = controller;
    xe.firmwarePorts.status = XELP::VBT::Status::Valid;
    xe.firmwarePorts.present = 3;
    for (unsigned ddi=0; ddi<2; ++ddi)
        xe.firmwarePorts.port[ddi].type = (panelMask & (1U << ddi)) ? 0x1004 : 0x14;
    XE::callbackXE = &xe;
#ifdef TRAINING_RATE_BASELINE
    // These are the three relevant entries of the predecessor's
    // processKextFull connection/AUX registration. The wrappers are the
    // predecessor's full production object.
    KernelPatcher::RouteRequest routes[] {
        {"__ZN14AppleIntelPort12linkTrainingEP18AGDCDPPortConfig_t", XE::wrapTGLPortTraining, xe.orgTGLPortTraining},
        {"__ZN14AppleIntelPort7readAUXEjPvj", XE::wrapTGLReadAUX, xe.orgTGLReadAUX},
        {"__ZN14AppleIntelPort8writeAUXEjPvj", XE::wrapTGLWriteAUX, xe.orgTGLWriteAUX}
    };
    patcher.routeMultiple(index,routes,3,base,size);
    return false;
#else
    xe.processTGLPathObservations(patcher,index,base,size);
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
