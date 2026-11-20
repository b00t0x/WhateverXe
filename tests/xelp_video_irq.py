"""Production VCS IRQ entry on a latched identity model, then native dispatch.

The W1C latch and per-pending-engine selection follow Linux v6.12
gen11_gt_engine_identity. Apple event numbers come from the exact donor's
readAndClearVCSInterrupts tables. MMIO timing/IRQ delivery are hardware tests.
"""
import ctypes as C
import hashlib
import mmap
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root/'WhateverXe/kern_xe.cpp').read_text()
wrapper = source.split('static void xelpVideoIRQ(', 1)[1].split('\n}', 1)[0]
wrapper = 'static void xelpVideoIRQ('+wrapper+'\n}'
a=source.index('                // The donor reads VCS0')
b=source.index('                if (hostOK && adlnDetected)',a)
installer=source[a:b]
code = r'''
#include "kern_xelp_video_irq.hpp"
#include <cassert>
#include <vector>
#include <cstdio>
#include <stdexcept>
#include <cstring>
#include <cstddef>
using mach_vm_address_t=uintptr_t;
struct Hardware {
 uint32_t intr[3] {0x110,0,0x111},latched=0;
 unsigned reads=0,acks=0,delay=0,elapsed=0;bool timeout=false;
 std::vector<unsigned> selected;
};
struct XELPVideoIRQIO {
 volatile uint8_t *bar;
 Hardware &hw() {return *reinterpret_cast<Hardware *>(const_cast<uint8_t *>(bar));}
 uint64_t now() {return hw().elapsed++*1000ULL;}
 void write(uint32_t reg,uint32_t v) {
  auto &h=hw();
  if(reg==0x190074) {
   const unsigned i=v==1?0:v==4?2:99;assert(i!=99);h.selected.push_back(i);
   if(!h.latched)h.latched=0x80010000U|(i<<20)|h.intr[i];
  } else {assert(reg==0x190064 && v==0x80000000U);h.latched=0;++h.acks;}
 }
 uint32_t read(uint32_t reg) {assert(reg==0x190064);auto &h=hw();++h.reads;
  return h.timeout || h.reads<=h.delay?0:h.latched;}
};
#define PANIC(...) throw std::runtime_error("identity")
WRAPPER
static void (*routed)(void *,uint64_t *,uint32_t);
struct KernelPatcher {
 struct RouteRequest {
  const char *symbol;decltype(routed) destination;
  RouteRequest(const char *s,decltype(routed) d):symbol(s),destination(d){}
 };
 template<class T> T solveSymbol(size_t,const char *symbol,uintptr_t a,size_t) {
  assert(!strcmp(symbol,"__ZN17IGInterruptBridge25readAndClearVCSInterruptsER8IGBitSetILm46EEj"));return T(a+0x4b210);
 }
 void clearError(){}
 bool routeMultiple(size_t,RouteRequest *r,unsigned n,uintptr_t,size_t) {assert(n==1);routed=r->destination;return true;}
};
bool install(uintptr_t address,size_t size) {
 KernelPatcher patcher;size_t index=1;bool hostOK=true;
 INSTALLER
 return hostOK;
}
int main() {
 std::vector<uint8_t> donor(0x4b323);
 const uint8_t head[]={0x55,0x48,0x89,0xe5,0x53,0x48,0x83,0xec,0x18};
 memcpy(donor.data()+0x4b210,head,sizeof(head));
 assert(!install(reinterpret_cast<uintptr_t>(donor.data()),0x4b210) && !routed);
 donor[0x4b210]^=1;assert(!install(reinterpret_cast<uintptr_t>(donor.data()),donor.size()) && !routed);
 donor[0x4b210]^=1;assert(install(reinterpret_cast<uintptr_t>(donor.data()),donor.size()) && routed);

 for(unsigned mask: {0U,1U,4U,5U}) {
  Hardware hw;uint8_t owner[0x1250]={},bridge[0x18]={};
  *reinterpret_cast<void **>(bridge+0x10)=owner;
  *reinterpret_cast<void **>(owner+0x1240)=&hw;
  uint64_t events=1ULL<<6; // An earlier RCS event belongs to native dispatch.
  routed(bridge,&events,mask|0x80000000U); // VECS remains its own consumer.
  uint64_t expected=1ULL<<6;
  if(mask&1)expected|=(1ULL<<9)|(1ULL<<15);
  if(mask&4)expected|=(1ULL<<4)|(1ULL<<10)|(1ULL<<16);
  assert(events==expected && !hw.latched);
  assert(hw.selected==((mask==0)?std::vector<unsigned>{}:mask==1?std::vector<unsigned>{0}:mask==4?std::vector<unsigned>{2}:std::vector<unsigned>{0,2}));
  assert(hw.acks==hw.selected.size());
  // A second request must see a new identity and preserve the same mapping.
  hw.intr[0]=hw.intr[2]=0x10;events=0;routed(bridge,&events,mask);
  assert(events==((mask&1?1ULL<<15:0)|(mask&4?1ULL<<16:0)));
  printf("%u %llu\n",mask,(unsigned long long)expected);
 }
 for(unsigned failure=0;failure<2;++failure) {
  Hardware hw;hw.timeout=failure==0;hw.latched=failure==1?0x80010010U:0;
  XELPVideoIRQIO io{reinterpret_cast<volatile uint8_t *>(&hw)};uint64_t events=0;
  const auto r=XELPVideoIRQ::drain(io,4,events);
  assert(r.error==failure+1 && r.instance==2 && !events && hw.reads<=101);
 }
 Hardware delayed;delayed.delay=12;uint64_t events=0;
 XELPVideoIRQIO io{reinterpret_cast<volatile uint8_t *>(&delayed)};
 assert(!XELPVideoIRQ::drain(io,4,events).error && delayed.acks==1 && events==(1ULL<<4|1ULL<<10|1ULL<<16));
}
'''.replace('WRAPPER', wrapper).replace('INSTALLER',installer)
with tempfile.TemporaryDirectory() as directory:
    directory = Path(directory)
    (directory/'test.cpp').write_text(code)
    subprocess.run(['clang++','-std=c++17','-I'+str(root/'WhateverXe'),str(directory/'test.cpp'),'-o',str(directory/'test')],check=True)
    output = subprocess.check_output([str(directory/'test')],text=True)

