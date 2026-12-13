// Read-only observations used at the donor's first SST modeset.
#ifndef KERN_DISPLAY13_HANDOFF_HPP
#define KERN_DISPLAY13_HANDOFF_HPP
#include "kern_display13_fb_memory.hpp"
#include "kern_display13_tc_clock.hpp"
#include "kern_xelp_call_target.hpp"

namespace Display13Handoff {
using Display13FBMemory::field;
// A full native modeset copies the request even if the old hardware is
// unreadable. Derive the RGB notification from the request before consulting
// live registers. VSC and non-RGB color signaling belong to their own modeset.
struct RGBStreamDepth {
    uint32_t code, msa;
    uint32_t notification(uint32_t misc) const {return (misc&~0xe0U)|msa;}
    static bool requested(const uint32_t *mode,unsigned ddi,RGBStreamDepth &out) {
        const auto link=mode[1], code=(link>>20)&7;
        if (ddi>=9 || (link&0xff000000U)!=(0x82000000U|((ddi+1)<<27)) ||
            code>=4 || (mode[3]&0xc006) || (mode[12]&0x08000800U)) return false;
        constexpr unsigned msa[]={0x20,0x40,0,0x60};
        out={code,msa[code]};
        return true;
    }
};
// setupPlane prepares the next scanout before hwRegsNeedUpdate. A queued
// native layout can already differ while PLANE_SURFLIVE still shows the GOP.
inline bool samePlane(const Display13FBMemory::Readout &boot,const void *plane) {
    return plane && field<uint32_t>(plane,0x100)==boot.control &&
        field<uint32_t>(plane,0x118)==boot.stride && field<uint32_t>(plane,0x11c)==boot.size &&
        field<uint32_t>(plane,0x120)==boot.surface;
}
struct Stream {
    uint32_t func {}, timings[6] {}, source {}, linkM {}, linkN {}, dataM {}, dataN {};
    uint32_t transport {}, pll {}, mux {}, symbolKHz {}, pipeMisc {};
    unsigned lanes() const { return ((func>>1)&7)+1; }
};

// i915 icl_ddi_combo_pll_get_freq, including ADL-P's 38.4 MHz fraction WA.
inline unsigned comboRate(unsigned ref,uint32_t cfg0,uint32_t cfg1) {
    if((ref!=19200 && ref!=24000 && ref!=38400) || cfg0==UINT32_MAX || cfg1==UINT32_MAX)return 0;
    const unsigned pdiv[]={0,2,3,0,5,0,0,0,7},kdiv[]={0,1,2,0,3};
    const auto p=(cfg1>>2)&15,k=(cfg1>>6)&7,q=(cfg1&(1U<<9))?(cfg1>>10)&255:1;
    if(p>=9 || k>=5 || !pdiv[p] || !kdiv[k] || !q)return 0;
    const uint64_t fraction=((cfg0>>10)&0x7fff)*(ref==38400?2:1);
    const auto crystal=ref==38400?19200:ref;
    return ((cfg0&1023)*crystal+fraction*crystal/32768)/(pdiv[p]*q*kdiv[k]*5);
}

struct ComboClock {
    uint32_t select {},control {},cfg0 {},cfg1 {},symbolKHz {};
    bool operator==(const ComboClock &other) const {
        return select==other.select && control==other.control && cfg0==other.cfg0 && cfg1==other.cfg1 &&
            symbolKHz==other.symbolKHz;
    }
};

template<class IO> ComboClock comboClock(IO &io,unsigned ddi,unsigned ref,uint32_t mux) {
    if(ddi>=2 || mux==UINT32_MAX || (mux&(1U<<(10+ddi))))return {};
    const auto select=(mux>>(2*ddi))&3;
    if(select>1)return {};
    const auto control=io.read(0x46010+4*select);
    if(control==UINT32_MAX || (control&0xcc000000)!=0xcc000000)return {};
    const auto cfg0=io.read(0x164284+8*select),cfg1=io.read(0x164288+8*select);
    return {select,control,cfg0,cfg1,comboRate(ref,cfg0,cfg1)};
}

template<class IO> bool stream(IO &io,AlderLakeN::DisplayReadout &scratch,unsigned ddi,bool panel,unsigned ref,Stream &s,bool *altOwnerLost=nullptr) {
    AlderLakeN::readDisplay(io,true,scratch);
    const auto tc=Display13TC::Boot::source(io,ddi>=3,ddi,true,altOwnerLost!=nullptr,false,altOwnerLost);
    if(!AlderLakeN::dpSource(scratch,0,ddi,ddi>=3?&tc:nullptr,panel))return false;
    if(!AlderLakeN::value(scratch,0x164280,s.mux))return false;
    if(ddi<2) {
        const auto clock=comboClock(io,ddi,ref,s.mux);
        s.mux=clock.select;
        s.pll=clock.control;
        s.symbolKHz=clock.symbolKHz;
    } else {
        if(s.mux&Display13TC::Clock::gateBit(ddi-3))return false;
        s.mux=tc.clock;
        s.pll=tc.pll;
        const unsigned rates[]={162000,270000,540000,810000,216000,243000,324000,432000};
        s.symbolKHz=rates[(tc.buffer>>20)&7];
    }
    if(!s.symbolKHz)return false;
    s.pipeMisc=io.read(0x70030);
    if(s.pipeMisc==UINT32_MAX || (s.pipeMisc&((1U<<27)|(1U<<11))))return false;
    uint32_t conf=0;
    for(unsigned i=0;i<6;++i)
        if(!AlderLakeN::value(scratch,0x60000+4*i,s.timings[i]))return false;
    return AlderLakeN::value(scratch,0x70008,conf) && (conf&0xc0000000)==0xc0000000 &&
        AlderLakeN::value(scratch,0x60400,s.func) && AlderLakeN::value(scratch,0x60540,s.transport) &&
        AlderLakeN::value(scratch,0x6001c,s.source) && AlderLakeN::value(scratch,0x60040,s.linkM) &&
        AlderLakeN::value(scratch,0x60044,s.linkN) && AlderLakeN::value(scratch,0x60030,s.dataM) &&
        AlderLakeN::value(scratch,0x60034,s.dataN);
}

// Legacy 8b/10b codes understood by the donor's current-mode decoder.
constexpr uint8_t legacyRateCodes[]={0x06,0x0a,0x0c,0x14,0x1e};
inline uint8_t legacyRateCode(uint32_t symbolKHz) {
    for(auto code:legacyRateCodes)
        if(symbolKHz==code*27000U)return code;
    return 0;
}

struct CurrentRateCall {
    uint32_t offset;
    uint8_t arguments[14];
    uintptr_t returnAddress(uintptr_t image,uintptr_t readAUX) const {
        const auto bytes=reinterpret_cast<const uint8_t *>(image+offset);
        if(memcmp(bytes,arguments,sizeof(arguments)))return 0;
        const auto call=bytes+sizeof(arguments);
        return XELPCall::targets(call,5,reinterpret_cast<uintptr_t>(call),readAUX) ?
            reinterpret_cast<uintptr_t>(call+5) : 0;
    }
};
constexpr CurrentRateCall currentRateCalls[]={
    // hwCRTCToIODetailedTimingInformation: address 0x100, length 1.
    {0x49fa4,{0x48,0x8d,0x55,0xd7,0xbe,0,1,0,0,0xb9,1,0,0,0}},
    // GetStreamAccessAUX: address, reply and length from the AGDP request.
    {0x6aaa5,{0x8b,0x73,8,0x49,0x8d,0x56,0x10,0x0f,0xb6,0x4b,0x0c,0x48,0x89,0xc7}}
};

inline bool sameSymbolRate(uint32_t sourceKHz,uint32_t sinkKHz) {
    // The hardware PLL readout is truncated to integer kHz.
    return sourceKHz && sinkKHz && sourceKHz+1>=sinkKHz && sinkKHz+1>=sourceKHz;
}

template<class Read> uint32_t currentRate(Read read,uint8_t code,bool panel,uint32_t sourceKHz) {
    const uint32_t direct=code*27000U;
    if(legacyRateCode(direct))return direct;
    if(!panel || (code!=0 && code!=1))return 0;
    // Some firmware leaves 01 in LINK_BW_SET while using the eDP rate table.
    // The byte alone is ambiguous. Require eDP 1.4 and a live clock witness.
    if(code==1) {
        uint8_t revision=0;
        if(!sourceKHz || !read(0x700,&revision,1) || revision<3 || revision==0xff)return 0;
    }
    uint8_t index=0,entry[2] {};
    if(!read(0x115,&index,1) || index>7 || !read(0x10+2*index,entry,2))return 0;
    // DPCD table units are 200 kbit/s, or 20 kHz at 10 bits/symbol.
    const auto rate=(uint32_t(entry[1])<<8|entry[0])*20;
    if(code==1) {
        uint8_t selected=0;
        if(!sameSymbolRate(sourceKHz,rate) || !read(0x115,&selected,1) || selected!=index)return 0;
    }
    return rate<=810000 ? rate : 0;
}

struct Receiver {
    uint32_t symbolKHz {};
    unsigned lanes {};
    bool enhanced {}, alternateReset {};
};
template<class Read> bool receiver(Read read,unsigned lanes,bool panel,Receiver &sink,uint32_t sourceKHz=0) {
    uint8_t config[3] {},status[3] {},compression=0;
    if(!read(0x100,config,sizeof(config)) || !read(0x202,status,sizeof(status)) ||
       (config[1]&31)!=lanes || (config[2]&0x2f) || !(status[2]&1))return false;
    for(unsigned i=0;i<lanes;++i)
        if(((status[i/2]>>(4*(i%2)))&7)!=7)return false;
    // DSC_ENABLE is optional. Only query the enable register if supported.
    uint8_t revision=0,cap=0;
    if(!read(0,&revision,1) || revision<0x10 || revision==0xff)return false;
    if(revision>=0x14) {
        if(!read(0x60,&cap,1))return false;
        if((cap&1) && (!read(0x160,&compression,1) || (compression&1)))return false;
    }
    uint8_t panelConfig=0;
    if(panel && !read(0x10a,&panelConfig,1))return false;
    const auto rate=currentRate(read,config[0],panel,sourceKHz);
    if(!rate)return false;
    sink={rate,lanes,bool(config[1]&0x80),bool(panelConfig&1)};
    return true;
}

// Convert the donor's candidate into the same stream on the running link.
// hwRegsNeedUpdate still checks forced modeset, timings, pipe parameters,
// scaler and SDP/color policy. Publish normalized values only on partial mode.
inline bool normalize(const Stream &s,const Receiver &sink,const void *timing,uint32_t *params) {
    if(!timing || !params || sink.symbolKHz>810000 || sink.lanes!=s.lanes() ||
       !sameSymbolRate(s.symbolKHz,sink.symbolKHz) ||
       (s.lanes()!=1 && s.lanes()!=2 && s.lanes()!=4) || sink.enhanced!=bool(s.transport&(1U<<18)) ||
       (sink.alternateReset!=bool(s.transport&(1U<<6))) || ((s.func^params[1])&~0x10eU) || memcmp(s.timings,params+4,sizeof(s.timings)) || s.source!=params[10])return false;
    const auto hz=field<uint64_t>(timing,0x28), low=field<uint64_t>(timing,0x30),high=field<uint64_t>(timing,0x38);
    const auto depth=(s.func>>20)&7;
    if(!hz || hz>UINT32_MAX || high>UINT32_MAX || depth>3 || !s.linkN || !s.dataN ||
       (low && low>hz) || (high && high<hz) || field<uint16_t>(timing,0x90))return false;
    const unsigned bpc[]={8,10,6,12}, pipeDepth[]={0,1,2,4}, requestedDepth[]={2,4,1,8};
    const auto encoding=field<uint16_t>(timing,0x88), component=field<uint16_t>(timing,0x8a);
    if((encoding && encoding!=1) || (component && !(component&requestedDepth[depth])) ||
       ((s.pipeMisc>>5)&7)!=pipeDepth[depth])return false;
    const uint64_t symbols=uint64_t(sink.symbolKHz)*1000,capacity=symbols*8*s.lanes();
    const uint64_t clock=symbols*s.linkM/s.linkN;
    const uint64_t pixelFromData=capacity*(s.dataM&0xffffff)/s.dataN/(3*bpc[depth]);
    // Both M/N ratios describe the actual stream. Small denominators must
    // never enlarge the requested timing's clock tolerance.
    const auto matches=[&](uint64_t value) {
        return value+1000 >= (low?low:hz) && value <= (high?high:hz)+1000;
    };
    if(hz*(3*bpc[depth])>capacity || !matches(clock) || !matches(pixelFromData))return false;
    params[1]=s.func;
    params[0x38/4]=s.linkM;params[0x3c/4]=s.linkN;
    params[0x40/4]=s.dataM;params[0x44/4]=s.dataN;
    return true;
}
}
#endif
