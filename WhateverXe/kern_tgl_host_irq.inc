// Fixed-donor interrupt bridge registration and shared bank 1 ownership.
// The enclosing translation unit supplies the MMIO/clock adapter.
#include "kern_xelp_video_irq.hpp"

namespace {
using XELPIRQRead=void (*)(void *,uint64_t *,uint32_t);
constexpr unsigned MediaForceWakeDomain = 4;
constexpr unsigned NativeVCS0Type = 3, NativeVCS2Type = 4, NativeVECS0Type = 5;
static XELPIRQRead xelpIRQBank0[4] {};
static void (*xelpIRQDispatch)(void *,const uint64_t *);
static void (*xelpIRQWake)(void *,bool,unsigned);
static IOSimpleLock *xelpIRQLock;
static IOTimerEventSource *xelpIRQTimer;
static IOWorkLoop *xelpIRQLoop;
static thread_call_t xelpIRQCall;
static bool xelpIRQInstalled;
static OSObject *xelpIRQBridge;
static XELPVideoIRQ::State xelpIRQState;
static bool xelpIRQEnabled,xelpIRQArmed;
static XELPVideoIRQIO xelpIRQIO(void *bridge) {
 auto owner=*reinterpret_cast<uint8_t **>(static_cast<uint8_t *>(bridge)+0x10);
 return {*reinterpret_cast<volatile uint8_t **>(owner+0x1240)};
}
static void xelpIRQArm() {
 if(xelpIRQState.pending && !xelpIRQArmed) {
  xelpIRQArmed=true;
  if(xelpIRQCall) {
   uint64_t deadline;
   clock_interval_to_deadline(xelpIRQState.delayMS,kMillisecondScale,&deadline);
   thread_call_enter_delayed(xelpIRQCall,deadline);
  } else {
   xelpIRQTimer->setTimeoutMS(xelpIRQState.delayMS);
  }
 }
}
static void xelpIRQRetry(OSObject *,IOTimerEventSource *) {
 // Dedicated WEX loop: native stop holds IOAccel locks that the accelerator
 // workloop GART collector also needs. Never join that native gate here.
 // All native leaves below already run on the hardware IRQ path; no sleeping
 // IOAccel calls are made. Stop joins this source before releasing the bridge.
 const auto entryPrior=IOSimpleLockLockDisableInterrupt(xelpIRQLock);
 auto bridge=xelpIRQEnabled ? xelpIRQBridge : nullptr;
 IOSimpleLockUnlockEnableInterrupt(xelpIRQLock,entryPrior);
 if(!bridge)return;
 auto owner=*reinterpret_cast<void **>(reinterpret_cast<uint8_t *>(bridge)+0x10);
 xelpIRQWake(owner,true,MediaForceWakeDomain);
 const auto prior=IOSimpleLockLockDisableInterrupt(xelpIRQLock);
 xelpIRQArmed=false;
 uint64_t events=0;
 // Stop can close admission while this callout is acquiring forcewake.
 if(xelpIRQEnabled) {
  auto io=xelpIRQIO(bridge);
  XELPVideoIRQ::service(io,xelpIRQState,io.read(XELPVideoIRQ::Bank),events,true);
  xelpIRQArm();
 }
 IOSimpleLockUnlockEnableInterrupt(xelpIRQLock,prior);
 // Deliver identities acquired before admission closed. Stop joins the
 // callout before native disable and keeps the bridge alive through dispatch.
 // A timeout never manufactures a stamp or a CSB event.
 if(events)xelpIRQDispatch(bridge,&events);
 xelpIRQWake(owner,false,MediaForceWakeDomain);
}
static void xelpIRQThreadRetry(thread_call_param_t,thread_call_param_t) {
 xelpIRQRetry(nullptr,nullptr);
}
static bool xelpIRQPrepare() {
 xelpIRQLock=IOSimpleLockAlloc();
 if(!xelpIRQLock)return false;

 // Acquire a working retry source before replacing the donor bank reader.
 // It belongs to the plugin: restarting a bridge does not reattach the timer.
 xelpIRQTimer=IOTimerEventSource::timerEventSource(
  kIOTimerEventSourceOptionsPriorityWorkLoop,IORegistryEntry::getRegistryRoot(),xelpIRQRetry);
 if(xelpIRQTimer) {
  xelpIRQLoop=IOWorkLoop::workLoop();
  if(xelpIRQLoop && xelpIRQLoop->addEventSource(xelpIRQTimer)==kIOReturnSuccess) {
   xelpIRQTimer->enable();
   return true;
  }
  OSSafeReleaseNULL(xelpIRQLoop);
  OSSafeReleaseNULL(xelpIRQTimer);
 }
 xelpIRQCall=thread_call_allocate_with_options(xelpIRQThreadRetry,nullptr,
  THREAD_CALL_PRIORITY_KERNEL,THREAD_CALL_OPTIONS_ONCE);
 if(xelpIRQCall)return true;
 IOSimpleLockFree(xelpIRQLock);xelpIRQLock=nullptr;
 return false;
}
static bool xelpIRQBind(void *bridge) {
 if(!xelpIRQInstalled)return true; // The donor still owns both banks.
 if(xelpIRQBridge)return xelpIRQBridge==bridge;
 xelpIRQBridge=static_cast<OSObject *>(bridge);xelpIRQBridge->retain();
 return true;
}
static void xelpIRQStart(void *bridge) {
 if(xelpIRQBridge!=bridge)return;
 const auto prior=IOSimpleLockLockDisableInterrupt(xelpIRQLock);
 // Native class-enable clears old IIRs and initializes masks. This is an
 // explicit epoch invalidation, not a successful delivery of pending work.
 XELPVideoIRQ::retire(xelpIRQState);
 // getGPUInfo publishes a native engine-type bitset at +0x1300. Convert
 // its fuse-based enumeration to bank 1 selector bits before admitting
 // identities. A foreign identity cannot add an engine to that enumeration.
 auto owner=*reinterpret_cast<uint8_t **>(static_cast<uint8_t *>(bridge)+0x10);
 const auto nativeTypes=*reinterpret_cast<uint64_t *>(owner+0x1300);
 using namespace XELPVideoIRQ;
 xelpIRQState.present =
    (nativeTypes & (1ULL << NativeVCS0Type) ? selectorBits[VCS0Slot] : 0) |
    (nativeTypes & (1ULL << NativeVCS2Type) ? selectorBits[VCS2Slot] : 0) |
    (nativeTypes & (1ULL << NativeVECS0Type) ? selectorBits[VECS0Slot] : 0);
 xelpIRQEnabled=true;
 IOSimpleLockUnlockEnableInterrupt(xelpIRQLock,prior);
}
static IOReturn xelpIRQCancelTimer(OSObject *,void *,void *,void *,void *) {
 xelpIRQTimer->cancelTimeout();
 return kIOReturnSuccess;
}
static void xelpIRQStop(void *bridge) {
 if(xelpIRQBridge!=bridge)return;
 const auto prior=IOSimpleLockLockDisableInterrupt(xelpIRQLock);
 xelpIRQEnabled=false;xelpIRQArmed=false;
 IOSimpleLockUnlockEnableInterrupt(xelpIRQLock,prior);
 // Admission and rearming are closed. Join the last callback on its own
 // execution context before dropping the bridge or allowing another epoch.
 if(xelpIRQCall)thread_call_cancel_wait(xelpIRQCall);
 else xelpIRQLoop->runAction(xelpIRQCancelTimer,nullptr);
 // Retire unresolved selectors after the join. The callback can no longer
 // recreate an obligation, and retirement delivers no native event.
 const auto finalPrior=IOSimpleLockLockDisableInterrupt(xelpIRQLock);
 XELPVideoIRQ::retire(xelpIRQState);
 IOSimpleLockUnlockEnableInterrupt(xelpIRQLock,finalPrior);
 xelpIRQBridge->release();xelpIRQBridge=nullptr;
 // The private loop, timer and spinlock are plugin-lifetime resources.
}
static bool xelpIRQSerialize(void *,void *,OSSerialize *serializer) {
 const auto prior=IOSimpleLockLockDisableInterrupt(xelpIRQLock);
 const auto s=xelpIRQState;
 IOSimpleLockUnlockEnableInterrupt(xelpIRQLock,prior);
 const uint64_t q[]={1,s.pending,s.timeouts,s.foreign,s.unknown,s.retries,s.resolved,s.retired,
  s.lastSelector,s.lastIdentity,s.delayMS};
 auto data=OSData::withBytes(q,sizeof(q));if(!data)return false;
 const bool ok=data->serialize(serializer);data->release();return ok;
}
static void xelpVideoIRQ(void *bridge,uint64_t *events) {
 auto io=xelpIRQIO(bridge);*events=0;
 const auto master=io.read(0x190010);
 if(master&1) {
  const auto bank=io.read(0x190018);
  if(bank) {for(auto read:xelpIRQBank0)read(bridge,events,bank);io.write(0x190018,bank);}
 }
 // Replace the entire bank1 owner, including VECS: a late VCS identity must
 // never be consumed by native's position-based VECS reader (or vice versa).
 const auto prior=IOSimpleLockLockDisableInterrupt(xelpIRQLock);
 if((master&2) && xelpIRQEnabled && xelpIRQBridge==bridge) {
  XELPVideoIRQ::service(io,xelpIRQState,io.read(XELPVideoIRQ::Bank),*events,false);
  xelpIRQArm();
 }
 IOSimpleLockUnlockEnableInterrupt(xelpIRQLock,prior);
}

// Qualify the parent reader, native bank 0 leaves and service consumer
// before replacing bank 1. Without a retry source, leave the donor in charge.
static bool installXELPVideoIRQ(KernelPatcher &patcher, size_t index,
                               mach_vm_address_t address, size_t size) {
    const char *symbol = "__ZN17IGInterruptBridge22readAndClearInterruptsER8IGBitSetILm46EE";
    const uint8_t head[] {0x55,0x48,0x89,0xe5,0x41,0x57,0x41,0x56,0x41,0x54,0x53};
    const uint8_t tail[] {0x44,0x89,0xb8,0x1c,0,0x19,0};
    const struct {const char *symbol; uint32_t offset;} readers[] {
        {"__ZN17IGInterruptBridge25readAndClearRCSInterruptsER8IGBitSetILm46EEj", 0x4b0c0},
        {"__ZN17IGInterruptBridge25readAndClearCCSInterruptsER8IGBitSetILm46EEj", 0x4b116},
        {"__ZN17IGInterruptBridge25readAndClearBCSInterruptsER8IGBitSetILm46EEj", 0x4b16c},
        {"__ZN17IGInterruptBridge25readAndClearGuCInterruptsER8IGBitSetILm46EEj", 0x4b1c2}
    };
    bool ready = size > 0x4B480 &&
        patcher.solveSymbol<mach_vm_address_t>(index,symbol,address,size) == address+0x4AFF0 &&
        !memcmp(reinterpret_cast<void *>(address+0x4AFF0),head,sizeof(head)) &&
        !memcmp(reinterpret_cast<void *>(address+0x4B0AF),tail,sizeof(tail));
    for (unsigned n=0; n<arrsize(readers) && ready; ++n) {
        const auto method = patcher.solveSymbol<mach_vm_address_t>(index,readers[n].symbol,address,size);
        ready = method == address+readers[n].offset;
        xelpIRQBank0[n] = reinterpret_cast<XELPIRQRead>(method);
    }
    const auto service = patcher.solveSymbol<mach_vm_address_t>(index,
        "__ZN17IGInterruptBridge17serviceInterruptsERK8IGBitSetILm46EE",address,size);
    const auto wake = patcher.solveSymbol<mach_vm_address_t>(index,
        "__ZN16IntelAccelerator22SafeForceWakeInterruptEbj",address,size);
    ready = ready && service == address+0x4B3A0 && wake == address+0x2DA26;
    xelpIRQDispatch = reinterpret_cast<decltype(xelpIRQDispatch)>(service);
    xelpIRQWake = reinterpret_cast<decltype(xelpIRQWake)>(wake);
    patcher.clearError();
    if (ready && xelpIRQPrepare()) {
        KernelPatcher::RouteRequest videoIRQ {symbol,xelpVideoIRQ};
        ready = patcher.routeMultiple(index,&videoIRQ,1,address,size);
        xelpIRQInstalled = ready;
    }
    if (xelpIRQInstalled) {
        if (auto live = OSSerializer::forTarget(nullptr,xelpIRQSerialize)) {
            IORegistryEntry::getRegistryRoot()->setProperty("XELPVideoIRQState",live);
            live->release();
        }
    }
    patcher.clearError();
    return ready;
}
}

