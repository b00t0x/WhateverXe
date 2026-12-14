// RAM BAR, PCI/IOKit services, interrupt delivery and donor routing leaves.
#include <map>
#include <vector>
#include <fstream>
#include <sys/mman.h>
#include "kern_display13_boot.hpp"
#include "kern_display13_firmware.hpp"
#include "kern_xelp_probe.hpp"
#include "kern_alderlake_s.hpp"
#include "kern_tgl_tc_boot.hpp"
#include "kern_display13_tc_mode.hpp"
#include "kern_display13_tc_dp.hpp"
#include "kern_display13_tc_native.hpp"
#include "kern_display13_tc_lightup.hpp"
#include "kern_display13_clock.hpp"
#include "kern_display13_transcoder.hpp"
#include "kern_xelp_link_requirements.hpp"
#include "kern_xelp_sst_route.hpp"
#include "kern_xelp_display_contract.hpp"
#include "kern_dsi_boot.hpp"
// OBJECTS
using C=XELP::DisplayContract;
using Display13FBMemory::field;
using mach_vm_address_t=uintptr_t;
using IOByteCount=size_t;
using IOInterruptState=unsigned;
constexpr unsigned kIOReturnNotReady=0xe00002d8,kIOReturnSuccess=0,kIOMapInhibitCache=1;
#define FunctionCast(f,p) reinterpret_cast<decltype(&f)>(p)
#define OSDynamicCast(T,p) reinterpret_cast<T*>(p)
#define OSSafeReleaseNULL(p) do{if(p)(p)->release();(p)=nullptr;}while(0)
#define SYSLOG(...) ((void)0)
template<typename T,size_t N>constexpr size_t arrsize(const T (&)[N]){return N;}
bool locked=false;
void IOLockLock(void*){assert(!locked);locked=true;}
void IOLockUnlock(void*){assert(locked);locked=false;}
struct IOSimpleLock {} simple;
IOSimpleLock *IOSimpleLockAlloc(){return &simple;}
unsigned IOSimpleLockLockDisableInterrupt(void*){return 0;}
void IOSimpleLockUnlockEnableInterrupt(void*,unsigned){}
std::map<const void*,unsigned> refs;
struct OSObject {
 unsigned size;
 const OSObject *getMetaClass(){return this;}
 unsigned getClassSize()const{return size;}
 void retain(){++refs[this];}
 void release(){assert(refs[this]);--refs[this];}
};
struct IORegistryEntry:OSObject {
 static IORegistryEntry *getRegistryRoot(){static IORegistryEntry root;return &root;}
 template<class... A>bool setProperty(A...){return true;}
 OSObject *getProperty(const char*){return nullptr;}
};
struct IOWorkLoop:OSObject {} loop;
struct IOService:IORegistryEntry {
 void *getProvider(){return this;}
 IOWorkLoop *getWorkLoop(){return &loop;}
};
struct OSNumber:OSObject {static OSNumber *withNumber(unsigned,unsigned){static OSNumber n;n.retain();return &n;}};
struct OSDictionary:OSObject {
 static OSDictionary *withCapacity(unsigned){static OSDictionary d;d.retain();return &d;}
 static OSDictionary *withDictionary(OSDictionary*){return withCapacity(2);}
 bool setObject(const char*,OSObject*){return true;}
};
struct OSSerializer {static OSObject *forTarget(void*,int){return nullptr;}};
int adlnGTPowerSerialize=0;
struct IOFilterInterruptEventSource:OSObject {
 void *provider;
 void *getProvider(){return provider;}
 int getIntIndex(){return 0;}
 IOWorkLoop *getWorkLoop(){return &loop;}
 bool isEnabled(){return true;}
} irq;
alignas(8) uint32_t bar[0x1000000/4];
uint32_t &reg(unsigned r){assert(r<sizeof(bar)&&!(r%4));return bar[r/4];}
unsigned ackPLL,requestsAtPLL;
void IODelay(unsigned us){
 if(ackPLL && us==10){
  if(requestsAtPLL==~0U)requestsAtPLL=reg(0x45454)&0xaaaa;
  auto &pll=reg(ackPLL);
  if(!(pll&0x80000000))pll&=~0x40000000;
  if(!(pll&0x08000000))pll&=~0x04000000;
 }else ++reg(0x70040);
}
struct IOMemoryMap {
 unsigned length=sizeof(bar);
 unsigned getLength(){return length;}
 unsigned getPhysicalAddress(){return 1;}
 unsigned getPhysicalSegment(unsigned,size_t*n){*n=length;return 1;}
 uintptr_t getVirtualAddress(){return uintptr_t(bar);}
 void release(){}
} mapping,aperture{0x10000000};
using IOMemoryDescriptor=IOMemoryMap;
struct IOPCIDevice:IOService {
 unsigned configRead16(unsigned){return 6;}
 IOMemoryMap *mapDeviceMemoryWithRegister(unsigned,unsigned){return &mapping;}
 IOMemoryMap *getDeviceMemoryWithRegister(unsigned r){return r==0x18?&aperture:&mapping;}
};
bool xelpDisplay13Device(IOPCIDevice*){return true;}
bool xelpMemoryMatches(IOPCIDevice*){return true;}
auto xelpMemory=XELPMemory::decode(0x04C1,0x38000000,0);
enum class Peer {None,HDMI,Alt};
enum class Fault {None,Reservation,Mapper,Drain,Buffer,Owner,Clock,Return,Source,Selector,Plane,Enable,Posted,Idle};
bool invalidWitness,witnessRead;
Fault fault;
std::vector<AlderLakeN::Register> writes;
bool memoryAvailable(){return fault!=Fault::Mapper;}
bool checkKernelArgument(const char*){return false;}
bool adlnFixedSysMemEnabled=false,display13Offline=false;
struct {void *lock=&simple,*retireLock=&simple;} display13FBSysMem;
// IRQ_MODEL
struct {IOService *controller;IOSimpleLock *lock;uintptr_t base;unsigned admittedPipes;
 Display13FBIRQ::State state;} display13FBIRQ;
bool adlnIRQOwner(IOService *ctl){return display13FBIRQ.controller==ctl;}
bool adlnWriterMappingBound(){return true;}
uintptr_t display13FBExpectedOwner(void*){return 0;}
alignas(8) uint8_t gpuBytes[0x1500]{};
bool adlnSharedBinding(void *ctl,void *gpu){return ctl==irq.provider && gpu==gpuBytes;}
void adlnFault(bool &f,unsigned){f=true;}
void display13FBPowerRecord(uint64_t*,unsigned,unsigned,const Display13Power::Result&){}
void adlnPublishPowerRecord(const char*,uint64_t*){}
struct Context {
 void *controller=nullptr,*lock=&simple,*power=nullptr,*access=nullptr,*altRejected=nullptr;
 IOMemoryMap *map=nullptr;IOWorkLoop *workLoop=nullptr;
 IOSimpleLock *tcBankLock=&simple;
 unsigned restoreEpoch=0;
 bool tcBankFaulted=false,tcSupported=false,bootAlt=false,bootPanel=false,bootDP=false;
 bool bootPanelDSCCheckPending=false,bootPanelCMTGSecondary=false;
 bool clockFaulted=false,memoryFaulted=false,panelFaulted=false,clockStopped=false,watermarkFaulted=false,engineEnabled=false;
 struct {bool updating=false,faulted=false;} dbuf;
 struct {unsigned status=1;} latency;
 struct {unsigned refKHz=24000;Display13Clock::Status status=Display13Clock::Status::Complete;} clock;
 Display13Power::NativeBridge bridge;Display13Power::MainLinkAUX mainLink[2];
 Display13TC::Mode tcMode[4];OSObject *tcObject[4]{},*firmwareLink=nullptr;
 unsigned tcBusy[4]{},tcDPLink[4]{},clippedDSIBootSize=0;bool tcSignalReady[4]{};
 struct {IOService *memoryFramebuffer=nullptr;bool destroyingPath=false;Display13FBMemory::Readout memory;} pipe[3];
 Display13FBMemory::Readout firmwarePlane;AlderLakeN::DisplayReadout displayScratch;
 Display13Transcoder::Bindings transcoders;XELP::DSI::Readout bootDSI;
} display13FBPower;
namespace Display13WM {struct Status {static constexpr unsigned Complete=1;};}
unsigned bootRead(unsigned,unsigned);
unsigned linkRead(unsigned,unsigned);
// POWER_IO
// SST_IO
// INSPECT

