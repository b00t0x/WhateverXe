#!/usr/bin/env python3
"""Production texture-copy handoff; native queue/decoder are recording leaves.

The tracked-resource contract requires the preceding render to be submitted
before the texture-copy decoder reads its access events. Native fill and buffer
copy already replay at their entry; the captured texture-copy token does not.
GPU visibility, native event bodies and kernel installation remain hardware
boundaries. No binary, device or test-only branch in production is used here.
"""
from pathlib import Path
import re, subprocess, tempfile
root=Path(__file__).resolve().parents[1]
s=(root/'WhateverXe/kern_xe.cpp').read_text()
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
