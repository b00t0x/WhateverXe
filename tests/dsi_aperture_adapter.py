#!/usr/bin/env python3
"""An unpublished DSI aperture stays unavailable while private scanout is armed."""
from pathlib import Path
from production_source import read_source
import re,subprocess,tempfile
root=Path(__file__).resolve().parents[1]
s=read_source(root/'WhateverXe/kern_xe.cpp')
body=re.search(r'IOMemoryDescriptor \*XE::wrapAlderLakeNAperture\(.*?\n\}',s,re.S)[0]
code=r'''
#include "kern_display13_fb_memory.hpp"
#include <cassert>
#include <cstdio>
#include <cstring>
using namespace Display13FBMemory;
using IOByteCount=uint64_t;
unsigned depth=0;struct IOLock{};void IOLockLock(IOLock*){assert(!depth++);}void IOLockUnlock(IOLock*){assert(depth--==1);}
struct OSObject {alignas(8) uint8_t data[0x4B90]{};unsigned refs=1;uint64_t length=0x10000000,address=0x80000000;
 OSObject *getMetaClass(){return this;}unsigned getClassSize(){return sizeof(data);}
 uint64_t getLength(){return length;}uint64_t getPhysicalSegment(uint64_t off,uint64_t *span,unsigned){*span=getLength()-off;return address+off;}
 void retain(){++refs;}void release(){assert(refs>1);--refs;}
};
using IOService=OSObject;using IOMemoryDescriptor=OSObject;
#define OSDynamicCast(T,p) static_cast<T*>(p)
#define OSSafeReleaseNULL(p) do{if(p)(p)->release();p=nullptr;}while(0)
constexpr unsigned kIODirectionInOut=1,kIOMemoryThreadSafe=2,kIOMemoryMapperNone=0;
IOMemoryDescriptor child;unsigned returnedBytes=0;
struct IOSubMemoryDescriptor {
 static IOMemoryDescriptor *withSubRange(IOMemoryDescriptor *parent,unsigned base,unsigned bytes,unsigned options){
  assert(!depth && parent->refs==2 && options==(kIODirectionInOut|kIOMemoryThreadSafe));
  returnedBytes=bytes;child.length=bytes;child.address=parent->address+base;child.retain();return &child;
 }
};
struct {IOLock *lock;void *controller;bool memoryFaulted=false;
 struct {IOService *memoryFramebuffer=nullptr;struct {Pool pool;}memory;}pipe[3];}display13FBPower;
bool associationOK=true,target=true,pending=false;
bool display13FBAssociations(void*,unsigned,void*,unsigned,uintptr_t){return associationOK;}
uintptr_t display13FBExpectedOwner(void*){return 1;}
bool dsiModeTarget(IOService*){return target;}bool dsiPendingTarget(IOService*){return pending;}
namespace Display13FBSysMem {enum class Status{Complete};}
struct Inspection{Display13FBSysMem::Status status=Display13FBSysMem::Status::Complete;};
Inspection adlnInspectSysMem(IOService*,IOService*,unsigned,const PoolLayout&){assert(false);return {};}
void adlnPublishMemory(const char*,unsigned,void*,unsigned,bool){}
void adlnFault(bool &v,unsigned){v=true;}
struct XE {bool display13FBMemoryHooksReady=true,dsiStopAttempted=false;struct {unsigned dsi=1;}adlnOutputWiring;
 static IOMemoryDescriptor *wrapAlderLakeNAperture(IOService*,int);
}*callbackXE;
BODY
template<class T>void put(void *p,unsigned off,T v){memcpy(static_cast<uint8_t*>(p)+off,&v,sizeof(v));}
int main(){
 for(unsigned problem=0;problem<7;++problem){IOService fb,controller,parent;IOLock lock;XE xe;callbackXE=&xe;
  display13FBPower={};auto &c=display13FBPower;c.lock=&lock;c.controller=&controller;c.pipe[0].memoryFramebuffer=&fb;
  put(&fb,0x1E0,uint8_t(1));put(&fb,0x4288,uint8_t(0));put(&controller,0xDF0,1U);
  put(&controller,0xDF4,uint8_t(1));put(&controller,0xDF5,uint8_t(3));put(&controller,0x1A10,1U);
  put(&controller,0x1A28,uint64_t(0x80000000));put(&controller,0x1A30,0x800000U);put(&controller,0x1A34,0x800U);
  put(&controller,0xC80,&parent);c.pipe[0].memory.pool=pool(&controller);
  pending=problem!=0;target=true;
  switch(problem){case 2:put(&fb,0x4314,1U);break;case 3:put(&fb,0x4330,1U);break;
   case 4:c.pipe[0].memory.pool.pages++;break;case 5:target=false;break;case 6:xe.dsiStopAttempted=true;break;}
  assert(!xe.wrapAlderLakeNAperture(&fb,0) && !depth && parent.refs==1);
  assert(c.memoryFaulted==(problem>=2));
 }
 // Reproduce the reported byte count at the native producer and check its last page.
 constexpr unsigned pitch=8960, height=1896, bytes=pitch*height;
 static_assert(bytes==0x1033800,"dimensions");
 for(unsigned i=0;i<5;++i) {
  IOService fb,ctl,parent;IOLock lock;XE xe;callbackXE=&xe;auto &c=display13FBPower;c={};
  c.lock=&lock;c.controller=&ctl;c.pipe[0].memoryFramebuffer=&fb;
  const unsigned base=4096,pages=(bytes+4095)/4096,rounded=pages*4096;
  put(&fb,0x1e0,uint8_t(1));put(&fb,0x4314,bytes);put(&fb,0x4330,base);
  put(&fb,0x4334,pitch);put(&fb,0x4324,height+(i==3));
  put(&ctl,0xdf0,1U);put(&ctl,0xdf4,uint8_t(1));put(&ctl,0xdf5,uint8_t(3));
  put(&ctl,0x1a10,1U);put(&ctl,0x1a14,base);
  put(&ctl,0x1a30,rounded-(i==1?4096:0));put(&ctl,0x1a34,pages-(i==1));
  parent.length=uint64_t(base)+rounded-(i==2);
  put(&ctl,0xc80,&parent);c.pipe[0].memory.pool=pool(&ctl);
  if(i==4)put(&fb,0x4324,UINT32_MAX);
  returnedBytes=0;auto result=xe.wrapAlderLakeNAperture(&fb,0);
  if(!i){assert(result==&child && returnedBytes==bytes && child.length==bytes);result->release();}
  else assert(!result && !returnedBytes);
  assert(parent.refs==1 && child.refs==1 && !depth && c.memoryFaulted==(i!=0));
 }
 puts("PASS production DSI aperture: zero unpublished range before/after private surface stays unavailable; byte-exact partial-page subrange; pool/BAR bounds, mismatched dimensions and reference balance");
}
'''.replace('BODY',body)
with tempfile.TemporaryDirectory(prefix='dsi-aperture-') as directory:
 p=Path(directory);(p/'test.cpp').write_text(code)
 subprocess.run(['clang++','-std=c++17','-O1','-fsanitize=address,undefined','-I'+str(root/'WhateverXe'),str(p/'test.cpp'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')],check=True)
