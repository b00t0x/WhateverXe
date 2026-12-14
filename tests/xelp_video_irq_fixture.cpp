#include <cassert>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <vector>
#include <deque>
#include <map>
#include <string>
#include <fstream>
#include <future>
#include <functional>
#include <mutex>
#include <iterator>
#include <sys/mman.h>
using mach_vm_address_t=uintptr_t;
static std::map<void *,int> refs;
struct OSObject {void retain(){++refs[this];} void release(){--refs[this];}};
struct IOTimerEventSource;
static std::mutex timerGate;
static std::function<void()> duringWake,beforeJoin,duringNativeDisable,duringNotify;
static bool failLoop=false,failTimer=false,failLock=false,failCall=false;
using IOReturn=int;
#define OSSafeReleaseNULL(obj) do { if(obj) {obj->release();obj=nullptr;} } while(false)
struct IOWorkLoop:OSObject {
 static IOWorkLoop *workLoop();
 IOTimerEventSource *source=nullptr;
 int addEventSource(IOTimerEventSource *s){if(failLoop)return 1;source=s;return 0;}
 int runAction(int (*action)(OSObject *,void *,void *,void *,void *),OSObject *target) {
  if(beforeJoin)beforeJoin();
  std::lock_guard<std::mutex> gate(timerGate);
  return action(target,nullptr,nullptr,nullptr,nullptr);
 }
} loop;
IOWorkLoop *IOWorkLoop::workLoop(){return &loop;}
struct IOService:OSObject {IOWorkLoop *getWorkLoop(){assert(false && "native IOAccel gate inversion");return &loop;}};
struct OSSerialize {};
struct OSData:OSObject {
 static OSData *withBytes(const void *,size_t){static OSData d;return &d;}
 bool serialize(OSSerialize *){return true;}
};
struct OSSerializer:OSObject {
 template<class T>static OSSerializer *forTarget(void *,T){static OSSerializer d;return &d;}
};
struct IORegistryEntry:IOService {
 static IORegistryEntry *getRegistryRoot(){static IORegistryEntry d;return &d;}
 bool mediaReady=false, statePublished=false, hostRouted=false;
 void setProperty(const char *key,bool value) {
  if(!strcmp(key,"XELPVideoIRQReady"))mediaReady=value;
  else if(!strcmp(key,"TGLHostObservationRouted"))hostRouted=value;
  else assert(false && "unexpected IRQ registry property");
 }
 void setProperty(const char *key,OSSerializer *) {
  assert(!strcmp(key,"XELPVideoIRQState"));statePublished=true;
 }
};
constexpr int kIOReturnSuccess=0,kIOTimerEventSourceOptionsPriorityWorkLoop=255;
struct IOTimerEventSource:OSObject {
 using Action=void (*)(OSObject *,IOTimerEventSource *);
 Action action;unsigned ms=0,arms=0;bool enabled=true,scheduled=false;
 static IOTimerEventSource *timerEventSource(unsigned option,OSObject *,Action a) {
  assert(option==255);if(failTimer)return nullptr;static IOTimerEventSource s;s.action=a;return &s;
 }
 int setTimeoutMS(unsigned delay){assert(loop.source==this);ms=delay;++arms;scheduled=enabled;return 0;}
 void enable(){enabled=true;}
 void disable(){enabled=false;cancelTimeout();}
 void cancelTimeout(){scheduled=false;}
 void fire(){std::lock_guard<std::mutex> gate(timerGate);assert(scheduled && loop.source==this);scheduled=false;action(nullptr,this);}
};
using thread_call_param_t=void *;
constexpr unsigned THREAD_CALL_PRIORITY_KERNEL=1, THREAD_CALL_OPTIONS_ONCE=1, kMillisecondScale=1000000;
struct ThreadCall {
 void (*callback)(void *,void *);bool scheduled=false;unsigned ms=0,arms=0;
 void fire(){std::lock_guard<std::mutex> gate(timerGate);assert(scheduled);scheduled=false;callback(nullptr,nullptr);}
};
using thread_call_t=ThreadCall *;
static thread_call_t allocatedCall;
static thread_call_t thread_call_allocate_with_options(void (*fn)(void *,void *),void *,unsigned priority,unsigned options) {
 assert(priority==THREAD_CALL_PRIORITY_KERNEL && options==THREAD_CALL_OPTIONS_ONCE);
 static ThreadCall c{fn};return allocatedCall=failCall?nullptr:&c;
}
static void clock_interval_to_deadline(unsigned ms,unsigned scale,uint64_t *d){assert(scale==kMillisecondScale);*d=ms;}
static void thread_call_enter_delayed(thread_call_t c,uint64_t d){c->scheduled=true;c->ms=d;++c->arms;}
static void thread_call_cancel_wait(thread_call_t c){
 if(beforeJoin)beforeJoin();
 std::lock_guard<std::mutex> gate(timerGate);
 c->scheduled=false;
}
struct IOSimpleLock {bool held=false;};
static IOSimpleLock *IOSimpleLockAlloc(){static IOSimpleLock l;return failLock?nullptr:&l;}
static void IOSimpleLockFree(IOSimpleLock *){}
static int IOSimpleLockLockDisableInterrupt(IOSimpleLock *l){assert(l && !l->held);l->held=true;return 1;}
static void IOSimpleLockUnlockEnableInterrupt(IOSimpleLock *l,int){assert(l->held);l->held=false;}
#define SYSLOG(...) ((void)0)
struct Hardware {
 uint32_t bank=0,bank0=0,latch=0,mask[3]={0x5a5a0000,0xa5a50000,0x12340000};
 uint32_t intr[3]={0x111,0x111,0x111};
 unsigned delay[3]={},polls[3]={},reads=0,acks=0,clears=0,wake=0;
 unsigned selected=0,ns=0,tick=1000;bool locked=false,stopped=false;
 std::deque<uint32_t> stale;
 std::vector<unsigned> choices,order;
 uint32_t pending()const {return bank&~((mask[0]&0xffff)?1U:0)&~((mask[1]&0xffff)?4U:0)&~((mask[2]&0xffff)?0x80000000U:0);}
};
static Hardware *active;
// Independent Gen11+ bank 1 selector bits and mask MMIO addresses for
// VCS0, VCS2 and VECS0. The donor's event indices are checked separately.
constexpr uint32_t bank1SelectorBits[]={0x1,0x4,0x80000000U};
constexpr uint32_t maskRegisters[]={0x1900a8,0x1900ac,0x1900d0};
struct XELPVideoIRQIO {
 volatile uint8_t *bar;
 Hardware &h(){return *reinterpret_cast<Hardware *>(const_cast<uint8_t *>(bar));}
 uint64_t nowNS(){auto &hw=h();hw.ns+=hw.tick;return hw.ns;}
 uint32_t read(uint32_t reg) {
  auto &hw=h();assert(!hw.stopped);
  if(reg==0x190010)return (hw.bank0?1:0)|(hw.pending()?2:0);
  if(reg==0x190018)return hw.bank0;
  if(reg==0x19001c){assert(!hw.locked);hw.locked=true;return hw.pending();}
  if(reg==0x190064) {
   ++hw.reads;
   if(hw.latch)return hw.latch;
   auto n=hw.selected;
   if(++hw.polls[n]<=hw.delay[n])return 0;
   if(!hw.stale.empty()){hw.latch=hw.stale.front();hw.stale.pop_front();}
   else hw.latch=0x80000000U|((n==2?2:1)<<16)|((n==1?2:0)<<20)|hw.intr[n];
   return hw.latch;
  }
  for(unsigned n=0;n<3;++n)if(reg==maskRegisters[n])return hw.mask[n];
  assert(false);return 0;
 }
 void write(uint32_t reg,uint32_t value) {
  auto &hw=h();assert(!hw.stopped);
  if(reg==0x190074) {
   unsigned n=value==1?0:value==4?1:value==0x80000000U?2:99;
   assert(n!=99);hw.selected=n;hw.choices.push_back(n);return;
  }
  if(reg==0x190064){assert(value==0x80000000U && hw.latch);hw.latch=0;++hw.acks;return;}
  if(reg==0x19001c){
   assert(hw.locked && !hw.latch && "acknowledge identity before releasing bank");
   hw.locked=false;hw.bank&=~value;++hw.clears;return;
  }
  if(reg==0x190018){hw.order.push_back(4);hw.bank0&=~value;return;}
  for(unsigned n=0;n<3;++n)if(reg==maskRegisters[n]){hw.mask[n]=value;return;}
  assert(false);
 }
};
static void nativeEnable(void *) {for(auto &m:active->mask)m=0;active->latch=0;}
static void nativeDisable(void *) {
 if(duringNativeDisable)duringNativeDisable();
 active->stopped=true;
}