donor = Path(sys.argv[1]).read_bytes()
assert hashlib.sha256(donor).hexdigest() in {
    'bd1a21f5e622aadabdab6441f6b5c38ed73fa3053c783fdf0fb7e4b309f273d0',
    'b4893d74f6a52ba01bcf7c18b019445c61f39b754a7cfab62d9d97ff5b5338a0',
}
assert struct.unpack_from('<6I',donor,0xbeb98) == (3,4,15,16,9,10)
image = mmap.mmap(-1,len(donor),prot=mmap.PROT_READ|mmap.PROT_WRITE|mmap.PROT_EXEC)
image[:] = donor
base = C.addressof(C.c_char.from_buffer(image))
bridge = C.create_string_buffer(0x900)
hits = []
callback = C.CFUNCTYPE(None,C.c_void_p,C.c_void_p)
callbacks = []
for event in (4,6,9,10,15,16):
    fn = callback(lambda owner,arg,e=event: hits.append(e))
    callbacks.append(fn)
    struct.pack_into('<QQQ',bridge,0xc8+event*32,C.cast(fn,C.c_void_p).value,event,0)
dispatch = C.CFUNCTYPE(None,C.c_void_p,C.POINTER(C.c_uint64))(base+0x4b3a0)
for line in output.splitlines():
    mask,events = map(int,line.split());hits.clear()
    dispatch(bridge,C.byref(C.c_uint64(events)))
    expected=[6]+([9,15] if mask&1 else [])+([4,10,16] if mask&4 else [])
    assert sorted(hits)==sorted(expected), (mask,hits,expected)
print('PASS physical VCS masks 0/1/4/5, latch ACK, second request, native event dispatch, delayed/invalid identity')
