#!/usr/bin/env python3
"""Production push entry and native-layout reader against a modeled address space.

Basis: the fixed donor's 512-entry ring, 25,000 sleeps and unchanged native
push/notify. Hardware retirement and the exact head dependency supply progress;
other work, changed records or already-reached dependencies cannot buy time.
Native getStamps, sleeping and the final enqueue are explicit boundaries.
"""
from pathlib import Path
import re,subprocess,tempfile,sys,hashlib
root=Path(__file__).resolve().parents[1]
source=(root/'WhateverXe/kern_xe.cpp').read_text()
wrapper=re.search(r'bool XE::wrapTGLSchedulerPush\(.*?\n}',source,re.S)[0]
header=(root/'WhateverXe/kern_tgl_push_wait.hpp').read_text()
call_header=(root/'WhateverXe/kern_xelp_call_target.hpp').read_text()
fixture=r'''
#include "kern_tgl_push_wait.hpp"
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>
#include <functional>
using event_t=uintptr_t;
#define THREAD_UNINT 0
#define THREAD_CONTINUE_NULL nullptr
constexpr uintptr_t base=0xFFFF900000000000ULL;
constexpr uintptr_t sched=base,ctx=base+0x10000,state=base+0x20000,owner=base+0x30000;
constexpr uintptr_t task=base+0x40000,queue=base+0x50000,stream=base+0x60000,stamps=base+0x70000;
struct Block{uintptr_t address;std::vector<uint8_t> bytes;};
struct Memory {
 std::vector<Block> blocks;
 template<class T>bool read(uintptr_t address,T &value){
  for(auto &b:blocks)if(address>=b.address&&address-b.address<=b.bytes.size()&&sizeof(T)<=b.bytes.size()-(address-b.address)){
   memcpy(&value,b.bytes.data()+address-b.address,sizeof(T));return true;
  }
  return false;
 }
 template<class T>void put(uintptr_t address,T value){
  for(auto &b:blocks)if(address>=b.address&&address-b.address+sizeof(T)<=b.bytes.size()){
   memcpy(b.bytes.data()+address-b.address,&value,sizeof(T));return;
  }
  assert(false&&"fixture write outside modeled memory");
 }
 template<class T>T get(uintptr_t address){T x{};assert(read(address,x));return x;}
} memory;
unsigned copyCalls;
uint64_t nofaultCopy(uint64_t address,uint64_t output,uint64_t size){
 ++copyCalls;
 for(auto &b:memory.blocks)if(address>=b.address&&address-b.address<=b.bytes.size()&&size<=b.bytes.size()-(address-b.address)){
  memcpy((void*)output,b.bytes.data()+address-b.address,size);return size;
 }
 return 0;
}
uint64_t partialCopy(uint64_t,uint64_t,uint64_t n){return n-1;}
unsigned step,nativeCalls,nativeEnqueues,expectedSleeps,expectedCalls;bool nativeResult;
std::function<void(unsigned)> hardware;
TGLPushWait::Result observed;
uintptr_t nativeGetStamps(void *p){assert((uintptr_t)p==task);return stamps;}
struct TGLPushMemory {
 uintptr_t getter;
 template<class T>bool read(uintptr_t address,T &value){return memory.read(address,value);}
 uintptr_t getStamps(uintptr_t p){return getter?reinterpret_cast<uintptr_t(*)(void*)>(getter)((void*)p):0;}
};
void recordTGLPushWait(const TGLPushWait::Result &r){observed=r;}
int assert_wait_timeout(event_t e,int mode,uint32_t interval,uint32_t scale){assert(e&&mode==THREAD_UNINT&&interval==100&&scale==1000);return 0;}
int thread_block(void *p){assert(!p);++step;assert(step<=expectedSleeps&&"wait exceeded native no-progress allowance");hardware(step);return 0;}
bool nativePush(void *s,void *c,uint32_t start,uint32_t end,bool first,bool last){
 assert((uintptr_t)s==sched&&(uintptr_t)c==ctx&&start==0x12345678&&end==0xABCDEF01&&first&&!last);
 assert(++nativeCalls<=expectedCalls);
 if(nativeResult){
  auto retired=memory.get<uint64_t>(queue+0x4000),pushed=memory.get<uint64_t>(queue+0x4048);
  assert((pushed+1)%512!=retired&&"native enqueue called while valid queue still full");
  memory.put<uint64_t>(queue+pushed*32,ctx);memory.put<uint32_t>(queue+pushed*32+8,start);
  memory.put<uint32_t>(queue+pushed*32+12,end);memory.put<uint64_t>(queue+0x4048,(pushed+1)%512);
  ++nativeEnqueues;
 }
 return nativeResult;
}
struct XE {
 uintptr_t orgTGLSchedulerPush=(uintptr_t)nativePush,tglPushGetStamps=(uintptr_t)nativeGetStamps;
 static bool wrapTGLSchedulerPush(void*,void*,uint32_t,uint32_t,bool,bool);
} object,*callbackXE=&object;
#define FunctionCast(f,p) reinterpret_cast<decltype(&f)>(p)
// WRAPPER
void reset(bool full=true,uint64_t pushed=10){
 memory.blocks.clear();for(auto b:std::vector<std::pair<uintptr_t,size_t>>{{sched,0xD00},{ctx,0x100},{state,0x40},{owner,0x200},{task,0x300},{queue,0x4050},{stream,0x1C50},{stamps,4096}})memory.blocks.push_back({b.first,std::vector<uint8_t>(b.second)});
 memory.put<uintptr_t>(ctx+0xB8,state);memory.put<int32_t>(state+0x20,32);memory.put<uint8_t>(ctx+0x6C,2);
 memory.put<uintptr_t>(sched+0x10,owner);memory.put<uintptr_t>(owner+0x150,task);
 memory.put<uintptr_t>(sched+0xAA0+32*8,queue);memory.put<uintptr_t>(sched+0xCA0+2*8,stream);
 memory.put<uintptr_t>(stream+0x10,owner);memory.put<uintptr_t>(stream+0x20,sched);
 memory.put<uint64_t>(queue+0x4048,pushed);memory.put<uint64_t>(queue+0x4000,full?(pushed+1)%512:(pushed+20)%512);
 const auto w=stream+0x1400+32*32;
 memory.put<uintptr_t>(w,base+0x80000);memory.put<uint32_t>(w+8,0x10000|16);
 memory.put<uint32_t>(w+12,100);memory.put<uint32_t>(stamps+16*64,1);
 object.tglPushGetStamps=(uintptr_t)nativeGetStamps;
 step=nativeCalls=nativeEnqueues=0;hardware=[](unsigned){};observed={};
}
void pop(){memory.put<uint64_t>(queue+0x4000,(memory.get<uint64_t>(queue+0x4000)+1)%512);}
void check(bool result,unsigned sleeps,unsigned calls,bool native=true){
 expectedSleeps=sleeps;expectedCalls=calls;nativeResult=native;
 auto r=XE::wrapTGLSchedulerPush((void*)sched,(void*)ctx,0x12345678,0xABCDEF01,true,false);
 assert(r==result&&step==sleeps&&nativeCalls==calls&&nativeEnqueues==unsigned(calls&&native));
 if(nativeEnqueues){
  const auto at=(memory.get<uint64_t>(queue+0x4048)+511)%512;
  assert(memory.get<uintptr_t>(queue+at*32)==ctx);
  assert(memory.get<uint32_t>(queue+at*32+8)==0x12345678&&memory.get<uint32_t>(queue+at*32+12)==0xABCDEF01);
 }
}
int main(){unsigned cases=0;
 reset(false);memory.put<uint64_t>(stamps+8,0x1122334455667788ULL);uint64_t output=0;
 copyCalls=0;assert(TGLPushWait::kernelRead(nofaultCopy,stamps+8,&output,8)&&output==0x1122334455667788ULL&&copyCalls==1);
 output=0;assert(TGLPushWait::kernelRead(nofaultCopy,stamps+8,&output,6)&&output==0x334455667788ULL&&copyCalls==2);
 copyCalls=0;
 assert(!TGLPushWait::kernelRead(nofaultCopy,0x600000,&output,8));
 assert(!TGLPushWait::kernelRead(nofaultCopy,UINT64_MAX-2,&output,8));
 assert(!TGLPushWait::kernelRead(nofaultCopy,stamps+8,&output,0));
 assert(!TGLPushWait::kernelRead(nofaultCopy,stamps+8,&output,9));
 assert(!TGLPushWait::kernelRead(nullptr,stamps+8,&output,8));assert(!copyCalls);
 assert(!TGLPushWait::kernelRead(partialCopy,stamps+8,&output,8));
 assert(!TGLPushWait::kernelRead(nofaultCopy,base+0xF0000,&output,8));
 puts("PASS production nofault policy: canonical bounded reads, overflow, missing/partial/unmapped copy rejection");

 for(bool n:{false,true}){reset(false);check(n,0,1,n);++cases;}
 reset();check(false,25000,0);++cases;
 reset();hardware=[](unsigned t){if(t==20000||t==40000)memory.put<uint32_t>(stamps+16*64,1+t/20000);if(t==60000)pop();};check(true,60000,1);++cases;
 reset();hardware=[](unsigned t){if(t==20000)memory.put<uint32_t>(stamps+7*64,99);};check(false,25000,0);++cases;
 reset();memory.put<uint32_t>(stamps+16*64,100);hardware=[](unsigned t){if(t==20000)memory.put<uint32_t>(stamps+16*64,101);};check(false,25000,0);++cases;
 reset();hardware=[](unsigned t){if(t==20000){memory.put<uintptr_t>(stream+0x1400+32*32,base+0x81000);memory.put<uint32_t>(stamps+16*64,2);}};check(false,25000,0);++cases;
 reset();hardware=[](unsigned t){if(t==20000){memory.put<uint32_t>(stream+0x1408+32*32,0x10000|17);memory.put<uint32_t>(stamps+17*64,2);}};check(false,25000,0);++cases;
 reset();memory.put<uint32_t>(stamps+32*64,10);hardware=[](unsigned t){if(t==20000)memory.put<uint32_t>(stamps+32*64,9);};check(false,25000,0);++cases;
 reset();memory.put<uint32_t>(stamps+32*64,0xFFFFFFFF);hardware=[](unsigned t){if(t==20000)memory.put<uint32_t>(stamps+32*64,0);if(t==40000)pop();};check(true,40000,1);++cases;
 reset();memory.put<uint32_t>(stamps+16*64,0xFFFFFFFE);memory.put<uint32_t>(stream+0x140C+32*32,2);hardware=[](unsigned t){if(t==20000)memory.put<uint32_t>(stamps+16*64,0);if(t==40000)pop();};check(true,40000,1);++cases;
 for(uint64_t pushed:{0ULL,510ULL,511ULL}){reset(true,pushed);hardware=[](unsigned t){if(t==200)pop();};check(true,200,1);++cases;}
 for(unsigned invalid=0;invalid<9;invalid++){
  reset();switch(invalid){
   case 0:memory.put<int32_t>(state+0x20,-1);break;
   case 1:memory.put<int32_t>(state+0x20,64);break;
   case 2:memory.put<uint8_t>(ctx+0x6C,5);break;
   case 3:memory.put<uint64_t>(queue+0x4000,512);break;
   case 4:memory.put<uintptr_t>(stream+0x10,owner+8);break;
   case 5:memory.put<uintptr_t>(stream+0x20,sched+8);break;
   case 6:memory.put<uintptr_t>(ctx+0xB8,base+0xF0000);break;
   case 7:object.tglPushGetStamps=0;break;
   case 8:memory.put<uintptr_t>(sched+0xAA0+32*8,0);break;
  }
  check(false,0,1,false);++cases;
 }
 reset();hardware=[](unsigned t){if(t==20000){memory.put<uint64_t>(queue+0x4000,12);memory.put<uint64_t>(queue+0x4048,11);}if(t==40000)pop();};check(true,40000,1);++cases;
 reset(true,510);hardware=[](unsigned t){if(t==20000){memory.put<uint64_t>(queue+0x4000,0);memory.put<uint64_t>(queue+0x4048,511);}if(t==40000)pop();};check(true,40000,1);++cases;
 reset();hardware=[](unsigned t){if(t==20000)memory.put<uintptr_t>(ctx+0xB8,base+0xF0000);};check(false,20000,1,false);++cases;
 printf("PASS %u production push/queue-consumer cases: retry ownership, dependency and counter wrap, unrelated/reached/changed-head progress, native args/results; hardware/getStamps/sleep are boundaries\n",cases);
}
'''
mutations=[
 ('no_refresh','header','if(changed)remaining=NativeSleeps;','if(changed)remaining=remaining;'),
 ('unrelated_progress','header','const uint32_t changed=progress(r.last,next);','const uint32_t changed=1;'),
 ('changed_head','header','a.head==b.head&&',''),
 ('past_target','header','!reached(a.observed,a.target)&&',''),
 ('reject_blit','header','engine>=5','engine>=2'),
 ('fake_success','wrapper','Decision::NoProgress)return false;','Decision::NoProgress)return true;'),
 ('arguments','wrapper','scheduler,context,start,end,first,last);','scheduler,context,end,start,first,last);'),
 ('user_pointer','header','(address>>47)!=0x1FFFF||',''),
 ('partial_copy','header','output),size)==size;','output),size)>0;'),
]
with tempfile.TemporaryDirectory(prefix='tgl-push-wait-') as directory:
 d=Path(directory)
 def run(label,h,w):
  (d/'kern_tgl_push_wait.hpp').write_text(h);cpp=d/(label+'.cpp');exe=d/label
  cpp.write_text(fixture.replace('// WRAPPER',w))
  subprocess.run(['clang++','-std=c++14','-O1','-g','-fsanitize=address,undefined','-fno-omit-frame-pointer',str(cpp),'-o',str(exe)],check=True)
  return subprocess.run([str(exe)],text=True,capture_output=True)
 r=run('production',header,wrapper)
 if r.returncode: print(r.stdout,r.stderr);raise SystemExit(r.returncode)
 print(r.stdout,end='')
 for label,where,old,new in mutations:
  h,w=header,wrapper;target=h if where=='header' else w;assert target.count(old)==1,(label,target.count(old))
  if where=='header':h=h.replace(old,new)
  else:w=w.replace(old,new)
  r=run(label,h,w);assert r.returncode and 'Assertion failed' in r.stderr,(label,r.stdout,r.stderr)
  print('DETECTED',label)

