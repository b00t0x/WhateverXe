// Legacy/DP-alt TC lifetime. The host serializes native clients and proves
// firmware adoption/quiescence; this core never executes the TGL FIA setter.
#ifndef KERN_DISPLAY13_TC_MODE_HPP
#define KERN_DISPLAY13_TC_MODE_HPP
#include "kern_display13_tc_aux.hpp"
#include "kern_display13_power_bridge.hpp"
namespace Display13TC {
struct Mode {
    enum class Phase : uint32_t {Idle,Active,Cleanup};
    struct Change {
        Status status {Status::Invalid};Result phy;
        Display13Power::Result power;uint32_t native {};
    };
    uintptr_t controller {},object {};unsigned ddi {};
    Phase phase {Phase::Idle};bool disconnectPending {},restorePending {};
    // A lost owner cannot be inferred from a later set bit. With only HPD
    // gone the old owner may still stop, but must not start new work.
    bool inheritedAlt {},detached {},ownerLost {};
    Ownership ownership;
    unsigned selectedMode {};Lanes lanes;
    // ADLP: register/lane access -> ownership -> AUX cold block.
    // DDI IO belongs to the clock lifecycle, after the PLL is running.
    // An already-powered firmware link is not evidence that these scopes can
    // be requested together on an unowned, cold PHY.
    Display13Power::Lease accessLease,auxLease;
    static uint32_t accessDomains() {return Display13Power::bit(Display13Power::Domain::PW2);}
    Mode()=default;Mode(const Mode&)=delete;Mode& operator=(const Mode&)=delete;
    // Only a caller which observed collapsed display power may invalidate
    // the physical ownership witness. Logical leases and native mode survive.
    void notePowerLoss() {
        if(phase==Phase::Active) {restorePending=true;ownership.active=false;}
    }
    static uint32_t domains(unsigned d) {
        Port p;return Port::resolve(d,p) ? Display13Power::ddiDomain(d)|
            Display13Power::auxDomain(d)|Display13Power::bit(Display13Power::Domain::PW2) : 0;
    }
    template<class IO> Change connect(IO &io,uintptr_t owner,uintptr_t identity,unsigned d,unsigned wanted=4,bool continuing=false) {
        Change r;
        if(!owner || !identity || !domains(d) || (wanted!=3 && wanted!=4))return r;
        if(controller && (owner!=controller || identity!=object || d!=ddi)){r.status=Status::InUse;return r;}
        if(!io.admissionReady()){r.status=Status::NotReady;return r;}
        if(detached || ownerLost || (continuing && phase!=Phase::Idle) || phase==Phase::Cleanup){r.status=Status::InUse;return r;}
        if(phase==Phase::Active) {
            if(wanted!=selectedMode || io.nativeMode()!=selectedMode ||
               (wanted==3 && !restorePending && !lanes.unchanged(io,ownership.port))){r.status=Status::Readback;return r;}
            r.phy=ownership.acquire(io,owner,identity,d,false,wanted);
            r.status=r.phy.status;
            // Active revalidation does not acquire a new owner. A missing
            // bit on either buffer read invalidates this Mode until teardown.
            if(inheritedAlt && !restorePending && r.status==Status::Readback &&
               (!(r.phy.before&64) || !(r.phy.after&64)))ownerLost=true;
            if(r.status==Status::Complete && restorePending) {
                // Restore the retained AUX leaf only after PHY ownership.
                // A temporary reference rearms hardware without replacing or
                // double-counting the native mode's original lease.
                Display13Power::Lease temporary;
                r.power=io.acquireDomains(temporary,Display13Power::auxDomain(d));
                if(r.power.status==Display13Power::Status::Complete)r.power=io.releaseDomains(temporary);
                if(r.power.status!=Display13Power::Status::Complete){r.status=Status::NoPower;return r;}
                if(wanted==3) {
                    lanes=Lanes::capture(io,ownership.port);
                    if(!lanes.valid()){r.status=Status::NotReady;return r;}
                }
                restorePending=false;
            }
            if(r.status==Status::Complete)disconnectPending=false;
            return r;
        }
        if(io.nativeMode()!=0){r.status=Status::NeedsAdoption;return r;}
        // Keep failed acquisitions bound, including their exact power/PHY
        // cleanup obligations. Never replace them with another native object.
        controller=owner;object=identity;ddi=d;selectedMode=wanted;phase=Phase::Cleanup;
        r.power=io.acquireDomains(accessLease,accessDomains());
        if(r.power.status!=Display13Power::Status::Complete){r.status=Status::NoPower;return r;}
        const bool firmware=io.inheritedVerified(owner,identity,d);
        inheritedAlt=continuing;
        r.phy=ownership.acquire(io,owner,identity,d,firmware,wanted,continuing);
        if(r.phy.status!=Status::Complete){r.status=r.phy.status;return r;}
        // Reject an in-flight command before the power transaction. No
        // request has failed, so the access lease can still be returned.
        if(continuing) {
            const auto power=io.read(0x45444);
            uint32_t reg;
            if(power==UINT32_MAX || !Aux::control(ownership.port.tc,reg)){r.status=Status::Unavailable;return r;}
            if((power&(1U<<(2*d))) && (!io.readable(reg) || (io.read(reg)&Aux::Busy))){r.status=Status::InUse;return r;}
        }
        r.power=io.acquireDomains(auxLease,Display13Power::auxDomain(d));
        if(r.power.status!=Display13Power::Status::Complete){r.status=Status::NoPower;return r;}
        if(wanted==3) {
            lanes=Lanes::capture(io,ownership.port);
            if(!lanes.valid()){r.status=Status::NotReady;return r;}
        }
        const auto width=continuing ? Boot::activeAltWidth(io,d) : 0;
        if(continuing && (!width || width>lanes.count())){r.status=Status::NotReady;return r;}
        r.native=io.nativeSetMode(wanted);
        if(r.native || io.nativeMode()!=wanted){r.status=Status::Readback;return r;}
        if(continuing && (Boot::activeAltWidth(io,d)!=width || !lanes.unchanged(io,ownership.port))) {
            r.status=Status::Readback;return r;
        }
        phase=Phase::Active;disconnectPending=false;r.status=Status::Complete;return r;
    }
    template<class IO> bool hasOwner(IO &io) const {
        const auto buffer=io.read(ownership.port.buffer);
        return buffer!=UINT32_MAX && (buffer&64);
    }
    template<class IO> Change disconnect(IO &io,uintptr_t owner,uintptr_t identity,unsigned d) {
        Change r;
        if(!owner || !identity || !domains(d))return r;
        if(!controller){r.status=io.nativeMode()==0 ? Status::Complete : Status::NeedsAdoption;return r;}
        if(owner!=controller || identity!=object || d!=ddi){r.status=Status::InUse;return r;}
        disconnectPending=true;
        if(!io.quiescent(owner,identity,d)){r.status=Status::InUse;return r;}
        if(inheritedAlt && ownership.owner && (ownerLost || !ownership.active || !hasOwner(io))) {
            ownerLost=true;r.status=Status::Readback;return r;
        }
        phase=Phase::Cleanup;
        if(io.nativeMode()!=0) {
            r.native=io.nativeSetMode(0);
            if(r.native || io.nativeMode()!=0){r.status=Status::Readback;return r;}
        }
        // Native reset drops the owner lock. For a transferred link use
        // the PHY release's existing second quiescence check *before*
        // returning the AUX cold block. A new user keeps both leases.
        auto unblock=[&]() {
            if(!auxLease.owner)return true;
            r.power=io.releaseDomains(auxLease);
            return r.power.status==Display13Power::Status::Complete;
        };
        if(!inheritedAlt && !unblock()){r.status=Status::NoPower;return r;}
        if(ownership.owner) {
            r.phy=inheritedAlt ? ownership.release(io,owner,identity,d,&ownerLost,unblock) :
                                 ownership.release(io,owner,identity,d);
            if(r.phy.status!=Status::Complete){r.status=r.phy.status;return r;}
        }
        if(accessLease.owner) {
            r.power=io.releaseDomains(accessLease);
            if(r.power.status!=Display13Power::Status::Complete){r.status=Status::NoPower;return r;}
        }
        inheritedAlt=detached=ownerLost=false;
        controller=object=0;ddi=selectedMode=0;lanes={};phase=Phase::Idle;disconnectPending=restorePending=false;r.status=Status::Complete;return r;
    }
};
}
#endif
