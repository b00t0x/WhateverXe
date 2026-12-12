#!/usr/bin/env python3
"""Shared production lease/adoption with exact donor AGDC and native path lookup.

Power/PHY/sink boundaries are mocks. This detects integration and ownership
regressions; it does not establish hardware readiness or requirement coverage.
"""
from pathlib import Path
import hashlib,re,struct,subprocess,sys,tempfile
r=Path(__file__).resolve().parents[1];s=(r/'WhateverXe/kern_xe.cpp').read_text();h=(r/'WhateverXe/kern_xe.hpp').read_text()
fields=h[h.index('\tstruct TGLTrainingLease {'):h.index('\tmach_vm_address_t orgTGLGetOSInformation')]
body=s[s.index('XE::TGLTrainingLease *XE::tglTrainingLeaseForDDI'):s.index('void XE::tglObserveActivation(')]
adopt=s[s.index('bool XE::wrapTGLAllocatePathResources'):s.index('void *XE::wrapTGLAddPath')]
f=(r/'tests/tgl_training_leases_fixture.cpp').read_text().split('int main(')[0]
f=f.replace('// TC_WIRING_FIELDS',h[h.index('\tbool tglAUXParentReady'):h.index('\tstatic void wrapTGLEnableAUXPower')])
f=f.replace('// LEASE_FIELDS',fields).replace('// LEASE_FUNCTIONS',body+adopt)
# Keep the native FB0 fixed-pipe choice, pool lookup, allocation and map
# publication. The simulated clamshell callback is the entry to that chain.
add=s[s.index('void *XE::wrapTGLAddPath('):s.index('// Path lifecycle and actual port training')]
lid=s[s.index('uint32_t XE::wrapDisplay13LidProbe('):s.index('uint32_t XE::wrapDisplay13FBEnable(')]
f=f.replace('struct IOService {};','struct IOService { IOService *getMetaClass(){return this;} unsigned getClassSize(){return 0x4b90;} };')
f=f.replace('struct XE {',"""
#include "kern_display13_fb_memory.hpp"
#include "kern_framebuffer_training_native.hpp"
#include "kern_display13_output_wiring.hpp"
struct XE {
 bool display13FramebufferRequested {};
 Display13BootSelection display13Selection;
 Display13OutputWiring adlnOutputWiring;
 void *display13OpeningThread {},*adlnTopologyController {};
 uintptr_t orgTGLAddPath {},display13DPImage {},orgDisplay13LidProbe {};
 static void *wrapTGLAddPath(void*,uint32_t);
 static uint32_t wrapDisplay13LidProbe(IOService*);
 static void *display13OptionalPanelFB(unsigned &);
 static bool display13CanReusePipeA();
 static uint32_t display13HasSinglePath();
""")+add+lid
# Use the actual controller FB array for both AGDC and path ownership.
f=f[:f.index('void *XE::tglResourceFB(')]+s[s.index('void *XE::tglResourceFB('):s.index('void XE::tglObserveResource(')]+f[f.index('void setup() {'):]
f=f.replace('Raw<0xe60> ctl;', 'Raw<0x1c20> ctl;')
b=Path(sys.argv[1]).read_bytes();assert hashlib.sha256(b).hexdigest()=='c004fc1ac9ee4157e2e12736f40fa6639bde025a279326beeb9dd48c9b445731'
# Symbols resolve pool globals and native boundary entries from the accepted donor.
pos=32;symbols={}
for _ in range(struct.unpack_from('<I',b,16)[0]):
 cmd,size=struct.unpack_from('<II',b,pos)
 if cmd==2:
  symoff,nsyms,stroff,strsize=struct.unpack_from('<IIII',b,pos+8)
  for i in range(nsyms):
   name,typ,sect,desc,value=struct.unpack_from('<IBBHQ',b,symoff+16*i)
   end=b.index(b'\0',stroff+name);symbols[b[stroff+name:end].decode()]=value
 pos+=size
# Entries and side-effect spans are also checked independently of route installation.
contract=(r/'WhateverXe/kern_framebuffer_training_native.hpp').read_text()
for name,off,values in re.findall(r'\{"([^"]+)",0x([0-9a-f]+),\{([^}]+)\}\}',contract):
 off=int(off,16);v=bytes(int(x,0) for x in values.split(','));assert symbols[name]==off and b[off:off+len(v)]==v
