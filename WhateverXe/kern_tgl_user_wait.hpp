// The synchronous finish_fence_event API already has an IOReturnTimeout exit.
// Use it for a stalled user wait without retiring a GPU event or its resources.
#ifndef KERN_TGL_USER_WAIT_HPP
#define KERN_TGL_USER_WAIT_HPP
#include <stdint.h>
#include <stddef.h>
namespace TGLUserWait {
template<class T> inline T &field(void *p,unsigned offset) {
    return *reinterpret_cast<T *>(static_cast<uint8_t *>(p)+offset);
}
constexpr uint32_t Timeout=0xe00002d6,Aborted=0xe00002e9,Failed=UINT32_MAX;
template<class IO> uint32_t finish(IO &io,void *events,const uint64_t *event) {
    const auto start=io.now();
    auto *owner=field<void *>(events,0x10);
    const auto seconds=field<uint32_t>(owner,0xcf0);
    const uint64_t budget=uint64_t(seconds ? seconds : 1)*1000000000;
    uint64_t aborts=0;
    for(unsigned n=0;n<8;++n) {
        const auto index=static_cast<int32_t>(event[n]);
        if(index==-1)continue;
        if(index<0 || uint32_t(index)>=field<uint32_t>(events,0x30))return Failed;
        const auto target=static_cast<uint32_t>(event[n]>>32);
        auto &cached=field<uint32_t>(events,0xf8+24*uint32_t(index));
        if(static_cast<int32_t>(target-cached)<=0)continue;
        const auto pointers=field<volatile uint32_t **>(events,0x28);
        cached=*pointers[index];
        if(static_cast<int32_t>(target-cached)<=0)continue;
        // The event is the native caller's validated, locked snapshot. Keep
        // native waitForStamp's registration, comparison and cleanup intact.
        for(;;) {
            // Native wait writes the actual observation into this shared
            // cache. A temporary output loses that production side effect.
            const auto result=io.wait(events,index,target,&cached);
            if(!result)break;
            if(result==Timeout) {
                io.error(events,3,index); // Native restart request, sleepable context.
                return Failed;
            }
            if(result!=Aborted || io.now()-start>=budget || ++aborts>budget/1000000)return Failed;
            // An unrelated engine's reset is global in IOAccel. Give that
            // owner time to finish without spinning or issuing another reset.
            io.delay();
        }
    }
    const auto elapsed=static_cast<uint32_t>(io.now()-start);
    return elapsed==Failed ? Failed-1 : elapsed;
}

// Match an instruction-aligned call inside finish_fence_event, its native
// event argument setup, and the existing -1 -> IOReturnTimeout consumer.
// Build strings, UUIDs, addresses and unrelated function placement are not ABI.
template<class Decode> size_t callSite(const uint8_t *p,size_t size,Decode decode) {
    size_t found=SIZE_MAX;
    for(size_t off=0;off<size;) {
        const auto length=decode(p+off,size-off);
        if(!length || length>size-off)return SIZE_MAX;
        if(length==6 && off>=13 && size-off>=15 &&
           p[off]==0xff && p[off+1]==0x90 && p[off+2]==0x78 && p[off+3]==1 && !p[off+4] && !p[off+5]) {
            const uint8_t setup[]{0x48,0x8b,0xb8,0x80,3,0,0,0x48,0x8b,7,0x4c,0x89,0xfe};
            bool match=true;
            for(unsigned n=0;n<sizeof(setup);++n)match&=p[off-sizeof(setup)+n]==setup[n];
            match&=p[off+6]==0x83 && p[off+7]==0xf8 && p[off+8]==0xff && p[off+9]==0x0f && p[off+10]==0x84;
            int32_t relative=0;
            for(unsigned n=0;n<4;++n)reinterpret_cast<uint8_t *>(&relative)[n]=p[off+11+n];
            const int64_t destination=int64_t(off)+15+relative;
            const uint8_t failure[]{0x41,0xbe,0xd6,2,0,0xe0};
            match&=destination>=0 && uint64_t(destination)+sizeof(failure)<=size;
            if(match)for(unsigned n=0;n<sizeof(failure);++n)match&=p[destination+n]==failure[n];
            if(match) {if(found!=SIZE_MAX)return SIZE_MAX;found=off;}
        }
        off+=length;
    }
    return found;
}
}
#endif