struct KernelPatcher {
 enum class Error {NoError};
 struct RouteRequest {
  const char *name;uintptr_t callback;uintptr_t &original;
  template<class F> RouteRequest(const char *s,F f,uintptr_t &o):name(s),callback(uintptr_t(f)),original(o){}
 };
 struct LookupPatch {void *image;const uint8_t *before,*after;size_t size,count;};
 std::map<std::string,uintptr_t> symbols;
 std::map<uintptr_t,uintptr_t> routes;
 unsigned fail=0;
 template<class T=uintptr_t>T solveSymbol(size_t,const char *s,uintptr_t base,size_t){return base+symbols.at(s);}
 bool routeMultipleShort(size_t,RouteRequest *r,size_t n,uintptr_t base,size_t) {
  for(size_t i=0;i<n;++i){
   auto off=symbols.at(r[i].name);if(fail==off)return false;
   assert(!routes.count(off));routes[off]=r[i].callback;r[i].original=base+off;
  }
  return true;
 }
 bool routeMultiple(size_t i,RouteRequest *r,size_t n,uintptr_t b,size_t z){return routeMultipleShort(i,r,n,b,z);}
 void applyLookupPatch(LookupPatch *p,uint8_t *where,size_t n){
  assert(n>p->size && !memcmp(where,p->before,p->size));
  if(fail!=1)memcpy(where,p->after,p->size);
 }
 void routeBlock(uintptr_t at,const uint8_t *data,size_t n){memcpy(reinterpret_cast<void *>(at),data,n);}
 Error getError(){return Error::NoError;}
 void clearError(){}
};
enum Case {Good,NoOwner,WrongMode,BadPTE,Busy,Narrow,ExitDuringMode,MissingPort,Unbound,BeforeTransfer,
           AfterTransfer,Changed,ReadError,Unplug,Lost,NoBase,WrongSource,PowerFailure,NewAux,NoRepresentative,InFlight,NoMode,NoLoop,LostAgain,LostFinal,InvalidFinal,RateChange,LostMode,LostFirst,InvalidFirst};
