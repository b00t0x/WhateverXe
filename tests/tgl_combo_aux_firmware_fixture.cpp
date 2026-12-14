#define FRAMEBUFFER_REPLAY_ROUTE_BLOCK
#include "tgl_edp_training_rate_fixture.cpp"
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/pci/IOPCIDevice.h>

// Use the SDK's actual virtual slots for the kernel boundary objects.
template<typename Method>
static size_t slot(Method method) {
    uintptr_t words[2];
    __builtin_memcpy(words,&method,sizeof(words));
    return (words[0]-1)/sizeof(uintptr_t);
}

extern "C" size_t fixtureFirmwareSlot(unsigned member) {
    switch (member) {
    case 2: return slot(static_cast<IOMemoryMap *(IOMemoryDescriptor::*)(IOOptionBits)>(&IOMemoryDescriptor::map));
    case 3: return slot(&IOMemoryMap::getVirtualAddress);
    case 4: return slot(&IOMemoryMap::getLength);
    case 5: return slot(static_cast<void (OSObject::*)() const>(&OSObject::release));
    case 6: return slot(static_cast<bool (IORegistryEntry::*)(const char *,void *,unsigned)>(&IORegistryEntry::setProperty));
    case 7: return slot(static_cast<bool (IORegistryEntry::*)(const char *,OSObject *)>(&IORegistryEntry::setProperty));
    case 8: return slot(static_cast<bool (IORegistryEntry::*)(const char *,bool)>(&IORegistryEntry::setProperty));
    case 9: return slot(static_cast<bool (IORegistryEntry::*)(const char *,unsigned long long,unsigned)>(&IORegistryEntry::setProperty));
    default: return 0;
    }
}

extern "C" void fixtureCaptureFirmware(IOPCIDevice *pci) {
    xe.xeProfile=XELP::identify(0x9a498086,1);
    xe.xelpReadFirmware(pci);
}

extern "C" bool fixtureWriteBlock(mach_vm_address_t,const uint8_t *,size_t);

mach_vm_address_t KernelPatcher::routeBlock(mach_vm_address_t address,const uint8_t *bytes,size_t length,bool,bool) {
    const bool written=fixtureWriteBlock(address,bytes,length);
    code=written ? Error::NoError : Error::Unsupported;
    return written ? address : 0;
}

extern "C" bool fixtureInstallComboAUX(size_t index,mach_vm_address_t base,size_t size,void *controller) {
    KernelPatcher patcher {};
    xe={};
    framebuffer.loadIndex=index;
    xe.currentFramebuffer=&framebuffer;
    xe.tglRequested=xe.tglActive=xe.tglPG1Poll=true;
    xe.xeProfile=XELP::identify(0x9a498086,1);
    xe.tglObservationController=controller;
    xe.tglPortByDDI=patcher.solveSymbol(index,"__ZN14AppleIntelPort12getPortByDDIEj");
    patcher.clearError();
    XE::callbackXE=&xe;
    return xe.processFramebufferKext(patcher,index,base,size) &&
        xe.tglComboAUXLifetimeReady && xe.tglTCNativeFunctions.complete() && xe.orgTGLRegisterRead;
}
