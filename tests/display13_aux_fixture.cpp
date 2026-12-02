// Uses display13_sst_fixture's real binding/bridge setup. Only the transport
// completion and kernel imports are mocked; optional native callers execute
// their original get/put, retry, buffer-copy and result paths.
bool failGet=false,failPut=false,failCommand=false;unsigned auxCalls=0,auxResult=0;
bool disconnectDuringCommand=false,loseTCIdentity=false;
void getAux(void *power,unsigned ddi){
 assert(!locked&&power==display13FBPower.power);auto &c=display13FBPower;Display13FBPowerIO io{c.map};
 if(failGet)c.map->drop=0x45444;
 auto r=c.bridge.getAUX(io,ddi);c.map->drop=0;
 if(r.status!=Display13Power::Status::Complete)c.bridge.state.faulted=true;
}
void putAux(void *power,unsigned ddi){
 assert(!locked&&power==display13FBPower.power);auto &c=display13FBPower;Display13FBPowerIO io{c.map};
 if(failPut)c.map->drop=0x45444;
 auto r=c.bridge.putAUX(io,ddi);c.map->drop=0;
 if(r.status!=Display13Power::Status::Complete)c.bridge.state.faulted=true;
}
unsigned auxTransport(void *port,unsigned,uint32_t *packet,unsigned,bool){
 assert(!locked);++auxCalls;auto &c=display13FBPower;Display13FBPowerIO io{c.map};
 const auto ddi=Display13FBMemory::field<unsigned>(port,0x120);
 assert(c.bridge.auxBusy()&&c.bridge.auxHeld(io,ddi));
 const auto writes=c.map->writes.size();
 assert(c.bridge.suspend(io).status==Display13Power::Status::NotReady&&c.map->writes.size()==writes);
 assert(c.bridge.putAUX(io,ddi).status==Display13Power::Status::Unbalanced&&c.map->writes.size()==writes);
 // Nested peer-native transactions preserve the active command's scope.
 assert(c.bridge.getAUX(io,ddi).status==Display13Power::Status::Complete);
 assert(c.bridge.putAUX(io,ddi).status==Display13Power::Status::Complete&&c.bridge.auxBusy());
 packet[0]=0;packet[1]=0x12345678;
 if(failCommand)c.map->regs[0x45444]=0;
 if(disconnectDuringCommand)tcConnected=false;
 if(loseTCIdentity)tcOwned=false;
 return auxResult;
}
unsigned syntheticFront(void *port,unsigned,void *data,unsigned){
 auto &c=display13FBPower;const auto ddi=Display13FBMemory::field<unsigned>(port,0x120);uint32_t packet[5]{};
 getAux(c.power,ddi);auto r=XE::wrapDisplay13RunAUX(port,0,packet,4,false);putAux(c.power,ddi);
 if(!r)memcpy(data,packet+1,4);return r;
}
unsigned syntheticI2C(void *port,unsigned command,uint32_t *data,unsigned length,uint8_t){return syntheticFront(port,command,data,length);}
unsigned unsafeTransport(void*,unsigned,uint32_t *packet,unsigned,bool){++auxCalls;packet[0]=0;packet[1]=0x12345678;return 0;}
void waitAUX(unsigned){assert(!locked);}
void copyAUX(const void *src,void *dst,size_t bytes){memcpy(dst,src,bytes);}
void stackFail(){assert(false);}
void auxSetup(Fixture &f,Map &map,unsigned ddi,bool hdmi,unsigned mode,bool panel=false){
 setup(f,map,ddi,0,2,20,panel);auto &c=display13FBPower;state.display13FBAUXHooksReady=true;
 if(hdmi){state.adlnOutputWiring.dp=0;state.adlnOutputWiring.hdmi=3;state.adlnOutputWiring.ddc[0]=1;state.adlnOutputWiring.ddc[1]=2;
  assert(Display13FBTopology::apply(f.platform,sizeof(f.platform),f.donor,state.adlnOutputWiring));}
 state.display13AUXControllerSlot=reinterpret_cast<uintptr_t>(&c.controller);put(f.ctl,0xC30,c.lock);
 for(unsigned n=0;n<6;++n)put(f.port,0x594+4*n,0x64010U+0x100*ddi+4*n);
 put(f.port,0x550,mode);
 state.orgDisplay13ReadAUX=state.orgDisplay13WriteAUX=reinterpret_cast<uintptr_t>(syntheticFront);
 state.orgDisplay13I2CAUX=reinterpret_cast<uintptr_t>(syntheticI2C);state.orgDisplay13RunAUX=reinterpret_cast<uintptr_t>(auxTransport);
 failGet=failPut=failCommand=false;auxCalls=auxResult=0;
 disconnectDuringCommand=loseTCIdentity=false;
 // Probe must work after all DDI/pipe owners are gone.
 Display13FBPowerIO io{&map};assert(c.bridge.putDDI(io,ddi).status==Display13Power::Status::Complete);
 assert(c.bridge.putPG(io,1).status==Display13Power::Status::Complete);
 assert(!c.bridge.state.refs[0]);
}

