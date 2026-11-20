// Gen11+ identity registers latch DATA_VALID until its W1C acknowledgement.
// Finish one physical engine before selecting the next. See Linux v6.12
// gen11_gt_engine_identity; Apple native event numbers remain unchanged.
#ifndef KERN_XELP_VIDEO_IRQ_HPP
#define KERN_XELP_VIDEO_IRQ_HPP
#include <stdint.h>
namespace XELPVideoIRQ {
constexpr uint32_t Selector=0x190074,Identity=0x190064,Valid=1U<<31;
struct Result { uint32_t error {},instance {},identity {}; };
template<class IO> Result drain(IO &io,uint32_t pending,uint64_t &events) {
    for(unsigned slot=0;slot<2;++slot) {
        const unsigned instance=2*slot;
        if(!(pending&(1U<<instance)))continue;
        io.write(Selector,1U<<instance);
        const auto start=io.now();
        uint32_t identity=0;
        for(unsigned poll=0;poll<4096;++poll) {
            identity=io.read(Identity);
            if(identity&Valid)break;
            if(io.now()-start>=100000)break;
        }
        if(!(identity&Valid))return {1,instance,identity};
        // Acknowledge the latched identity, including a valid empty identity.
        // Never carry it into another selector or route it by loop position.
        io.write(Identity,Valid);
        if(((identity>>16)&7)!=1 || ((identity>>20)&63)!=instance)
            return {2,instance,identity};
        if(identity&1)events|=1ULL<<(3+slot);
        if(identity&0x10)events|=1ULL<<(15+slot);
        if(identity&0x100)events|=1ULL<<(9+slot);
    }
    return {};
}
}
#endif