Case scenario;
unsigned ddi,starts,attachments,enables,disables,logical,notifies,reads,baseCalls;
bool comparing;
unsigned sourceSamples,nativeComparisons;
unsigned sampledAt;
enum class Exit {Normal,DuringReset,BusyAfterReset,StuckAux,Suspend,OwnAux,OwnDDI,BootHealthLoss,ResumeHealthLoss,ResetHealthLoss};
Exit exitCase;
unsigned dropSample,bufferSamples;
enum LinkOperation {Stop,Restart,Prepare,Handback};
LinkOperation operation;
bool watchLink;
unsigned refsAtLoss,pllAtLoss;
unsigned linkRead(unsigned r,unsigned value){
 if(watchLink && r==0x64000+256*ddi && ++bufferSamples==dropSample){
  assert(value&64);
  refsAtLoss=display13FBPower.bridge.nativeDDIRefs(ddi);
  pllAtLoss=reg(0x46038+8*(ddi-3));
  return value&~64U;
 }
 return value;
}
unsigned bootRead(unsigned r,unsigned value){
 if(exitCase==Exit::StuckAux && r==0x45444 && !(value&(2U<<(2*ddi)))){
  assert(locked && display13FBPower.tcMode[ddi-3].auxLease.owner);
  return reg(r)=value|(2U<<(2*ddi));
 }
 // The boot BAR adapter sees the two source snapshots. The separate
 // TC adapter reads the live owner around AUX commands and during exit.
 if(comparing && r==0x64000+256*ddi){
  assert(locked && (value&64));
  ++sourceSamples;
  const bool first=scenario==LostFirst || scenario==InvalidFirst;
  const bool last=scenario==LostFinal || scenario==InvalidFinal || scenario==RateChange;
  if(!sampledAt && ((first && !reads) || (last && reads))){
   // DPCD config, status and revision twice, with the native comparison
   // in between. Change just this sample, leaving subsequent reads intact.
   assert(reads==(first?0U:6U) && nativeComparisons==unsigned(last));
   sampledAt=sourceSamples;
   if(scenario==RateChange)return value^(1U<<20);
   if(scenario==InvalidFirst || scenario==InvalidFinal)return UINT32_MAX;
   return value&~64U;
  }
 }
 return value;
}
uint8_t *image=nullptr;
Display13OutputWiring board;
struct XE {
 bool display13FramebufferRequested=true,display13BootReady=false,tglActive=true,adlpDisplaySelected=true;
 bool dsiFreePlane=false,dsiFreeScaler=false,dsiDetachPath=false,dsiRemovePath=false,dsiPipeMap=false;
 bool display13DSIModeHooksReady=false,dsiNativeWriterHooksReady=false,dsiBootProbeReady=false,dsiCacheHooksReady=false;
 bool adlnScanoutDisableFB=true,orgAlderLakeNSysMemAllocate=true,orgAlderLakeNSysMemFree=true;
 bool adlnWorkLoopInGate=true,adlnWorkLoopTryClose=true,adlnWorkLoopOpen=true;
 bool display13FBTopologyHooksReady=true,display13TCProbeReady=true,display13FBTCHooksReady=false;
 bool display13TCDPProbeReady=true,display13FBSSTHooksReady=true,display13FBAUXHooksReady=true;
 bool display13DPAltProbeReady=true,display13PanelProbeReady=true,display13PanelPowerReady=true;
 bool framebufferDonorRuntimeReady=true,display13FBPowerReferencesReady=true,display13FBEngineEnableHookReady=true;
 bool display13FBLifecycleHooksReady=true,display13FBDBUFHooksReady=true,display13FBWatermarkHooksReady=true;
 bool display13FBClockReadoutHooksReady=true,display13FBClockSetHookReady=true,display13FBMemoryHooksReady=true;
 bool display13FBGTTHooksReady=true,display13FBABIReady=true,display13FBBootHandoffHookReady=true;
 bool display13FBIRQReady=true,display13FBWatermarkLayoutReady=true,display13FBOutputHooksReady=true;
 bool display13SharedModePatchFaulted=false,display13AltBootReady=false;
 bool display13TrainingReady=true,display13FramingReady=true,display13ClockOrderReady=true;
 bool tglPanelPowerPropertyReady=true,tglEDPTranscoderReady=true,tglPanelDepthReady=true,tglPanelTimingReady=true,display13PanelPWMReady=true;
 bool adlnNativeReady=false;
 XELP::Profile xeProfile=XELP::identify(0x46A68086,1);
 XELP::DSI::Boot dsiBoot;
 unsigned display13AltDDI=UINT32_MAX,display13PreparedDDI=UINT32_MAX;
 void *tglObservationController=nullptr,*adlnTopologyController=nullptr,*adlnPlatform=nullptr,*tglPlatformCopy=nullptr,*currentFramebuffer=nullptr;
 Display13BootSelection display13Selection;
 Display13OutputWiring adlnOutputWiring;
 Display13OutputWiring display13BoardWiring(IOService *){return board;}
 uintptr_t display13TCBaseMode=0,tglPortByDDI=0,orgFramebufferStart=0,orgDisplay13TCMode=0,orgAlderLakeNSetupWorkLoop=0;
 uintptr_t orgAltSetupBoot=0,orgAltLogicalBuffer=0,orgAltSetDisplay=0,orgBootModeCompare=0,bootModeCaller=0,orgBootResourceInit=0;
 uintptr_t orgDisplay13TCSetMode=0,display13TCNotify=0,display13TCFullClocks=0,display13TCPlane=0,display13TCScaler=0;
 uintptr_t display13TCPipe=0,display13TCPackets=0,display13DPTraining=0,display13DPSDPs=0,display13DPImage=0;
 uintptr_t orgDisplay13TCLightUp=0,orgDisplay13DPLightUp=0,orgDisplay13DPPhyGating=0,orgDisplay13DPLaneMask=0,orgDisplay13DPPortWrite=0;
 static void wrapDisplay13TCLightUp(){} static void wrapDisplay13DPLightUp(){}
 static void wrapDisplay13DPPhyGating(){} static void wrapDisplay13DPLaneMask(){} static void wrapDisplay13DPPortWrite(){}
 bool tglHDMIEligible(const uint32_t*){return false;}XELP::Display12SSTRoutes tglSSTRoutes(){return {};}
 static bool dsiLifecycleTarget(void*,void*){assert(false);return false;}
 static unsigned setDSIPortMode(OSObject*,unsigned){assert(false);return 1;}
 bool bindDSIResources(IOService*){assert(false);return false;}
 bool adoptDSIBootPath(IOService*,OSObject*){assert(false);return false;}
 bool adlsDisplaySelected=false,tglHDMIWiringApplied=false,tglTCWiringLoaded=false,dsiResourcesReady=false;
 AlderLakeS::Wiring adlsWiring;
 TGLHDMIWiring tglHDMIWiring;
 TGLTCWiring tglTCWiring;
 unsigned tglTCProbeMask(){assert(false);return 0;}
 unsigned tglAUXParentMask=0;
 uintptr_t xelpProviderProbe=0,xelpProviderConfigureProbe=0;
 bool xelpBindProbe(void*);
 static uint32_t wrapDisplay13ProbeMode(OSObject*);
 static void wrapAlderLakeNEngineEnable(void*){display13FBPower.engineEnabled=true;}
 static unsigned wrapDisplay13FBEnableIRQ(IOService *ctl){
  assert(!locked && adlnIRQOwner(ctl));++enables;
  const auto result=Display13FBIRQ::enable(irqIO,display13FBIRQ.state,0,0,1,board.hotplug(),board.typeC);
  assert(result==Display13FBIRQ::Status::Complete);
  if(scenario==BeforeTransfer || scenario==InFlight)reg(0x44470)=0;
  if(scenario==InFlight){
   Display13FBPowerIO io{&mapping};
   assert(display13FBPower.bridge.getAUX(io,ddi).status==Display13Power::Status::Complete);
   assert(display13FBPower.bridge.beginAUXCommand(io,ddi));
  }
  if(scenario==AfterTransfer)put(ctl,0xc8,uintptr_t(0));
  return 0;
 }
 static void wrapDisplay13FBDisableIRQ(IOService*){assert(!locked);++disables;
  assert(Display13FBIRQ::disable(irqIO,display13FBIRQ.state)==Display13FBIRQ::Status::Complete);}
 uintptr_t display13AUXControllerSlot=0,orgDisplay13ReadAUX=0,orgDisplay13RunAUX=0;
 static bool display13AUXReady(void*,bool,bool=false);
 static unsigned wrapDisplay13ReadAUX(void*,unsigned,void*,unsigned);
 static unsigned wrapDisplay13RunAUX(void*,unsigned,unsigned*,unsigned,bool);
 static unsigned readDisplay13AUX(void*,unsigned,void*,unsigned);
 static unsigned wrapDisplay13TCSetMode(void*,void*,const void*);
 static uint8_t *display13SSTPort(void*);
 uintptr_t orgDisplay13DisablePort=0,orgDisplay13TCDisableClocks=0;
 static bool comboClockTarget(void*,void*,void*){assert(false);return false;}
 static bool comboBeginClock(void*,void*,bool,bool&){assert(false);return false;}
 static void comboEndClock(){assert(false);}
 static bool display13HDMIPort(void*);
 static bool display13MainLinkAUX(void*,bool,bool=false);
 static unsigned wrapDisplay13DisablePort(void*);
 static void wrapDisplay13TCDisableClocks(void*,void*,void*);
 static bool display13DeferClock(void*,uint64_t,uint32_t,uintptr_t);
 static bool display13StopTranscoder(void*);
 uintptr_t orgTGLPathLookup=0;
 static uint32_t wrapBootModeCompare(void*,void*,void*,void*,const void*,void*);
 static uint32_t selectBootMode(void*,void*,void*,void*,const void*,void*);
 static bool prepareDisplay13RGBMode(void*,void*,void*,uint32_t*,const void*,bool);
 static void *wrapBootResourceInit(void*,unsigned,void*);
 static void wrapAlderLakeNPowerInit(void*,void*);
 static void wrapAlderLakeNSetupWorkLoop(IOService*,IOWorkLoop*);
 static uint32_t wrapDisplay13TCMode(OSObject*,uint32_t);
 static unsigned display13TCTarget(OSObject*,bool=false);
 static XELP::LinkRequirements framebufferLinkRequirements(void*,unsigned);
 static bool wrapDisplay13FramebufferStart(IOService*,IOService*);
 bool prepareDisplay13BootScanout(IOPCIDevice*);
 C::Mask display13Available()const;
 bool display13PortReady(unsigned,bool=false)const;
 static bool altModeRejected(void *,bool allowStop=false);
 static unsigned wrapAltSetupBoot(void*);
 static unsigned wrapAltSetDisplay(void*,int,int);
 static unsigned wrapAltLogicalBuffer(void*);
 bool processDisplay13AltBoot(KernelPatcher&,size_t,uintptr_t,size_t);
 bool processDisplay13FramebufferTC(KernelPatcher&,size_t,uintptr_t,size_t);
 void install(KernelPatcher &patcher,uintptr_t address,size_t size){
  size_t index=0;
  // REGISTER
 }
 void bootstrap(IOPCIDevice *pci){
  struct IO:Display13FBBootIO {
   using Display13FBBootIO::Display13FBBootIO;
   uint64_t readPTE(unsigned r){return field<uint64_t>(bar,r);}
   mutable unsigned samples=0;
   unsigned read(unsigned r) const {
    const auto data=Display13FBBootIO::read(r);
    if(r!=0x64000+256*ddi || witnessRead)return data;
    // Corrupt a single observation. The BAR itself still reports an owner.
    if(writes.empty() ? fault==Fault::Enable && ++samples==2 :
       (fault==Fault::Posted && writes.back().offset==r) ||
       (fault==Fault::Idle && writes.back().offset==0x61540)){
     assert(data&64);witnessRead=true;
     return invalidWitness?UINT32_MAX:data&~64U;
    }
    return data;
   }
   void delay(){
    IODelay(100);
    if(fault!=Fault::Drain)++reg(0x71040);
    if(fault==Fault::Source)reg(0x60400)^=1U<<8;
   }
   // The early PCI BAR is writable. Model only hardware acknowledgements.
   void write(unsigned r,unsigned v){
    writes.push_back({r,v});reg(r)=v;
    if(r==0x71008)reg(r)&=~0x40000000U;
    if(r>=0x64000 && r<=0x64600 && !(r&255) && !(v>>31))reg(r)|=0x80;
    const auto buffer=0x64000+256*ddi;
    if(r==0x61400 && fault==Fault::Buffer)reg(buffer)&=~64U;
    if(r==0x46144 && fault==Fault::Owner)reg(buffer)&=~64U;
    if(r==Display13TC::Clock::Gate && fault==Fault::Clock)reg(buffer)&=~64U;
    if(r==0x46038+8*(ddi-3)){
     reg(r)&=~0x44000000U;if(v&0x08000000)reg(r)|=0x04000000;
     if(!reg(r) && fault==Fault::Return)reg(buffer)&=~64U;
    }
   }
  } io{&mapping};
  bool barReady=true,reservationReady=fault!=Fault::Reservation,displayRequested=true,linearTest=true,renderReady=ddi==3;
  uint32_t bootDDI=UINT32_MAX,connector[6]{};
  struct {Display13Boot::NormalizeScratch normalize;} scratch,*snapshot=&scratch;
  auto result=AlderLakeN::readDisplay(io,true);
  // BOOTSTRAP
 }
} state,*callbackXE=&state;
// METHODS
Fixture *fixture;
void *lookup(void *port){assert(port==fixture->port);return fixture->path;}
XELP::ProbeBinding binding;
bool configure(void *ctl,const XELP::ProbeConfig *config){
 if(ctl!=fixture->ctl || scenario==Unbound)return false;
 binding={uintptr_t(ctl),uintptr_t(fixture->access),uintptr_t(fixture->platform),*config};
 return binding.valid();
}
unsigned providerProbe(void *port){
 Display13FBBootIO io{&mapping};
 auto record=field<unsigned*>(port,0x548);
 return XELP::probeMode(io,binding,field<uintptr_t>(port,0x578),uintptr_t(record),record);
}
unsigned offlineStops;
unsigned branch; // 0 partial, 1 full, or native error
unsigned probe(void*,bool *internal,unsigned *port) {
 assert(scenario!=Busy && scenario!=Narrow && scenario!=NoRepresentative);
 *internal=false;*port=ddi;return reg(0x60400)>>31 ? 0:0xffff;
}
OSObject *getPort(unsigned d){
 assert(d==ddi);return scenario==MissingPort?nullptr:reinterpret_cast<OSObject*>(fixture->port);
}
bool attach(void *fb,unsigned d) {
 auto &f=*fixture;assert(d==ddi && fb==f.fb);
 ++attachments;
 f.attach();put(f.fb,0x1e7,uint8_t(1));put(f.fb,0x3fd8,0U);
 put(f.fb,0x4a00,1U);put(f.fb,0x4a08,f.path+0);
 put(f.ctl,0xdf0,1U);f.ctl[0xdf4]=1;f.ctl[0xdf5]=3;
 put(f.ctl,0x1a10,1U);put(f.ctl,0x1a28,xelpMemory.base);
 put(f.ctl,0x1a30,0x4000000U);put(f.ctl,0x1a34,0x4000U);
 put(f.plane,0x100,reg(0x70180));put(f.plane,0x118,120U);put(f.plane,0x11c,0x437077fU);
 display13FBPower.pipe[0].memoryFramebuffer=static_cast<IOService*>(fb);
 return true;
}
unsigned setupBoot(void *ctl){
 bool internal;unsigned port;
 if(probe(ctl,&internal,&port)==0xffff)return 0;
 auto fb=field<uint8_t*>(ctl,board.panel?0xd68:0xd60);
 fb[0x1e0]=fb[0x44de]=1;return attach(fb,port)?0:1;
}
void setupLoop(IOService *ctl,IOWorkLoop *l){put(ctl,0xe00,l);put(ctl,0xe20,&irq);}
unsigned baseMode(OSObject *p,unsigned mode) {
 assert(!locked);++baseCalls;
 if(!mode && baseCalls==2){
  assert(reg(0x45444)&(2U<<(2*ddi)));
  if(exitCase==Exit::DuringReset || exitCase==Exit::ResetHealthLoss){
   auto &c=display13FBPower;Display13FBPowerIO io{c.map};
   IOLockLock(c.lock);
   assert(c.tcBusy[ddi-3]);
   if(exitCase==Exit::ResetHealthLoss){
    bufferSamples=0;dropSample=1;watchLink=true;
    const auto get=c.bridge.getAUX(io,ddi);
    watchLink=false;dropSample=0;
    assert(get.status==Display13Power::Status::UnqualifiedTCAUX && bufferSamples==1);
   }else assert(c.bridge.getAUX(io,ddi).status==Display13Power::Status::Complete);
   assert(!XE::display13AUXReady(p,true));
   IOLockUnlock(c.lock);
  }
  if(exitCase==Exit::BusyAfterReset)reg(0x64010+256*ddi)=0x80000000;
 }
 if(scenario==ExitDuringMode)reg(0x44470)=0;
 if(image && mode)return reinterpret_cast<decltype(&baseMode)>(image+0x1b4c8)(p,mode);
 put(p,0x550,mode);return 0;
}
bool start(IOService *ctl,IOService*) {
 ++starts;
 if(scenario==Busy)reg(0x64010+256*ddi)=0x80000000;
 if(scenario==PowerFailure)reg(0x42000)=0;
 if(scenario==NoRepresentative)reg(0x64010+256*ddi)=0x80000000;
 if(scenario==NoMode)put(fixture->port,0x550,3U);
 XE::wrapAlderLakeNPowerInit(field<void*>(ctl,0xc8),ctl);
 if(scenario==NoRepresentative)reg(0x60400)=0;
 if(XE::wrapAltSetupBoot(ctl) || scenario==NoLoop)return false;
 XE::wrapAlderLakeNSetupWorkLoop(ctl,&loop);
 return true;
}
// The native reader takes an AUX reference around each command. Only
// packet encoding and the receiver response are synthetic here.
unsigned reader(void *port,unsigned address,void *out,unsigned n) {
 auto &c=display13FBPower;
 Display13FBPowerIO io{c.map};
 assert(c.bridge.getAUX(io,ddi).status==Display13Power::Status::Complete);
 unsigned packet[5]{};
 auto status=XE::wrapDisplay13RunAUX(port,address,packet,n,false);
 assert(!c.bridge.auxCommands[ddi]);
 const bool returned=c.bridge.putAUX(io,ddi).status==Display13Power::Status::Complete;
 assert(returned==!c.bridge.state.faulted);
 // Loss observed by readDisplay13AUX after the command lease was returned.
 if(scenario==LostAgain)reg(0x64000+256*ddi)&=~64U;
 if(!status){assert(n<=sizeof(packet));memcpy(out,packet,n);}
 return status;
}
unsigned command(void *port,unsigned address,unsigned *out,unsigned n,bool) {
 assert(display13FBPower.bridge.auxCommands[ddi]==1);
 assert(!locked && port==fixture->port);++reads;
 auto bytes=reinterpret_cast<uint8_t*>(out);memset(out,0,n);
 if(scenario==Lost || scenario==Unplug || scenario==ReadError) {
  if(scenario!=ReadError)reg(0x44470)=0;
  if(scenario==Lost)reg(0x64000+256*ddi)&=~64U;
  return kIOReturnNotReady;
 }
 if(address==0x100){bytes[0]=20;bytes[1]=0x82;}
 else if(address==0x202){bytes[0]=0x77;bytes[2]=1;}
 else if(!address)bytes[0]=0x12;
 else assert(false);
 return 0;
}
unsigned logicalBuffer(void*){++logical;return 0;}
void notify(void*,void*,unsigned e){assert(e==1);++notifies;}
bool compare(void*,void*,void*,void*,const void*,void*){++nativeComparisons;return scenario==Changed;}
unsigned setMode(void *ctl,void *fb,const void *timing) {
 auto path=fixture->path;auto params=reinterpret_cast<unsigned*>(fixture->path+0x128);
 ++notifies;
 if(image)branch=reinterpret_cast<decltype(&XE::wrapBootModeCompare)>(image+0x695a3)(ctl,fb,path,params,timing,nullptr);
 else branch=XE::selectBootMode(ctl,fb,path,params,timing,nullptr);
 if(branch>1)return branch;
 notify(ctl,fb,1);return 0;
}
unsigned setDisplay(void *fb,int,int) {
 if(!field<uint8_t>(fb,0x1e0)){++offlineStops;return 0;}
 auto &f=*fixture;
 alignas(8) uint8_t timing[0xa0]{};
 put(timing,0x28,uint64_t(135000000));put(timing,0x88,uint16_t(1));put(timing,0x8a,uint16_t(2));
 if(image)return reinterpret_cast<decltype(&setMode)>(image+0x31188)(f.ctl,fb,timing);
 XE::wrapDisplay13TCSetMode(f.ctl,fb,timing);
 XE::wrapAltLogicalBuffer(fb);
 return 0;
}
void *resourceInit(void*,unsigned,void *resource){put(resource,0x194,3U);return resource;}
void resource(Fixture &f,unsigned index) {
 alignas(8) uint8_t pipe[0x1300]{},info[0x200]{};
 put(pipe,0x88,gpuBytes+0);put(pipe,0x98,f.fb+0);put(pipe,0x388,info+0);put(pipe,0x128c,7680U);
 put(f.fb,0x4314,7680U*1080);put(info,0xb0,uint16_t(1920));put(info,0xb2,uint16_t(1080));
 put(info,0xb8,uint64_t(7680));put(info,0xd8,uint8_t(4));put(info,0x190,0xc0U);
 state.orgBootResourceInit=uintptr_t(resourceInit);
 auto run=[&](unsigned slot,unsigned fb,unsigned tile){
  put(pipe,0x284,fb);assert(XE::wrapBootResourceInit(pipe,slot,info)==info && field<unsigned>(info,0x194)==tile);
 };
 run(0,index^1,3);run(1,index,3);run(0,index,0);run(0,index,3);
}