using ClassRoute=void (*)(void *);
using BankReader=void (*)(void *,uint64_t *);
static constexpr char ClassEnable[]="__ZN17IGInterruptBridge16enableInterruptsEv";
static constexpr char ClassDisable[]="__ZN17IGInterruptBridge17disableInterruptsEv";
static constexpr char ParentReader[]="__ZN17IGInterruptBridge22readAndClearInterruptsER8IGBitSetILm46EE";

static std::map<std::string,uintptr_t> donorSymbols;
struct KernelPatcher {
 enum class Error {NoError, RouteFailed};
 struct RouteRequest {
  const char *symbol;
  uintptr_t destination;
  uintptr_t *original;
  template<class T>RouteRequest(const char *s,T d)
   :symbol(s),destination(reinterpret_cast<uintptr_t>(d)),original(nullptr) {}
  template<class T>RouteRequest(const char *s,T d,uintptr_t &delegate)
   :symbol(s),destination(reinterpret_cast<uintptr_t>(d)),original(&delegate) {}
 };

 ClassRoute enable=nullptr,disable=nullptr;
 BankReader bankReader=nullptr;
 bool failHostRoute=false, loadRouted=false;
 Error error=Error::NoError;
 void clearError(){error=Error::NoError;}
 Error getError()const{return error;}
 template<class T>T solveSymbol(size_t index,const char *symbol,uintptr_t address,size_t) {
  assert(index==1);
  return T(address+donorSymbols.at(symbol));
 }
 bool routeMultiple(size_t index,RouteRequest *routes,size_t count,uintptr_t address,size_t) {
  assert(index==1 && error==Error::NoError);
  if(failHostRoute){
   assert(count>1);
   error=Error::RouteFailed;
   return false;
  }
  for(size_t n=0;n<count;++n){
   auto &route=routes[n];
   const auto original=address+donorSymbols.at(route.symbol);
   if(!strcmp(route.symbol,ParentReader)){
    assert(enable && disable && "bank takeover requires the class routes");
    assert(!route.original && !bankReader);
    assert(((loop.source && loop.source->enabled) || allocatedCall) && "bank takeover requires retry");
    bankReader=reinterpret_cast<BankReader>(route.destination);
   }else if(!strcmp(route.symbol,ClassEnable)){
    *route.original=reinterpret_cast<uintptr_t>(nativeEnable);
    enable=reinterpret_cast<ClassRoute>(route.destination);
   }else if(!strcmp(route.symbol,ClassDisable)){
    *route.original=reinterpret_cast<uintptr_t>(nativeDisable);
    disable=reinterpret_cast<ClassRoute>(route.destination);
   }else{
    // Adjacent observation hooks do not change native IRQ dispatch here.
    *route.original=original;
   }
  }
  return true;
 }
 void routeBlock(uintptr_t address,const uint8_t *bytes,size_t size){
  memcpy(reinterpret_cast<void *>(address),bytes,size);
  loadRouted=true;
 }
};