void XE::wrapTGLHostIRQClassEnable(void *bridge) {
 auto owner=*reinterpret_cast<void **>(static_cast<uint8_t *>(bridge)+0x10);
 auto r=owner && owner==tglHost.owner ? tglFBIRQBegin(5,callbackXE->tglObservationController,
  reinterpret_cast<uintptr_t>(bridge),reinterpret_cast<uintptr_t>(__builtin_return_address(0))) : nullptr;
 xelpIRQStop(bridge); // Join the previous epoch before native resets its latch/masks.
 if(!xelpIRQBind(bridge)) {
  IORegistryEntry::getRegistryRoot()->setProperty("XELPVideoIRQReady",false);
  SYSLOG("igfx","video IRQ bridge already owned");return;
 }
 FunctionCast(wrapTGLHostIRQClassEnable,callbackXE->orgTGLHostIRQClassEnable)(bridge);
 xelpIRQStart(bridge);
 IORegistryEntry::getRegistryRoot()->setProperty("XELPVideoIRQReady",xelpIRQInstalled);
 tglFBIRQEnd(r,0);
}
void XE::wrapTGLHostIRQClassDisable(void *bridge) {
 auto owner=*reinterpret_cast<void **>(static_cast<uint8_t *>(bridge)+0x10);
 auto r=owner && owner==tglHost.owner ? tglFBIRQBegin(6,callbackXE->tglObservationController,
  reinterpret_cast<uintptr_t>(bridge),reinterpret_cast<uintptr_t>(__builtin_return_address(0))) : nullptr;
 xelpIRQStop(bridge);
 IORegistryEntry::getRegistryRoot()->setProperty("XELPVideoIRQReady",false);
 FunctionCast(wrapTGLHostIRQClassDisable,callbackXE->orgTGLHostIRQClassDisable)(bridge);
 tglFBIRQEnd(r,0);
}