uint8_t dpcd[0x701];
alignas(8) uint8_t listedMode[0xa0];
uintptr_t listedModeVtable[64];
uintptr_t *listedModeObject=listedModeVtable;
uintptr_t listedModeClass;
std::vector<unsigned> rateReads;
unsigned failRateRead=0;
bool moveRateSelection=false,unlockPLL=false;
unsigned readRateDPCD(void *port,unsigned address,void *out,unsigned length) {
 assert(!locked && address+length<=sizeof(dpcd));
 assert(address==0xff || address==0x100 || address==0x107 || address==0x700 ||
        address==0x115 || address==0x14 || address==0x1a);
 rateReads.push_back(address);
 if(address==failRateRead)return kIOReturnNotReady;
 memcpy(out,dpcd+address,length);
 if(address==0x14 || address==0x1a) {
  assert(objectRefs.count(port)==1);
  if(moveRateSelection)dpcd[0x115]=1;
  if(unlockPLL)display13FBPower.map->regs[0x46010]=0;
 }
 return 0;
}

bool KernelPatcher::routeMultiple(size_t index,RouteRequest *requests,size_t count,uintptr_t address,size_t size) {
 // Model the original continuations with the fixture's AUX leaves. Use each
 // requested replacement at the resolved donor entry, preserving its caller.
 const std::map<uintptr_t,uintptr_t> originals={
  {image+0x1cc72,reinterpret_cast<uintptr_t>(readRateDPCD)},
  {image+0x1ceb0,reinterpret_cast<uintptr_t>(syntheticFront)},
  {image+0x1d2b6,reinterpret_cast<uintptr_t>(syntheticI2C)},
  {image+0x61748,reinterpret_cast<uintptr_t>(auxTransport)}
 };
 for(size_t i=0;i<count;++i) {
  const auto &request=requests[i];
  const auto original=solveSymbol<uintptr_t>(index,request.symbol,address,size);
  request.original=originals.at(original);
  SavedRoute route{reinterpret_cast<uint8_t *>(original),{}};
  memcpy(route.bytes,route.entry,sizeof(route.bytes));
  installed.push_back(route);
  jump(route.entry,request.replacement);
 }
 return true;
}

KernelPatcher::~KernelPatcher() {
 for(auto route=installed.rbegin();route!=installed.rend();++route)
  memcpy(route->entry,route->bytes,sizeof(route->bytes));
}

