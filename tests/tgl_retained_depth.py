#!/usr/bin/env python3
"""Exercise native full/partial selection and the production eDP register consumer."""
import ctypes
import hashlib
import mmap
import platform
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / "WhateverXe/kern_xe.cpp").read_text()
wrapper = source[source.index("bool XE::wrapTGLRetainedMode"):source.index("// Successful base reads")]
# Only the native mode-change caller enters the mutation path.
harness = r"""
#include <cassert>
#include <cstdint>
#include <cstring>
uintptr_t caller = 1;
uint32_t regs[3];
unsigned writes;
bool nativeUpdate;
struct Root { void setProperty(const char *, void *, unsigned long) {} };
struct IORegistryEntry { static Root *getRegistryRoot() {static Root root; return &root;} };
struct XE {
    uintptr_t tglRetainedModeCaller = 1;
    void *tglObservationController;
    bool (*orgTGLRetainedMode)(void*,void*,void*,void*,const void*,void*);
    uint32_t (*orgTGLRegisterRead)(void*,unsigned long);
    void (*orgTGLRegisterWrite)(void*,unsigned long,uint32_t);
    // This fixture starts after the bootstrap decision. Its physical-link
    // alternative is exercised separately with the original mode comparator.
    static bool selectTGLBootDepth(bool update,void*,void*,void*,void*,const void*,void*) {return update;}
    static bool wrapTGLRetainedMode(void*,void*,void*,void*,const void*,void*);
    static uint32_t tglPanelDepthPort(void *p) {return p ? 1 : 9;}
} xe, *callbackXE = &xe;
#define FunctionCast(f,p) (p)
#define __builtin_return_address(n) caller
WRAPPER
static unsigned indexOf(unsigned long reg) {
    switch (reg) {
    case 0x62400: return 0;
    case 0x72030: return 1;
    case 0x62410: return 2;
    default: __builtin_trap();
    }
}
extern "C" unsigned replay(bool full, uint32_t liveLink, uint32_t requestedLink, uint32_t pipe,
                           uint32_t msa, uint32_t plannedMSA, uint32_t plannedPipe,
                           unsigned scenario, uint32_t *result) {
    alignas(8) uint8_t ctrl[0xc48]{}, fb[0x200]{}, path[0x3650]{};
    uint32_t params[60]{};
    uint16_t timing[80]{};
    auto putPtr=[](uint8_t *out, void *ptr){memcpy(out,&ptr,sizeof(ptr));};
    putPtr(fb+0x1d0,ctrl); putPtr(ctrl+0xc40,ctrl);
    putPtr(path+0x3648,scenario==1 ? nullptr : path);
    path[0x3640]=2;
    timing[0x88/2]=scenario==2 ? 2 : 1;
    params[1]=requestedLink; params[3]=plannedMSA; params[12]=plannedPipe;
    xe.tglObservationController=ctrl; caller=scenario==3 ? 2 : 1;
    xe.orgTGLRetainedMode=[](void*,void*,void*,void*,const void*,void*){return nativeUpdate;};
    xe.orgTGLRegisterRead=[](void*,unsigned long reg){return regs[indexOf(reg)];};
    xe.orgTGLRegisterWrite=[](void*,unsigned long reg,uint32_t v){regs[indexOf(reg)]=v; ++writes;};
    nativeUpdate=full; regs[0]=liveLink; regs[1]=pipe; regs[2]=msa; writes=0;
    assert(XE::wrapTGLRetainedMode(ctrl,fb,path,params,timing,nullptr)==full);
    result[0]=regs[1]; result[1]=regs[2]; result[2]=params[3];
    return writes;
}
"""
with tempfile.TemporaryDirectory() as d:
    cpp, lib = Path(d)/"replay.cpp", Path(d)/"replay.dylib"
    cpp.write_text(harness.replace("WRAPPER", wrapper))
    subprocess.run(["clang++","-std=c++17","-shared","-fPIC",str(cpp),"-o",str(lib)],check=True)
    replay = ctypes.CDLL(str(lib)).replay
    word = ctypes.c_uint32
    replay.argtypes = [ctypes.c_bool] + [word]*7 + [ctypes.POINTER(word)]
    replay.restype = word
    compare = None
    if len(sys.argv) > 1:
        if platform.machine() != "x86_64":
            raise SystemExit("Native framebuffer replay requires an x86_64 Python process")
        image = Path(sys.argv[1]).read_bytes()
        assert hashlib.sha256(image).hexdigest() in {
            "c004fc1ac9ee4157e2e12736f40fa6639bde025a279326beeb9dd48c9b445731",
            "115a4616e862228a8c82df6e52ba41ac02b9750f116352ff3575aadcc950888e",
        }
        assert image[0x4fca1:0x4fcaa] == bytes.fromhex("e8 9e f3 ff ff 84 c0 74 3d")
        memory = mmap.mmap(-1,0x100000,prot=mmap.PROT_READ|mmap.PROT_WRITE)
        memory[0x4f1c0:0x4f2d5] = image[0x4f1c0:0x4f2d5]
        base = ctypes.addressof(ctypes.c_char.from_buffer(memory))
        assert ctypes.CDLL(None).mprotect(ctypes.c_void_p(base+0x4f000),0x1000,mmap.PROT_READ|mmap.PROT_EXEC)==0
        compare = ctypes.CFUNCTYPE(ctypes.c_bool,*[ctypes.c_void_p]*3)(base+0x4f1c0)
    for code, msaBits in [(2,0),(0,0x20),(1,0x40)]:
        active = 0x92000006 | code<<20  # DDI B, pipe C
        pipe = 0x01000010 | code<<5
        for other, partial in [(active,True),(active ^ (1<<20),False)]:
            for stale in [False,True]:
                actualMSA = 1 | (msaBits ^ (0x20 if stale else 0))
                plan = 1 | msaBits
                if compare:
                    ctrl, old, new = bytearray(0xf00), bytearray(0xf0), bytearray(0xf0)
                    for blob, link, msa in [(old,active,actualMSA),(new,other,plan)]:
                        struct.pack_into("<I",blob,4,link)
                        struct.pack_into("<I",blob,12,msa)
                        struct.pack_into("<I",blob,48,pipe)
                    def ptr(b):
                        return ctypes.addressof(ctypes.c_char.from_buffer(b))
                    assert compare(ptr(ctrl),ptr(new),ptr(old)) == partial
                for scenario in range(4):
                    result = (word*3)()
                    changed = partial and stale and scenario==0
                    count = replay(not partial,active,other,pipe,actualMSA,plan,pipe,scenario,result)
                    assert count==int(changed)
                    assert list(result)==[pipe,plan if changed else actualMSA,plan]
        # Future setColorMode consumes the copied CRTCParams, including when
        # only the planned notification is stale and hardware is coherent.
        result = (word*3)()
        assert replay(False,active,active,pipe,1|msaBits,1|(msaBits^0x20),pipe,0,result)==0
        assert list(result)==[pipe,1|msaBits,1|msaBits]
        wrong = (pipe & ~0xe0) | ((code+1)%3)<<5
        result = (word*3)()
        assert replay(False,active,active,wrong,1|msaBits,1|msaBits,pipe,0,result)==1
        assert list(result)==[pipe,1|msaBits,1|msaBits]
        assert replay(False,active,active,wrong,0x4001,0x4001,pipe,0,result)==0
        assert list(result)==[wrong,0x4001,0x4001]
    if compare:
        # Captured 6 bpc firmware and 8 bpc request on TL156MDMP01. The donor
        # requests a complete modeset even with every other field equal.
        ctrl, old, new = (ctypes.create_string_buffer(n) for n in (0xf00,0xf0,0xf0))
        struct.pack_into("<I",old,4,0x8a230006)
        struct.pack_into("<I",new,4,0x8a030006)
        full = not compare(ctrl,new,old)
        assert full
        result = (word*3)()
        assert replay(full,0x8a230006,0x8a030006,0x01000050,1,0x21,0x01800010,0,result)==0
        assert list(result)==[0x01000050,1,0x21]
print("Checked retained eDP depth, unchanged full transitions and register targets")
