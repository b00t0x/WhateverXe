/* Independent packet oracle: Intel media-driver intel-media-20.1.1 Gen9 KBL
 * and Gen12 command definitions, plus Gen12 AVC AddVdenc* runtime fields.
 * These are synthetic commands, not redistributed Apple command buffers.
 * Production conversion executes; native relocation/submission and GPU encode
 * remain live-test boundaries.
 */
#include "kern_tgl_vdenc.hpp"
#include <cassert>
#include <cstdio>
#include <vector>
#include <algorithm>
using Words=std::vector<uint32_t>;
static void append(Words &v,uint32_t h,unsigned n,uint32_t salt=0) {
 v.push_back(h);for(unsigned i=1;i<n;i++)v.push_back(salt? salt+i:0);
}
static Words fixture(unsigned width,unsigned slices) {
 Words v;append(v,0x13000083,5); // Bit7 is invalidate, not packet length.
 append(v,0x11000003,5,0x70800000); // A command-like value is payload.
 append(v,0x70800000,2);v.back()=0x82;
 for(unsigned surface=1;surface<=3;surface++) {
  append(v,0x70800004|(surface<<16),6);
  v[v.size()-4]=((width-1)<<4)|((720-1)<<18);
  v[v.size()-3]=0x48000003;v[v.size()-2]=720;v.back()=720;
 }
 append(v,0x70840023,37,0x40300000); // Distinct bound addresses/control words.
 append(v,0x70850021,35);v.back()=0x06404000;
 for(unsigned i=0;i<slices;i++) {
  append(v,0x71030009,11,0xabc00000+i*16);
  append(v,0x70870002,4);v[v.size()-3]=i*12;v[v.size()-2]=(i+1)*12;v.back()=5;
  append(v,0x77800000,2);v.back()=0x0002001a;
  append(v,0x13000003,5); // Keep valid QWord NoWrite flush length.
 }
 v.push_back(0);v.push_back(0);return v;
}
static Words padded(const Words &v,unsigned skew=0) {
 const size_t reserved=v.size()*7+4;Words r(reserved+((reserved+skew)&1?3:2),0);std::copy(v.begin(),v.end(),r.begin());
 r[reserved-4]=0x185631;r[reserved-3]=(uint32_t)v.size()&0x3fffff;r[reserved-2]=(uint32_t)v.size()>>22;r[reserved-1]=0x185632;return r;
}
static size_t expect(const Words &v,size_t p,uint32_t header,unsigned n) {
 assert(p+n<=v.size() && v[p]==header);return p+n;
}