void rateNativeLock(void *){assert(!locked);}
void *rateModeAt(void *,unsigned index){return index==0 ? &listedModeObject : nullptr;}
void *rateModeTiming(void *){return listedMode;}
void *rateModeCast(void *object,void *){return object;}
void *ratePort(unsigned ddi) {
 auto port=Display13FBMemory::field<void *>(currentPath,0x3648);
 assert(Display13FBMemory::field<unsigned>(port,0x120)==ddi);
 return port;
}
void checkCurrentRateCalls(uint8_t *image) {
 const auto base=reinterpret_cast<uintptr_t>(image);
 KernelPatcher patcher{base};
 Fixture f(0,0,0);Map map;auxSetup(f,map,0,false,0,true);
 // The wrapper must use the deployed call site, even with an E8 opcode intact.
 image[0x49fb3]^=1;
 assert(state.processDisplay13FramebufferAUX(patcher,0,base,0x400000));
 assert(!state.display13CurrentRateCallers[0] && state.display13CurrentRateCallers[1]==base+0x6aab8);
 image[0x49fb3]^=1;
}
void currentRatePaths(uint8_t *image) {
 checkCurrentRateCalls(image);
 const auto base=reinterpret_cast<uintptr_t>(image);
 jump(image+0x5e344,reinterpret_cast<uintptr_t>(nativeRead));
 jump(image+0x1b19c,reinterpret_cast<uintptr_t>(ratePort));
 put(image,0xc8050,&listedModeClass);
 for(unsigned at:{0x49dacU,0x4a1e2U})redirect(image,at,0x300100,reinterpret_cast<uintptr_t>(rateNativeLock));
 for(unsigned at:{0x32b7cU,0x32c64U})redirect(image,at,0x300120,reinterpret_cast<uintptr_t>(rateModeCast));
 redirect(image,0x49fff,0x300140,reinterpret_cast<uintptr_t>(nativeLog));
 const auto getMode=reinterpret_cast<unsigned (*)(void *,int *,int *)>(image+0x32a88);
 const auto getTiming=reinterpret_cast<void (*)(void *,void *,void *)>(image+0x49d46);
 const auto agdpRead=reinterpret_cast<unsigned (*)(void *,void *,void *)>(image+0x6aa3c);
 enum RateCase { MatchingHBR2, DifferentPLL, ChangedSelection, LostLock, External,
                 OlderEDP, DirectHBR, MissingEntry, Unrepresentable };
 for(unsigned ddi:{0U,1U})for(auto test:{MatchingHBR2,DifferentPLL,ChangedSelection,LostLock,External,
                                        OlderEDP,DirectHBR,MissingEntry,Unrepresentable}) {
  const bool panel=test!=External;
  Fixture f(0,0,ddi);Map map;auxSetup(f,map,ddi,false,ddi,panel);
  auto &c=display13FBPower;
  c.bridge.~NativeBridge();new(&c.bridge)Display13Power::NativeBridge;
  Display13FBBootIO io{&map};
  assert(c.bridge.begin(io,ddi,f.wiring.selected()).status==Display13Power::Status::Complete);
  c.bootPanel=panel;
  put(image,0x138ba8,c.controller);
  KernelPatcher patcher{base};
  assert(state.processDisplay13FramebufferAUX(patcher,0,base,0x400000));
  put(f.ctl,0xc40,c.access);put(f.port,0x554,2U);
  put(f.fb,0x1d0,f.ctl+0);put(f.fb,0x1e0,uint8_t(1));put(f.fb,0x44de,uint8_t(1));
  put(f.fb,0x3fd8,0U);put(f.fb,0x4a08,f.path+0);
  put(f.path,0x154,0x80000000U);put(f.path,0x32c0,f.plane+0);
  put(f.path,0x138,2199U<<16|1919U);put(f.path,0x144,1124U<<16|1079U);
  put(f.path,0x3648,f.port+0);
  map.regs[0x6f040]=1;map.regs[0x6f044]=4; // donor's eDP transcoder selector
  map.regs[0x60040]=1;map.regs[0x60044]=4;
  map.regs[0x60400]=0x82000006U|((ddi+1)<<27);
  map.regs[0x64000+0x100*ddi]=0x80000006;map.regs[0x60540]=0x80040300;
  map.regs[0x70008]=0xc0000000;map.regs[0x46140]=(ddi+1)<<28;
  map.regs[0x164280]=0;map.regs[0x46010]=0xcc000000;
  map.regs[0x164284]=337U|(16384U<<10); // 8100000 kHz DCO
  map.regs[0x164288]=(2U<<2)|((test==DifferentPLL || test==DirectHBR ? 2U : 1U)<<6);
  memset(dpcd,0,sizeof(dpcd));dpcd[0xff]=0x5a;
  dpcd[0x100]=test==DirectHBR ? 0x0a : 1;dpcd[0x101]=0x84;dpcd[0x103]=0x35;
  dpcd[0x700]=test==OlderEDP ? 2 : 3;
  const unsigned index=test==MatchingHBR2 && ddi==1 ? 5 : 2;
  dpcd[0x115]=index;
  dpcd[0x14]=0xbc;dpcd[0x15]=0x34; // HBR decoy when a different entry is selected
  dpcd[0x10+2*index]=0x78;dpcd[0x11+2*index]=0x69;
  moveRateSelection=test==ChangedSelection;unlockPLL=test==LostLock;failRateRead=test==MissingEntry ? 0x14 : 0;
  if(test==Unrepresentable) {
   // 216000 kHz is real but has no code in the donor's decoder.
   map.regs[0x164284]=270;map.regs[0x164288]=(2U<<2)|(2U<<6);
   dpcd[0x14]=0x30;dpcd[0x15]=0x2a;
  }
  const auto clockHz=test==MatchingHBR2 ? 135000000ULL : test==DirectHBR ? 67500000ULL : 0ULL;
  const unsigned expectedCode=test==MatchingHBR2 ? 0x14 : dpcd[0x100];
  rateReads.clear();
  uint8_t untouched[3]{};
  assert(!XE::wrapDisplay13ReadAUX(f.port,0x100,untouched,3) &&
         untouched[0]==dpcd[0x100] && untouched[1]==0x84 && untouched[2]==0);
  assert(rateReads==std::vector<unsigned>{0x100});
  rateReads.clear();
  alignas(8) uint8_t timing[0xa0]{};
  getTiming(f.ctl,f.fb,timing);
  if(test==DirectHBR)assert((rateReads==std::vector<unsigned>{0x107,0x100}));

  dpcd[0x115]=index;map.regs[0x46010]=0xcc000000;
  uintptr_t modeTableVtable[64]{},*modeTable=modeTableVtable;
  modeTableVtable[0x1e8/8]=reinterpret_cast<uintptr_t>(rateModeAt);
  listedModeVtable[0x178/8]=reinterpret_cast<uintptr_t>(rateModeTiming);
  // The mode object shares the timing pointer in the fixture's native vtable leaf.
  put(listedMode,0,77U);put(listedMode,0x28,test==DirectHBR ? 67500000ULL : 135000000ULL);
  for(unsigned field:{0x14U,0x18U,0x1cU,0x20U,0x40U,0x50U})
   put(listedMode,field,Display13FBMemory::field<unsigned>(timing,field));
  put(f.fb,0x4260,&modeTable);put(f.fb,0x4250,-5);
  int mode=0,depth=0;
  assert(!getMode(f.fb,&mode,&depth));
  const int expectedMode=clockHz ? 77 : -5;
  const auto pixelClock=Display13FBMemory::field<uint64_t>(timing,0x28);
  if(mode!=expectedMode)
   fprintf(stderr,"Current mode %d, expected %d (reconstructed pixel clock %llu Hz)\n",
           mode,expectedMode,static_cast<unsigned long long>(pixelClock));
  assert(mode==expectedMode);
  assert(pixelClock==clockHz);

  dpcd[0x115]=index;map.regs[0x46010]=0xcc000000;
  alignas(4) uint8_t request[0x15]{},reply[0x15]{};
  put(request,0,ddi+1);put(request,8,0x100U);put(request,0xc,uint8_t(2));
  const auto writes=map.writes.size();
  assert(!agdpRead(f.ctl,request,reply));
  assert(reply[0x10]==expectedCode && reply[0x11]==0x84);
  if(test==MatchingHBR2) {
   put(request,8,0xffU);put(request,0xc,uint8_t(5));
   assert(!agdpRead(f.ctl,request,reply));
   assert(reply[0x10]==0x5a && reply[0x11]==0x14 && reply[0x12]==0x84 && reply[0x13]==0 && reply[0x14]==0x35);
  }
  assert(map.writes.size()==writes && dpcd[0x100]==untouched[0] && objectRefs.empty());
 }
 puts("PASS exact donor getCurrentDisplayMode and AGDP AUX: selected HBR2, HBR passthrough, and unproven-rate controls");
}
int main(int argc,char **argv){
 uint8_t *image=nullptr;uint64_t canary=0x123456789ABCDEF0ULL;uintptr_t portVT[64]{};
 portVT[0x170/8]=reinterpret_cast<uintptr_t>(XE::wrapDisplay13RunAUX);
 if(argc>1){
  std::ifstream f(argv[1],std::ios::binary);std::vector<char> bytes((std::istreambuf_iterator<char>(f)),{});
  image=static_cast<uint8_t *>(mmap(nullptr,0x400000,PROT_READ|PROT_WRITE|PROT_EXEC,MAP_PRIVATE|MAP_ANON,-1,0));assert(image!=MAP_FAILED);
  memcpy(image,bytes.data(),bytes.size());put(image,0xC80A8,reinterpret_cast<uintptr_t>(&canary));
  jump(image+0x5C4BA,reinterpret_cast<uintptr_t>(getAux));jump(image+0x5AE0A,reinterpret_cast<uintptr_t>(putAux));
  for(unsigned at:{0x1CDF6U,0x1D0F7U,0x1D3B2U,0x1D46DU,0x1D52AU})redirect(image,at,0x300000,reinterpret_cast<uintptr_t>(waitAUX));
  for(unsigned at:{0x1CE6CU,0x1D0AFU})redirect(image,at,0x300020,reinterpret_cast<uintptr_t>(copyAUX));
  for(unsigned at:{0x1CEABU,0x1D19CU})redirect(image,at,0x300040,reinterpret_cast<uintptr_t>(stackFail));
 }
 unsigned cases=0;
 // A selected DSI path must never reach native AUX get/put or HAL, even if
 // its port object has the donor's AUX-A register coordinates initialized.
 {Fixture f(0,0,0);Map map;auxSetup(f,map,0,false,1);
  state.adlnOutputWiring.dp&=~1U;state.adlnOutputWiring.panel=0;state.adlnOutputWiring.dsi=1;
  assert(Display13FBTopology::apply(f.platform,sizeof(f.platform),f.donor,state.adlnOutputWiring));
  const auto reads=map.reads.size(),writes=map.writes.size();uint32_t data[5]{0xabcdef01};
  assert(XE::wrapDisplay13ReadAUX(f.port,0x100,data,4)==kIOReturnNotReady);
  assert(XE::wrapDisplay13WriteAUX(f.port,0x100,data,4)==kIOReturnNotReady);
  assert(XE::wrapDisplay13I2CAUX(f.port,0,data,4,0)==kIOReturnNotReady);
  assert(XE::wrapDisplay13RunAUX(f.port,0,data,4,false)==kIOReturnNotReady);
  assert(!auxCalls && data[0]==0xabcdef01 && map.reads.size()==reads && map.writes.size()==writes);
  assert(!display13FBPower.bridge.state.faulted && !display13FBPower.bridge.nativeAUXRefs(0));
 }
 // Exact production completion checks: a disconnect during AUX is a failed
 // transaction, not a permanently faulted bridge. Lost ownership still is.
 for(unsigned ddi=3;ddi<=6;++ddi)for(bool lost:{false,true})for(unsigned nativeError:{0U,0xE00002BCU}) {
  Fixture f(0,0,ddi);Map map;auxSetup(f,map,ddi,false,3);auto &c=display13FBPower;
  tcOwned=true;disconnectDuringCommand=true;loseTCIdentity=lost;auxResult=nativeError;
  uint32_t data[5]{};
  assert(XE::wrapDisplay13ReadAUX(f.port,0x202,data,4)==(nativeError?nativeError:kIOReturnNotReady));
  assert(auxCalls==1 && !c.bridge.auxBusy() && c.bridge.state.faulted==lost);
  assert(!data[0]);
  if(!lost) {
   assert(!c.bridge.nativeAUXRefs(ddi));
   const auto calls=auxCalls;
   assert(XE::wrapDisplay13ReadAUX(f.port,0x202,data,4)==kIOReturnNotReady && auxCalls==calls);
   tcConnected=true;disconnectDuringCommand=false;auxResult=0;
   assert(!XE::wrapDisplay13ReadAUX(f.port,0x202,data,4) && data[0]==0x12345678);
   assert(!c.bridge.state.faulted && !c.bridge.nativeAUXRefs(ddi));
  }
 }
 for(unsigned ddi=0;ddi<2;++ddi)for(bool hdmi:{false,true})for(unsigned mode:{0U,1U})
 for(unsigned op=0;op<3;++op)for(unsigned fault=0;fault<5;++fault){
  Fixture f(0,0,ddi);Map map;auxSetup(f,map,ddi,hdmi,mode);auto &c=display13FBPower;
  if(image){nativePortObject=f.port;put(f.port,0,reinterpret_cast<uintptr_t>(portVT));put(image,0x138BA8,c.controller);
   state.orgDisplay13ReadAUX=reinterpret_cast<uintptr_t>(image+0x1CC72);
   state.orgDisplay13WriteAUX=reinterpret_cast<uintptr_t>(image+0x1CEB0);
   state.orgDisplay13I2CAUX=reinterpret_cast<uintptr_t>(image+0x1D2B6);}
  failGet=fault==1;failPut=fault==2;failCommand=fault==3;auxResult=fault==4?0xE00002BCU:0;
  uint32_t data[5]{};auto result=op==0?XE::wrapDisplay13ReadAUX(f.port,0x100,data,4):
   op==1?XE::wrapDisplay13WriteAUX(f.port,0x100,data,4):XE::wrapDisplay13I2CAUX(f.port,0,data,4,0);
  assert(result==(fault==4?auxResult:fault?kIOReturnNotReady:0));
  assert(!c.bridge.auxBusy() && (fault==4 && image ? auxCalls==7 : auxCalls==(fault==1?0U:1U)));
  if(!fault||fault==4){assert(!c.bridge.nativeAUXRefs(ddi)&&!c.bridge.state.refs[0]);}
  if(fault==1)assert(c.bridge.state.faulted&&!c.bridge.nativeAUXRefs(ddi));
  if(fault==2||fault==3)assert(c.bridge.state.faulted&&c.bridge.nativeAUXRefs(ddi)==1);
  nativePortObject=nullptr;++cases;
 }
 // All-ones power, retained main-link-only AUX, unbound objects and unknown
 // banks must not reach the transport, even when the firmware left AUX on.
 for(unsigned bad=0;bad<21;++bad){
  Fixture f(0,0,0);Map map;auxSetup(f,map,0,false,0);auto &c=display13FBPower;Display13FBPowerIO io{&map};
  assert(c.bridge.getAUX(io,0).status==Display13Power::Status::Complete);
  if(bad==0)state.display13FramebufferRequested=false;if(bad==1)state.display13FBAUXHooksReady=false;
  if(bad==2)state.xeProfile.display=XELP::Display::XeD;if(bad==3)state.adlnTopologyController=nullptr;
  if(bad==4)state.display13AUXControllerSlot=0;if(bad==5)bound=false;
  if(bad==6)c.bridge.state.faulted=true;if(bad==7)c.bridge.state.suspended=true;
  if(bad==8)put(f.ctl,0xD0,static_cast<void *>(f.port));if(bad==9)put(f.port,0x550,2U);
  if(bad==10)put(f.port,0x578,static_cast<void *>(f.port));if(bad==11)put(f.port,0x598,0x64114U);
  if(bad==12)put(f.port,0x120,1U);if(bad==13)map.regs[0x45444]=UINT32_MAX;
  if(bad==14)c.bridge.auxRefs[0]=0;if(bad==15)c.bridge.auxLease[0].owner=nullptr;
  if(bad==16)map.regs[0x45404]=0;if(bad==17)c.bridge.auxCommands[0]=UINT32_MAX;
  if(bad==18)put(f.ctl,0xB48,1U);if(bad==19)f.ctl[0x1BD8]=1;if(bad==20)put(f.ctl,0xC30,static_cast<void *>(nullptr));
  uint32_t packet[5]{};auto reads=map.reads.size();assert(XE::wrapDisplay13RunAUX(f.port,0,packet,4,false)==kIOReturnNotReady&&!auxCalls);
  if(bad<13)assert(map.reads.size()==reads);
 }
 // Two native callers waiting on the donor channel lock retain independent
 // command counts; the first completion cannot release the second caller.
 {Fixture f(0,0,0);Map map;auxSetup(f,map,0,false,0);auto &b=display13FBPower.bridge;Display13FBPowerIO io{&map};
  assert(b.getAUX(io,0).status==Display13Power::Status::Complete&&b.beginAUXCommand(io,0));
  assert(b.getAUX(io,0).status==Display13Power::Status::Complete&&b.beginAUXCommand(io,0));
  assert(b.auxCommands[0]==2&&b.endAUXCommand(io,0));
  assert(b.putAUX(io,0).status==Display13Power::Status::Complete&&b.auxBusy());
  assert(b.endAUXCommand(io,0)&&b.putAUX(io,0).status==Display13Power::Status::Complete);
  assert(!b.auxBusy()&&!b.state.refs[0]);}
 unsigned counterexamples=0;
 if(image){
  for(unsigned ddi=0;ddi<2;++ddi)for(unsigned op=0;op<3;++op)for(unsigned fault=1;fault<=2;++fault){
   Fixture f(0,0,ddi);Map map;auxSetup(f,map,ddi,false,0);auto &c=display13FBPower;
   nativePortObject=f.port;put(f.port,0,reinterpret_cast<uintptr_t>(portVT));put(image,0x138BA8,c.controller);
   portVT[0x170/8]=reinterpret_cast<uintptr_t>(unsafeTransport);failGet=fault==1;failPut=fault==2;
   uint32_t data[5]{};auto read=reinterpret_cast<decltype(&XE::wrapDisplay13ReadAUX)>(image+0x1CC72);
   auto write=reinterpret_cast<decltype(&XE::wrapDisplay13WriteAUX)>(image+0x1CEB0);
   auto i2c=reinterpret_cast<decltype(&XE::wrapDisplay13I2CAUX)>(image+0x1D2B6);
   const auto result=op==0?read(f.port,0x100,data,4):op==1?write(f.port,0x100,data,4):i2c(f.port,0,data,4,0);
   assert(!result&&auxCalls==1&&c.bridge.state.faulted);++counterexamples;nativePortObject=nullptr;
  }
  assert(counterexamples==12);currentRatePaths(image);munmap(image,0x400000);
  printf("PASS %u old native false-success counterexamples (failed AUX get/put)\n",counterexamples);
 }
 printf("PASS Display13 AUX: %u %s transactions; get/put/HAL fault propagation, native errors, no-DDI probe, active-command suspend/put guards, 21 rejected bindings\n",cases,image?"exact-donor":"synthetic");
}
