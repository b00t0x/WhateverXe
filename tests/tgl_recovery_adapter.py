"""Compile the production recovery wrapper and reset poll bridge for RAM replay."""
import ctypes as C
from pathlib import Path
import subprocess


def build(directory,hde=None,headers=None,transform=None):
    root=Path(__file__).resolve().parents[1]
    source=(root/'WhateverXe/kern_xe.cpp').read_text()
    a=source.index('void XE::wrapTGLRecovery(void *channel) {')
    b=source.index('\nextern "C" {\n\tuintptr_t tglCCSPSResume',a)
    bodies=source[a:b]
    a=source.index('\t\t\t\t\tstatic const uint8_t poll[]')
    b=source.index('\n\t\t\t\t}\n\t\t\t\tIORegistryEntry',a)
    installer=source[a:b].replace('reinterpret_cast<int64_t>(tglResetPollBridge)',
                                'static_cast<int64_t>(testBridge)')
    code=r'''
#include <cstdint>
#include <cstring>
#include <climits>
#include "kern_tgl_recovery.hpp"
#include "kern_tgl_reset_poll.hpp"
#include "kern_tgl_user_wait.hpp"
#include "kern_host_power_contract.hpp"
#define arrsize(a) (sizeof(a)/sizeof((a)[0]))
static uint64_t (*nowFn)();static void (*delayFn)();static void (*sleepFn)();
static void clock_get_uptime(uint64_t *p){*p=nowFn();}
static void absolutetime_to_nanoseconds(uint64_t n,uint64_t *p){*p=n;}
static void IODelay(unsigned){delayFn();}
static void IOSleep(unsigned){if(sleepFn)sleepFn();else delayFn();}
using mach_vm_address_t=uintptr_t;
struct KernelPatcher;
struct XE{
 static void wrapTGLRecovery(void *);
 static uint32_t wrapTGLUserFenceWait(void *,const uint64_t *);
 bool processUserFenceWait(KernelPatcher &,size_t,uintptr_t,size_t);
 void *tglAcceleratorOwner{};uintptr_t hostSignalHardwareError{};
 bool hostUserWaitReady{},tglAcceleratorRequested{true};
};
static XE instance;static XE *callbackXE=&instance;
static uint32_t tglRecoveryCalls{},tglRecoveryReturns{};
static uint64_t tglRecoveryRecords[16][16]{};
static uint64_t tglUserWaitCalls{},tglUserWaitReturns{},tglUserWaitTimeouts{},tglUserWaitDelegates{};
static TGLRecovery::StampOps tglRecoveryStamp{};
BODIES
struct KernelPatcher {
 enum class Error{NoError};
 uintptr_t finish{},signal{};
 template<class T>T solveSymbol(size_t,const char *name,uintptr_t,size_t){
  return static_cast<T>(strstr(name,"finish_fence_event")?finish:signal);
 }
 void routeBlock(uintptr_t site,const uint8_t *bytes,size_t n){memcpy(reinterpret_cast<void *>(site),bytes,n);}
 Error getError(){return Error::NoError;}void clearError(){}
};
extern "C" bool install(uintptr_t address,uintptr_t testBridge){
 bool recoveryOK=true;KernelPatcher patcher;
 INSTALLER
 return recoveryOK;
}
extern "C" void configure(uint64_t (*n)(),void (*d)()){nowFn=n;delayFn=d;}
extern "C" void stamps(TGLRecovery::SubmitStamp s,TGLRecovery::WaitStamp w){tglRecoveryStamp={s,w};}
extern "C" void recover(void *p){XE::wrapTGLRecovery(p);}
extern "C" uint32_t userWait(void *p,const uint64_t *e){return XE::wrapTGLUserFenceWait(p,e);}
extern "C" void userOwner(void *p,uintptr_t signal){instance.tglAcceleratorOwner=p;instance.hostSignalHardwareError=signal;}
extern "C" uintptr_t userSignal(){return instance.hostSignalHardwareError;}
extern "C" void userSleep(void (*fn)()){sleepFn=fn;}
HOST_INSTALLER
'''.replace('BODIES',bodies).replace('\n INSTALLER\n','\n'+installer+'\n')
    if hde:
        host=(root/'WhateverXe/kern_host.cpp').read_text()
        a=host.index('bool XE::processUserFenceWait(')
        b=host.index('\nXeHost *XeHost::callbackHost;',a)
        host=host[a:b].replace('reinterpret_cast<int64_t>(wrapTGLUserFenceWait)',
                               'static_cast<int64_t>(testUserBridge)')
        host_adapter=r'''
#include "hde64.h"
static uintptr_t testUserBridge;
static bool checkKernelArgument(const char *){return true;}
struct IORegistryEntry {
 static IORegistryEntry *getRegistryRoot(){static IORegistryEntry r;return &r;}
 void setProperty(const char *,bool){}
};
static size_t hostInstructionSize(const uint8_t *p,size_t size) {
 hde64s decoded{};auto n=hde64_disasm(p,&decoded);
 return !(decoded.flags&F_ERROR) && n<=size ? n : 0;
}
static size_t hostFunctionExtent(uintptr_t fn,uintptr_t base,size_t size) {
 if(fn<base || fn-base>=size)return 0;
 return HostPowerContract::extent(reinterpret_cast<const uint8_t *>(fn),size-(fn-base)<2048?size-(fn-base):2048,hostInstructionSize);
}
HOST_METHOD
extern "C" bool installUser(uintptr_t base,size_t size,uintptr_t finish,uintptr_t signal,uintptr_t bridge){
 KernelPatcher p;p.finish=finish;p.signal=signal;testUserBridge=bridge;
 return instance.processUserFenceWait(p,0,base,size);
}
extern "C" size_t userLength(uintptr_t fn,uintptr_t base,size_t size){return hostFunctionExtent(fn,base,size);}
'''.replace('HOST_METHOD',host)
    else:
        host_adapter=''
    code=code.replace('HOST_INSTALLER',host_adapter)
    for name,contents in (headers or {}).items():
        (directory/name).write_text(contents)
    if transform:
        code=transform(code)
    (directory/'adapter.cpp').write_text(code)
    objects=[]
    if hde:
        subprocess.run(['clang','-I'+str(Path(hde).parent),'-c',str(hde),'-o',str(directory/'hde.o')],check=True)
        objects=[str(directory/'hde.o')]
    subprocess.run(['clang++','-arch','x86_64','-std=c++17','-dynamiclib','-O1',
                    '-I'+str(root/'WhateverXe'),*(['-I'+str(Path(hde).parent)] if hde else []),str(directory/'adapter.cpp'),*objects,
                    '-o',str(directory/'adapter.dylib')],check=True)
    library=C.CDLL(str(directory/'adapter.dylib'))
    library.install.argtypes=[C.c_size_t,C.c_size_t]
    library.install.restype=C.c_bool
    library.configure.argtypes=[C.c_void_p,C.c_void_p]
    library.stamps.argtypes=[C.c_void_p,C.c_void_p]
    library.userOwner.argtypes=[C.c_void_p,C.c_size_t]
    library.userSignal.restype=C.c_size_t
    library.userSleep.argtypes=[C.c_void_p]
    if hde:
        library.installUser.argtypes=[C.c_size_t]*5
        library.installUser.restype=C.c_bool
        library.userLength.argtypes=[C.c_size_t]*3
        library.userLength.restype=C.c_size_t
    return library