// Intel media-driver 54492c0d: codechal_vdenc_avc_g12.cpp enables
// oneOnOneMapping; AddMfxPipeBufAddrCmd uses physical step2 and
// AddMfxAvcRefIdx supplies frameStoreIDs0/2/4. No Apple input is used here.
static unsigned references() {
 unsigned cases=0;
 constexpr unsigned slots[3]={0,2,4},entries[3]={0,4,8};
 for(unsigned first=0;first<16;first++)for(unsigned count:{1U,2U,3U})
 for(unsigned duplicate:{0U,1U})for(unsigned flags:{0U,0x61U}) {
  Words old;append(old,0x70020042,68);unsigned ids[3];
  for(unsigned i=0;i<16;i++) {
   old[19+2*i]=0x30000000+i*0x100000;old[20+2*i]=0x1234;
   old[61]|=(i%4)<<(2*i);
  }
  append(old,0x70800000,2);old.back()=2;
  append(old,0x70810004,6);old[old.size()-4]=1279<<4;old[old.size()-3]=0x48000003;
  const auto buffer=old.size();append(old,0x70840023,37);
  for(unsigned i=0;i<count;i++) {
   ids[i]=(first+(duplicate?0:i*5))%16;
   old[buffer+22+i*3]=old[19+2*ids[i]];
   old[buffer+23+i*3]=old[20+2*ids[i]];
  }
  for(unsigned slice=0;slice<4;slice++) {
   const auto list=old.size();append(old,0x71040008,10);
   std::fill(old.begin()+list+2,old.end(),0x80808080);
   for(unsigned i=0;i<count;i++) {
    const unsigned shift=8*i;old[list+2]=(old[list+2]&~(255U<<shift))|((ids[i]*2+flags)<<shift);
   }
   append(old,0x71030009,11);old[old.size()-9]=(slice==3?1:count)<<16;
   append(old,0x70870002,4);old[old.size()-2]=45;
  }
  old.push_back(0);old.push_back(0);
  auto v=padded(old);assert(TGLVDEnc::convert(v.data(),v.size()));
  uint32_t mc=0;
  for(unsigned i=0;i<16;i++) {
   unsigned logical=3;for(unsigned j=0;j<count;j++)if(i==slots[j])logical=j;
   assert(v[19+2*i]==(logical<3?old[19+2*ids[logical]]:0));
   assert(v[20+2*i]==(logical<3?0x1234U:0U));
   if(logical<3)mc|=(ids[logical]%4)<<(2*i);
  }
  assert(v[61]==mc);unsigned lists=0;
  for(size_t at=0;at<v.size();) {
   const unsigned n=TGLVDEnc::packetWords(v[at]);assert(n&&n<=v.size()-at);
   if(v[at]==0x71040008) {
    ++lists;
    for(unsigned i=0;i<32;i++)assert(((v[at+2+i/4]>>(8*(i%4)))&255)==(i<count?entries[i]+flags:0x80));
   }
   at+=n;
  }
  assert(lists==4);++cases;
  // Inactive list data is not an admission condition.
  if(count==1) {
   auto unused=old;
   for(size_t at=0;at<unused.size();) {
    const unsigned n=TGLVDEnc::packetWords(unused[at]);assert(n);
    if(unused[at]==0x71040008)unused[at+3]=0xdeadbeef;
    at+=n;
   }
   auto extra=padded(unused);assert(TGLVDEnc::convert(extra.data(),extra.size()));++cases;
  }
  // Bound address disagreement must leave every native byte intact.
  auto bad=old;bad[buffer+22]^=0x1000;bad=padded(bad);const auto saved=bad;
  assert(!TGLVDEnc::convert(bad.data(),bad.size())&&bad==saved);++cases;
 }
 return cases;
}

