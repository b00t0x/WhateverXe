#!/usr/bin/env python3
"""Run the original framebuffer's normal training through the RELEASE completion patch."""
import argparse
import ctypes as C
import hashlib
from pathlib import Path
import struct
import tempfile

from native_macho import address, put
from tgl_combo_aux_firmware import FRAMEBUFFER_DONORS, FirmwareReplay, build_fixture, firmware_inputs, synthetic_input
from tgl_edp_training_rate import ROOT, OBSERVATIONS, TRAIN, READ, WRITE, PTR, U32, U64, absolute_jump

EQ_READY = 'WEXDPChannelEqualizationReady'
TRAINING_ERROR = 0xe00002bc
AUX_ERROR = 0xe00002d6


class TrainingReplay(FirmwareReplay):
    def route_native(self, index, symbol, replacement, original, base, size, count, short_only):
        name = symbol.decode()
        if name not in (READ, WRITE, TRAIN):
            if name in OBSERVATIONS:
                return True  # Other observation wrappers are not used here.
            return super().route_native(index,symbol,replacement,original,base,size,count,short_only)
        offset = self.native.symbols[name]
        if name == TRAIN:
            length = 17
            trampoline = self.native.thunk
            self.native.thunk += 48
            copied = self.native.mem[offset:offset+length] + absolute_jump(base+offset+length)
            self.native.mem[trampoline:trampoline+len(copied)] = copied
            original[0] = base+trampoline
        else:
            leaf = self.read_status if name == READ else self.write_dpcd
            original[0] = self.callback(U32,(PTR,U32,PTR,U32),leaf)
        near = self.native.jump(replacement)
        self.native.mem[offset:offset+5] = b'\xe9'+struct.pack('<i',near-(base+offset+5))
        self.installed.append(name)
        return True

    def train_link(self, lanes, responses, *, external=False, eq_pattern=3, request=True):
        self.pattern, self.eq_polls = 0, 0
        self.responses, self.agdc, self.writes = responses, [], []
        self.lanes = lanes
        path, fb = bytearray(0x3800), bytearray(0x4b00)
        platform, request_record = bytearray(0x200), bytearray(0x40)
        access_methods = (U64*64)()
        access_methods[0x130//8]=self.callback(None,(),lambda: None)
        put(self.access,0,C.addressof(access_methods))
        put(self.controller,0xd40,address(platform))
        put(fb,0x4a40,address(self.access))
        put(path,0x3648,address(self.port))
        put(path,0x32b0,address(fb))
        self.native.override('__ZN21AppleIntelDisplayPath18getFirstPathByPortEP14AppleIntelPort',
                             self.callback(PTR,(),lambda: address(path)))
        def agdc(_, event, ddi, argument):
            self.agdc.append((event,ddi,argument))
            return 0
        self.native.override('__ZN31AppleIntelFramebufferController12CallBackAGDCE31kAGDCRegisterLinkControlEvent_tmj',
                             self.callback(U32,(PTR,U32,U64,U32),agdc))
        for offset in (0x128,0x188):
            self.port_methods[offset//8] = self.callback(U32,(),lambda: 0)
        put(self.port,0x128,0x0a,'I')
        put(self.port,0x124,lanes,'I')
        self.port[0x12] = int(eq_pattern >= 3)  # Receiver's TPS3 capability as seen by setupPort.
        self.port[0xfb] = int(eq_pattern == 4)
        if external:
            put(self.config,0x08,1,'I')
        assert {READ,WRITE,TRAIN}.issubset(self.installed), self.installed
        train = self.native.function(TRAIN,U32,PTR,PTR)
        result = train(address(self.port),address(request_record) if request else 0)
        self.check_callbacks()
        assert self.writes[0] == (0x100,bytes([0x0a,lanes])), self.writes
        assert self.writes[-1] == (0x102,b'\x00'), 'receiver training was not disabled'
        phase = struct.unpack_from('<I',request_record,0x38)[0] if request else None
        return result, phase

    def write_dpcd(self, _, reg, data, length):
        payload = C.string_at(data,length)
        self.writes.append((reg,payload))
        if reg == 0x102:
            self.pattern = payload[0]
        return 0

    def read_status(self, _, reg, data, length):
        assert (reg,length) == (0x202,6)
        if self.pattern == 0x21:
            # All active lanes recovered. ALIGN is only checked for EQ.
            flags = sum(1<<(4*i) for i in range(self.lanes))
            C.memmove(data,flags.to_bytes(2,'little')+bytes(4),length)
            return 0
        assert self.pattern in (0x22,0x23,0x07)
        response = self.responses[min(self.eq_polls,len(self.responses)-1)]
        self.eq_polls += 1
        if response is None:
            # A transport can report an error after bytes reached its buffer.
            # Even a complete-looking buffer cannot authorize success.
            C.memmove(data,bytes.fromhex('777781000000'),length)
            return AUX_ERROR
        C.memmove(data,bytes.fromhex(response),length)
        return 0


def main():
    cases = {
        'one-lane': (1,['070081000000'],False,2,True,0,0,1),
        'external': (4,['777701000000'],True,4,True,0,0,1),
        'external-lane3': (4,['773701000000'],True,4,True,TRAINING_ERROR,5,6),
        'wait-align': (2,['770080004099','770081004099'],False,3,True,0,0,2),
        'missing-align': (2,['770080004099'],False,3,True,TRAINING_ERROR,5,6),
        'missing-symbol': (2,['730081000000'],False,3,True,TRAINING_ERROR,5,6),
        'failed-AUX': (2,[None],False,3,False,TRAINING_ERROR,None,1),
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('donor',type=Path)
    parser.add_argument('--product',type=Path,required=True)
    parser.add_argument('--product-source-root',type=Path,default=ROOT)
    parser.add_argument('--case',choices=cases)
    args = parser.parse_args()
    assert hashlib.sha256(args.donor.read_bytes()).hexdigest() in FRAMEBUFFER_DONORS
    firmware, opregion = firmware_inputs(*synthetic_input(),'normal')
    with tempfile.TemporaryDirectory(prefix='wex-dp-eq-') as tmp:
        build = args.product, build_fixture(Path(tmp),args.product_source_root.resolve())
        for name in ([args.case] if args.case else cases):
            lanes,replies,external,eq_pattern,request,expected,phase,polls = cases[name]
            replay = TrainingReplay(build,args.donor,firmware,opregion)
            result = replay.train_link(lanes,replies,external=external,eq_pattern=eq_pattern,request=request)
            print(f'{name}: result={result[0]:#010x}, phase={result[1]}, EQ polls={replay.eq_polls}, '
                  f'AGDC={replay.agdc}, installed={replay.boolean_properties.get(EQ_READY)}',flush=True)
            assert result == (expected,phase), 'native completion accepted the wrong status'
            assert replay.eq_polls == polls, 'native completion did not wait for a valid aligned reply'
            assert replay.agdc == ([] if request else [(0xb,0,0)]), 'incorrect native failure notification'
        if args.case is None:
            assert replay.boolean_properties.get(EQ_READY), 'production loader did not apply the repair'


if __name__ == '__main__':
    main()