struct XE {
 bool adlnDetected=false;
 void *tglObservationController=nullptr;
 uintptr_t orgTGLHostIRQClassEnable=0,orgTGLHostIRQClassDisable=0;
 uintptr_t orgTGLHostIRQEnable=0,orgTGLHostSubmit=0,orgTGLHostWait=0,orgTGLHostCSB=0;
 uintptr_t orgTGLHostCSBPanic=0,orgTGLHostCSBIDPanic=0,orgTGLHostIRQProcess=0;
 uintptr_t orgTGLHostIRQService=0,orgTGLHostSWInterrupt=0,orgAlderLakeNExecutionWake=0;
 bool installTGLHostObservation(KernelPatcher &,size_t,mach_vm_address_t,size_t);
 static void wrapTGLHostIRQClassEnable(void *);
 static void wrapTGLHostIRQClassDisable(void *);
 static void wrapTGLHostIRQEnable(){}
 static void wrapTGLHostSubmit(){}
 static void wrapTGLHostWait(){}
 static void wrapTGLHostCSB(){}
 static void wrapTGLHostCSBPanic(){}
 static void wrapTGLHostCSBIDPanic(){}
 static void wrapTGLHostIRQProcess(){}
 static void wrapTGLHostIRQService(){}
 static void wrapTGLHostSWInterrupt(){}
 static void wrapAlderLakeNExecutionWake(){}
 bool installTGLCSB12(KernelPatcher &patcher,size_t,uintptr_t,size_t){return patcher.loadRouted;}
} xe,*callbackXE=&xe;
static struct {void *owner=nullptr;}tglHost;
static void *tglFBIRQBegin(unsigned,void *,uintptr_t,uintptr_t){return nullptr;}
static void tglFBIRQEnd(void *,unsigned){}
static uintptr_t tglHostLoadResume;
static void tglHostLoadBridge(){}
static bool disableGfxFirmware=true;
static bool checkKernelArgument(const char *argument) {
 assert(!strcmp(argument,"-disablegfxfirmware"));
 return disableGfxFirmware;
}
template<class T,size_t N>constexpr size_t arrsize(const T (&)[N]){return N;}
#define FunctionCast(fn,addr) reinterpret_cast<decltype(&fn)>(addr)

