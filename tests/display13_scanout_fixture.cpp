// Layout adapter only. The replay invokes the separately linked RELEASE
// binary. Its private object addresses are supplied by the RAM loader.
#include "kern_xe.cpp"

template<class Method> static size_t slot(Method method) {
    uintptr_t words[2];
    __builtin_memcpy(words,&method,sizeof(words));
    return (words[0]-1)/sizeof(uintptr_t);
}

extern "C" void fixtureSlots(size_t *out) {
    *out++=slot(&OSObject::getMetaClass);
    *out++=slot(&OSObject::retain);
    *out++=slot(static_cast<void(OSObject::*)() const>(&OSObject::release));
    *out++=slot(&IOService::getProvider);
    *out++=slot(static_cast<OSObject *(IORegistryEntry::*)(const char *) const>(&IORegistryEntry::getProperty));
    *out++=slot(static_cast<bool(IORegistryEntry::*)(const char *,void *,unsigned)>(&IORegistryEntry::setProperty));
    *out++=slot(static_cast<bool(IORegistryEntry::*)(const char *,bool)>(&IORegistryEntry::setProperty));
    *out++=slot(static_cast<bool(IORegistryEntry::*)(const char *,unsigned long long,unsigned)>(&IORegistryEntry::setProperty));
    *out++=slot(&IOPCIDevice::getDeviceMemoryWithRegister);
    *out++=slot(&IOMemoryMap::getVirtualAddress);
    *out++=slot(&IOMemoryMap::getLength);
    *out++=slot(&IOMemoryDescriptor::getLength);
    *out++=slot(&IOMemoryDescriptor::getPhysicalSegment);
    *out++=slot(static_cast<void *(IOBufferMemoryDescriptor::*)()>(&IOBufferMemoryDescriptor::getBytesNoCopy));
}

static XE instance;
static KernelPatcher::KextInfo info;
extern "C" XE *fixtureStart(XELPMemory::Layout *memory,uint16_t *ggc,XELP::Profile *profile,
                            unsigned wiring) {
    *ggc=0x03C1;
    *memory=XELPMemory::decode(*ggc,0x7A800001,0);
    if(!XELPMemory::reservation(*memory,0x80000000))return nullptr;
    *profile=XELP::identify(0x46D18086,1);
    auto &xe=instance;
    info.loadIndex=17;
    xe.currentFramebuffer=&info;
    xe.framebufferDonorCommonReady=true;xe.display13FramebufferRequested=true;
    xe.xeProfile=*profile;
    auto &w=xe.adlnOutputWiring;
    w={};w.valid=true;w.hdmi=2;w.ddc[1]=2;
    if(wiring==2) {w.typeC=w.dp=8;xe.display13AltDDI=3;}
    else if(wiring==3)w.dsi=1;
    else if(!wiring) {w.hdmi|=1;w.ddc[0]=1;}
    return &xe;
}

extern "C" uintptr_t fixtureBind(Display13FBPowerContext *c,Display13FBIRQContext *irq,
                                  Display13FBGTTContext *g,Display13FBSysMemContext *sys,
                                  IOService *ctl,IOService *fb,IOMemoryMap *map,uintptr_t bar,
                                  IOWorkLoop *loop,unsigned flags,uintptr_t *watch) {
    auto &xe=instance;
    if(!xe.display13FBMemoryHooksReady || !xe.display13FBLifecycleHooksReady ||
       !xe.orgAlderLakeNSysMemAllocate || !xe.orgAlderLakeNSysMemFree ||
       !sys->retireLock || !sys->lock || !c->lock)return 0;
    auto &w=xe.adlnOutputWiring;
    uint32_t donor[0x1C0/4] {};
    reinterpret_cast<uint8_t *>(donor)[0x12]=9;
    donor[8+4]=2;donor[8+5]=0x18;
    for(unsigned i=1;i<9;++i) {
        const uint32_t row[]={i,i<3?i+1:i+6,1,i<3?0U:1U,0x400,0x201};
        memcpy(donor+8+6*i,row,sizeof(row));
    }
    if(!Display13FBTopology::apply(xe.adlnPlatform,sizeof(xe.adlnPlatform),donor,w))return 0;
    c->controller=ctl;c->workLoop=loop;c->map=map;
    c->bridge.begun=c->bridge.bootAdopted=true;
    c->clockStopped=true;c->dbuf.begun=true;c->dbuf.selected=1;
    c->dbuf.updating=bool(flags&2);
    auto &p=c->pipe[0];
    p.memoryFramebuffer=fb;p.memory.pool=Display13FBMemory::pool(ctl);
    p.memory.status=Display13FBMemory::Status::Complete;
    p.memory.verifiedPages=p.memory.pool.pages;
    if(flags&8)p.destroyingPath=true;
    if(flags&16)xe.dsiStopAttempted=true;
    irq->lock=reinterpret_cast<IOSimpleLock *>(0x9010);irq->controller=ctl;irq->base=bar;irq->state.begun=irq->state.enabled=true;
    irq->state.configured=irq->admittedPipes=1;irq->handlers=bool(flags&4);
    g->controller=ctl;g->map=map;g->initialized=true;
    // Only multi-output registration extends the native prefix.
    g->sharedPoolPrefix=Display13FBTopology::multiOutputWiring(w) ? 0x6802000 : 0;
    *watch++=reinterpret_cast<uintptr_t>(&p.setupThread);
    *watch++=reinterpret_cast<uintptr_t>(&p.publishedScanout);
    *watch++=reinterpret_cast<uintptr_t>(&c->memoryFaulted);
    *watch++=reinterpret_cast<uintptr_t>(&sys->slot[1].buffer);
    *watch++=reinterpret_cast<uintptr_t>(&irq->quiescing);
    *watch++=reinterpret_cast<uintptr_t>(&irq->blockedPipes);
    *watch++=reinterpret_cast<uintptr_t>(&c->altRejected);
    *watch++=reinterpret_cast<uintptr_t>(c->lock);
    return reinterpret_cast<uintptr_t>(xe.adlnPlatform)+0x20+24;
}
