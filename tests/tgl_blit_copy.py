#!/usr/bin/env python3
"""Production texture-copy handoff; native queue/decoder are recording leaves.

The tracked-resource contract requires the preceding render to be submitted
before the texture-copy decoder reads its access events. Native fill and buffer
copy already replay at their entry; the captured texture-copy token does not.
GPU visibility, native event bodies and kernel installation remain hardware
boundaries. No binary, device or test-only branch in production is used here.
"""
from pathlib import Path
import re, subprocess, tempfile, sys, hashlib
root=Path(__file__).resolve().parents[1]
sourcetext=(root/'WhateverXe/kern_xe.cpp').read_text()
s=sourcetext
body=re.search(r'uint32_t XE::wrapTGLMTLBlitExecute\(.*?\n}',s,re.S)[0]
fixture=r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <initializer_list>
#include <sys/mman.h>
struct XE {uintptr_t orgTGLMTLBlitExecute{},tglMTLBlitReplay{};
 static uint32_t wrapTGLMTLBlitExecute(uint32_t,void*,void*,const void*,void*,void*,void*,void*,void*);
} object,*callbackXE=&object;
#define FunctionCast(f,p) reinterpret_cast<decltype(&f)>(p)
struct Queue {bool pending,visible;};
void *expected[8];uint32_t token,result;bool replayExpected;unsigned replayCalls,copyCalls;
void replay(void *p,bool force){
 assert(p==expected[0]&&!force&&copyCalls==0&&replayCalls==0);
 auto q=static_cast<Queue*>(p);if(q->pending){q->pending=false;q->visible=true;}++replayCalls;
}
uint32_t decoder(uint32_t t,void*q,void*r,const void*c,void*d,void*h,void*a,void*x,void*e){
 void *got[]={q,r,const_cast<void*>(c),d,h,a,x,e};
 assert(t==token);for(unsigned i=0;i<8;i++)assert(got[i]==expected[i]);
 assert(copyCalls++==0);
 if(replayExpected)assert(static_cast<Queue*>(q)->visible&&"copy observed an unsubmitted render");
 assert(replayCalls==unsigned(replayExpected));return result;
}
// PRODUCTION
int main(){
 object.orgTGLMTLBlitExecute=(uintptr_t)decoder;
 uint32_t command[16]{};unsigned cases=0;char objects[7]{};
 for(bool installed:{false,true})for(bool pending:{false,true})
 for(uint32_t t:{0x10001u,0x30000u,0x30001u,0x30002u,0x30003u,0x30004u,0x30005u,0x30006u,0x40000u})
 for(uint32_t size:{0u,8u,55u,56u,60u})for(bool present:{false,true})
 for(uint32_t status:{0u,0xe00002c2u,0xe00002bcu}){
  Queue q{pending,!pending};token=t;result=status;command[0]=t;command[1]=size;
  expected[0]=&q;expected[1]=objects;expected[2]=present?command:nullptr;
  for(unsigned i=3;i<8;i++)expected[i]=objects+i-2;
  object.tglMTLBlitReplay=installed?(uintptr_t)replay:0;
  replayExpected=installed&&present&&t==0x30001&&size==56;
  replayCalls=copyCalls=0;
  auto got=XE::wrapTGLMTLBlitExecute(t,expected[0],expected[1],expected[2],expected[3],expected[4],expected[5],expected[6],expected[7]);
  assert(got==status&&copyCalls==1&&replayCalls==unsigned(replayExpected));
  assert(q.pending==(pending&&!replayExpected));++cases;
 }
 // Unrelated tokens retain native ownership without inspecting their payload.
 void *guard=mmap(nullptr,4096,PROT_NONE,MAP_ANON|MAP_PRIVATE,-1,0);assert(guard!=MAP_FAILED);
 Queue q{true,false};expected[0]=&q;expected[2]=guard;token=0x40000;result=0xe00002c2;
 object.tglMTLBlitReplay=(uintptr_t)replay;replayCalls=copyCalls=0;replayExpected=false;
 assert(XE::wrapTGLMTLBlitExecute(token,expected[0],expected[1],guard,expected[3],expected[4],expected[5],expected[6],expected[7])==result);
 assert(q.pending&&copyCalls==1&&!replayCalls);munmap(guard,4096);
 printf("PASS %u production handoffs: render visibility before copy, native arguments/results, other tokens and malformed headers retained; native bodies/GPU are boundaries\n",cases+1);
}
'''
mutations=[
 ('omit_replay','reinterpret_cast<Replay>(callbackXE->tglMTLBlitReplay)(queue,false);','(void)queue;'),
 ('wrong_token','token==0x30001','token==0x30002'),
 ('invalid_header','==0x38)', '!=0x38)'),
 ('corrupt_context','accelerator,context,event);','accelerator,descriptor,event);'),
]
with tempfile.TemporaryDirectory(prefix='tgl-blit-copy-') as directory:
 d=Path(directory)
 def exercise(name,text):
  cpp=d/(name+'.cpp');exe=d/name;cpp.write_text(fixture.replace('// PRODUCTION',text))
  subprocess.run(['clang++','-std=c++14','-O1','-g','-fsanitize=address,undefined','-fno-omit-frame-pointer',str(cpp),'-o',str(exe)],check=True)
  return subprocess.run([str(exe)],capture_output=True,text=True)
 r=exercise('production',body)
 if r.returncode:print(r.stderr);raise SystemExit(r.returncode)
 print(r.stdout,end='')
 for name,old,new in mutations:
  assert body.count(old)==1,name
  r=exercise(name,body.replace(old,new));assert r.returncode and 'Assertion failed' in r.stderr,(name,r.stdout,r.stderr)
  print('DETECTED',name)

# Optional pinned-donor mode checks the actual production registration block,
# including every guarded byte and both route-failure outcomes. It executes the
# installer on a RAM copy; native queue/decoder/GPU bodies remain boundaries.
if len(sys.argv)>1:
 donor=Path(sys.argv[1]);data=donor.read_bytes()
 assert hashlib.sha256(data).hexdigest() in {
  'b4893d74f6a52ba01bcf7c18b019445c61f39b754a7cfab62d9d97ff5b5338a0',
  '630ae465b0d0ea8fad72ad4eb1be3d56da361fe8f4ae69acfd59a125e6831ca1',
  'ee7cc11bac5281733239824d71eed6f968bef4e5148395caf3e61407d7f2ce89',
  '6c8ab6cce50b9529679ee4fdf5b1c37d091677d945076f41cb4b7f8196c51449',
 }
 installer=re.search(r'            const char \*blitExecute=.*?setProperty\("TGLBlitCopyReplayReady",blitCopyReady\);',sourcetext,re.S)[0]
 native_fixture=r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <vector>
using mach_vm_address_t=uintptr_t;
using Execute=uint32_t(*)(uint32_t,void*,void*,const void*,void*,void*,void*,void*,void*);
struct KernelPatcher {
 struct RouteRequest {const char *symbol;Execute replacement;uintptr_t &original;};
 bool wrongSymbol=false;unsigned routes=0,mode=0;
 enum class Error {NoError,Failed};Error error=Error::NoError;
 template<class T>T solveSymbol(size_t,const char*,uintptr_t base,size_t){return base+0x59950+(wrongSymbol?1:0);}
 void clearError(){error=Error::NoError;}
 bool routeMultiple(size_t,RouteRequest *r,size_t n,uintptr_t,size_t);
};
static bool ready;static unsigned publications;
struct IORegistryEntry {
 static IORegistryEntry *getRegistryRoot(){static IORegistryEntry root;return &root;}
 void setProperty(const char *name,bool value){assert(!strcmp(name,"TGLBlitCopyReplayReady"));ready=value;++publications;}
};
template<class T,size_t N>constexpr size_t arrsize(const T(&)[N]){return N;}
struct XE {
 uintptr_t tglMTLBlitReplay=0x123,orgTGLMTLBlitExecute=0x456;
 static uint32_t wrapTGLMTLBlitExecute(uint32_t,void*,void*,const void*,void*,void*,void*,void*,void*){return 0;}
 void install(KernelPatcher &patcher,uintptr_t address,size_t size){size_t index=0;
 INSTALLER
 }
};
bool KernelPatcher::routeMultiple(size_t index,RouteRequest *r,size_t n,uintptr_t,size_t){
 assert(index==0&&n==1&&strstr(r[0].symbol,"IntelMTLBlitFunctions7execute"));
 assert(r[0].replacement==XE::wrapTGLMTLBlitExecute);++routes;
 if(mode==1){error=Error::Failed;return false;}
 r[0].original=0xfeed;
 if(mode==2){error=Error::Failed;return false;}
 return true;
}
int main(int argc,char **argv){
 assert(argc==2);FILE *f=fopen(argv[1],"rb");assert(f);fseek(f,0,SEEK_END);size_t length=ftell(f);rewind(f);
 std::vector<uint8_t> bytes(length);assert(fread(bytes.data(),1,length,f)==length);fclose(f);
 const uint8_t execute[]={0x55,0x48,0x89,0xe5,0x41,0x57,0x41,0x56,0x41,0x55,0x41,0x54,0x53,0x48,0x81,0xec,0xd8,1,0,0};
 const uint8_t replay[]={0x55,0x48,0x89,0xe5,0x41,0x57,0x41,0x56,0x41,0x55,0x41,0x54,0x53,0x48,0x83,0xec,0x48,0x4c,0x8b,0xbf,0x48,7,0,0};
 const uint8_t copy[]={0x41,0x83,0x7d,4,0x38,0x0f,0x85,0x52,2,0,0};
 assert(length>0x5b018&&!memcmp(bytes.data()+0x59950,execute,sizeof(execute))&&!memcmp(bytes.data()+0x5adac,replay,sizeof(replay))&&!memcmp(bytes.data()+0x59a0a,copy,sizeof(copy)));
 unsigned cases=0;
 auto check=[&](bool expected,unsigned mode,bool symbol,size_t size){
  XE x;KernelPatcher p;p.mode=mode;p.wrongSymbol=symbol;publications=0;ready=!expected;
  x.install(p,(uintptr_t)bytes.data(),size);
  assert(ready==expected&&publications==1&&p.error==KernelPatcher::Error::NoError);
  if(expected)assert(p.routes==1&&x.tglMTLBlitReplay==(uintptr_t)bytes.data()+0x5adac&&x.orgTGLMTLBlitExecute==0xfeed);
  else assert(x.tglMTLBlitReplay==0);
  if(!expected&&!mode)assert(p.routes==0&&x.orgTGLMTLBlitExecute==0x456);
  ++cases;
 };
 check(true,0,false,length);check(false,0,true,length);
 check(false,1,false,length);check(false,2,false,length);
 check(false,0,false,0);check(false,0,false,0x59950);check(false,0,false,0x5b018);
 for(auto range:{std::pair<size_t,size_t>{0x59950,sizeof(execute)},{0x5adac,sizeof(replay)},{0x59a0a,sizeof(copy)}})
  for(size_t i=0;i<range.second;i++){bytes[range.first+i]^=1;check(false,0,false,length);bytes[range.first+i]^=1;}
 printf("PASS %u pinned-donor production installs: every opcode/symbol/bounds guard, route failures, registration and readiness; native callees/GPU unexecuted\n",cases);
}
'''
 with tempfile.TemporaryDirectory(prefix='tgl-blit-copy-native-') as directory:
  d=Path(directory);cpp=d/'installer.cpp';exe=d/'installer'
  cpp.write_text(native_fixture.replace('INSTALLER',installer))
  subprocess.run(['clang++','-std=c++14','-O1','-g','-fsanitize=address,undefined',str(cpp),'-o',str(exe)],check=True)
  subprocess.run([str(exe),str(donor)],check=True)
