#include "kern_tgl_user_wait.hpp"
#include <cassert>
#include <cstring>
#include <array>
using namespace TGLUserWait;
struct IO {
    uint64_t clock{};unsigned calls{},errors{},delays{};
    uint32_t status{};unsigned aborted{};bool stoppedClock{};
    uint64_t now(){return clock;}
    void delay(){++delays;assert(delays<5000);if(!stoppedClock)clock+=1000000;}
    uint32_t wait(void *,int,uint32_t target,uint32_t *actual) {
        ++calls;if(aborted){--aborted;return Aborted;}
        if(!status)*actual=target;
        return status;
    }
    void error(void *,int reason,int index){assert(reason==3 && index==36);++errors;}
};
int main() {
    alignas(8) uint8_t events[4096]{},owner[4096]{};
    uint32_t stamps[64]{};volatile uint32_t *pointers[64]{};
    for(unsigned n=0;n<64;++n)pointers[n]=stamps+n;
    field<void *>(events,0x10)=owner;
    field<volatile uint32_t **>(events,0x28)=pointers;
    field<uint32_t>(events,0x30)=64;
    field<uint32_t>(owner,0xcf0)=2;
    std::array<uint64_t,8> event;event.fill(UINT32_MAX);
    event[0]=36ULL|(12ULL<<32);stamps[36]=11;
    const auto original=event;
    IO reached;assert(finish(reached,events,event.data())!=Failed);
    assert(reached.calls==1 && !reached.errors && !reached.delays);
    assert(stamps[36]==11 && event==original); // Native wait is a boundary here.
    assert(field<uint32_t>(events,0xf8+24*36)==12);
    field<uint32_t>(events,0xf8+24*36)=11;
    IO timeout;timeout.status=Timeout;
    assert(finish(timeout,events,event.data())==Failed);
    assert(timeout.calls==1 && timeout.errors==1 && timeout.delays==0);
    assert(stamps[36]==11 && field<uint32_t>(events,0xf8+24*36)==11);
    IO reset;reset.aborted=5;
    assert(finish(reset,events,event.data())!=Failed && reset.errors==0 && reset.calls==6);
    field<uint32_t>(events,0xf8+24*36)=11;
    for(bool stopped:{false,true}) {
        IO permanent;permanent.status=Aborted;permanent.stoppedClock=stopped;
        assert(finish(permanent,events,event.data())==Failed);
        assert(permanent.errors==0 && permanent.calls<5000 && permanent.delays<5000);
        assert(stamps[36]==11 && event==original);
    }
    field<uint32_t>(events,0xf8+24*36)=11;
    IO unknown;unknown.status=0xe00002c0;
    assert(finish(unknown,events,event.data())==Failed && unknown.errors==0 && unknown.calls==1);
    // Reached peers and wraparound comparisons preserve native admission.
    stamps[36]=12;event[1]=52ULL|(1ULL<<32);stamps[52]=UINT32_MAX;
    IO peer;assert(finish(peer,events,event.data())!=Failed && peer.calls==1);
    event[1]=64;IO invalid;assert(finish(invalid,events,event.data())==Failed && invalid.calls==0);
}
