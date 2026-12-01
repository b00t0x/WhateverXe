#!/usr/bin/env python3
"""Exercise the production low-level AUX entry for explicit absent-eDP intent.

Expectations come from the native panel/DP/HDMI connector roles and #218's
absent-panel request. Native power ownership and every external route remain.
No hardware, Apple binary or test-only production branch is used.
"""
from pathlib import Path
import re, subprocess, tempfile
repo=Path(__file__).resolve().parents[1]
source=(repo/'WhateverXe/kern_xe.cpp').read_text()
body=re.search(r'uint32_t XE::wrapTGLRunAUX\(.*?\n\}',source,re.S).group()
fixture=r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <initializer_list>
#include <sys/mman.h>
constexpr uint32_t kIOReturnNoDevice=0xe00002c0;
struct XE { bool tglActive{},display13FramebufferRequested{}; uintptr_t orgTGLRunAUX{};
 static uint32_t wrapTGLRunAUX(void*,uint32_t,uint32_t*,uint32_t,bool); } object,*callbackXE=&object;
#define FunctionCast(f,p) reinterpret_cast<decltype(&f)>(p)
bool requested;unsigned queries,nativeCalls,observerCalls,publications,powerRefs=5;
uint32_t publishedCount,expectedCommand,expectedLength,nativeResult,originalHeader;
bool expectedFlag;void *expectedPort;uint32_t *expectedPacket;
bool checkKernelArgument(const char *arg){assert(!strcmp(arg,"-wex-no-edp"));++queries;return requested;}
struct IORegistryEntry {
 static IORegistryEntry *getRegistryRoot(){static IORegistryEntry root;return &root;}
 void setProperty(const char *key,uint32_t count,unsigned bits){
  assert(!strcmp(key,"WhateverXeNoEDPAUXCount") && bits==32);
  assert(count==publishedCount+1);publishedCount=count;++publications;
 }
};
void tglAUXRecord(void *port,uint32_t event,bool done,uint32_t result,uint32_t command,uint32_t args,uint32_t header,uint32_t packet){
 assert(port==expectedPort && event==0 && command==expectedCommand);
 assert(args==(expectedLength|(uint32_t(expectedFlag)<<16)) && header==originalHeader);
 if(!done)assert(observerCalls==0 && result==0 && packet==originalHeader);
 else assert(observerCalls==1 && result==nativeResult && packet==((expectedPacket&&expectedLength>=4)?(originalHeader^0x12345678):0));
 ++observerCalls;
}
uint32_t native(void *port,uint32_t command,uint32_t *packet,uint32_t length,bool flag){
 assert(port==expectedPort && command==expectedCommand && packet==expectedPacket && length==expectedLength && flag==expectedFlag);
 assert(observerCalls==1 && powerRefs==5);++nativeCalls;
 if(packet && length>=4)*packet^=0x12345678;
 return nativeResult;
}
// PRODUCTION
int main(){
 alignas(8) uint8_t port[0x600]{};uint32_t config[6]{};uint32_t packet[5]{};
 *reinterpret_cast<uint32_t**>(port+0x548)=config;object.orgTGLRunAUX=(uintptr_t)native;
 unsigned cases=0;
 for(bool opt:{false,true})for(bool tgl:{false,true})for(bool d13:{false,true})
 for(unsigned ddi=0;ddi<9;ddi++)for(uint32_t role:{2u,0x400u,0x800u,0u})
 for(unsigned shape=0;shape<4;shape++)for(uint32_t result:{0u,0xe00002d6u,0xe00002d8u}) {
  requested=opt;object.tglActive=tgl;object.display13FramebufferRequested=d13;
  config[0]=ddi;config[4]=role;config[1]=91;config[2]=77;config[3]=63;config[5]=0xDEADBEEF;
  *reinterpret_cast<uint32_t**>(port+0x548)=shape==2?nullptr:config;
  expectedPort=shape==3?nullptr:port;expectedPacket=shape==1?nullptr:packet;
  expectedLength=shape==0?20:4;expectedCommand=0x62+cases;expectedFlag=cases&1;
  packet[0]=0xFEDCBA98;originalHeader=expectedPacket?packet[0]:0;
  nativeResult=result;nativeCalls=observerCalls=publications=queries=0;
  const auto got=XE::wrapTGLRunAUX(expectedPort,expectedCommand,expectedPacket,expectedLength,expectedFlag);
  const bool absentPanelRequest=opt&&tgl&&!d13&&ddi==0&&role==2&&shape<2;
  if(absentPanelRequest){
   assert(got==kIOReturnNoDevice && "absent panel must fail before native AUX polling");
   assert(!nativeCalls&&!observerCalls&&publications==1&&packet[0]==0xFEDCBA98);
  }else{
   assert(nativeCalls==1 && observerCalls==2 && publications==0 && got==result && "retained connector must reach native AUX unchanged");
   assert(packet[0]==((expectedPacket&&expectedLength>=4)?(0xFEDCBA98^0x12345678):0xFEDCBA98));
  }
  assert(powerRefs==5);++cases;
 }
 // A valid absent-panel decision must not even inspect request bytes.
 auto inaccessible=static_cast<uint32_t*>(mmap(nullptr,4096,PROT_NONE,MAP_ANON|MAP_PRIVATE,-1,0));assert(inaccessible!=MAP_FAILED);
 requested=true;object.tglActive=true;object.display13FramebufferRequested=false;
 config[0]=0;config[4]=2;*reinterpret_cast<uint32_t**>(port+0x548)=config;
 nativeCalls=observerCalls=publications=0;
 assert(XE::wrapTGLRunAUX(port,0,inaccessible,20,false)==kIOReturnNoDevice);
 assert(!nativeCalls&&!observerCalls&&publications==1&&powerRefs==5);munmap(inaccessible,4096);
 printf("PASS: %u production AUX entries preserve native arguments/results/observer and upper power ownership; explicit absent eDP alone fails early, including inaccessible packet\n",cases+1);
}
'''
mutations=[
 ('wrong_ddi','config[0] == 0','config[0] == 3'),
 ('lost_opt_in','checkKernelArgument("-wex-no-edp")','true'),
 ('lost_panel_role','config[4] == 2','true'),
 ('lost_native','const auto result = FunctionCast(wrapTGLRunAUX, callbackXE->orgTGLRunAUX)(port, command, packet, length, flag);','const auto result = 0U;'),
 ('wrong_failure','return kIOReturnNoDevice;','return 0;'),
]
with tempfile.TemporaryDirectory(prefix='tgl-no-edp-') as directory:
 d=Path(directory)
 def exercise(name,text):
  cpp=d/(name+'.cpp');exe=d/name;cpp.write_text(fixture.replace('// PRODUCTION',text))
  subprocess.run(['clang++','-std=c++14','-O1','-g','-fsanitize=address,undefined','-fno-omit-frame-pointer',str(cpp),'-o',str(exe)],check=True)
  return subprocess.run([str(exe)],capture_output=True,text=True)
 result=exercise('production',body)
 if result.returncode:print(result.stderr,end='');raise SystemExit(result.returncode)
 print(result.stdout,end='')
 for name,old,new in mutations:
  assert body.count(old)==1,(name,'mutation target missing or ambiguous')
  result=exercise(name,body.replace(old,new))
  assert result.returncode!=0 and 'Assertion failed' in result.stderr,(name,result.stdout,result.stderr)
  print('DETECTED:',name)
