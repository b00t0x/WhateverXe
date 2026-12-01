"""Run the production Media end wrapper and fixed-donor installer in CPU RAM.

Native end/submission and Lilu routing are recording leaves. No GPU or kernel
code executes. Supply --accelerator through tools/test.py for donor ABI checks.
"""
from pathlib import Path
import ctypes as C
import hashlib,re,struct,subprocess,sys,tempfile
root=Path(__file__).resolve().parents[1]
source=(root/'WhateverXe/kern_xe.cpp').read_text()
block=re.search(r'static uintptr_t tglVDEncBaseEnd;.*?\n}\n',source,re.S)[0]
installer=re.search(r'static void installTGLVDEnc\(.*?\n}',source,re.S)[0]
assert 'installTGLVDEnc(patcher,index,address,size);' in source
fixture=r'''
#include "kern_tgl_vdenc.hpp"
#include <cassert>
#include <vector>
#include <cstdio>
#include <cstring>
using mach_vm_address_t=uintptr_t;
#define FunctionCast(f,p) reinterpret_cast<decltype(&f)>(p)
// WRAPPER
struct IORegistryEntry {static IORegistryEntry *getRegistryRoot(){static IORegistryEntry r;return &r;}
 void setProperty(const char *key,bool value){assert(!strcmp(key,"TGLVDEncReady"));published=value;}
 static bool published;};bool IORegistryEntry::published;
struct KernelPatcher {
 unsigned mode=0,routes=0,wrong=0;
 void clearError(){}
 template<class T>T solveSymbol(size_t,const char *s,uintptr_t base,size_t){assert(!strcmp(s,"__ZN24IGAccelVideoContextMedia16endCommandStreamER24IOAccelCommandStreamInfo"));return wrong?0:base+0x40d62;}
 struct RouteRequest {
  const char *name;
  uintptr_t(*replacement)(void*,void*);
  RouteRequest(const char *s,uintptr_t(*r)(void*,void*)):name(s),replacement(r){}
 };
 bool routeMultiple(size_t,RouteRequest *r,size_t n,uintptr_t,size_t){assert(n==1 && r->replacement==tglVDEncEnd);assert(!strcmp(r->name,"__ZN24IGAccelVideoContextMedia16endCommandStreamER24IOAccelCommandStreamInfo"));++routes;return mode==0;}
};
// INSTALLER
static unsigned calls;static uint8_t *expectedInfo;static void *expectedContext;static bool converted;
static uintptr_t native(void *context,void *info){assert(context==expectedContext && info==expectedInfo);assert(++calls==1);
 uintptr_t base;uint32_t offset,count;memcpy(&base,expectedInfo+8,8);memcpy(&offset,expectedInfo+0x30,4);memcpy(&count,expectedInfo+0x34,4);
 auto words=(uint32_t *)(base+offset);assert((words[0]==0x70800004)==converted);
 bool stored=false;
 for(unsigned at=0;at<count;){unsigned n=TGLVDEnc::packetWords(words[at]);assert(n && n<=count-at);
  if((words[at]&0xff800000U)==0x12000000){assert(words[at]==(converted?0x12080002U:0x12000002U));assert(words[at+1]==(converted?0x8a0U:0x128a0U));assert(words[at+2]==0xabcde018 && words[at+3]==0x12345678);stored=true;}at+=n;}
 if(count)assert(stored);
 offset+=count*4;memcpy(expectedInfo+0x30,&offset,4);memset(expectedInfo+0x34,0,8);return 0xfedcba9876543210ULL;}
extern "C" uintptr_t baseDelegate(){return tglVDEncBaseEnd;}
extern "C" int install(uintptr_t base,size_t size,unsigned mode,unsigned wrong){KernelPatcher p;p.mode=mode;p.wrong=wrong;tglVDEncBaseEnd=0;IORegistryEntry::published=false;installTGLVDEnc(p,0,base,size);return (IORegistryEntry::published?100:0)+p.routes;}
int main(){
 // The independent packet fixture covers geometry, format and full buffers.
 // Here native must see conversion before its unchanged once-only submission.
 for(unsigned variant=0;variant<5;variant++){
  const unsigned old=2+6+37+4+4+2,reserved=old*7+4,n=reserved+(reserved&1?3:2);std::vector<uint32_t>v(n+32,0);auto w=v.data()+8;
  w[0]=0x70800000;w[1]=2;w[2]=0x70810004;w[4]=(1279<<4);w[5]=0x48000003;w[8]=0x70840023;w[45]=0x70870002;w[47]=45;
  w[49]=0x12000002;w[50]=0x128a0;w[51]=0xabcde018;w[52]=0x12345678;
  w[reserved-4]=0x185631;w[reserved-3]=old;w[reserved-2]=0;w[reserved-1]=0x185632;
  uint8_t info[64]={};uintptr_t base=(uintptr_t)v.data();uint32_t capacity=v.size()*4,offset=32,count=n;memcpy(info+8,&base,8);memcpy(info+0x10,&capacity,4);memcpy(info+0x30,&offset,4);memcpy(info+0x34,&count,4);info[0x3c]=1;
  if(variant==1)info[0x3c]=0;
  if(variant==2)w[reserved-4]=0;
  if(variant==3){capacity=count*4;memcpy(info+0x10,&capacity,4);}
  if(variant==4){count=0;memcpy(info+0x34,&count,4);}
  converted=variant==0;expectedInfo=info;expectedContext=(void*)0x1234;calls=0;
  tglVDEncBaseEnd=(uintptr_t)native;
  assert(tglVDEncEnd(expectedContext,info)==0xfedcba9876543210ULL && calls==1);
  uint32_t after;memcpy(&after,info+0x30,4);assert(after==offset+count*4);
 }
 puts("PASS production end wrapper: pre-submit conversion, native arguments/raw return/once-only calls/cleanup; native end is a leaf");
}
'''.replace('// WRAPPER',block).replace('// INSTALLER',installer)
with tempfile.TemporaryDirectory(prefix='tgl-vdenc-') as temp:
 p=Path(temp);(p/'fixture.cpp').write_text(fixture)
 if len(sys.argv)==1:
  subprocess.run(['clang++','-std=c++17','-O1','-g','-fsanitize=address,undefined','-I'+str(root/'WhateverXe'),str(p/'fixture.cpp'),'-o',str(p/'run')],check=True)
  subprocess.run([str(p/'run')],check=True)
 else:
  from native_macho import Image
  path=Path(sys.argv[1]);assert hashlib.sha256(path.read_bytes()).hexdigest()=='6c8ab6cce50b9529679ee4fdf5b1c37d091677d945076f41cb4b7f8196c51449'
  image=Image(path)
  # The donor's dispatch tables distinguish the VCS Media owner from the
  # RCS Main owner. Both original thin tails delegate to the base finalizer.
  for name,entry in [('__ZTV19IGAccelVideoContext',0x775f2),
                     ('__ZTV23IGAccelVideoContextMain',0x36a6c),
                     ('__ZTV24IGAccelVideoContextMedia',0x40d62)]:
   slot=image.symbols[name]+0xa48
   assert struct.unpack_from('<Q',image.mem,slot)[0]==image.base+entry
  subprocess.run(['clang++','-std=c++17','-O1','-dynamiclib','-I'+str(root/'WhateverXe'),str(p/'fixture.cpp'),'-o',str(p/'fixture.dylib')],check=True)
  lib=C.CDLL(str(p/'fixture.dylib'));lib.install.argtypes=[C.c_uint64,C.c_size_t,C.c_uint,C.c_uint];lib.install.restype=C.c_int
  lib.baseDelegate.restype=C.c_uint64
  assert lib.install(image.base,len(image.mem),0,0)==101
  assert lib.baseDelegate()==image.base+0x775f2
  assert lib.install(image.base,len(image.mem),1,0)==1
  assert lib.baseDelegate()==image.base+0x775f2
  assert lib.install(image.base,len(image.mem),0,1)==0
  assert lib.install(image.base,0x7795e,0,0)==0
  assert lib.install(image.base,0xdae7f,0,0)==0
  for at,n in [(0x40d62,18),(0x775f2,20),(0x7771d,13),(0x77751,10),(0xdae78,8)]:
   for offset in range(at,at+n):
    old=image.mem[offset];image.mem[offset]=old^1
    assert lib.install(image.base,len(image.mem),0,0)==0
    image.mem[offset]=old
  calls=[]
  def native_end(context,info):
   calls.append((context,info))
   return 0xfedcba9876543210
  native=image.callback(C.c_uint64,(C.c_void_p,C.c_void_p),native_end)
  image.override('__ZN19IGAccelVideoContext16endCommandStreamER24IOAccelCommandStreamInfo',native)
  for owner in ['__ZN24IGAccelVideoContextMedia16endCommandStreamER24IOAccelCommandStreamInfo',
                '__ZN23IGAccelVideoContextMain16endCommandStreamER24IOAccelCommandStreamInfo']:
   function=image.function(owner,C.c_uint64,C.c_void_p,C.c_void_p)
   assert function(0x1234,0x5678)==0xfedcba9876543210
  assert calls==[(0x1234,0x5678),(0x1234,0x5678)]
  print('PASS fixed-donor installer: exact consumer guards, symbol/size and route-failure delegation; routing/write protection/GPU are boundaries')
