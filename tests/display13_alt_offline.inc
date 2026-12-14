// The fixed TGL donor calls disableDisplay from offline setDisplayMode.
// Keep the real plane writes, TRANS_CONF polling loop, port HAL, clock
// dispatch and free-time PG/Mode decisions. Model the electrical responses,
// not completion at entry. The intervening remap and retirement are inputs.
namespace offline {
unsigned pending,reads,sleeps,stage,portStatus,depth;
uint64_t canary;
void next(unsigned from){assert(stage==from);++stage;}
void lock(void*){assert(depth<2);++depth;}
void unlock(void*){assert(depth);--depth;}
void sleep(unsigned ms){assert(ms==2 && stage==4 && reads==sleeps+1);++sleeps;}
void delay(unsigned us){assert(us==8);assert(stage==7 || stage==8);}
void leaf(){}
void vbl(void *ctl,void *fb,void *path,bool enable,bool){
 assert(ctl==fixture->ctl && fb==fixture->fb && path==fixture->path && !enable);
 next(2);
}
unsigned read(void *access,uint64_t r){
 assert(access==fixture->access);
 if(r==0x71008){
  assert(stage==4 && reads==sleeps);
  if(++reads>pending)reg(r)&=~0x40000000U;
 }else if(r==0x61400){
  assert(reads==(pending==20?20:pending+1) && sleeps==pending);
 }else assert(r==0x7119c || r==0x7169c);
 return reg(r);
}
void write(void *access,uint64_t r,unsigned v){
 assert(access==fixture->access && depth);
 switch(r){
  case 0x71180:next(0);assert(!v);break;
  case 0x71680:next(1);assert(!v);break;
  case 0x71008:next(3);assert(v==0x24);v=0x40000000;break;
  case 0x61400:next(4);assert(v==0x02030002);break;
  case 0x46144:
   next(5);
   assert(!v && XE::display13DeferClock(access,r,v,uintptr_t(__builtin_return_address(0))));
   assert(display13DeferredClocks[1].pending && !display13DeferredClocks[0].pending);
   return;
  default:assert(false);
 }
 reg(r)=v;
}
void *lookup(void *p){return p==fixture->port?fixture->path:nullptr;}
OSObject *portByDDI(unsigned d){return d==ddi?getPort(d):nullptr;}
unsigned readBuffer(void *port,unsigned r){
 assert(port==fixture->port && r==0x64000+256*ddi && !locked);return reg(r);
}
void writeBuffer(void *port,unsigned r,unsigned v){
 next(6);assert(v==(readBuffer(port,r)&0x7fffffff) && reg(0x46144)==(ddi+3)<<28);
 reg(r)=v|0x80;
}
void transport(void *path,bool enable){
 next(7);assert(path==fixture->path && !enable && !locked);
 reg(0x61540)&=0x7fffffff;
}
unsigned disable(void *port){
 assert(port==fixture->port && depth==1);
 portStatus=XE::wrapDisplay13DisablePort(port);
 assert(stage==8 && portStatus==(pending==20?kIOReturnNotReady:0));
 return portStatus;
}
void clocks(void *ctl,void *port,void *other){
 next(8);assert(ctl==fixture->ctl && port==fixture->port && !other);
 assert(display13DeferredClocks[1].pending==(pending==20));
 XE::wrapDisplay13TCDisableClocks(ctl,port,other);
}
void putPG(void *power,unsigned pg){
 next(9);assert(power==display13FBPower.power && pg==3);
 Display13FBPowerIO io{&mapping};
 assert(display13FBPower.bridge.putPG(io,pg).status==Display13Power::Status::Complete);
}
void powerScope(void *power,unsigned pg,bool acquire){
 auto &c=display13FBPower;Display13FBPowerIO io{&mapping};
 assert(power==c.power && pg==3);
 auto result=acquire?c.bridge.getPG(io,pg):c.bridge.putPG(io,pg);
 assert(result.status==Display13Power::Status::Complete);
}
void getPortPG(void *p,unsigned pg){powerScope(p,pg,true);}
void putPortPG(void *p,unsigned pg){powerScope(p,pg,false);}
void reset(void *p){
 next(10);assert(!locked && p==fixture->port && field<unsigned>(p,0x550)==3);
 assert(!reg(ackPLL) && !display13FBPower.bridge.nativeDDIRefs(ddi));
 assert((reg(0x45444)&(2U<<(2*ddi))) && (reg(0x64000+256*ddi)&64));
}
void detach(void *fb,void *path){
 next(11);assert(fb==fixture->fb && path==fixture->path && !field<void*>(path,0x3648));
}
void remove(void *fb,void *path){
 next(12);assert(fb==fixture->fb && path==fixture->path);
 put(fb,0x4a00,0U);put(fb,0x4a08,uintptr_t(0));
}
void routes(){
 unsigned stub=0x300200;
 auto call=[&](unsigned at,uintptr_t fn){redirect(at,stub,fn);stub+=32;};
 // Supply virtual targets without replacing the RAM object's size word.
 auto dispatch=[&](unsigned at,unsigned slot,uintptr_t fn){
  assert(image[at]==0xff && image[at+1]==0x90 && field<unsigned>(image,at+2)==slot);
  bytes(at,{0xe8,0,0,0,0,0x90});call(at,fn);
 };
 // Omit display manager and persistence as in the first-mode replay.
 memcpy(image+0x31009,donor.data()+0x31009,18);
 bytes(0x30f34,{0xe9});put(image,0x30f35,0x30fbb-0x30f39);
 bytes(0x30f84,{0xe9});put(image,0x30f85,0x30fe2-0x30f89);
 put(image,0xc80a8,&canary);
 // Audio, HDCP, VRR, flip IRQ, packets, DSC, scaler, FEC and trigger leaves.
 for(auto at:{0x4d4e2,0x4d4ea,0x4d5a3,0x4d5ed,0x4d95a,0x4d99c,0x4d9aa,
              0x4db58,0x4db64,0x4db6c,0x4dba2,0x1efa,0x1f26,0x1f2f,
              0x68ac9,0x68b3f,0x68b52,0x68b5a})call(at,uintptr_t(leaf));
 for(auto at:{0x4d506,0x1e6b})call(at,uintptr_t(lock));
 for(auto at:{0x4dbd8,0x1eb4})call(at,uintptr_t(unlock));
 for(auto at:{0x4d76f,0x4d932,0x1ee8,0x1f14})call(at,uintptr_t(read));
 for(auto at:{0x4dbac,0x5fc99})call(at,uintptr_t(delay));
 call(0x4d5d4,uintptr_t(vbl));call(0x4d77f,uintptr_t(sleep));
 bytes(0x1f4a,{0xc3}); // omit plane shadow bzero
 dispatch(0x4db99,0x130,uintptr_t(disable));
 call(0x5fc73,uintptr_t(readBuffer));call(0x5fc8f,uintptr_t(writeBuffer));
 bytes(0x5fca8,{0xe8,0,0,0,0,0x90});put(image,0x5fca9,0x1b456-0x5fcad);
 call(0x1b466,uintptr_t(lookup));call(0x1b4ba,uintptr_t(transport));
 jump(0x6dae6,uintptr_t(clocks));
 call(0x6a59d,uintptr_t(portByDDI));call(0x6a5dc,uintptr_t(getPortPG));call(0x6a630,uintptr_t(putPortPG));
 call(0x68bb3,uintptr_t(putPG));dispatch(0x68c0f,0x138,patcher.routes.at(0x5fcb8));
 dispatch(0x1b507,0x120,uintptr_t(reset));
 call(0x68c2d,uintptr_t(detach));call(0x68c38,uintptr_t(remove));
 bytes(0x68c60,{0xc3}); // omit slice evaluation
}
void run(Fixture &f,Display13TC::Port phy,unsigned busyReads,bool added){
 auto &c=display13FBPower;auto &b=c.bridge;auto &mode=c.tcMode[phy.tc];
 Display13FBPowerIO io{&mapping};using Display13Power::Status;
 // Model the new FB bindings after opening the panel and waking the
 // displays. Mode and its power leases survive the external pipe change.
 Fixture panel(0,0,0);panel.attach();
 put(panel.fb,0,unsigned(sizeof(panel.fb)));put(panel.path,0,unsigned(sizeof(panel.path)));
 put(panel.plane,0,unsigned(sizeof(panel.plane)));
 put(panel.fb,0x4a40,f.access+0);put(panel.plane,0x90,f.access+0);
 put(f.ctl,0xd60,panel.fb+0);put(panel.fb,0x1d0,f.ctl+0);panel.fb[0x1e0]=1;
 put(f.ctl,0xf58,panel.plane+0);put(f.ctl,0xf58+5*8,f.plane+0);
 put(f.path,0x3640,1U);put(f.plane,0x78,1U);put(f.plane,0x7c,5U);
 put(f.plane,0x98,0x71180U);put(f.plane,0xb8,0x7119cU);
 put(f.plane,0xa0,0x7127cU);put(f.plane,0xa4,0x7117cU);
 put(f.path,0x154,0x80000024U);put(f.path,0x128,(ddi+3)<<28);
 put(panel.port,0,unsigned(sizeof(panel.port)));put(panel.port,0x548,f.platform+0x20);
 put(panel.port,0x578,f.access+0);put(panel.port,0x590,0x64000U);
 if(added){
  assert(reg(0x45454)==3 && reg(0x45444)==3 && reg(0x60400)==0x8a010102);
  assert(b.begin(io,0,board.selected()).status==Status::Complete);
  assert(b.adoptBootPath(uintptr_t(panel.path),0,0).status==Status::Complete);
  assert(Display13Power::publishObject(b,c.power,0x80,f.ctl,sizeof(f.ctl)));
  // Supply state (even) bits for RAM ACKs, never driver requests.
  reg(0x44470)=1U<<(16+phy.tc);reg(0x45444)|=1U<<(2*ddi);
  assert(!XE::wrapDisplay13TCMode(getPort(ddi),3) && !mode.inheritedAlt);
  reg(phy.pll)=0xcc000000;reg(phy.clock)=0x80000000;
  reg(0x45454)|=1U<<(2*ddi);
  Display13FBTCIO tc{getPort(ddi),phy.tc};assert(tc.linkPower(true));
 }else{
  assert(b.forgetBootPath(uintptr_t(f.path)) && b.putPG(io,1).status==Status::Complete);
  assert(b.getPG(io,1).status==Status::Complete);
  reg(0x45454)|=1;reg(0x45444)|=1;
  assert(b.getDDI(io,0).status==Status::Complete);
 }
 assert(b.getPG(io,3).status==Status::Complete);
 c.pipe[1].memoryFramebuffer=(IOService*)f.fb;c.pipe[0].memoryFramebuffer=(IOService*)panel.fb;

 reg(0x64000)=0x80;
 assert(c.mainLink[0].begin(io,b,uintptr_t(panel.port),0).status==Status::Complete);
 reg(0x64000)=0x80000002;reg(0x60400)=0x8a010102;reg(0x46140)=0x10000000;
 reg(0x70180)=0x94000008;reg(0x7019c)=0x200000;reg(0x68180)=0x80000000;
 reg(0x71008)=0xc0000000;reg(0x61400)=0x82030002|((ddi+1)<<27);
 reg(0x61540)=0x80040300;reg(0x46144)=(ddi+3)<<28;reg(phy.buffer)=0x80203642;
 reg(0x71180)=0x94000008;reg(0x71680)=0x80000000;
 assert(b.outputHeld(io,0,0) && b.outputHeld(io,ddi,1));
 auto inner=panel.objects();inner.controller=f.objects().controller;
 auto checkBinding=[&](const TGLFBBinding::Objects &objects,unsigned pipe,unsigned port){
  const auto binding=TGLFBBinding::inspect(objects,f.platform,board,true);
  assert(binding.status==TGLFBBinding::Status::Complete && binding.pipe==pipe && binding.ddi==port);
 };
 checkBinding(inner,0,0);checkBinding(f.objects(),1,ddi);
 routes();uintptr_t vt[64]{};vt[0x130/8]=uintptr_t(write);put(f.access,0,vt+0);
 state.orgDisplay13DisablePort=uintptr_t(image+0x5fc56);
 state.orgAltSetDisplay=uintptr_t(image+0x30f10);
 state.orgTGLPathLookup=uintptr_t(lookup);state.tglPortByDDI=uintptr_t(portByDDI);
 state.display13TCBaseMode=uintptr_t(image+0x1b4c8);
 // AGDCPortEnable can retain an additional coarse PG3 until after
 // free. Exercise both histories without assigning a timer to this call.
 auto portEnable=reinterpret_cast<unsigned(*)(void*,unsigned*)>(image+0x6a57c);
 unsigned request[]={ddi+1,0,1};
 const bool extra=busyReads==5 || busyReads==19;
 if(extra)assert(!portEnable(f.ctl,request));
 pending=busyReads;stage=reads=sleeps=depth=0;ackPLL=phy.pll;requestsAtPLL=~0U;
 // The observed offline request precedes Mode 0. Supply the connection
 // result, not an early probe that would mark disconnectPending.
 reg(0x44470)=0;f.fb[0x1e0]=0;put(f.port,0x554,0U);put(f.fb,0x4250,0x80007000U);
 auto display=added?reinterpret_cast<decltype(&XE::wrapAltSetDisplay)>(image+0x30f10):XE::wrapAltSetDisplay;
 assert(!display(f.fb,0x80007000,0) && !stage);
 assert(!display(f.fb,0x100,0) && stage==9 && !depth);
 assert(!display(f.fb,0x100,0) && stage==9);
 assert(field<unsigned>(f.path,0x3644)==1 && field<unsigned>(f.fb,0x4250)==0x100);
 assert(!reg(0x71180) && !reg(0x71680) && reg(0x61540)==0x40300);
 assert(mode.inheritedAlt==!added && !mode.disconnectPending && mode.auxLease.owner);
 if(pending==20){
  assert(display13DeferredClocks[1].pending && reg(0x46144)==(ddi+3)<<28);
  assert(reg(phy.pll)==0xcc000000 && b.nativeDDIRefs(ddi)==1);
  assert(XE::wrapDisplay13TCMode(getPort(ddi),0)!=0 && mode.disconnectPending);
  display13DeferredClocks[1]={};
 }else{
  assert(!display13DeferredClocks[1].pending && !reg(0x46144));
  assert(!reg(phy.pll) && !b.nativeDDIRefs(ddi) && reg(phy.buffer)==0x2036c2);
  // Resume at the native free body after the separate retirement contract.
  reinterpret_cast<void(*)(void*,void*)>(image+0x68aae)(f.fb,f.path);
  assert(stage==13 && !depth && !mode.auxLease.owner && !mode.accessLease.owner);
  assert(!refs[f.port] && reg(phy.buffer)==0x203682 && !field<unsigned>(f.port,0x550));
  assert(!b.nativeAUXRefs(ddi) && !b.state.refs[11+2*phy.tc] && !b.state.refs[12+2*phy.tc]);
 }
 assert(!locked && b.outputHeld(io,0,0) && c.mainLink[0].owner==uintptr_t(panel.port));
 assert(Display13Power::held(io,b.state,Display13Power::auxDomain(0)));
 // State ACKs need not fall with a request. Check only driver bits.
 const unsigned requests=2U|((pending==20?2U:0U)<<(2*ddi));
 assert((reg(0x45454)&0xaaaa)==requests && (reg(0x45444)&0xaaaa)==requests);
 assert(requestsAtPLL==(pending==20?~0U:requests));
 checkBinding(inner,0,0);
 assert(reg(0x70008)==0xc0000000 && reg(0x60400)==0x8a010102 && reg(0x46140)==0x10000000);
 assert(reg(0x70180)==0x94000008 && reg(0x7019c)==0x200000 && reg(0x68180)==0x80000000);
 assert(Display13FBMemory::singlePath<void*>(panel.fb)==panel.path && panel.fb[0x1e0]);
 if(pending!=20){
  assert(b.pgRefs[2]==unsigned(extra));
  // A later panel request reaches the hwSetMode comparison, not
  // the initial receiver check. Require the retained RGB MSA write.
  alignas(8) uint8_t timing[0xa0]{};put(timing,0x88,uint16_t(1));
  auto params=reinterpret_cast<unsigned*>(panel.path+0x128);
  params[1]=0x8a010102;params[3]=1;params[12]=0xe0;
  reg(0x70030)=0;reg(0x60410)=1;
  scenario=Good;
  auto compareMode=reinterpret_cast<decltype(&XE::wrapBootModeCompare)>(image+0x695a3);
  assert(!XE::altModeRejected(panel.fb));
  assert(!compareMode(f.ctl,panel.fb,panel.path,params,timing,nullptr));
  assert(!(params[12]&0xe0) && reg(0x60410)==0x21 && params[3]==0x21);
  if(extra){
   request[2]=0;assert(!portEnable(f.ctl,request));
   assert(!b.pgRefs[2] && b.outputHeld(io,0,0) && Display13Power::held(io,b.state,Display13Power::auxDomain(0)));
  }
 }
 // A rolled-back timeout on a fresh AUX request must stay local
 // after either kind of teardown. Keep the panel and its leases live.
 if(pending==4 || pending==5){
  const auto elapsed=reg(0x70040);
  reg(0x44470)=1U<<(16+phy.tc);
  if(pending==4)reg(0x45444)&=~(1U<<(2*ddi));
  else reg(phy.phyRegister(0x236c))=0;
  assert(XE::wrapDisplay13TCMode(getPort(ddi),3)!=0);
  assert(reg(0x70040)-elapsed==(pending==4?500000U:1000U));
  assert(!b.state.faulted && b.outputHeld(io,0,0) && (reg(0x45444)&0xaaaa)==2);
  assert(!XE::wrapDisplay13TCMode(getPort(ddi),0) && !refs[f.port]);
  assert(!(b.state.borrowed&(Display13Power::ddiDomain(ddi)|Display13Power::auxDomain(ddi))));
  assert(Display13Power::held(io,b.state,Display13Power::auxDomain(0)));
 }
 printf("offline DDI%u added=%d pending=%u sleeps=%u port=%x PLL=%x requests=%x/%x A retained\n",
        ddi,added,pending,sleeps,portStatus,reg(phy.pll),reg(0x45454)&0xaaaa,reg(0x45444)&0xaaaa);
 ackPLL=0;
}
}