if len(sys.argv)>1:
 donor=Path(sys.argv[1]);data=donor.read_bytes()
 assert hashlib.sha256(data).hexdigest() in {
 'b4893d74f6a52ba01bcf7c18b019445c61f39b754a7cfab62d9d97ff5b5338a0',
 '630ae465b0d0ea8fad72ad4eb1be3d56da361fe8f4ae69acfd59a125e6831ca1',
 'ee7cc11bac5281733239824d71eed6f968bef4e5148395caf3e61407d7f2ce89',
 '6c8ab6cce50b9529679ee4fdf5b1c37d091677d945076f41cb4b7f8196c51449'}
 installer=re.search(r'bool XE::installTGLSchedulerPush\(.*?\n}',source,re.S)[0].split('{',1)[1].rsplit('}',1)[0]
 production_call=re.search(r'const bool pushWaitReady=installTGLSchedulerPush\(patcher,index,address,size\);',source)[0]
 production_gate=re.search(r'tglAcceleratorReady = resourcesReady &&[^;]+;',source)[0]
 # These other producer assumptions are explicit in the separate accelerator
 # resource contract fixture, not generated from the production expression.
 resources=(root/'tests/accelerator_resources.py').read_text()
 prerequisites=re.search(r'prerequisites = """(.*?)"""\.split\(\)',resources,re.S)[1].split()
 modeled='bool resourcesReady=true; bool '+','.join(n+'=true' for n in prerequisites if n!='pushWaitReady')+';'
 native_fixture=r'''
#include "kern_tgl_push_wait.hpp"
#include "kern_xelp_call_target.hpp"
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>
using mach_vm_address_t=uintptr_t;
// Platform symbol addresses model the two Mach KPI providers. Their bodies
// are not executed; KXLD's signed BRANCH relocation is replayed below.
struct FunctionReference {uintptr_t value{};void *operator&(){return reinterpret_cast<void *>(value);}} assert_wait_timeout,thread_block;
uintptr_t nativeImage;size_t nativeSpan;bool nofaultMissing=false;
uint64_t nativeCopy(uint64_t address,uint64_t output,uint64_t size){
 if(address<nativeImage||address-nativeImage>nativeSpan||size>nativeSpan-(address-nativeImage))return 0;
 memcpy((void*)output,(const void*)address,size);return size;
}
// RAM-image address-space adapter. The production canonical/nofault policy
// is executed above against a modeled high kernel address space.
struct TGLPushImportRead {
 TGLPushWait::NoFaultCopy copy;
 bool operator()(uintptr_t address,void *out,size_t size)const{return copy&&size&&size<=8&&copy(address,(uintptr_t)out,size)==size;}
};
struct KernelPatcher {
 static constexpr size_t KernelID=SIZE_MAX;
 enum class Error{NoError,Failed};Error error=Error::NoError;unsigned routes=0,mode=0,wrong=0;
 Error getError(){return error;}void clearError(){error=Error::NoError;}
 uintptr_t solveSymbol(size_t index,const char*n){
  assert(index==KernelID&&!strcmp(n,"_ml_nofault_copy"));return nofaultMissing?0:(uintptr_t)nativeCopy;
 }
 template<class T>T solveSymbol(size_t index,const char*n,uintptr_t address,size_t){
  assert(index==0);
  if(strstr(n,"IGScheduler54push"))return address+0x38C52+(wrong==1);
  if(strstr(n,"IGAccelTask9getStamps"))return address+0x8248+(wrong==2);
  return 0;
 }
 struct RouteRequest{const char*symbol;bool(*replacement)(void*,void*,uint32_t,uint32_t,bool,bool);uintptr_t &original;};
 bool routeMultiple(size_t,RouteRequest*,size_t,uintptr_t,size_t);
};
struct OSSerialize{};
bool tglPushWaitSerialize(void*,void*,OSSerialize*){return false;}
struct OSSerializer {static OSSerializer*forTarget(void*,bool(*)(void*,void*,OSSerialize*)){return nullptr;}void release(){}};
bool published;unsigned publications;
struct IORegistryEntry{static IORegistryEntry*getRegistryRoot(){static IORegistryEntry r;return &r;}
 void setProperty(const char*n,bool b){assert(!strcmp(n,"TGLSchedulerPushWaitReady"));published=b;++publications;}};
template<class T,size_t N>constexpr size_t arrsize(const T(&)[N]){return N;}
struct XE {
 uintptr_t tglPushGetStamps=0x123,orgTGLSchedulerPush=0x456;
 static bool wrapTGLSchedulerPush(void*,void*,uint32_t,uint32_t,bool,bool){return false;}
 bool tglAcceleratorReady=false;
 bool installTGLSchedulerPush(KernelPatcher&patcher,size_t index,uintptr_t address,size_t size){
 // INSTALLER
 }
 bool start(KernelPatcher&patcher,uintptr_t address,size_t size){size_t index=0;
 // MODELED_PREREQUISITES
 // PRODUCTION_CALL
 // PRODUCTION_GATE
 return tglAcceleratorReady;
 }
};
bool KernelPatcher::routeMultiple(size_t index,RouteRequest*r,size_t n,uintptr_t,size_t){
 assert(!index&&n==1&&!strcmp(r[0].symbol,"__ZN12IGScheduler54pushEP17IGHardwareContextjjbb")&&r[0].replacement==XE::wrapTGLSchedulerPush);++routes;
 if(mode==1){error=Error::Failed;return false;}r[0].original=0xfeed;
 if(mode==2){error=Error::Failed;return false;}return true;
}
int main(int argc,char**argv){
 assert(argc==2);FILE*f=fopen(argv[1],"rb");assert(f);fseek(f,0,SEEK_END);size_t size=ftell(f);rewind(f);
 std::vector<uint8_t> bytes(size+8192);assert(fread(bytes.data(),1,size,f)==size);fclose(f);unsigned cases=0;
 auto check=[&](bool ready,unsigned wrong,unsigned mode,size_t length){
  nativeImage=(uintptr_t)bytes.data();nativeSpan=bytes.size();
  XE x;KernelPatcher p;p.wrong=wrong;p.mode=mode;publications=0;published=!ready;
  const bool returned=x.start(p,(uintptr_t)bytes.data(),length);assert(returned==ready&&published==ready&&publications==1&&p.error==KernelPatcher::Error::NoError);
  if(ready)assert(p.routes==1&&x.orgTGLSchedulerPush==0xfeed&&x.tglPushGetStamps==(uintptr_t)bytes.data()+0x8248);
  else assert(!x.tglPushGetStamps);
  if(!ready&&!mode)assert(!p.routes&&x.orgTGLSchedulerPush==0x456);
  ++cases;
 };
 auto relocate=[&](uintptr_t first,uintptr_t second){
  assert_wait_timeout.value=first;thread_block.value=second;
  for(auto entry:std::vector<std::pair<size_t,uintptr_t>>{{0x38CC5,first},{0x38CCC,second}}){
   const intptr_t delta=intptr_t(entry.second)-intptr_t((uintptr_t)bytes.data()+entry.first+4);
   assert(delta>=INT32_MIN&&delta<=INT32_MAX);int32_t value=int32_t(delta);memcpy(bytes.data()+entry.first,&value,4);
  }
 };
 // The original producer assumption (unrelocated zero operands) must fail.
 assert_wait_timeout.value=(uintptr_t)bytes.data()+0x400000;
 thread_block.value=(uintptr_t)bytes.data()+0x500000;
 check(false,0,0,size);
 relocate((uintptr_t)bytes.data()+0x400000,(uintptr_t)bytes.data()+0x500000);
 check(true,0,0,size);check(false,1,0,size);check(false,2,0,size);
 check(false,0,1,size);check(false,0,2,size);check(false,0,0,0x3CA33);
 // Independently selected consumer ranges for the layout/retry contract.
 for(auto span:std::vector<std::pair<size_t,size_t>>{{0x38C52,0x38C75},{0x38C75,0x38CA2},{0x38CB5,0x38CD7},{0x38D3B,0x38D4F},{0x3B5F1,0x3B5FD},{0x3B66A,0x3B67A},{0x3B749,0x3B778},{0x2ABDB,0x2ABEE},{0x8248,0x8259},{0x38D8A,0x38D95},{0x3C920,0x3C92E},{0x3C9E9,0x3C9F5}}){
  for(size_t i=span.first;i<span.second;++i){bytes[i]^=1;check(false,0,0,size);bytes[i]^=1;}
 }
 // KC shared stubs/GOT are outside the calling kext's declared extent.
 auto branch=[&](size_t operand,uintptr_t entry){int64_t delta=int64_t(entry)-int64_t((uintptr_t)bytes.data()+operand+4);assert(delta>=INT32_MIN&&delta<=INT32_MAX);int32_t d=int32_t(delta);memcpy(bytes.data()+operand,&d,4);};
 auto stub=[&](size_t operand,size_t off,uintptr_t expected){
  uint8_t *code=bytes.data()+size+off;code[0]=0xFF;code[1]=0x25;int32_t d=10;memcpy(code+2,&d,4);memcpy(code+16,&expected,8);
  branch(operand,(uintptr_t)code);
 };
 stub(0x38CC5,0x100,assert_wait_timeout.value);stub(0x38CCC,0x200,thread_block.value);check(true,0,0,size);
 nofaultMissing=true;check(false,0,0,size);nofaultMissing=false;
 bytes[size+0x100]=0x90;check(false,0,0,size);bytes[size+0x100]=0xFF;
 uintptr_t wrong=thread_block.value;memcpy(bytes.data()+size+0x110,&wrong,8);check(false,0,0,size);
 memcpy(bytes.data()+size+0x110,&assert_wait_timeout.value,8);
 int32_t unmapped=0x100000;memcpy(bytes.data()+size+0x102,&unmapped,4);check(false,0,0,size);
 int32_t mapped=10;memcpy(bytes.data()+size+0x102,&mapped,4);
 uintptr_t cycle=(uintptr_t)bytes.data()+size+0x100;memcpy(bytes.data()+size+0x110,&cycle,8);check(false,0,0,size);
 memcpy(bytes.data()+size+0x110,&assert_wait_timeout.value,8);check(true,0,0,size);
 // Retain admission when both image placement and valid KPI bindings change.
 relocate((uintptr_t)bytes.data()-0x400000,(uintptr_t)bytes.data()+0x600000);check(true,0,0,size);
 std::vector<uint8_t> moved=bytes;bytes.swap(moved);
 relocate((uintptr_t)bytes.data()+0x300000,(uintptr_t)bytes.data()-0x200000);check(true,0,0,size);
 printf("PASS %u pinned-donor installer cases: queue/stamp/wait ABI guards, exact symbols and both route-failure stages; native execution/kernel write protection/GPU are boundaries\n",cases);
}
'''
 with tempfile.TemporaryDirectory(prefix='tgl-push-native-') as directory:
  d=Path(directory);cpp=d/'test.cpp';exe=d/'test'
  (d/'kern_tgl_push_wait.hpp').write_text(header)
  (d/'kern_xelp_call_target.hpp').write_text(call_header)
  text=native_fixture.replace('// INSTALLER',installer).replace('// MODELED_PREREQUISITES',modeled).replace('// PRODUCTION_CALL',production_call).replace('// PRODUCTION_GATE',production_gate)
  cpp.write_text(text)
  subprocess.run(['clang++','-std=c++14','-O1','-g','-fsanitize=address,undefined','-fno-omit-frame-pointer',str(cpp),'-o',str(exe)],check=True)
  subprocess.run([str(exe),str(donor)],check=True)
  for label,bad in [('missing_gate',production_gate.replace(' && pushWaitReady','')),('forced_ready','const bool pushWaitReady=true;')]:
   mutated=text.replace(production_gate,bad) if label=='missing_gate' else text.replace(production_call,bad)
   cpp.write_text(mutated)
   subprocess.run(['clang++','-std=c++14','-O1','-g','-fsanitize=address,undefined',str(cpp),'-o',str(exe)],check=True)
   r=subprocess.run([str(exe),str(donor)],capture_output=True,text=True)
   assert r.returncode and 'Assertion failed' in r.stderr,(label,r.stdout,r.stderr)
   print('DETECTED',label)

  # A correct instruction shape is insufficient when the bound KPI is wrong.
  assert call_header.count('return target==expected ? target : 0;')==1
  (d/'kern_xelp_call_target.hpp').write_text(call_header.replace('return target==expected ? target : 0;','return expected;'))
  cpp.write_text(text)
  subprocess.run(['clang++','-std=c++14','-O1','-g','-fsanitize=address,undefined',str(cpp),'-o',str(exe)],check=True)
  r=subprocess.run([str(exe),str(donor)],capture_output=True,text=True)
  assert r.returncode and 'Assertion failed' in r.stderr,('wrong_callee',r.stdout,r.stderr)
  print('DETECTED wrong_callee')
