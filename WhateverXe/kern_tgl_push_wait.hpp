// Backpressure for the fixed TGL scheduler's 512-entry per-stamp software queue.
// Native owns enqueue, reference counts, notification and every stamp write.
#ifndef kern_tgl_push_wait_hpp
#define kern_tgl_push_wait_hpp
#include <stdint.h>
#include <stddef.h>
namespace TGLPushWait {
constexpr uint32_t Slots=512, NativeSleeps=25000;
using NoFaultCopy=uint64_t (*)(uint64_t,uint64_t,uint64_t);
// Import stubs and GOT slots may live in a KC region outside this kext.
// Keep their reads bounded, canonical and nofault; no MMIO or driver calls.
inline bool kernelRead(NoFaultCopy copy,uintptr_t address,void *output,size_t size) {
 if(!copy||!size||size>8||(address>>47)!=0x1FFFF||address>UINTPTR_MAX-(size-1))return false;
 return copy(address,reinterpret_cast<uintptr_t>(output),size)==size;
}
struct Snapshot {
 uintptr_t queue{},stamps{},streamer{},owner{},task{},state{};
 uint64_t retired{},pushed{},head{};
 uint32_t index{},own{},dependency{},target{},observed{},flags{};
 bool dependent{};
};
// Memory and the native getStamps leaf are boundaries; the same layout reader
// is exercised by CPU fixtures with an address-space adapter.
template<class Memory> bool capture(Memory &m,uintptr_t scheduler,uintptr_t context,Snapshot &s) {
 uintptr_t state{},owner{},task{},streamOwner{},streamScheduler{};int32_t index{};uint8_t engine{};
 if(!m.read(context+0xB8,state)||!m.read(state+0x20,index)||index<0||index>=64 ||
    !m.read(scheduler+0x10,owner)||!m.read(owner+0x150,task)||
    !m.read(scheduler+0xAA0+uintptr_t(index)*8,s.queue)||
    !m.read(context+0x6C,engine)||engine>=5||
    !m.read(scheduler+0xCA0+uintptr_t(engine)*8,s.streamer)||
    !m.read(s.streamer+0x10,streamOwner)||streamOwner!=owner||
    !m.read(s.streamer+0x20,streamScheduler)||streamScheduler!=scheduler) return false;
 s.index=uint32_t(index);s.owner=owner;s.task=task;s.state=state;s.stamps=m.getStamps(task);
 if(!s.stamps||!m.read(s.queue+0x4000,s.retired)||!m.read(s.queue+0x4048,s.pushed)||
    s.retired>=Slots||s.pushed>=Slots||!m.read(s.stamps+uintptr_t(index)*64,s.own))return false;
 const uintptr_t wait=s.streamer+0x1400+uintptr_t(index)*32;
 if(!m.read(wait,s.head)||!m.read(wait+8,s.flags)||!m.read(wait+12,s.target))return false;
 s.dependency=s.flags&0xFFFF;
 s.dependent=s.head&&(s.flags&0x10000)&&s.dependency<64;
 if(s.dependent) {
  uintptr_t head{};uint32_t flags{},target{};
  if(!m.read(s.stamps+uintptr_t(s.dependency)*64,s.observed)||
     !m.read(wait,head)||!m.read(wait+8,flags)||!m.read(wait+12,target))return false;
  // Interrupts can replace a wait record during observation. Do not interpret
  // a mixed record as progress or retain its dependency across that change.
  s.dependent=head==s.head&&flags==s.flags&&target==s.target;
 }
 return true;
}
inline bool full(const Snapshot&s){return ((s.pushed+1)&(Slots-1))==s.retired;}
inline bool forward(uint32_t before,uint32_t after){return int32_t(after-before)>0;}
inline bool reached(uint32_t value,uint32_t target){return int32_t(value-target)>=0;}
enum Progress:uint32_t {Own=1,Dependency=2,Retired=4};
inline uint32_t progress(const Snapshot&a,const Snapshot&b) {
 uint32_t mask=forward(a.own,b.own)?Own:0;
 if(a.retired!=b.retired)mask|=Retired;
 if(a.dependent&&b.dependent&&a.head==b.head&&a.flags==b.flags&&a.target==b.target&&
    !reached(a.observed,a.target)&&forward(a.observed,b.observed))mask|=Dependency;
 return mask;
}
enum class Decision:uint8_t {Native,NoProgress};
struct Result {Decision decision{Decision::Native};uint32_t sleeps{},ownProgress{},dependencyProgress{},retiredProgress{};bool waited{},delegated{};Snapshot first{},last{};};
// Match the native retry allowance (including scheduling delay), rather than
// shorten its 25,000 sleeps to a stricter wall-clock 2.5-second deadline.
// The caller invokes native push exactly once on Native, and returns false on
// NoProgress. It never returns true without native enqueue/notify succeeding.
template<class Ops> Result wait(Ops &ops) {
 Result r;
 if(!ops.sample(r.first)){r.delegated=true;return r;}
 r.last=r.first;
 if(!full(r.last))return r;
 r.waited=true;uint32_t remaining=NativeSleeps;
 for(;;) {
  ops.sleep();++r.sleeps;
  Snapshot next{};
  if(!ops.sample(next)||next.queue!=r.first.queue||next.stamps!=r.first.stamps||
     next.streamer!=r.first.streamer||next.index!=r.first.index||next.owner!=r.first.owner||
     next.task!=r.first.task||next.state!=r.first.state) {r.delegated=true;return r;}
  if(!full(next)){r.last=next;return r;}
  const uint32_t changed=progress(r.last,next);
  if(changed&Retired)++r.retiredProgress;
  if(changed&Own)++r.ownProgress;
  if(changed&Dependency)++r.dependencyProgress;
  r.last=next;
  if(changed)remaining=NativeSleeps;
  else if(!--remaining){r.decision=Decision::NoProgress;return r;}
 }
}
}
#endif