int main() {
 const unsigned referenceCases=references();
 unsigned cases=0;
 for(unsigned width:{320U,1280U,1918U,3840U})for(unsigned slices:{1U,4U,68U})for(unsigned extra:{0U,1U})for(unsigned skew:{0U,1U}) {
  auto old=fixture(width,slices);if(extra)old.push_back(0);auto v=padded(old,skew);const unsigned prefix=8+skew;
  // Sentinels represent adjoining commands in the same allocation.
  Words allocation(prefix+v.size()+8,0xdeadbeef);std::copy(v.begin(),v.end(),allocation.begin()+prefix);
  assert(TGLVDEnc::convert(allocation.data()+prefix,v.size()));
  assert(std::all_of(allocation.begin(),allocation.begin()+prefix,[](uint32_t x){return x==0xdeadbeef;}));
  assert(std::all_of(allocation.end()-8,allocation.end(),[](uint32_t x){return x==0xdeadbeef;}));
  std::copy(allocation.begin()+prefix,allocation.end()-8,v.begin());size_t p=0,o=0;
  p=expect(v,p,0x13000083,5);assert(std::equal(v.begin(),v.begin()+5,old.begin()));o+=5;
  p=expect(v,p,0x11000003,5);assert(std::equal(v.begin()+5,v.begin()+10,old.begin()+5));o+=5;
  p=expect(v,p,0x70800004,6);assert(v[p-5]==0x82 && v[p-4]==0x002b030a && v[p-3]==0x07000303 && !v[p-2] && !v[p-1]);o+=2;
  for(unsigned surface=1;surface<=3;surface++) {
   const unsigned n=surface==3?10:6;p=expect(v,p,(surface==3?0x70830008:0x70800004|(surface<<16)),n);
   assert(v[p-n+2]==old[o+2] && v[p-n+3]==0x20000003);
   assert(v[p-n+4]==720 && v[p-n+5]==720);
   for(unsigned j=6;j<n;j++)assert(v[p-n+j]==(j==7?3U:0U));o+=6;
  }
  p=expect(v,p,0x70840045,71);
  for(unsigned j=1;j<37;j++)assert(v[p-71+j]==(j>=7 && j<=9?0:old[o+j]));
  for(unsigned j=37;j<71;j++)assert(!v[p-71+j]);o+=37;
  p=expect(v,p,0x70850021,35);assert(v[p-1]==0x06400000);o+=35;
  for(unsigned i=0;i<slices;i++) {
   p=expect(v,p,0x71030009,11);assert(std::equal(v.begin()+p-11,v.begin()+p,old.begin()+o));o+=11;
   p=expect(v,p,0x70870019,27);assert(v[p-26]==i*12 && v[p-25]==(i+1)*12 && v[p-24]==5 && v[p-22]==width-1);
   for(unsigned j=4;j<27;j++)if(j!=5)assert(!v[p-27+j]);o+=4;
   p=expect(v,p,0x77800000,2);assert(v[p-1]==0x2001a);o+=2;
   p=expect(v,p,0x13000003,5);for(unsigned j=1;j<5;j++)assert(!v[p-5+j]);o+=5;
  }
  assert(std::all_of(v.begin()+p,v.end(),[](uint32_t x){return !x;}));
  // A second conversion must be a pass-through, without reallocating a stream.
  auto saved=v;assert(!TGLVDEnc::convert(v.data(),v.size()) && v==saved);++cases;
 }
 // The Intel Gen12 writer strips the media-instance base and sets
 // AddCsMmioStartOffset. Both Gen9 nodes must follow the executing VCS;
 // result addresses and the global/local memory choice remain unchanged.
 for(unsigned base:{0x12000U,0x1c000U})
 for(unsigned reg:{0x600U,0x604U,0x620U,0x624U,0x658U,0x65cU,0x660U,0x664U,
                   0x800U,0x850U,0x868U,0x8a0U,0x8a4U,0x8b4U,0x8b8U,0x8bcU,0x8d0U,0x954U})
 for(unsigned global:{0U,1U}) {
  auto old=fixture(1280,4);const uint32_t h=0x12000002U|(global<<22);
  old.insert(old.end()-2,{h,base+reg,0xabcde018,0x12345678});
  auto v=padded(old);assert(TGLVDEnc::convert(v.data(),v.size()));
  unsigned stores=0;
  for(size_t at=0;at<v.size();) {
   const unsigned n=TGLVDEnc::packetWords(v[at]);assert(n && n<=v.size()-at);
   if((v[at]&0xff800000U)==0x12000000) {
    assert(v[at]==(h|0x80000) && v[at+1]==reg);
    assert(v[at+2]==0xabcde018 && v[at+3]==0x12345678);++stores;
   }
   at+=n;
  }
  assert(stores==1);++cases;
 }
 for(unsigned variant=0;variant<3;variant++) {
  auto old=fixture(1280,4);
  const uint32_t h=variant==0?0x12080002:0x12000002;
  const uint32_t reg=variant==0?0x8a0:variant==1?0x12340:0x1c08a0;
  old.insert(old.end()-2,{h,reg,0x70800000,0x70840023});
  auto v=padded(old);assert(TGLVDEnc::convert(v.data(),v.size()));
  const Words expected={h,reg,0x70800000,0x70840023};
  assert(std::search(v.begin(),v.end(),expected.begin(),expected.end())!=v.end());++cases;
 }
 const auto original=fixture(1280,4);
 for(unsigned variant=0;variant<11;variant++) {
  auto v=padded(original);
  switch(variant) {
   case 0:v[original.size()*7]=0;break; // Ordinary/unmarked native path.
   case 1:v[original.size()*7+1]++;break;
   case 2:v[10]=0x70800004;break; // Gen12 mode already owned by native.
   case 3:v[11]=3;break; // Other codec.
   case 4:v[0]=0x80000000;break;
   case 5:v[12]=0x708100ff;break; // Truncated packet.
   case 6:v[10]=0x13000000;break; // No VDEnc mode.
   case 7:v[30]=0x70840045;break; // Different resource layout.
   case 8:v[original.size()*7+2]=0xffffffff;break;
   case 9:v.back()=1;break;
   case 10:v[original.size()*7+3]=0;break;
  }
  const auto saved=v;assert(!TGLVDEnc::convert(v.data(),v.size()) && v==saved);++cases;
 }
 assert(!TGLVDEnc::convert(nullptr,0));
 printf("PASS %u packet/address/geometry/neighbor/failure and %u reference-layout cases; native binding/submit and GPU are boundaries\n",cases,referenceCases);
}