// Execute donor instructions between modeled leaves. At the compare branch,
// report the first destination before any plane or disable operations.
void bytes(unsigned off,std::initializer_list<uint8_t> data){memcpy(image+off,data.begin(),data.size());}
void jump(unsigned off,uintptr_t fn){
 bytes(off,{0x48,0xb8});put(image,off+2,fn);bytes(off+10,{0xff,0xe0});
}
void redirect(unsigned at,unsigned slot,uintptr_t fn){
 assert(image[at]==0xe8);put(image,at+1,slot-at-5);jump(slot,fn);
}
unsigned unlocks,failures;
void unlock(void *lock){assert(lock==&simple);++unlocks;}
void report(){++failures;}
void replay(KernelPatcher &p,bool added) {
 if(!added){
  assert(p.routes.at(0x4360a)==uintptr_t(XE::wrapAltSetupBoot));
  assert(p.routes.at(0x30f10)==uintptr_t(XE::wrapAltSetDisplay));
 }else assert(!p.routes.count(0x30f10) && !p.routes.count(0x31726));
 assert(p.routes.at(0x5fcb8)==uintptr_t(XE::wrapDisplay13TCMode));
 assert(state.display13TCBaseMode==uintptr_t(image+0x1b4c8));
 redirect(0x4362a,0x300000,uintptr_t(probe));
 redirect(0x436bc,0x300020,uintptr_t(getPort));
 redirect(0x436ea,0x300040,uintptr_t(attach));
 // Replay the actual outer call and its patched status consumer. Stop at
 // the epilogue or the first successful configuration test.
 bytes(0x695a3,{0x48,0x83,0xec,8});
 // Save r12, r13, r14 and supply the native controller and FB registers.
 bytes(0x4f9d4,{0x41,0x54,0x41,0x55,0x41,0x56,0x49,0x89,0xfc,0x49,0x89,0xf6,0xe9});
 put(image,0x4f9e1,0x4fca1-0x4f9e5);
 bytes(0x695b4,{0x48,0x83,0xc4,8,0xc3});
 bytes(0x698ed,{0x48,0x83,0xc4,8,0xc3});
 redirect(0x4fca1,0x300060,p.routes.at(0x4f044));
 redirect(0x4fc51,0x3000e0,uintptr_t(unlock));
 redirect(0x4fc78,0x300100,uintptr_t(report));
 bytes(0x50130,{0x41,0x5e,0x41,0x5d,0x41,0x5c,0xc3});
 bytes(0x4fce7,{0x31,0xc0,0x41,0x5e,0x41,0x5d,0x41,0x5c,0xc3});
 bytes(0x4fcb1,{0xb8,1,0,0,0,0x41,0x5e,0x41,0x5d,0x41,0x5c,0xc3});
 bytes(0x31188,{0x53,0x48,0x89,0xf3});
 redirect(0x3118c,0x300080,p.routes.at(0x693ec));
 if(!added)redirect(0x31194,0x3000a0,p.routes.at(0x31726));
 bytes(0x30fe4,{0xeb,0x21}); // no optional manager, keep the shared status in EBX
 bytes(0x31009,{0x5b,0xc3});
 bytes(0x50eee,{0x48,0x83,0xec,8});
 redirect(0x50ef2,0x3000c0,p.routes.at(0x4f044));
 bytes(0x50ef7,{0x48,0x83,0xc4,8,0xc3});
 bytes(0x311b5,{0x5b,0x31,0xc0,0xc3});
}
std::vector<uint8_t> donor;
KernelPatcher patcher;
void prepareImage(){
 memcpy(image,donor.data(),donor.size());patcher.routes.clear();
 // Production installs the shared status path before the optional Alt routes.
 assert(display13ModeStatus(patcher,uintptr_t(image)));
}
#include "display13_alt_offline.inc"
void run(unsigned port,unsigned index,Case test,unsigned pending=0,bool added=false,
         Peer peer=Peer::None,Fault failure=Fault::None) {
 fault=failure;writes.clear();witnessRead=false;
 const bool mixed=peer!=Peer::None,retire=peer==Peer::Alt;
 sampledAt=sourceSamples=nativeComparisons=0;ddi=port;scenario=test;starts=attachments=enables=disables=logical=notifies=reads=baseCalls=0;
 auto &c=display13FBPower;c.~Context();new(&c)Context;
 refs.clear();state={};display13FBIRQ={};irqIO=IRQModel::IO{};memset(bar,0,sizeof(bar));
 Fixture f(index,0,ddi);fixture=&f;
 alignas(8) uint8_t power[0x80]{};
 put(power,0,0x80U);put(f.ctl,0xc8,power+0);put(f.ctl,0x90,&simple);put(f.ctl,0xc80,&aperture);
 put(f.ctl,0,unsigned(sizeof(f.ctl)));put(f.fb,0,unsigned(sizeof(f.fb)));
 put(f.path,0,unsigned(sizeof(f.path)));put(f.port,0,unsigned(sizeof(f.port)));put(f.plane,0,unsigned(sizeof(f.plane)));
 for(unsigned i=0;i<6;++i)put(f.port,0x594+4*i,0x64010+256*ddi+4*i);
 put(f.ctl,0xc30,f.access+0);
 state.display13AUXControllerSlot=uintptr_t(&state.adlnTopologyController);
 state.orgDisplay13ReadAUX=uintptr_t(reader);state.orgDisplay13RunAUX=uintptr_t(command);
 put(f.port,0x578,f.access+0);put(f.port,0x590,0x64000+256*ddi);
 f.ctl[0xe55]=index;irq.provider=f.ctl;
 board={};board.valid=true;board.typeC=board.dp=1U<<ddi;board.panel=index;
 if(ddi==5){board.hdmi=2;board.ddc[1]=2;}
 if(mixed){
  // VBT child records, independent of which transcoder currently drives them.
  XELP::VBT::Ports v;v.status=XELP::VBT::Status::Valid;v.present=(1U<<ddi)|2|index;
  v.port[1]={0x60d2,1,2,0,0,0};
  v.port[ddi]={0x68c6,7+2*ddi,0,16*(ddi+3),0xc0,3};
  if(index){
   v.port[0]={0x78c6,10,0,0x40,0,0};auto &p=v.panel;
   p.valid=p.backlightValid=p.pwmPresent=true;p.ddi=0;p.backlightType=2;p.pwmHz=200;
  }
  state.xeProfile=XELP::identify(index?0x46a38086:0x46d38086,0);
  state.adlpDisplaySelected=index;
  assert(XELP::VBT::ddi(state.xeProfile.family,v.port[ddi].dvo)==ddi);
  board=XELP::VBT::display13Fixed(v,Display13OutputWiring::Physical,state.xeProfile.family);
  assert(board.alt(ddi) && board.hdmi==2 && board.panel==index);
 }
 state.xelpProviderProbe=uintptr_t(providerProbe);state.xelpProviderConfigureProbe=uintptr_t(configure);
 put(f.donor,0x20+24*ddi+4,ddi+6);put(f.donor,0x20+24*ddi+12,1U);
 assert(Display13FBTopology::apply(f.platform,sizeof(f.platform),f.donor,board));
 state.adlnPlatform=f.platform;state.adlnOutputWiring=board;state.adlnTopologyController=f.ctl;
 Display13TC::Port phy;assert(Display13TC::Port::resolve(ddi,phy));
 reg(0x45404)=0xfc0f;reg(0x45454)=reg(0x45444)=3U<<(2*ddi);reg(0x42000)=0x8e380000;
 reg(phy.buffer)=0x80203742;reg(phy.ready)=0x1d;reg(phy.clock)=0x80000000;reg(phy.pll)=0xcc000000;
 reg(0x46140)=(ddi+3)<<28;reg(0x60400)=0x82030102|((ddi+1)<<27);reg(0x60540)=0x80040300;
 reg(0x70008)=0xc0000000;reg(0x70028)=0xa0f;reg(0x70180)=0x84000008;reg(0x70188)=120;reg(0x70190)=0x437077f;
 reg(0x60030)=0x7e300000;reg(0x60034)=reg(0x60044)=0x800000;reg(0x60040)=0x200000;
 reg(0x60000)=0x0897077f;reg(0x6000c)=0x04640437;reg(0x6001c)=0x077f0437;
 reg(phy.phyRegister(0x236c))=0x8000;reg(0x44470)=1U<<(16+phy.tc);
 reg(phy.laneAssignment())=(test==Narrow?1U:index?12U:3U)<<(8*(phy.tc&1));
 reg(phy.pinAssignment())=(index?4U:2U)<<(4*(phy.tc&1));
 for(unsigned i=0;i<xelpMemory.bytes/4096;++i)put(bar,0x800000+8*i,xelpMemory.pte(uint64_t(i)*4096));
 if(exitCase==Exit::OwnAux)reg(0x45444)=1U<<(2*ddi);
 if(exitCase==Exit::OwnDDI)reg(0x45454)=1U<<(2*ddi);
 if(test==NewAux){reg(0x45444)=1U<<(2*ddi);reg(phy.laneAssignment())=0;}
 if(test==NoOwner)reg(phy.buffer)&=~64U;
 if(test==WrongMode)reg(phy.ready)=4;
 if(test==BadPTE)reg(0x800000+8*(xelpMemory.bytes/4096-1))^=4096;
 IOPCIDevice pci;
 if(added){
  reg(0x45454)=reg(0x45444)=3;reg(0x60400)=0x8a010102;reg(0x46140)=0x10000000;
  reg(0x64000)=0x80000002;reg(0x70180)=0x94000008;reg(0x70028)=0x2a0f;
  reg(phy.buffer)=0x80;reg(phy.pll)=reg(phy.clock)=0;reg(0x44470)=0;
 }
 if(mixed){
  for(auto offset:{0x60000,0x6000c,0x6001c,0x70008,0x70180,0x70188,0x70190})
   reg(offset+0x1000)=reg(offset);
  reg(0x7127c)=0x3ff0000;
  if(retire){
   for(auto offset:{0x60400,0x60540,0x60030,0x60034,0x60040,0x60044}){
    reg(offset+0x1000)=reg(offset);reg(offset)=0;
   }
   reg(0x46144)=reg(0x46140);
  }
  reg(retire?0x60400:0x61400)=0x90030500;reg(retire?0x46140:0x46144)=0x20000000;
  reg(0x64100)=0x80000000;reg(0x45454)|=12;reg(0x45444)|=12;
  if(fault==Fault::Selector)reg(0x46148)=(ddi+3)<<28;
  if(fault==Fault::Plane)reg(0x72780)=0x80000000;
 }
 state.bootstrap(&pci);
 if(mixed){
  if(fault==Fault::Enable || fault==Fault::Posted || fault==Fault::Idle){
   assert(witnessRead && !state.display13BootReady && state.display13AltDDI==UINT32_MAX);
   assert((reg(phy.buffer)&64) && reg(phy.pll) && reg(0x7127c));
   if(fault==Fault::Enable)assert(writes.empty());
   else assert(!writes.empty() && writes.back().offset==(fault==Fault::Posted?phy.buffer:0x61540));
   return;
  }
  if(test==NoOwner || test==WrongMode || test==BadPTE || fault==Fault::Mapper ||
     fault==Fault::Reservation || fault==Fault::Plane || fault==Fault::Selector){
   assert(!state.display13BootReady && writes.empty());return;
  }
  assert(!writes.empty());
  for(auto w:writes){
   assert(w.offset!=0x70180 && w.offset!=0x60400 && w.offset!=0x70008 && w.offset!=0x46140);
   assert(w.offset!=(retire?0x64100:phy.buffer));
  }
  if(fault!=Fault::None){
   assert(!state.display13BootReady && reg(0x7127c) && state.display13AltDDI==UINT32_MAX);
   if(fault==Fault::Buffer || fault==Fault::Owner || fault==Fault::Clock || fault==Fault::Return){
    assert(!(reg(phy.buffer)&64));
    assert(writes.back().offset==(fault==Fault::Buffer?0x61400:fault==Fault::Owner?0x46144:
                                  fault==Fault::Clock?Display13TC::Clock::Gate:phy.pll));
   }
   return;
  }
  assert(state.display13BootReady && !(reg(0x71008)>>30) && !(reg(0x61400)>>31) &&
         !reg(0x46144) && !reg(0x7127c));
  if(retire){
   assert(!(reg(0x61540)>>31) && !reg(phy.pll) && !reg(phy.clock) && (reg(phy.buffer)&0xc0)==0x80);
   assert(reg(0x60400)==0x90030500 && reg(0x64100)==0x80000000);
  }else assert(reg(0x64100)==0x80 && reg(0x60400)==(0x82030102|((ddi+1)<<27)));
 }
 assert(state.adlnNativeReady==(ddi==3 && state.display13BootReady));
 assert(state.display13AltDDI==((added||retire)?UINT32_MAX:ddi) && state.display13PreparedDDI==UINT32_MAX);
 assert(state.display13BootReady==(test!=NoOwner && test!=WrongMode && test!=BadPTE));
 if(!state.display13BootReady)return;
 if(!retire)assert(reg(phy.buffer)==(added?0x80:0x80203742));
 state.tglPortByDDI=uintptr_t(getPort);
 if(image){
  if(test==Good && ddi==3 && !retire) {
   for(unsigned failure:{0x4f044U,0x4360aU,0x30f10U,0x31726U,0x4fca6U,0x31195U}) {
    auto saved=state;patcher.fail=failure;
    prepareImage();
    if(failure==0x4fca6 || failure==0x31195)image[failure]^=1;
    state.install(patcher,uintptr_t(image),donor.size());
    assert(!state.display13PortReady(ddi,true) && state.display13PortReady(ddi));
    assert(!state.prepareDisplay13BootScanout(&pci) && reg(0x70180)==0x84000008);
    state=saved;patcher.fail=0;
   }
  }
  prepareImage();
  state.install(patcher,uintptr_t(image),donor.size());
  assert(state.display13AltBootReady==!(added||retire) && state.display13PortReady(ddi,!(added||retire)));
  replay(patcher,added||retire);
 }else {
  // CPU mode models the presence of the native hooks. Only donor mode
  // verifies their actual installation and call-site dispatch.
  c.tcSupported=state.display13FBTCHooksReady=true;
  state.display13AltBootReady=!retire;
  state.bootModeCaller=1;state.orgAltSetupBoot=uintptr_t(setupBoot);
 }
 state.display13TCBaseMode=uintptr_t(baseMode);
 state.orgFramebufferStart=uintptr_t(start);state.orgAlderLakeNSetupWorkLoop=uintptr_t(setupLoop);
 if(retire){
  // The native walk and hotplug events are inputs. Bind the actual
  // probe policy and recover the stopped TC port as a cold connection.
  c.controller=f.ctl;c.access=f.access;c.map=&mapping;c.power=power;
  Display13FBPowerIO io{&mapping};
  assert(c.bridge.begin(io,1,board.selected()).status==Display13Power::Status::Complete);
  Fixture hdmi(0,0,1);
  assert(c.bridge.adoptBootPath(uintptr_t(hdmi.path),0,1).status==Display13Power::Status::Complete);
  assert(Display13Power::publishObject(c.bridge,power,0x80,f.ctl,sizeof(f.ctl)));
  assert(!state.display13PortReady(ddi,true) && state.display13PortReady(ddi));
  assert(state.xelpBindProbe(f.ctl));auto port=getPort(ddi);
  reg(0x44470)=0;
  assert(!XE::wrapDisplay13ProbeMode(port) && !(reg(phy.buffer)&64));
  reg(0xc4000)=1U<<(24+phy.tc);
  assert(!XE::wrapDisplay13ProbeMode(port) && XE::wrapDisplay13TCMode(port,4)==kIOReturnNotReady);
  reg(0xc4000)=0;
  reg(0x44470)=1U<<(16+phy.tc);
  const auto mode=XE::wrapDisplay13ProbeMode(port);assert(mode==3);
  assert(!XE::wrapDisplay13TCMode(port,mode) && baseCalls==1 && field<unsigned>(port,0x550)==3);
  assert(!c.tcMode[phy.tc].inheritedAlt && (reg(phy.buffer)&64) && reg(0x60400)==0x90030500);
  return;
 }
 if(added){
  // Model the panel handoff at the power bridge after native route selection.
  c.controller=f.ctl;c.access=f.access;c.map=&mapping;c.power=power;
  state.orgBootModeCompare=uintptr_t(compare);
  attach(f.fb,ddi);
  offline::run(f,phy,pending,true);return;
 }
 if(peer==Peer::HDMI && test==Good){
  // A different, valid TMDS source must not inherit Alt boot approval.
  auto trans=reg(0x60400),clock=reg(0x46140);
  reg(0x60400)=0x90030500;reg(0x46140)=0x20000000;reg(0x64100)=0x80000000;
  assert(!state.prepareDisplay13BootScanout(&pci) && reg(0x70180)==0x84000008);
  reg(0x60400)=trans;reg(0x46140)=clock;reg(0x64100)=0x80;
 }
 if(test==WrongSource)reg(0x60400)^=1U<<27;
 if(test==NoBase)state.display13TCBaseMode=0;
 auto ctl=reinterpret_cast<IOService*>(f.ctl);
 if(exitCase==Exit::BootHealthLoss){bufferSamples=0;dropSample=5;watchLink=true;}
 const bool started=XE::wrapDisplay13FramebufferStart(ctl,&pci);
 if(exitCase==Exit::BootHealthLoss){
  watchLink=false;dropSample=0;
  assert(!started && bufferSamples==5 && !baseCalls && c.tcMode[phy.tc].ownerLost);
  assert(!c.bridge.bootLinkRequest && !c.bridge.bootAuxRequest && c.bridge.bootDDIProtected);
  assert(reg(phy.buffer)==0x80203742 && reg(0x45444)==reg(0x45454) && reg(0x45444)==(3U<<(2*ddi)));
  return;
 }
 const bool lost=test==Lost || test==LostAgain || test==LostFinal || test==InvalidFinal || test==LostMode || test==LostFirst || test==InvalidFirst;
 const bool success=test==Good || test==Changed || test==RateChange || test==ReadError || test==Unplug || lost;
 const bool attached=success || test==BeforeTransfer || test==AfterTransfer || test==InFlight;
 assert(started==success && !locked);
 assert(starts==unsigned(test!=WrongSource && test!=NoBase));
 assert(attachments==unsigned(attached || test==NoLoop) && enables==unsigned(attached) && disables==unsigned(attached&&!success));
 assert(display13FBIRQ.state.enabled==success);
 assert(bool(irqIO.r[Display13FBIRQ::Master]&Display13FBIRQ::Enable)==success);
 auto &m=c.tcMode[phy.tc];
 assert(c.bridge.bootAdopted==(success || test==AfterTransfer));
 const auto pair=(3U<<(2*ddi))|(mixed?12U:0U),request=2U<<(2*ddi);
 assert(reg(0x45454)==pair);
 assert(bool(c.bridge.state.owned&Display13Power::ddiDomain(ddi))==(exitCase==Exit::OwnDDI));
 assert(c.bridge.bootLinkRequest==(success && exitCase!=Exit::OwnDDI));
 assert(c.bridge.bootAuxRequest==(success && exitCase!=Exit::OwnAux));
 if(success)assert(bool(c.bridge.state.owned&Display13Power::auxDomain(ddi))==(exitCase==Exit::OwnAux));
 assert(reg(phy.buffer)==0x80203742 && !c.tcSignalReady[phy.tc]);
 if(!success){
  if(c.bridge.begun) {
   assert(c.bridge.state.faulted && c.bridge.nativeDDIRefs(ddi)==1 && c.bridge.pgRefs[0]==1);
   assert(c.bridge.bootDDIProtected==(test!=AfterTransfer));
   const bool held=test==AfterTransfer || test==InFlight;
   assert(bool(m.auxLease.owner)==held && bool(m.accessLease.owner)==held);
   assert(refs[f.port]==unsigned(held));
   assert(reg(0x45444)==((test==NewAux?1U:3U)<<(2*ddi)));
   assert(c.bridge.state.refs[1]==1+2*held+(test==InFlight));
   assert(XE::wrapDisplay13TCMode(reinterpret_cast<OSObject*>(f.port),3)!=0);
   assert(!c.firmwareLink && refs[f.ctl]==1 && refs[power]==1 && refs[f.access]==1);
  }
  return;
 }
 assert(c.firmwareLink==(OSObject*)f.port && refs[f.port]==1 && baseCalls==1 && m.selectedMode==3 && m.lanes.count()==2);
 assert(c.bridge.bootPath==uintptr_t(f.path) && !c.bridge.bootDDIProtected);
 resource(f,index);
 if(test==LostMode) {
  reg(phy.buffer)&=~64U;
  assert(XE::wrapDisplay13TCMode(getPort(ddi),3)==kIOReturnNotReady && m.ownerLost);
  reg(phy.buffer)|=64U;
  assert(XE::wrapDisplay13TCMode(getPort(ddi),3)==kIOReturnNotReady && baseCalls==1);
 }
 state.orgAltSetDisplay=uintptr_t(setDisplay);state.orgAltLogicalBuffer=uintptr_t(logicalBuffer);
 state.orgDisplay13TCSetMode=uintptr_t(setMode);state.display13TCNotify=uintptr_t(notify);
 state.orgBootModeCompare=uintptr_t(compare);
 auto params=reinterpret_cast<unsigned*>(f.path+0x128);
 params[1]=reg(0x60400);params[3]=1;params[10]=reg(0x6001c);
 for(unsigned i=0;i<6;++i)params[4+i]=reg(0x60000+4*i);
 // A query must call the boolean comparator even with complete mode
 // arguments. Only the setting caller can consume an abort status.
 auto query=image ? reinterpret_cast<decltype(&XE::wrapBootModeCompare)>(image+0x50eee) : XE::wrapBootModeCompare;
 alignas(8) uint8_t timing[0xa0]{};
 assert(query(f.ctl,f.fb,f.path,params,nullptr,nullptr)==unsigned(test==Changed));
 assert(nativeComparisons==1 && !reads);
 assert(query(f.ctl,f.fb,f.path,params,timing,nullptr)==unsigned(test==Changed));
 assert(nativeComparisons==2 && !reads && c.firmwareLink && !c.altRejected);
 nativeComparisons=0;
 unlocks=failures=0;put(f.ctl,0x9b8,&simple);f.fb[0x4229]=1;
 comparing=true;
 const auto status=XE::wrapAltSetDisplay(f.fb,1,0);
 comparing=false;
 const bool interrupted=test==Unplug || lost;
 const bool early=test==LostFirst || test==InvalidFirst;
 const bool final=test==LostFinal || test==InvalidFinal || test==RateChange;
 assert(sampledAt==(early?1U:final?2U:0U));
 if(final || test==Good)assert(reads==6 && nativeComparisons==1 && sourceSamples==2);
 if(test==ReadError)assert(reads==1 && !nativeComparisons);
 if(test==Changed)assert(reads==3 && nativeComparisons==1);
 assert((c.altRejected==f.fb)==interrupted);
 if(image)assert(unlocks==unsigned(interrupted) && failures==unlocks && f.fb[0x4229]==!interrupted);
 assert(bool(reads)==(test!=LostMode && !early) && notifies==2 && logical==unsigned(!interrupted));
 assert(status==(interrupted?kIOReturnNotReady:0));
 assert(branch==(interrupted?kIOReturnNotReady:test==Good?0:1));
 assert(bool(c.firmwareLink)==(test==Good));
 if(interrupted) {
  assert(m.detached && m.ownerLost==(test!=Unplug));
  reg(phy.buffer)|=64;reg(0x44470)=1U<<(16+phy.tc);
  assert(XE::wrapDisplay13TCMode(getPort(ddi),3)!=0);
  assert(XE::wrapAltSetDisplay(f.fb,1,0)==kIOReturnNotReady && notifies==2);
  f.fb[0x1e0]=0;offlineStops=0;
  assert(XE::wrapAltSetDisplay(f.fb,0,0)==(test==Unplug?0:kIOReturnNotReady));
  assert(offlineStops==unsigned(test==Unplug));
 }
 if(pending){offline::run(f,phy,pending,false);return;}
 // Model completion of the native pipe/buffer stop and PLL acknowledgements.
 // Neither a lost owner nor a live transcoder may pass clock stop.
 struct StopIO:Display13FBTCIO {
  using Display13FBTCIO::Display13FBTCIO;
  void write(unsigned r,unsigned value){
   assert(!watchLink || !display13FBPower.tcMode[tc].ownerLost);
   Display13FBTCIO::write(r,value);
  }
  void delayUs(unsigned){
   auto &pll=reg(0x46038+8*tc);
   using Clock=Display13TC::Clock;
   if(!(pll&Clock::Enable))pll&=~Clock::Locked;else pll|=Clock::Locked;
   if(!(pll&Clock::Power))pll&=~Clock::Powered;else pll|=Clock::Powered;
  }
 } stop{getPort(ddi),phy.tc};
 assert(!Display13TC::Clock::stopLink(stop,phy));
 state.orgTGLPathLookup=uintptr_t(lookup);
 reg(phy.buffer)=0xc0;reg(0x70008)=reg(0x60400)=reg(0x60540)=0;
 display13DeferredClocks[0]={f.port,0,true};
 assert(c.bridge.state.faulted==(test==Lost) && c.bridge.nativeAUXRefs(ddi)==unsigned(test==Lost));
 assert(XE::display13StopTranscoder(f.port)==!lost);
 assert(display13DeferredClocks[0].pending==lost && bool(reg(0x46140))==lost);
 display13DeferredClocks[0]={};
 if(lost) {
  assert(reg(0x45454)==pair);
  assert(!Display13TC::Clock::stopLink(stop,phy) && c.bridge.nativeDDIRefs(ddi)==1);
  assert(XE::wrapDisplay13TCMode(getPort(ddi),0)!=0 && baseCalls==1 && reg(phy.buffer)==0xc0);
 } else {
  Display13FBPowerIO powerIO{&mapping};
  using Display13Power::Status;
  if(dropSample && operation==Handback){
   assert(Display13TC::Clock::stopLink(stop,phy));
   bufferSamples=0;watchLink=true;
   assert(XE::wrapDisplay13TCMode(getPort(ddi),0)!=0);
   watchLink=false;
   assert(bufferSamples>=dropSample && m.ownerLost && reg(phy.buffer)==0xc0);
   assert(XE::wrapDisplay13TCMode(getPort(ddi),0)!=0 && reg(phy.buffer)==0xc0);
   assert(m.accessLease.owner && !c.bridge.nativeDDIRefs(ddi) && !reg(phy.pll));
   assert(reg(0x45454)==(pair&~request));
   assert(reg(0x45444)==(dropSample==4?(pair&~request):pair));
   assert(bool(m.auxLease.owner)==(dropSample<4));
   return;
  }
  if(dropSample){
   // One missing bit, followed immediately by a set bit. Include
   // signal programming after the PLL and DDI are reacquired.
   bufferSamples=0;watchLink=true;
   if(operation==Restart)
    assert(!Display13TC::DPSignal::startLink(stop,phy,Display13TC::DPClock::calculate(20,24000),
                                            2,nullptr,m.lanes.pin,m.lanes.mask));
   else if(operation==Prepare){
    uint32_t before[2]{},after[2]{};
    assert(!Display13TC::DPSignal::prepareBuffer(stop,phy,before,after));
   }else assert(!Display13TC::Clock::stopLink(stop,phy));
   watchLink=false;
   assert(bufferSamples>=dropSample && m.ownerLost && reg(phy.buffer)==0xc0);
   assert(!Display13TC::Clock::stopLink(stop,phy));
   assert(c.bridge.nativeDDIRefs(ddi)==refsAtLoss);
   assert(reg(0x45454)==(refsAtLoss?pair:(pair&~request)));
   assert(reg(0x45444)==pair && reg(phy.pll)==pllAtLoss);
   return;
  }
  // A nested native user prevents spending the initial reference.
  auto &b=c.bridge;
  assert(b.getDDI(powerIO,ddi).status==Status::Complete);
  assert(!Display13TC::Clock::stopLink(stop,phy) && reg(0x45454)==pair && reg(phy.pll)==0xcc000000);
  assert(b.putDDI(powerIO,ddi).status==Status::Complete && reg(0x45454)==pair);
  assert(Display13TC::Clock::stopLink(stop,phy) && !b.nativeDDIRefs(ddi));
  assert(!b.bootLinkRequest && !(reg(0x45454)&request) && reg(0x45444)==pair);
  assert(stop.linkResult.writes==1 && !reg(phy.pll) && (reg(phy.buffer)&64));
  if(test==Changed){
   // Reconfiguration followed by temporary link off without Mode 0.
   // Model PLL enable/ACK, retaining only state bits in the RAM well.
   for(unsigned pass=0;pass<2;++pass){
    reg(phy.pll)=0xcc000000;reg(phy.clock)=0x80000000;
    assert(stop.linkPower(true) && reg(0x45454)==pair && b.nativeDDIRefs(ddi)==1);
    assert(stop.linkResult.writes==1 && reg(0x45444)==pair);
    assert(Display13TC::Clock::stopLink(stop,phy) && !reg(phy.pll));
    assert(!(reg(0x45454)&request) && reg(0x45444)==pair && (reg(phy.buffer)&64));
   }
   // A later request already present at get belongs to a new borrower.
   XE::wrapAlderLakeNSetupWorkLoop(ctl,&loop);
   reg(0x45454)=pair;reg(phy.pll)=0xcc000000;reg(phy.clock)=0x80000000;
   assert(stop.linkPower(true) && !stop.linkResult.writes);
   assert(Display13TC::Clock::stopLink(stop,phy) && reg(0x45454)==pair);
  }
  // An outstanding command must finish before Mode 0 can return the PHY.
  if(test==Good){
   assert(b.getAUX(powerIO,ddi).status==Status::Complete && b.beginAUXCommand(powerIO,ddi));
   assert(XE::wrapDisplay13TCMode(getPort(ddi),0)!=0 && baseCalls==1 && reg(phy.buffer)==0xc0);
   assert(b.putAUX(powerIO,ddi).status==Status::Unbalanced && b.endAUXCommand(powerIO,ddi));
   assert(b.putAUX(powerIO,ddi).status==Status::Complete);
  }
  if(exitCase==Exit::ResetHealthLoss){
   assert(XE::wrapDisplay13TCMode(getPort(ddi),0)!=0 && baseCalls==2);
   assert(m.ownerLost && m.auxLease.owner && m.accessLease.owner && b.state.faulted);
   assert(reg(phy.buffer)==0xc0 && reg(0x45444)==pair);
   return;
  }
  if(exitCase==Exit::DuringReset || exitCase==Exit::BusyAfterReset || exitCase==Exit::StuckAux){
   assert(XE::wrapDisplay13TCMode(getPort(ddi),0)!=0 && baseCalls==2);
   assert(m.disconnectPending && m.auxLease.owner && m.accessLease.owner && reg(phy.buffer)==0xc0);
   assert(reg(0x45444)==pair && !field<unsigned>(f.port,0x550));
   if(exitCase==Exit::StuckAux){
    assert(b.state.faulted && b.state.refs[12+2*phy.tc]==1 && (b.state.owned&Display13Power::auxDomain(ddi)));
    assert(XE::wrapDisplay13TCMode(getPort(ddi),0)!=0 && reg(phy.buffer)==0xc0);
    return;
   }
   assert(b.bootAuxRequest && !b.state.faulted);
   if(exitCase==Exit::DuringReset)assert(b.putAUX(powerIO,ddi).status==Status::Complete);
   else reg(0x64010+256*ddi)=0;
   assert(reg(0x45444)==pair);
  }
  if(exitCase==Exit::Suspend || exitCase==Exit::ResumeHealthLoss){
   assert(b.suspend(powerIO).status==Status::Complete && reg(0x45444)==pair && !b.bootAuxRequest);
   m.notePowerLoss();
   assert(Display13Power::restore(powerIO,b.state,true).status==Status::Complete);
   if(exitCase==Exit::ResumeHealthLoss){
    bufferSamples=0;dropSample=3;watchLink=true;
    assert(XE::wrapDisplay13TCMode(getPort(ddi),3)!=0);
    watchLink=false;dropSample=0;
    assert(bufferSamples==3 && m.ownerLost && m.restorePending && m.auxLease.owner);
    assert(XE::wrapDisplay13TCMode(getPort(ddi),0)!=0 && reg(phy.buffer)==0xc0 && reg(0x45444)==pair);
    return;
   }
   // A zero before reacquisition is legal after collapse.
   reg(phy.buffer)&=~64U;
   assert(!XE::wrapDisplay13TCMode(getPort(ddi),3) && !m.restorePending && !m.ownerLost);
  }
  assert(!XE::wrapDisplay13TCMode(getPort(ddi),0) && baseCalls==2 && reg(phy.buffer)==0x80);
  assert(!m.auxLease.owner && !m.accessLease.owner && !refs[f.port]);
  assert(!b.bootAuxRequest && reg(0x45444)==(exitCase==Exit::Suspend?pair:(pair&~request)));
  assert(c.bridge.putPG(powerIO,1).status==Display13Power::Status::Complete);
  for(auto count:c.bridge.state.refs)assert(!count);
  // New borrower on the same physical AUX channel after handback.
  if(test==Changed)reg(0x45444)=pair;
  state.display13AltBootReady=false;
  reg(phy.laneAssignment())=15U<<(8*(phy.tc&1));reg(phy.pinAssignment())=3U<<(4*(phy.tc&1));
  assert(!XE::wrapDisplay13TCMode(getPort(ddi),3) && m.lanes.mask==15 && !m.inheritedAlt);
  reg(phy.pll)=0xcc000000;reg(phy.clock)=0x80000000;
  assert(stop.linkPower(true) && reg(0x45454)==pair);
  assert(Display13TC::Clock::stopLink(stop,phy));
  assert(bool(reg(0x45454)&request)==(test==Changed) && reg(0x45444)==pair);
  assert(!XE::wrapDisplay13TCMode(getPort(ddi),0));
  assert(bool(reg(0x45444)&request)==(test==Changed || exitCase==Exit::Suspend));
 }
}
int main(int argc,char **argv){
 if(argc>1){
  std::ifstream in(argv[1],std::ios::binary);donor.assign(std::istreambuf_iterator<char>(in),{});
  image=(uint8_t*)mmap(nullptr,0x400000,PROT_READ|PROT_WRITE|PROT_EXEC,MAP_PRIVATE|MAP_ANON,-1,0);
  assert(image!=MAP_FAILED && donor.size()<0x300000);
  std::ifstream nm(argv[2]);std::string name;uintptr_t off;
  while(nm>>name>>off)patcher.symbols[name]=off;
 }
 for(unsigned d:{3U,4U,5U,6U})for(unsigned i:{0U,1U})
  for(auto t:{Good,NoOwner,WrongMode,BadPTE,Busy,Narrow,ExitDuringMode,MissingPort,Unbound,
              BeforeTransfer,AfterTransfer,Changed,ReadError,Unplug,Lost,NoBase,WrongSource,PowerFailure,NewAux,NoRepresentative,InFlight,NoMode,NoLoop,LostAgain,LostFinal,InvalidFinal,RateChange,LostMode,LostFirst,InvalidFirst})run(d,i,t);
 for(unsigned d:{3U,6U})for(unsigned i:{0U,1U})for(auto peer:{Peer::HDMI,Peer::Alt}){
  for(auto test:{Good,NoOwner,WrongMode,BadPTE})run(d,i,test,0,false,peer);
  for(auto fault:{Fault::Mapper,Fault::Reservation,Fault::Drain,Fault::Source,Fault::Plane})
   run(d,i,Good,0,false,peer,fault);
  for(bool invalid:{false,true}){
   invalidWitness=invalid;
   run(d,i,Good,0,false,peer,Fault::Enable);
   if(peer==Peer::Alt)for(auto fault:{Fault::Posted,Fault::Idle})run(d,i,Good,0,false,peer,fault);
  }
  if(peer==Peer::Alt)for(auto fault:{Fault::Selector,Fault::Buffer,Fault::Owner,Fault::Clock,Fault::Return})
   run(d,i,Good,0,false,peer,fault);
  else run(d,i,Lost,0,false,peer);
 }
 puts("PASS VBT Alt/HDMI in both pipe orders, peer stop, boot transfer and HPD re-acquisition");
 if(image)for(unsigned d:{3U,4U,5U,6U})for(unsigned n:{4U,5U,19U,20U})
  for(bool added:{false,true})run(d,1,Changed,n,added);
 for(auto e:{Exit::DuringReset,Exit::BusyAfterReset,Exit::StuckAux,Exit::Suspend,Exit::OwnAux,Exit::OwnDDI,Exit::BootHealthLoss,Exit::ResumeHealthLoss,Exit::ResetHealthLoss}){
  exitCase=e;
  run(3,1,Good);
 }
 exitCase=Exit::Normal;
 // Four samples before PHY return. The readback after our own clear
 // must still succeed in the normal disconnect tests above.
 operation=Handback;
 for(dropSample=1;dropSample<=4;++dropSample)run(6,1,Good);
 for(auto op:{Prepare,Stop,Restart}){
  operation=op;
  // Two buffer reads in PCS preparation, four per clock check,
  // then three during DP signal setup following a successful restart.
  const unsigned samples=op==Prepare?2:op==Stop?8:19;
  for(dropSample=1;dropSample<=samples;++dropSample){
   run(6,1,Good);
   assert(refsAtLoss==unsigned(dropSample<=4 || dropSample>16));
   assert(pllAtLoss==((dropSample<=8 || dropSample>16)?0xcc000000U:0U));
  }
  dropSample=0;
 }
 puts(image?"PASS donor TC routes, representative, base Mode and compare/caller branches":"PASS CPU Alt bootstrap, start, ownership, handoff, resource and mode outcomes");
}