bool XE::installTGLHostObservation(KernelPatcher &patcher,size_t index,mach_vm_address_t address,size_t size) {
    if (!checkKernelArgument("-disablegfxfirmware")) return true;

    KernelPatcher::RouteRequest host[] {
        {"__ZN17IGInterruptBridge6enableEv",wrapTGLHostIRQEnable,orgTGLHostIRQEnable},
        {"__ZN17IGInterruptBridge16enableInterruptsEv",wrapTGLHostIRQClassEnable,orgTGLHostIRQClassEnable},
        {"__ZN17IGInterruptBridge17disableInterruptsEv",wrapTGLHostIRQClassDisable,orgTGLHostIRQClassDisable},
        {"__ZN26IGHardwareCommandStreamer514submitExecListEj",wrapTGLHostSubmit,orgTGLHostSubmit},
        {"__ZN20IGHardwareRingBuffer13sleepForStampEPjjj",wrapTGLHostWait,orgTGLHostWait},
        {"__ZN26IGHardwareCommandStreamer516processCSBDetailEP28SGfxContextStatusBufferEntryRj",wrapTGLHostCSB,orgTGLHostCSB},
        {"__ZL27ContextStatusBufferValidateRK15IGHwCsExecList5PK28SGfxContextStatusBufferEntry.cold.1",wrapTGLHostCSBPanic,orgTGLHostCSBPanic},
        {"__ZL27ContextStatusBufferValidateRK15IGHwCsExecList5PK28SGfxContextStatusBufferEntry.cold.2",wrapTGLHostCSBIDPanic,orgTGLHostCSBIDPanic},
        {"__ZN17IGInterruptBridge17processInterruptsEv",wrapTGLHostIRQProcess,orgTGLHostIRQProcess},
        {"__ZN17IGInterruptBridge17serviceInterruptsERK8IGBitSetILm46EE",wrapTGLHostIRQService,orgTGLHostIRQService},
        {"__ZN26IGHardwareCommandStreamer536handleSoftwareContextSwitchInterruptEP22IOInterruptEventSourcei",wrapTGLHostSWInterrupt,orgTGLHostSWInterrupt}
    };
    // Private layouts below are only for the exact analyzed donor methods.
    bool hostOK=patcher.solveSymbol<mach_vm_address_t>(index,"__ZN17IGInterruptBridge6enableEv",address,size)==address+0x4A332 &&
        patcher.solveSymbol<mach_vm_address_t>(index,"__ZN17IGInterruptBridge16enableInterruptsEv",address,size)==address+0x4A42E &&
        patcher.solveSymbol<mach_vm_address_t>(index,"__ZN17IGInterruptBridge17disableInterruptsEv",address,size)==address+0x4A778 &&
        patcher.solveSymbol<mach_vm_address_t>(index,"__ZN26IGHardwareCommandStreamer514submitExecListEj",address,size)==address+0x3A65A &&
        patcher.solveSymbol<mach_vm_address_t>(index,"__ZN20IGHardwareRingBuffer13sleepForStampEPjjj",address,size)==address+0x41FE4 &&
        patcher.solveSymbol<mach_vm_address_t>(index,"__ZN26IGHardwareCommandStreamer516processCSBDetailEP28SGfxContextStatusBufferEntryRj",address,size)==address+0x3CA8E &&
        patcher.solveSymbol<mach_vm_address_t>(index,"__ZL27ContextStatusBufferValidateRK15IGHwCsExecList5PK28SGfxContextStatusBufferEntry.cold.1",address,size)==address+0x90A41 &&
        patcher.solveSymbol<mach_vm_address_t>(index,"__ZL27ContextStatusBufferValidateRK15IGHwCsExecList5PK28SGfxContextStatusBufferEntry.cold.2",address,size)==address+0x90A58 &&
        patcher.solveSymbol<mach_vm_address_t>(index,"__ZN17IGInterruptBridge17processInterruptsEv",address,size)==address+0x4B414 &&
        patcher.solveSymbol<mach_vm_address_t>(index,"__ZN17IGInterruptBridge17serviceInterruptsERK8IGBitSetILm46EE",address,size)==address+0x4B3A0 &&
        patcher.solveSymbol<mach_vm_address_t>(index,"__ZN26IGHardwareCommandStreamer536handleSoftwareContextSwitchInterruptEP22IOInterruptEventSourcei",address,size)==address+0x39C9C;
    const uint8_t wakeHead[] {0x55,0x48,0x89,0xE5,0x41,0x57,0x41,0x56,0x41,0x55,0x41,0x54,0x53,0x48,0x83,0xEC,0x38};
    hostOK=hostOK && (!adlnDetected || (size>0x2DA26 &&
     patcher.solveSymbol<mach_vm_address_t>(index,"__ZN16IntelAccelerator26SafeForceWakeMultithreadedEbjj",address,size)==address+0x2D5AA &&
     !memcmp(reinterpret_cast<void *>(address+0x2D5AA),wakeHead,sizeof(wakeHead))));
    const uint8_t loadBlock[] {0x48,0x8B,0x7B,0x10,0x48,0x8B,0x4B,0x28,0x48,0x8B,0x87,0x40,0x12,0x00,0x00,0x31,0xD2,0x8D,0x34,0xD5,0x00,0x00,0x00,0x00,0x03,0x71,0x19,0x8B,0x5C,0xD5,0xC0,0x89,0x1C,0x30,0x8B,0x5C,0xD5,0xC4,0x89,0x5C,0x30,0x04,0x48,0x85,0xD2,0xBA,0x01,0x00,0x00,0x00,0x74,0xDD,0x8B,0x49,0x1D,0xC7,0x04,0x08,0x01,0x00,0x00,0x00,0xF6,0x87,0x72,0x0F,0x00,0x00,0x20};
    auto loadSite=reinterpret_cast<uint8_t *>(address+0x3AA02);
    hostOK=hostOK && size>0x3AA47 && !memcmp(loadSite,loadBlock,sizeof(loadBlock));
    if (hostOK) hostOK=patcher.routeMultiple(index,host,arrsize(host),address,size);
    // The class lifecycle routes must be in place before taking bank 1.
    if (hostOK) hostOK=installXELPVideoIRQ(patcher,index,address,size);

    if (hostOK && adlnDetected) {
     KernelPatcher::RouteRequest wake {"__ZN16IntelAccelerator26SafeForceWakeMultithreadedEbjj",wrapAlderLakeNExecutionWake,orgAlderLakeNExecutionWake};
     hostOK=patcher.routeMultiple(index,&wake,1,address,size);
    }
    if (hostOK) {
        tglHostLoadResume=address+0x3AA47;
        uint8_t jump[14] {0xFF,0x25,0,0,0,0};
        const auto target=reinterpret_cast<uintptr_t>(tglHostLoadBridge);
        memcpy(jump+6,&target,sizeof(target));patcher.clearError();
        patcher.routeBlock(reinterpret_cast<mach_vm_address_t>(loadSite),jump,sizeof(jump));
        hostOK=patcher.getError()==KernelPatcher::Error::NoError && !memcmp(loadSite,jump,sizeof(jump));
    }
    IORegistryEntry::getRegistryRoot()->setProperty("TGLHostObservationRouted",hostOK);
    patcher.clearError();
    if (hostOK)
        hostOK=installTGLCSB12(patcher,index,address,size);
    return hostOK;
}