for off,length,values in re.findall(r'\{0x([0-9a-f]+),(\d+),\{([^}]+)\}\}',contract):
 off=int(off,16);v=bytes(int(x,0) for x in values.split(','));assert len(v)==int(length) and b[off:off+len(v)]==v
extra=r'''
#include <fstream>
#include <iterator>
#include <vector>
uint8_t *image;void *nativePaths[4];unsigned linkCalls,clockStarts,clockStops;bool rejectPowerGet,rejectPowerPut,stoppedProof;
bool clockProof(void*,void*){return stoppedProof;}
void jump(unsigned off,uintptr_t target){image[off]=0x48;image[off+1]=0xb8;memcpy(image+off+2,&target,8);image[off+10]=0xff;image[off+11]=0xe0;}
bool hpd(void*){return false;}
uint32_t dpcd(void*){return 0;}
void setLink(void *p,void*){assert(p);}
void setupClock(void*,void*){}
void enableClock(void*,void*,void*,void*){++clockStarts;}
void stopClock(void*c,void*p,void*o){++clockStops;disableClocks(c,p,o);}
void *poolAllocate(){auto p=reinterpret_cast<void*(*)()>(image+0x9188a)();
 if(p)for(unsigned i=0;i<3;++i)if(p==paths[i].data())used[i]=true;return p;}
void *poolFixed(unsigned pipe){
 auto p=reinterpret_cast<void*(*)(unsigned)>(image+0x91950)(pipe);
 if(p)used[pipe]=true;
 return p;
}
void *poolLookup(void*p){return reinterpret_cast<void*(*)(void*)>(image+0x91bca)(p);}
uint32_t sinkTraining(void*p,void*out){
 ++linkCalls;auto path=poolLookup(p);assert(path); // r23 failed here, before sink/PHY training.
 auto &lease=obj.tglTrainingLeases[reinterpret_cast<uint8_t*>(p)==ports[3].data()?3:
  reinterpret_cast<uint8_t*>(p)==ports[4].data()?4:reinterpret_cast<uint8_t*>(p)==ports[5].data()?5:6];
 assert(path==lease.path && lease.powerOwned && lease.trainingThread==current_thread());
 assert(pgRefs[lease.pipe?lease.pipe+2:1]==1);
 assert(!*reinterpret_cast<void**>(static_cast<uint8_t*>(path)+0x32c8)); // No primary plane yet.
 static_cast<uint32_t*>(out)[0x38/4]=0;return 0;
}
bool adapterValidate(void*c,void*p,uint32_t pipe){
 if(c!=ctl.data() || !p)return false;
 return pipe==UINT32_MAX || (pipe<3 && pgRefs[pipe?pipe+2:1]>0);
}
bool adapterPower(void*p,uint32_t pg,bool get){
 if((get&&rejectPowerGet)||(!get&&rejectPowerPut))return false;
 if(get)enablePG(p,pg);else disablePG(p,pg);return true;
}
void init(unsigned ddi,unsigned pipe){
 setup();
 ctl.at<unsigned>(0xd5c)=3;
 for(unsigned i=0;i<3;++i)ctl.at<void*>(0xd60+8*i)=fbs[i].data();
 rejectPowerGet=rejectPowerPut=false;linkCalls=clockStarts=clockStops=0;
 obj.trainingLeaseDP13Mask=0x78;obj.trainingLeaseValidate=adapterValidate;obj.trainingLeasePower=adapterPower;
 obj.orgTGLAllocatePathFixed=(uintptr_t)poolFixed;
 obj.orgTGLPathLookup=(uintptr_t)poolLookup;obj.orgTGLAllocatePathAny=(uintptr_t)poolAllocate;
 obj.orgTGLTrainingBegin=(uintptr_t)(image+0x6aae0);obj.orgTGLTraining=(uintptr_t)(image+0x6ab7e);obj.orgTGLTrainingEnd=(uintptr_t)(image+0x6ad06);
 for(unsigned i=0;i<3;++i){nativePaths[i]=paths[i].data();paths[i].at<uint32_t>(0x3644)=i==pipe?0:2;}
 // Other native pipes are reserved; free pipe is selected by the actual allocator.
 static uint32_t config[6];config[0]=ddi;config[2]=1;ports[ddi].at<void*>(0x548)=config;ports[ddi].at<uint8_t>(0x11)=4;
 static uintptr_t vt[64];vt[0x130/8]=(uintptr_t)disablePort;ports[ddi].at<void*>(0)=vt;
}
void *nativeMap[3],*added;
unsigned panelIndex,scenario;
bool allocatePanel(void *fb,unsigned port,unsigned stream){
 added=reinterpret_cast<void*(*)(void*,unsigned,unsigned)>(image+0x679a6)(fb,port,stream);
 return added!=nullptr;
}
uint32_t probePanel(IOService *fb){
 // c004fc1a connectionProbe updates the cached lid before requesting FB0.
 ctl.at<uint8_t>(0xe54)=scenario==5;
 return XE::wrapTGLAllocatePathResources(fb,panelIndex,0)?0:1;
}
void runPanelCase(unsigned panel,unsigned busy,unsigned guard,unsigned want){
 init(3,0);added=nullptr;
 // Native getBuiltInPort and getPortByDDI share the same table.
 static void *table[]={ports[0].data(),ports[1].data(),ports[3].data()};
 static unsigned config[2][6];
 for(unsigned i=0;i<2;++i){
  config[i][0]=i;config[i][5]=i==panel?8:0;ports[i].at<void*>(0x548)=config[i];
 }
 *reinterpret_cast<void***>(image+0x138ac0)=table;
 *reinterpret_cast<unsigned*>(image+0x138ab8)=3;
 obj.trainingLeaseDP13Mask|=1U<<panel;
 obj.tglPortByDDI=(uintptr_t)(image+0x1b1ea);
 assert(reinterpret_cast<void*(*)()>(image+0x1b2e8)()==ports[panel].data());
 panelIndex=panel;scenario=guard;
 obj.display13FramebufferRequested=guard!=1;
 obj.adlnTopologyController=ctl.data();
 obj.adlnOutputWiring.panel=1U<<panel;
 obj.display13Selection.optionalPanel=guard==2?0:1U<<panel;
 obj.display13DPImage=(uintptr_t)image;
 obj.orgTGLAddPath=(uintptr_t)(image+0x68d3e);
 obj.orgTGLAllocatePathResources=(uintptr_t)allocatePanel;
 obj.orgDisplay13LidProbe=(uintptr_t)probePanel;
 ctl.at<uint8_t>(0xe55)=1;ctl.at<uint8_t>(0xe56)=1;
 ctl.at<uint8_t>(0xe54)=guard!=4;
 fbs[0].at<uint8_t>(0x44de)=guard==6;
 if(guard==3)panelIndex=1-panel;
 for(unsigned i=0;i<3;++i){
   paths[i].at<uint32_t>(0x3644)=(busy&(1U<<i))?2:0;
   nativeMap[i]=(busy&(1U<<i))?fbs[1].data():nullptr;
 }
 if(guard==8){
  auto &lease=reserve(panel);
  assert(lease.pipe==want && lease.prepared && !lease.adopted);
 }
 auto fb=reinterpret_cast<IOService*>(fbs[0].data());
 if(guard==7)probePanel(fb);else XE::wrapDisplay13LidProbe(fb);
 assert(!obj.display13OpeningThread && !obj.tglAllocatingFB[panelIndex]);
 if(guard==8)assert(!obj.tglTrainingLeases[panel].path && !pgRefs[want+2]);
 assert(added==(want<3?paths[want].data():nullptr));
 assert(fbs[0].at<uint32_t>(0x49e8)==(want<3));
 assert(fbs[0].at<void*>(0x49f0)==added);
 for(unsigned i=0;i<3;++i)assert(nativeMap[i]==(i==want?fbs[0].data():(busy&(1U<<i))?fbs[1].data():nullptr));
}
// Native AGDC single-output request. The score is out[3], not the
// function status. The two-path request must keep its own threshold.
unsigned admitted(unsigned ddi,unsigned fb,unsigned flags=5,unsigned width=1920){
 *reinterpret_cast<void**>(image+0x138ba8)=ctl.data();
 unsigned req[260]={1},out[260]={};
 req[4]=fb;req[5]=flags;req[0x48/4]=ddi+1;req[0x84/4]=width;
 assert(!reinterpret_cast<unsigned(*)(void*,void*,void*)>(image+0x6b7dc)(ctl.data(),req,out));
 return out[3];
}
// Model commit of the panel and completed retirement of the boot HDMI.
// Re-enter the donor through the actual ordinary and training pool callers.
void reconnect(unsigned panel,unsigned alternate,bool keepTC,unsigned fault){
 const unsigned other=3-alternate;
 const unsigned occupied=1|(keepTC || alternate==2 ? 1U<<other:0);
 runPanelCase(panel,occupied,0,alternate);
 auto &active=paths[alternate];
 active.at<uint32_t>(0x3644)=2;
 active.at<void*>(0x3648)=ports[panel].data();
 fbs[0].at<uint8_t>(0x1e7)=1;
 fbs[0].at<uint32_t>(0x4a00)=1;
 fbs[0].at<void*>(0x4a08)=active.data();
 paths[0].at<uint32_t>(0x3644)=0;nativeMap[0]=nullptr;
 paths[other].at<uint32_t>(0x3644)=keepTC?2:0;
 nativeMap[other]=keepTC?fbs[2].data():nullptr;
 if(fault==1)paths[0].at<uint32_t>(0x3644)=1; // still reserved
 if(fault==2)active.at<void*>(0x3648)=ports[1-panel].data();
 if(fault==3)active.at<uint32_t>(0x3644)=1;
 if(fault==4)fbs[0].at<uint8_t>(0x1e9)=1;
 if(fault==5)obj.display13Selection.optionalPanel=0;
 if(fault==6)active.at<void*>(0x32b0)=fbs[1].data();
 if(fault==7)fbs[0].at<uint8_t>(0x44de)=1;
 if(fault==8)obj.tglLeasesStopping=true;
 fbs[1].at<uint32_t>(0x1dc)=1;
 assert(!admitted(1-panel,1,2));
 assert(admitted(1-panel,1)==unsigned(!fault));
 ctl.at<uint8_t>(0x91a)=1;
 assert(admitted(1-panel,1)==unsigned(!fault));
 assert(!admitted(1-panel,1,5,7680));
 ctl.at<uint8_t>(0x91a)=0;
 added=nullptr;
 const bool ok=XE::wrapTGLAllocatePathResources(fbs[1].data(),1-panel,0);
 assert(ok==!fault && nativeMap[alternate]==fbs[0].data());
 if(fault){assert(!added && !nativeMap[0]);return;}
 const unsigned hdmi=keepTC?0:other;
 assert(added==paths[hdmi].data() && nativeMap[hdmi]==fbs[1].data());
 if(keepTC){assert(nativeMap[other]==fbs[2].data());return;}
 assert(admitted(3,2));
 auto &lease=reserve(3);
 assert(!admitted(1-panel,1));
 assert(lease.pipe==0 && lease.path==paths[0].data() && pgRefs[1]==1);
 fbs[2].at<uint32_t>(0x1dc)=2;
 assert(XE::wrapTGLAllocatePathResources(fbs[2].data(),3,0));
 assert(!lease.path && nativeMap[0]==fbs[2].data() && added==paths[0].data());
 assert(!pgRefs[1] && nativeMap[hdmi]==fbs[1].data());
}
int main(int argc,char**argv){
 std::ifstream input(argv[1],std::ios::binary);std::vector<char> b((std::istreambuf_iterator<char>(input)),{});
 image=(uint8_t*)mmap(nullptr,0x400000,PROT_READ|PROT_WRITE|PROT_EXEC,MAP_ANON|MAP_PRIVATE,-1,0);assert(image!=MAP_FAILED);memcpy(image,b.data(),b.size());
 INSTALL
 assert(image[0x6aba6]==0xe8);jump(0x300000,(uintptr_t)memcpy);
 int32_t copyCall=0x300000-0x6aba6-5;memcpy(image+0x6aba7,&copyCall,4);
 *reinterpret_cast<void***>(image+PATHS)=nativePaths;*reinterpret_cast<uint32_t*>(image+COUNT)=3;
 // Redirect the call to the production add wrapper. Stop at its
 // return, before scaler, plane and link programming. Donor prologue saved
 // r15/r14/r12/rbx. The native return PC is a production admission input.
 // Route both ordinary calls to the same hooks as the driver,
 // leaving the original allocator entries available to the wrappers.
 auto route=[&](unsigned site,unsigned original,unsigned stub,uintptr_t target){
  int32_t rel;memcpy(&rel,image+site+1,4);
  assert(image[site]==0xe8 && site+5+rel==original);
  jump(stub,target);rel=stub-site-5;memcpy(image+site+1,&rel,4);
 };
 FramebufferTrainingNative::SinglePathCalls calls;
 jump(0x300400,(uintptr_t)XE::display13HasSinglePath);
 auto base=(uintptr_t)image;
 image[0x6b990]^=1;
 assert(!calls.prepare(base,base+0x300400));
 image[0x6b990]^=1;
 assert(calls.prepare(base,base+0x300400));
 for(auto &site:calls.sites)memcpy(image+site.offset,site.bytes,sizeof(site.bytes));
 route(0x68e0b,0x9188a,0x300200,(uintptr_t)XE::wrapTGLAllocatePathAny);
 route(0x68e3b,0x91950,0x300300,(uintptr_t)XE::wrapTGLAllocatePathFixed);
 jump(0x300100,(uintptr_t)XE::wrapTGLAddPath);
 int32_t call=0x300100-0x67a35;memcpy(image+0x67a31,&call,4);
 const uint8_t finish[]={0x5b,0x41,0x5c,0x41,0x5e,0x41,0x5f,0x5d,0xc3};
 memcpy(image+0x67a35,finish,sizeof(finish));
 *reinterpret_cast<void***>(image+PIPEMAP)=nativeMap;
 for(unsigned panel:{0U,1U}){
  runPanelCase(panel,0,0,0);runPanelCase(panel,1,0,1);runPanelCase(panel,3,0,2);runPanelCase(panel,7,0,3);
  for(unsigned guard=1;guard<=7;++guard)runPanelCase(panel,1,guard,3);
  runPanelCase(panel,1,8,1);runPanelCase(panel,3,8,2);
  for(unsigned alt:{1U,2U}){
   for(unsigned fault=0;fault<=8;++fault)reconnect(panel,alt,true,fault);
   reconnect(panel,alt,false,0);
  }
 }
 *reinterpret_cast<unsigned*>(image+0x138ab8)=0;
 for(unsigned ddi=3;ddi<7;++ddi)for(unsigned pipe=0;pipe<3;++pipe){
  init(ddi,pipe);uint32_t req[20]={ddi+1},out[20]={};req[4]=4U<<24;
  assert(!XE::wrapTGLTrainingBegin(ctl.data(),req));assert(!poolLookup(ports[ddi].data()));
  assert(!XE::wrapTGLTraining(ctl.data(),req,out));auto &lease=obj.tglTrainingLeases[ddi];auto path=lease.path;
  assert(path==paths[pipe].data()&&linkCalls==1&&clockStarts==1);
  assert(!XE::wrapTGLTraining(ctl.data(),req,out));assert(lease.path==path&&clockStops==1&&clockStarts==2);
  req[2]=1;assert(!XE::wrapTGLTrainingEnd(ctl.data(),req));assert(lease.path==path);
  // Native resource allocation acquires its own PG before returning. The
  // production wrapper must return only the reservation's extra reference.
  nativeBoundary=[&]{enablePG(power.data(),lease.pg);};
  assert(XE::wrapTGLAllocatePathResources(fbs[0].data(),ddi,0));nativeBoundary={};
  assert(!lease.path&&pgRefs[pipe?pipe+2:1]==1);disablePG(power.data(),pipe?pipe+2:1);freePath(path);clean();
  // Abort End consumes native stop exactly once and releases the reservation.
  init(ddi,pipe);req[2]=0;assert(!XE::wrapTGLTraining(ctl.data(),req,out));
  assert(!XE::wrapTGLTrainingEnd(ctl.data(),req));assert(!obj.tglTrainingLeases[ddi].path&&clockStops==1);clean();
 }
 // A void native clock-stop return is not a completed cleanup.
 init(5,1);uint32_t endReq[20]={6},endOut[20]={};
 assert(!XE::wrapTGLTraining(ctl.data(),endReq,endOut));obj.trainingLeaseStop=clockProof;stoppedProof=false;
 assert(XE::wrapTGLTrainingEnd(ctl.data(),endReq)==kIOReturnBusy&&clockStops==1);
 assert(obj.tglTrainingLeases[5].path&&obj.tglTrainingLeases[5].powerOwned);
 stoppedProof=true;assert(!XE::wrapTGLTrainingEnd(ctl.data(),endReq)&&clockStops==1);clean();
 // An in-flight call blocks native teardown. The refusal is bounded and the
 // controller stays retained until a later real stop can drain the pool.
 init(5,1);assert(!XE::wrapTGLTraining(ctl.data(),endReq,endOut));
 obj.tglTrainingLeases[5].busy=true;XE::wrapTGLControllerStop(ctl.data(),nullptr);
 assert(!stopCalled&&obj.tglStopRetained&&retained[ctl.data()]==1);
 obj.tglTrainingLeases[5].busy=false;XE::wrapTGLControllerStop(ctl.data(),nullptr);
 assert(stopCalled&&!obj.tglStopRetained);clean();
 // Adoption owns the native path even when our extra PG put fails. Stop
 // retries only that extra reference and must not inspect the adopted path.
 init(5,1);assert(!XE::wrapTGLTraining(ctl.data(),endReq,endOut));rejectPowerPut=true;
 nativeBoundary=[&]{enablePG(power.data(),obj.tglTrainingLeases[5].pg);};
 assert(!XE::wrapTGLAllocatePathResources(fbs[0].data(),5,0));nativeBoundary={};
 auto &adopted=obj.tglTrainingLeases[5];auto nativePath=adopted.path;auto nativePG=adopted.pg;
 assert(adopted.adopted&&adopted.powerOwned&&pgRefs[nativePG]==2);
 adopted.path=(void*)1; // Native-owned path may already be destroyed.
 XE::wrapTGLControllerStop(ctl.data(),nullptr);assert(!stopCalled&&obj.tglStopRetained&&adopted.adopted);
 rejectPowerPut=false;XE::wrapTGLControllerStop(ctl.data(),nullptr);
 assert(stopCalled&&!adopted.path&&pgRefs[nativePG]==1);
 disablePG(power.data(),nativePG);freePath(nativePath);clean();
 // Failed power acquisition retains the reservation and cannot train on retry.
 init(5,1);uint32_t req[20]={6},out[20]={};rejectPowerGet=true;
 assert(XE::wrapTGLTraining(ctl.data(),req,out)==kIOReturnBusy&&linkCalls==0);
 assert(XE::wrapTGLTraining(ctl.data(),req,out)==kIOReturnBusy&&linkCalls==0);
 XE::wrapTGLControllerStop(ctl.data(),nullptr);
 assert(!stopCalled&&obj.tglStopRetained&&obj.tglTrainingLeases[5].path&&!obj.tglTrainingLeases[5].powerOwned);
 assert(retained[ctl.data()]==1); // Unproven transition remains quarantined, not synthetic cleanup.
 munmap(image,0x400000);
 puts("PASS production Display13 lease dispatch with native AGDC Begin/Train/retry/End and pool lookup; mock power/sink/adoption boundaries");
}
'''
install=[]
for symbol,fn in [('__ZN14AppleIntelPort14getPortByIndexEj','getPort'),('__ZN14AppleIntelPort8isHPDLowEv','hpd'),('__ZN14AppleIntelPort11getDPCDInfoEv','dpcd'),('__ZN14AppleIntelPort13setLinkConfigEP18AGDCDPLinkConfig_t','setLink'),('__ZN31AppleIntelFramebufferController11setupClocksEP14AppleIntelPort','setupClock'),('__ZN31AppleIntelFramebufferController12enableClocksEP14AppleIntelPortS1_P11ClockParams','enableClock'),('__ZN31AppleIntelFramebufferController13disableClocksEP14AppleIntelPortS1_','stopClock'),('__ZN14AppleIntelPort12linkTrainingEP18AGDCDPPortConfig_t','sinkTraining')]:
 install.append(f'jump(0x{symbols[symbol]:x},(uintptr_t){fn});')
extra=extra.replace('INSTALL','\n '.join(install)).replace('PIPEMAP',str(symbols['__ZN31AppleIntelFramebufferController12fPipeToFBMapE'])).replace('PATHS',str(symbols['__ZN21AppleIntelDisplayPath6fPathsE'])).replace('COUNT',str(symbols['__ZN21AppleIntelDisplayPath10fPathCountE']))
with tempfile.TemporaryDirectory(prefix='display13-training-') as d:
 p=Path(d);(p/'check.cpp').write_text(f+extra)
 subprocess.run(['clang++','-arch','x86_64','-std=c++17','-O1','-g','-fsanitize=address,undefined','-I'+str(r/'WhateverXe'),str(p/'check.cpp'),'-o',str(p/'check')],check=True)
 subprocess.run([str(p/'check'),sys.argv[1]],check=True)