#include "kern_tgl_host_irq.inc"

static std::vector<unsigned> hits;
static void hit(void *,void *arg){
 hits.push_back(reinterpret_cast<uintptr_t>(arg));
 if(duringNotify)duringNotify();
}
static void bank0(unsigned n,void *,uint64_t *events,uint32_t p){assert(p==0x2008011);active->order.push_back(n);*events|=1ULL<<(n==3?36:6+n);}
static void rcs(void *b,uint64_t *e,uint32_t p){bank0(0,b,e,p);}
static void ccs(void *b,uint64_t *e,uint32_t p){bank0(1,b,e,p);}
static void bcs(void *b,uint64_t *e,uint32_t p){bank0(2,b,e,p);}
static void guc(void *b,uint64_t *e,uint32_t p){bank0(3,b,e,p);}
static void wake(void *,bool on,unsigned domains){assert(domains==4);if(on){++active->wake;if(duringWake)duringWake();}else {assert(active->wake);--active->wake;}}
static void jump(uint8_t *p,uintptr_t target){const uint8_t h[]={0xff,0x25,0,0,0,0};memcpy(p,h,6);memcpy(p+6,&target,8);}
static constexpr uint64_t Bank0Events=(1ULL<<6)|(1ULL<<7)|(1ULL<<8)|(1ULL<<36);
static uint64_t expect(unsigned mask){return (mask&1?((1ULL<<3)|(1ULL<<9)|(1ULL<<15)):0)|(mask&4?((1ULL<<4)|(1ULL<<10)|(1ULL<<16)):0)|(mask&0x80000000U?((1ULL<<5)|(1ULL<<11)|(1ULL<<17)):0);}
static void checkHits(uint64_t expected,const char *scenario) {
 uint64_t got=0;
 for(auto n:hits){
  if(got&(1ULL<<n)){fprintf(stderr,"duplicate notification: %s\n",scenario);abort();}
  got|=1ULL<<n;
 }
 if(got!=expected){
  fprintf(stderr,"wrong notifications: %s (expected %#llx, got %#llx)\n",scenario,
          (unsigned long long)expected,(unsigned long long)got);
  abort();
 }
 hits.clear();
}
int main(int argc,char **argv) {
 assert(argc==3 || argc==4);
 std::ifstream symbols(argv[2]);
 uintptr_t offset;
 std::string symbol;
 while(symbols>>std::hex>>offset>>symbol)donorSymbols.emplace(symbol,offset);
 assert(!donorSymbols.empty());
 std::ifstream f(argv[1],std::ios::binary);std::vector<char> original((std::istreambuf_iterator<char>(f)),{});
 auto image=static_cast<uint8_t *>(mmap(nullptr,original.size(),PROT_READ|PROT_WRITE|PROT_EXEC,MAP_ANON|MAP_PRIVATE,-1,0));assert(image!=MAP_FAILED);
 auto base=reinterpret_cast<uintptr_t>(image);
 auto resetImage=[&]{memcpy(image,original.data(),original.size());};
 resetImage();
 const auto install=[&](KernelPatcher &patcher,size_t size){
  return xe.installTGLHostObservation(patcher,1,base,size);
 };
 auto registry=IORegistryEntry::getRegistryRoot();
 {
  disableGfxFirmware=false;
  KernelPatcher patcher;
  assert(install(patcher,original.size()) && !patcher.enable && !patcher.disable && !patcher.bankReader);
  disableGfxFirmware=true;
 }
 {
  KernelPatcher patcher;
  patcher.failHostRoute=true;
  assert(!install(patcher,original.size()) && !patcher.bankReader && !patcher.loadRouted);
 }
 {
  KernelPatcher patcher;
  assert(!install(patcher,0x4b480) && !patcher.bankReader && !patcher.loadRouted &&
         "truncated donor must fail bank qualification");
 }
 {
  KernelPatcher patcher;
  image[0x4b0af]^=1;
  assert(!install(patcher,original.size()) && !patcher.bankReader && !patcher.loadRouted);
  resetImage();
 }
 alignas(8) uint8_t unclaimed[0x20]={};Hardware native;active=&native;
 for(bool failAllocatingLock:{true,false}){
  failLock=failAllocatingLock;
  failTimer=failCall=!failAllocatingLock;
  KernelPatcher patcher;
  assert(install(patcher,original.size()) && !patcher.bankReader && !registry->statePublished);
  assert(patcher.enable && patcher.disable);
  native.mask[0]=1;native.stopped=false;
  patcher.enable(unclaimed);
  assert(native.mask[0]==0 && !registry->mediaReady);
  patcher.disable(unclaimed);
  assert(native.stopped);
  resetImage();
 }
 failLock=failTimer=failCall=false;
 failLoop=argc==4;
 KernelPatcher patcher;
 assert(install(patcher,original.size()) && "host IRQ registration");
 assert(patcher.enable && patcher.disable && patcher.bankReader && "host class and bank reader routes");
 assert(registry->hostRouted && registry->statePublished);
 assert((allocatedCall!=nullptr)==failLoop);
 auto scheduled=[] {return allocatedCall?allocatedCall->scheduled:loop.source->scheduled;};
 auto armsCount=[] {return allocatedCall?allocatedCall->arms:loop.source->arms;};
 auto delay=[] {return allocatedCall?allocatedCall->ms:loop.source->ms;};
 auto fire=[] {if(allocatedCall)allocatedCall->fire();else loop.source->fire();};
 auto cancelledCallback=[] {
  assert(!((allocatedCall && allocatedCall->scheduled) || (loop.source && loop.source->scheduled)));
  if(allocatedCall)allocatedCall->callback(nullptr,nullptr);
  else loop.source->action(nullptr,loop.source);
 };
 jump(image+donorSymbols.at(ParentReader),reinterpret_cast<uintptr_t>(patcher.bankReader));
 jump(image+0x4b0c0,(uintptr_t)rcs);jump(image+0x4b116,(uintptr_t)ccs);jump(image+0x4b16c,(uintptr_t)bcs);jump(image+0x4b1c2,(uintptr_t)guc);
 jump(image+0x2da26,(uintptr_t)wake);
 static uint64_t cookie=42;auto ptr=&cookie;memcpy(image+0xc8200,&ptr,8);
 assert(!memcmp(image+0xbeb98,"\3\0\0\0\4\0\0\0\17\0\0\0\20\0\0\0\11\0\0\0\12\0\0\0",24));
 alignas(8)uint8_t owner[0x1310]={},bridge[0x900]={};
 *reinterpret_cast<void **>(bridge+0x10)=owner;bridge[0x8a8]=1;
 for(unsigned n=0;n<46;++n){*reinterpret_cast<void **>(bridge+0xc8+n*32)=(void *)hit;*reinterpret_cast<uintptr_t *>(bridge+0xd8+n*32)=n;}
 auto process=reinterpret_cast<void (*)(void *)>(image+0x4b414);
 auto start=[&](Hardware &hw,unsigned media=5){
  *reinterpret_cast<uint64_t *>(owner+0x1300)=media==1?0x2f:media==4?0x37:0x3f;
  active=&hw;*reinterpret_cast<void **>(owner+0x1240)=&hw;xelpIRQState={};patcher.enable(bridge);assert(registry->mediaReady);};
 auto stop=[&](){patcher.disable(bridge);assert(!registry->mediaReady && !scheduled() && refs[reinterpret_cast<OSObject *>(bridge)]==0);};
 for(unsigned mask:{0U,1U,4U,5U,0x80000000U,0x80000005U}) {
  Hardware hw;start(hw);hw.bank=mask;hw.bank0=0x2008011;
  process(bridge);checkHits(expect(mask)|Bank0Events,"synchronous peer and bank 0 dispatch");assert(!hw.locked && !hw.latch && hw.acks==hw.choices.size());
  assert(hw.order==std::vector<unsigned>({0,1,2,3,4}));
  hw.bank=mask;process(bridge);checkHits(expect(mask),"synchronous media dispatch");assert(!xelpIRQState.pending);stop();
 }
 // Delayed DATA_VALID retains the preexisting positive input.
 {Hardware hw;start(hw);hw.bank=4;hw.delay[1]=12;process(bridge);checkHits(expect(4),"identity inside synchronous poll window");assert(hw.reads==13 && !xelpIRQState.pending);stop();}
 // Either engine times out: preserve the acquired peer, unlock the bank,
 // quarantine just the unresolved source and retain its notification for retry.
 for(unsigned failed:{0U,1U,2U}) {
  Hardware hw;start(hw);hw.bank=0x80000005U;hw.bank0=0x2008011;hw.delay[failed]=~0U;
  hw.mask[0]=0x5a5a0000;hw.mask[1]=0xa5a50000;hw.mask[2]=0x12340000;
  process(bridge);checkHits(expect(0x80000005U^bank1SelectorBits[failed])|Bank0Events,"timeout preserves other consumers");
  assert(xelpIRQState.pending==bank1SelectorBits[failed] && "unresolved selector must retain a retry obligation");
  assert(xelpIRQState.timeouts==1 && hw.reads<=103 && !hw.locked);
  assert(hw.mask[failed]==((failed==2?0x12340000U:failed==1?0xa5a50000U:0x5a5a0000U)|0xffff) &&
         "quarantine masks the unresolved engine");
  assert(!hw.pending() && scheduled() && "the delayed identity must have a scheduled retry");
  // Unrelated render traffic cannot postpone an already armed retry.
  const auto arms=armsCount();
  for(unsigned i=0;i<100;++i){hw.bank0=0x2008011;process(bridge);checkHits(Bank0Events,"bank 0 traffic while retry is armed");}
  assert(armsCount()==arms);
  // A stuck producer reasserts but cannot storm the parent line.
  hw.bank|=bank1SelectorBits[failed];assert(!hw.pending());
  for(unsigned i=0;i<10;++i){auto before=hw.reads;fire();assert(hw.reads-before<=100 && hw.wake==0 && !hw.pending() && delay()<=100);checkHits(0,"no acquired event");}
  assert(delay()==100 && xelpIRQState.pending);
  hw.delay[failed]=0;fire();checkHits(expect(bank1SelectorBits[failed]),"retry delivers acquired identity");
  assert(!xelpIRQState.pending && !scheduled() && xelpIRQState.resolved==1 && !(hw.mask[failed]&0xffff));
  stop();
 }
 // Native getGPUInfo enumeration (also replayed by adlp_video_route_native)
 // publishes types3/4/5 as 0x2f/0x37/0x3f for physical media masks1/4/5.
 // A foreign identity from an absent engine must never notify that consumer.
 for(unsigned media:{1U,4U}) {
  Hardware hw;start(hw,media);hw.bank=media;
  hw.stale.push_back(media==1?0x80210111U:0x80010111U);
  process(bridge);checkHits(expect(media),"absent engine cannot notify");assert(xelpIRQState.unknown==1 && !xelpIRQState.pending);stop();
 }
 // All pending engines can fail together, then recover independently.
 {Hardware hw;start(hw);hw.bank=0x80000005U;for(auto &d:hw.delay)d=~0U;
  process(bridge);checkHits(0,"no acquired event");assert(xelpIRQState.pending==0x80000005U && hw.reads<=303 && !hw.pending());
  hw.delay[1]=0;fire();checkHits(expect(4),"retry only delivers recovered VCS2");assert(xelpIRQState.pending==0x80000001U);
  hw.delay[0]=hw.delay[2]=0;fire();checkHits(expect(0x80000001U),"remaining engines recover independently");assert(!xelpIRQState.pending);stop();}
 // A nonadvancing clock still has a read bound. An empty matching identity
 // releases quarantine without inventing any native notification.
 {Hardware hw;start(hw);hw.tick=0;hw.bank=4;hw.delay[1]=~0U;process(bridge);assert(hw.reads==4096);checkHits(0,"no acquired event");
  hw.delay[1]=0;hw.intr[1]=0;fire();checkHits(0,"no acquired event");assert(!xelpIRQState.pending);stop();}
 // Stale peer and VECS identities are routed by actual identity, once, before
 // reselecting the original source. Unknown class/instance never dispatches.
 for(uint32_t stale:{0x80210111U,0x80020111U,0x80030111U,0x80310111U}) {
  Hardware hw;start(hw);hw.bank=0x80000005U;hw.stale.push_back(stale);process(bridge);
  checkHits(expect(0x80000005U),"foreign identity reaches its real consumer");assert(xelpIRQState.foreign==1 && !xelpIRQState.pending && !hw.latch);stop();
 }
 // Four foreign identities bound the drain and become a visible obligation.
 {Hardware hw;start(hw);hw.bank=1;for(unsigned i=0;i<4;++i)hw.stale.push_back(0x80030001U);
  process(bridge);checkHits(0,"no acquired event");assert(xelpIRQState.pending==1 && xelpIRQState.unknown==4 && hw.reads==4);
  fire();checkHits(expect(1),"bounded foreign drain retains retry");assert(!xelpIRQState.pending);stop();}
 // Stopping retires an unresolved identity. Reconnecting the same bridge
 // may then acquire a new late VCS2 identity and delivers it exactly once.
 {Hardware hw;start(hw);hw.bank=4;hw.delay[1]=~0U;process(bridge);checkHits(0,"old bridge times out");
  stop();
  assert(xelpIRQState.retired==1 && !xelpIRQState.pending);
  const auto stoppedReads=hw.reads,stoppedArms=armsCount();
  cancelledCallback();
  checkHits(0,"cancelled callback after stop");
  assert(hw.reads==stoppedReads && armsCount()==stoppedArms && !hw.wake);
  hw.stopped=false;
  patcher.enable(bridge);
  hw.bank=4;process(bridge);checkHits(0,"reconnected bridge times out");
  assert(xelpIRQState.pending==4 && scheduled() && "reconnected bridge must schedule retry");
  hw.delay[1]=0;fire();
  checkHits(expect(4),"delayed notification after reconnect");
  assert(!xelpIRQState.pending && !scheduled());
  process(bridge);checkHits(0,"no repeat delivery after reconnect");
  stop();}
 // Forcewake can be in progress on the private loop when class-disable
 // closes admission. Synchronous cancellation joins that callback. Donor processInterrupts
 // still sees bridge+0x8a8 set until the outer disable completes.
 {Hardware hw;start(hw);hw.bank=4;hw.delay[1]=~0U;process(bridge);checkHits(0,"no acquired event");
  const auto reads=hw.reads,arms=armsCount();
  std::promise<void> inWake,allowReturn;
  auto release=allowReturn.get_future();
  duringWake=[&]{inWake.set_value();release.wait();};
  beforeJoin=[&]{allowReturn.set_value();};
  duringNativeDisable=[&]{
   assert(!xelpIRQBridge && !hw.wake);
   checkHits(0,"retry returning from forcewake after stop");
   hw.bank0=0x2008011;hw.bank=1;
   process(bridge);checkHits(Bank0Events,"late IRQ during native disable delivers only bank 0");
   assert(hw.bank==1 && !xelpIRQState.pending);
  };
  auto worker=std::async(std::launch::async,[&]{fire();});
  inWake.get_future().wait();
  hw.delay[1]=0;
  stop();worker.get();
  assert(hw.reads==reads && armsCount()==arms && !xelpIRQArmed);
  assert(xelpIRQState.retired==1 && xelpIRQState.resolved==0);
  duringWake={};beforeJoin={};duringNativeDisable={};
 }
 // An identity already acquired before stop still belongs to the
 // callback. Its native delivery must finish before native class-disable.
 {Hardware hw;start(hw);hw.bank=4;hw.delay[1]=~0U;process(bridge);checkHits(0,"identity delayed before stop");
  hw.delay[1]=0;
  std::promise<void> enteredDispatch,allowDispatch;
  auto release=allowDispatch.get_future();
  bool first=true;
  duringNotify=[&]{
   if(first){first=false;enteredDispatch.set_value();release.wait();}
  };
  beforeJoin=[&]{allowDispatch.set_value();};
  duringNativeDisable=[&]{
   assert(!hw.wake);
   checkHits(expect(4),"acquired retry finishes before native disable");
  };
  auto worker=std::async(std::launch::async,[&]{fire();});
  enteredDispatch.get_future().wait();
  stop();worker.get();
  assert(xelpIRQState.retired==0 && xelpIRQState.resolved==1);
  duringNotify={};beforeJoin={};duringNativeDisable={};
 }
 printf("Checked donor dispatch and modeled retry lifecycle (%s)\n",failLoop?"thread call":"workloop");
}
