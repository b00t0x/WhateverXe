/* Legacy AVC VDEnc packets arrive from the fixed VA donor. Resource relocation
 * remains native; convert only the explicitly padded, already bound segment.
 * Packet definitions/runtime basis: Intel media-driver intel-media-20.1.1,
 * mhw_vdbox_vdenc_hwcmd_g9_kbl.h, mhw_vdbox_vdenc_hwcmd_g12_X.h and
 * mhw_vdbox_vdenc_g12_X.h (Intel Corporation, MIT licensed).
 */
#ifndef KERN_TGL_VDENC_HPP
#define KERN_TGL_VDENC_HPP
#include <stdint.h>
#include <stddef.h>
#include <string.h>
namespace TGLVDEnc {
constexpr uint32_t marker = 0x185631, markerEnd = 0x185632; // Valid MI_NOOP IDs.
inline unsigned packetWords(uint32_t h) {
 if ((h & 0xff800000U) == 0 || h == 0x05000000) return 1;
 if ((h & 0xff800000U) == 0x13000000) return (h & 0x3f) + 2;
 if ((h >> 29) == 0) return (h & 0xff) + 2;
 if ((h >> 29) == 3) return (h & 0xfff) + 2;
 return 0;
}
inline unsigned expandedWords(uint32_t h,unsigned n) {
 switch (h) {
  case 0x70800000: return 6;
  case 0x70830004: return 10;
  case 0x70840023: return 71;
  case 0x70870002: return 27;
  default: return n;
 }
}
// Intel's Gen9/Gen12 MFX MMIO definitions retain these register meanings,
// but Gen12 media commands use an offset from the executing VCS instance.
// This also works when native scheduling chooses a different VCS engine.
inline bool relativeRegister(uint32_t reg,uint32_t &relative) {
 const uint32_t base=reg&0xfffff000U;
 if (base!=0x12000 && base!=0x1c000) return false;
 switch (reg-base) {
  case 0x600: case 0x604: case 0x620: case 0x624:
  case 0x658: case 0x65c: case 0x660: case 0x664:
  case 0x800: case 0x850: case 0x868: case 0x8a0: case 0x8a4:
  case 0x8b4: case 0x8b8: case 0x8bc: case 0x8d0: case 0x954:
   relative=reg-base;return true;
  default:return false;
 }
}

// Intel Gen12 AVC VDEnc uses one-on-one reference indices: MFX buffers
// occupy slots 0/2/4 and list entries name those same slots. Gen9 instead
// names the full DPB. Read both already-bound views before changing either.
struct ReferenceMap {
 bool enabled=false;unsigned active=0;
 uint32_t addresses[6]={},compression=0;
 bool prepare(const uint32_t *w,size_t count) {
  size_t pipe=SIZE_MAX,vdenc=SIZE_MAX,list=SIZE_MAX;
  for(size_t at=0;at<count;) {
   const uint32_t h=w[at];const unsigned n=packetWords(h);
   if(!n || n>count-at)return false;
   if(h==0x70020042){if(pipe!=SIZE_MAX)return false;pipe=at;}
   if(h==0x70840023)vdenc=at;
   at+=n;
  }
  // No MFX reference state is owned by a segment without that buffer command.
  if(pipe==SIZE_MAX)return true;
  if(vdenc==SIZE_MAX)return false;
  for(size_t at=0;at<count;) {
   const uint32_t h=w[at];const unsigned n=packetWords(h);
   if(h==0x71040008 && !(w[at+1]&1))list=at;
   if(h==0x71030009) {
    const unsigned type=w[at+1]&15;
    if(type==1)return false; // B-reference adaptation is not implemented here.
    if(type==0) {
     const unsigned refs=(w[at+2]>>16)&63;
     if(!refs || refs>3 || list==SIZE_MAX)return false;
     for(unsigned i=0;i<refs;i++) {
      const uint8_t entry=(w[list+2+i/4]>>(8*(i%4)))&255;
      if(entry&0x80)return false;
      const unsigned old=(entry>>1)&15;
      const uint32_t *address=w+pipe+19+old*2;
      // The native active list and VDEnc binding must identify the same
      // resource in the same logical position. Duplicate pictures are legal.
      if(!(address[0]|address[1]) || address[0]!=w[vdenc+22+3*i] ||
         address[1]!=w[vdenc+23+3*i])return false;
      const uint32_t mode=(w[pipe+61]>>(2*old))&3;
      if(i<active && (addresses[2*i]!=address[0] ||
         addresses[2*i+1]!=address[1] || ((compression>>(4*i))&3)!=mode))return false;
      addresses[2*i]=address[0];addresses[2*i+1]=address[1];
      compression=(compression&~(3U<<(4*i)))|(mode<<(4*i));
     }
     if(active<refs)active=refs;
     enabled=true;
    }
   }
   at+=n;
  }
  return true;
 }
 void apply(uint32_t *packet,uint32_t h)const {
  if(!enabled)return;
  if(h==0x70020042) {
   memset(packet+19,0,32*sizeof(uint32_t));
   for(unsigned i=0;i<active;i++){packet[19+4*i]=addresses[2*i];packet[20+4*i]=addresses[2*i+1];}
   packet[61]=compression;
  }
  if(h==0x71040008 && !(packet[1]&1)) {
   for(unsigned i=0;i<active;i++) {
    const unsigned shift=8*(i%4);uint32_t &word=packet[2+i/4];
    const uint8_t entry=(word>>shift)&255;
    if(entry&0x80)continue;
    // bottomField, fieldPic, longTerm and absent flags retain native meaning.
    const uint8_t mapped=(entry&0xe1)|(i*4);
    word=(word&~(255U<<shift))|(uint32_t(mapped)<<shift);
   }
  }
 }
};

// No mutation on failure. The span is the current native-owned command segment,
// not its allocation capacity. No other segments, sideband or descriptor change.
inline bool convert(uint32_t *words,size_t count) {
 if (!words || count < 20) return false;
 size_t old=0,reserved=0;
 // a9dc aligns the reservation end to eight bytes and appends two zero
 // words. endCommandStream later uses those final two words for BB_END.
 for (unsigned trailer=2;trailer<=3;trailer++) {
  const size_t end=count-trailer;
  const uint32_t *tail=words+end-4;
  if (tail[0]!=marker || tail[3]!=markerEnd || tail[1]>0x3fffff || tail[2]>0x3ff) continue;
  const size_t n=size_t(tail[1])|(size_t(tail[2])<<22);
  if (n<2 || n>(SIZE_MAX-4)/7 || n*7+4!=end) continue;
  const unsigned expected=2+((reinterpret_cast<uintptr_t>(words+end)&7)?1:0);
  if (trailer!=expected) continue;
  bool zero=true;for(size_t j=end;j<count;j++)if(words[j])zero=false;
  if (zero) {old=n;reserved=end;break;}
 }
 if (!old) return false;
 unsigned modes=0,buffers=0,walkers=0,width=0,format=0;
 size_t output=0;
 for (size_t at=0;at<old;) {
  const uint32_t h=words[at];const unsigned n=packetWords(h);
  if (!n || n>old-at) return false;
  if ((h & 0xffff0000U)==0x70800000U) {
   if (h!=0x70800000 || (words[at+1]&0xf)!=2 || ++modes!=1) return false;
  }
  if (h==0x70810004) {
   const unsigned w=((words[at+2]>>4)&0x3fff)+1;
   if (width && width!=w) return false;
   width=w;format=words[at+3]>>28;
  }
  if ((h & 0xffff0000U)==0x70840000U) {
   if (h!=0x70840023 || ++buffers!=1) return false;
  }
  if ((h & 0xffff0000U)==0x70870000U) {
   if (h!=0x70870002) return false;
   ++walkers;
  }
  const unsigned expanded=expandedWords(h,n);
  if (expanded>reserved-4-output) return false;
  output+=expanded;at+=n;
 }
 if (modes!=1 || buffers!=1 || !walkers || !width) return false;
 ReferenceMap references;if(!references.prepare(words,old))return false;
 // Each packet grows by less than 7x. This relocation keeps unread input
 // beyond every output prefix, including the final expanded packet.
 uint32_t *source=words+6*old;
 memmove(source,words,old*sizeof(uint32_t));
 size_t at=0,dest=0;
 while (at<old) {
  const uint32_t h=source[at];const unsigned n=packetWords(h),expanded=expandedWords(h,n);
  uint32_t packet[71]={};
  // Only expanded packets need scratch. Other command payloads may be large.
  if (expanded!=n) {
   memcpy(packet,source+at,n*sizeof(uint32_t));
   packet[0]=(h&0xfffff000U)|(expanded-2);
   if (h==0x70800000) {
    packet[2]=0x002b030a;packet[3]=0x07000303;
    if (format!=4) packet[3]&=~2U;
   } else if (h==0x70830004) {
    packet[7]=3; // Added inactive surface retains Gen12 Y-tiled defaults.
   } else if (h==0x70840023) {
    packet[7]=packet[8]=packet[9]=0; // Reserved in Gen12 AVC.
   } else if (h==0x70870002) {
    packet[5]=width-1;
   }
   memcpy(words+dest,packet,expanded*sizeof(uint32_t));
  } else {
   memmove(words+dest,source+at,n*sizeof(uint32_t));
  }
  references.apply(words+dest,h);
  if (h==0x70810004 || h==0x70820004 || h==0x70830004) {
   auto &surface=words[dest+3];
   surface=(surface&0x07ffffffU)|((surface>>28)<<27);
  }
  if (h==0x70850021) words[dest+34]&=~(1U<<14); // Removed QP override.
  if ((h&0xff800000U)==0x12000000U && n==4 && !(h&(1U<<19))) {
   uint32_t relative=0;
   if (relativeRegister(source[at+1],relative)) {
    // MI_STORE_REGISTER_MEM: VCS uses AddCsMmioStartOffset, not RCS remap.
    words[dest]=(h&~(1U<<17))|(1U<<19);
    words[dest+1]=relative;
   }
  }
  at+=n;dest+=expanded;
 }
 memset(words+dest,0,(reserved-dest)*sizeof(uint32_t));
 return true;
}
}
#endif
