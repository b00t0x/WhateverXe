#!/usr/bin/env python3
"""Replay the release-compiled TGL route, original probe, source PLL and training writes."""
import argparse
import ctypes as C
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from native_macho import Image, get, put

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT/'WhateverXe/kern_xe.cpp'
DONORS = {
    '1b9f425f46c2a833e3c819b1efc6b7be2f52eac80390f699f37b339d1134129f',
    '115a4616e862228a8c82df6e52ba41ac02b9750f116352ff3575aadcc950888e',
    'c004fc1ac9ee4157e2e12736f40fa6639bde025a279326beeb9dd48c9b445731',
}
INFO = '__ZN14AppleIntelPort11getDPCDInfoEv'
READ = '__ZN14AppleIntelPort7readAUXEjPvj'
WRITE = '__ZN14AppleIntelPort8writeAUXEjPvj'
TRAIN = '__ZN14AppleIntelPort12linkTrainingEP18AGDCDPPortConfig_t'
FAST_TRAIN = '__ZN14AppleIntelPort16fastLinkTrainingEv'
DO_TRAIN = '__ZN31AppleIntelFramebufferController14doLinkTrainingEP18AGDCDPPortConfig_tS1_'
PATH = '__ZN21AppleIntelDisplayPath18getFirstPathByPortEP14AppleIntelPort'
SETUP = '__ZN14AppleIntelPort9setupPortEv'
LINK_CONFIG = '__ZN14AppleIntelPort13setLinkConfigEP18AGDCDPLinkConfig_t'
LANES = '__ZN14AppleIntelPort21setupOptimalLaneCountEPK29IODetailedTimingInformationV2j'
CLOCK = '__ZN31AppleIntelFramebufferController12enableClocksEP14AppleIntelPortS1_P11ClockParams'
CONTROL = '__ZN31AppleIntelRegisterAccessManager14ReadRegister32Em'
OBSERVATIONS = {
    INFO, READ, WRITE, TRAIN, FAST_TRAIN, PATH,
    '__ZN31AppleIntelFramebufferController9LightUpDPEP21AppleIntelFramebufferP21AppleIntelDisplayPathPK29IODetailedTimingInformationV2',
    '__ZN31AppleIntelFramebufferController11LightUpTMDSEP21AppleIntelFramebufferP21AppleIntelDisplayPathPK29IODetailedTimingInformationV2',
    '__ZN31AppleIntelFramebufferController14disableDisplayEP21AppleIntelFramebufferP21AppleIntelDisplayPathh',
    '__ZN31AppleIntelFramebufferController10enablePipeEP21AppleIntelFramebufferP21AppleIntelDisplayPathPK29IODetailedTimingInformationV2',
}
BANK_WIDTH = 0x100
BANK_LANES = 0x101
SELECT = 0x115
IO_ERROR = 0xe00002ca
AUX_ERROR = 0xe00002d6
NOT_READY = 0xe00002d8
UNSUPPORTED = 0xe00002c7
PHASE_ERROR = 0xe00002bc
PTR, U32, U64 = C.c_void_p, C.c_uint32, C.c_uint64


def build_product(out, source, *, baseline=False):
    sys.path.insert(0, str(ROOT/'tools'))
    from build import compile_targets

    (out/'WhateverXe').mkdir(parents=True)
    sdk = (ROOT/'MacKernelSDK').resolve()
    lilu = (ROOT/'Lilu.kext/Contents/Resources').resolve()
    _, _, commands = next(compile_targets(sdk, lilu, out, release=True))
    _, obj, command = next(record for record in commands if record[0] == SOURCE)
    fixture = ROOT/'tests/tgl_edp_training_rate_fixture.cpp'
    fixture_obj = out/'fixture.o'
    if source.parent != SOURCE.parent:
        command = [('-I'+str(source.parent)) if arg == '-I'+str(SOURCE.parent) else arg for arg in command]
    if baseline:
        command += ['-DTRAINING_RATE_BASELINE']
    for cmd in (
        [source if arg == SOURCE else arg for arg in command],
        [fixture if arg == SOURCE else fixture_obj if arg == obj else arg for arg in command] +
        ['-fno-access-control'],
    ):
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        if result.returncode:
            sys.stderr.write(result.stderr)
            result.check_returncode()
    image = out/'production'
    subprocess.run(['xcrun', 'ld', '-arch', 'x86_64', '-kext', '-undefined', 'dynamic_lookup',
                    '-no_fixup_chains', '-macos_version_min', '10.6', '-o', image, obj, fixture_obj],
                   check=True)
    return image


def absolute_jump(target):
    return b'\xff\x25\0\0\0\0' + struct.pack('<Q', target)


class Replay:
    def __init__(self, product_path, donor_path, installation='normal', baseline=False, panel_mask=1):
        self.product, self.native = Image(product_path), Image(donor_path)
        self.callbacks_error = None
        self.platform = bytearray(0x800)
        self.controller = bytearray(0x2000)
        self.access = C.c_uint64()
        self.path = C.c_uint64()
        self.guard = C.c_uint64(0x1234)
        self.registers = {}
        self.installed = []
        self.blocked = []
        self.mmio = []
        self.phase_result = 0
        self.installation = installation
        self.baseline = baseline
        self.native_branch = None
        self.do_train = None
        self.aux = []
        self.sink = bytearray(0x2300)
        self.config, self.port = bytearray(0x40), bytearray(0x800)

        product, native = self.product, self.native
        libc = C.CDLL(None)
        bindings = {name: C.cast(getattr(libc, name[1:]), PTR).value for name in
                    ('_memcmp', '_memset', '_memcpy', '_bzero', '_bcmp', '_snprintf')}
        bindings['___bzero'] = bindings['_bzero']
        bindings['___memcpy_chk'] = C.cast(libc.memcpy, PTR).value
        bindings['___stack_chk_guard'] = C.addressof(self.guard)
        for key in ('_kprintf', '_lilu_os_log', '_lilu_os_log_dbg', '_IOLog', '_IODelay', '_IOSleep'):
            bindings[key] = self.callback(None, (), lambda: None)
        for key in ('_IOSimpleLockAlloc', '_IORecursiveLockAlloc', '_IOLockAlloc'):
            bindings[key] = self.callback(PTR, (), lambda: None)
        time_pointer = C.POINTER(U64)
        bindings['_clock_get_uptime'] = self.callback(None,(time_pointer,),lambda out: out.__setitem__(0,1))
        bindings['_absolutetime_to_nanoseconds'] = self.callback(
            None,(U64,time_pointer),lambda value,out: out.__setitem__(0,value))
        bindings['_current_thread'] = self.callback(PTR, (), lambda: 0x12340)
        bindings['_PE_parse_boot_argn'] = self.callback(C.c_bool, (), lambda: False)
        bindings['__ZN15IORegistryEntry15getRegistryRootEv'] = self.callback(
            PTR, (), lambda: C.addressof(self.registry))
        bindings['_fixtureLookup'] = self.callback(U64, (C.c_size_t, C.c_char_p),
            lambda _, name: native.ptr(name.decode()) if name.decode() in OBSERVATIONS else 0)
        bindings['_fixtureRoute'] = self.callback(
            C.c_bool, (C.c_size_t, C.c_char_p, U64, C.POINTER(U64), U64, C.c_size_t, C.c_size_t, C.c_bool),
            self.route)
        bindings['_fixtureWriteBlock'] = self.callback(C.c_bool,(U64,PTR,C.c_size_t),self.write_block)
        product.link(bindings=bindings)
        native.link(bindings=bindings)
        self.aux_read = self.callback(U32, (PTR, U32, PTR, U32), self.read_aux)
        self.aux_write = self.callback(U32, (PTR, U32, PTR, U32), self.write_aux)
        self.access_methods = (U64 * 64)()
        self.access_methods[0x130//8] = self.callback(None, (PTR, U64, U32), self.write_mmio)
        self.access.value = C.addressof(self.access_methods)
        put(self.controller,0xc40,C.addressof(self.access))
        put(self.controller,0xd40,self.addr(self.platform))
        put(native.mem,native.symbols['_gController'],self.addr(self.controller))
        native.override(CONTROL,self.callback(U32,(PTR,U64),self.read_mmio))
        native.override('__ZN31AppleIntelFramebufferController14hwWriteMailboxEjjb',
                        self.callback(U32,(),lambda: 0))
        native.override('__ZN14AppleIntelPort18enablePowerWellDDIEv',
                        self.callback(None,(),lambda: None))
        native.override('__ZN31AppleIntelFramebufferController21calculateVoltageLevelEv',
                        self.callback(U32,(),lambda: 0))
        native.override(PATH,self.callback(PTR,(PTR,),self.lookup_path))

        property_slot = product.function('_fixturePropertySlot',C.c_size_t,C.c_bool)
        self.methods = (U64 * 256)()
        self.methods[property_slot(False)] = self.callback(C.c_bool,(PTR,C.c_char_p,C.c_bool),lambda *_: True)
        self.methods[property_slot(True)] = self.callback(C.c_bool,(PTR,C.c_char_p,U64,C.c_uint),lambda *_: True)
        self.registry = U64(C.addressof(self.methods))

        if installation == 'wrong-callee':
            # Keep the call opcode, arguments and locations intact. Change only
            # the resolved callee at the fast training write.
            put(native.mem,0x1c82a,native.symbols[READ]-0x1c82e,'i')
        if installation == 'retarget-counter':
            # An unrelated RIP-relative counter in the clock decision has
            # moved to a different writable word in the donor's data range.
            put(native.mem,0x6d525,native.symbols['_gController']+8-0x6d529,'i')
        install = product.function('_fixtureInstallTrainingRate',C.c_bool,C.c_size_t,U64,C.c_size_t,PTR,U32)
        ready = install(17,native.base,len(native.mem),self.addr(self.controller),panel_mask)
        self.check_callbacks()
        assert ready == (installation not in ('wrong-callee','no-probe-route','fail-fast-patch') and not baseline), (
            'production route',self.installed,self.blocked)
        assert all(symbol in self.installed for symbol in (READ,WRITE,TRAIN)), self.installed
        self.probe = native.function(INFO,U32,PTR)
        self.set_config = native.function(LINK_CONFIG,U32,PTR,PTR)
        self.setup = native.function(SETUP,U32,PTR)
        self.compute_lanes = native.function(LANES,U32,PTR,PTR,U32)
        self.enable_clock = native.function(CLOCK,None,PTR,PTR,PTR,PTR)
        self.train = native.function(TRAIN,U32,PTR,PTR)
        self.raw_read = native.function(READ,U32,PTR,U32,PTR,U32)

    @staticmethod
    def addr(buffer):
        return C.addressof(C.c_char.from_buffer(buffer))

    def callback(self, result, args, body):
        def record(*values):
            try:
                return body(*values)
            except Exception as error:
                if self.callbacks_error is None:
                    self.callbacks_error = error
                return None if result is None else 0
        return self.product.callback(result,args,record)

    def check_callbacks(self):
        if self.callbacks_error:
            raise self.callbacks_error

    def route(self, index, symbol, replacement, original, base, size, count, short_only):
        name = symbol.decode()
        assert index == 17 and base == self.native.base and size == len(self.native.mem)
        if name not in OBSERVATIONS:
            return False
        self.installed.append(name)
        if name == INFO and (self.baseline or self.installation == 'no-probe-route' or
                             (self.installation == 'far-route' and short_only)):
            self.blocked.append(name)
            return False
        if name not in (INFO,READ,WRITE,TRAIN):
            # Unused lifecycle entries are out of the replay.
            return True
        if name in (READ,WRITE):
            original[0] = self.aux_read if name == READ else self.aux_write
        else:
            offset = self.native.symbols[name]
            length = 20 if name == INFO else 17
            site = self.native.thunk
            self.native.thunk += 48
            self.native.mem[site:site+length] = self.native.mem[offset:offset+length]
            jump = absolute_jump(self.native.base+offset+length)
            self.native.mem[site+length:site+length+len(jump)] = jump
            original[0] = self.native.base+site
        offset = self.native.symbols[name]
        jump = absolute_jump(replacement)
        self.native.mem[offset:offset+len(jump)] = jump
        return True

    def write_block(self, address, data, length):
        offset = address-self.native.base
        if offset not in (0x1bc1d,0x1c81c) or length != 18:
            return False
        if self.installation == 'fail-fast-patch' and offset == 0x1c81c:
            return False
        self.native.mem[offset:offset+length] = C.string_at(data,length)
        return True

    def lookup_path(self, port):
        assert port == self.addr(self.port)
        lookup = len(self.lookups)
        available = self.path_results[lookup] if lookup < len(self.path_results) else True
        self.lookups.append((available,tuple(self.aux)))
        return C.addressof(self.path) if available else None

    def read_aux(self, port, reg, data, length):
        assert port == self.addr(self.port) and 0 < length <= 16 and reg+length <= len(self.sink)
        self.aux.append(('R',reg,length))
        if ('R',reg) == self.fail and not self.after_write:
            return AUX_ERROR
        value = bytes(self.sink[reg:reg+length])
        if self.bad_readback and reg == SELECT and self.after_write:
            value = bytes([value[0] ^ 1])
        C.memmove(data,value,length)
        return 0

    def write_aux(self, port, reg, data, length):
        assert port == self.addr(self.port) and 0 < length <= 16 and reg+length <= len(self.sink)
        value = C.string_at(data,length)
        self.aux.append(('W',reg,value))
        self.after_write = True
        if ('W',reg) == self.fail:
            return AUX_ERROR
        # eDP 1.4x ignores LINK_RATE_SET when legacy bandwidth is nonzero.
        if reg != SELECT or not self.sink[BANK_WIDTH]:
            self.sink[reg:reg+length] = value
        return 0

    def write_mmio(self, _, reg, value):
        self.mmio.append((reg,value))
        self.registers[reg] = value

    def read_mmio(self, _, reg):
        value = self.registers.get(reg,0)
        # Supply a locked clock after its native enable request.
        if reg in (0x46010,0x46014):
            if value & 0x08000000:
                value |= 0x04000000
            if value & 0x80000000:
                value |= 0x40000000
        return value

    def prepare(self, table, *, legacy=0, ddi=0, lanes=2, cap=0, ext=None, stale=0,
                old_selector=0xa5, alternate_reset=True, edp_revision=3, board_rate=False,
                ext_lanes=None, port_type=0):
        # The donor's capability-valid bit starts clear on a new port object.
        self.port, self.config = bytearray(0x800), bytearray(0x40)
        self.platform[0xf8] = cap
        self.sink[:] = bytes(len(self.sink))
        self.sink[:4] = bytes([0x14,legacy,0xc0 | lanes,0x41])
        self.sink[13] = 8 if alternate_reset else 0
        if ext is not None:
            self.sink[14] = 0x80
            self.sink[0x2200:0x2210] = self.sink[:16]
            self.sink[0x2201] = ext
            if ext_lanes is not None:
                self.sink[0x2202] = 0xc0 | ext_lanes
        self.sink[0x10:0x20] = struct.pack('<8H',*table,*([0]*(8-len(table))))
        self.sink[0x700] = edp_revision
        self.sink[BANK_WIDTH] = stale
        self.sink[SELECT] = old_selector
        put(self.config,0,ddi,'I')
        put(self.config,0x08,port_type,'I')
        self.config[0x15] = int(board_rate)
        put(self.port,0x548,self.addr(self.config))
        put(self.port,0x578,C.addressof(self.access))
        put(self.port,0x120,ddi,'I')
        self.aux.clear()
        self.mmio.clear()
        self.registers.clear()
        self.fail, self.bad_readback, self.after_write = None, False, False
        self.path_results, self.lookups, self.native_calls = [], [], []
        self.native_branch = None
        self.phase_result = 0
        return self.addr(self.port)

    def source(self, port, requested=None, *, timing_hz=148500000, bpp=24, lane_count=2):
        if requested is not None:
            config = bytearray(0x40)
            config[2] = requested
            config[0xb] = lane_count
            assert self.set_config(port,self.addr(config)) == 0
        self.setup(port)
        if requested is None:
            timing = bytearray(0x100)
            put(timing,0x28,timing_hz)
            self.compute_lanes(port,self.addr(timing),bpp)
        clock_params = bytearray(0x80)
        self.enable_clock(self.addr(self.controller),port,0,self.addr(clock_params))
        self.check_callbacks()
        return self.source_plan()

    def source_plan(self):
        return (get(self.port,0x128), get(self.port,0x124), get(self.port,0x140,'Q'))

    def connection_max_rate(self, port):
        framebuffer, path = bytearray(0x4b90), bytearray(0x3650)
        put(framebuffer,0x1d0,self.addr(self.controller))
        put(framebuffer,0x3fd8,0xffffffff,'I')
        put(framebuffer,0x49e8,1,'I')
        put(framebuffer,0x49f0,self.addr(path))
        put(framebuffer,0x4a40,C.addressof(self.access))
        put(path,0x32b0,self.addr(framebuffer))
        put(path,0x3648,port)
        info = bytearray(0x20)
        get_attribute = self.native.function(
            '__ZN21AppleIntelFramebuffer25getAttributeForConnectionEijPm',U32,PTR,U32,U32,PTR)
        assert get_attribute(self.addr(framebuffer),0,int.from_bytes(b'dpta','big'),self.addr(info)) == 0
        self.check_callbacks()
        assert get(info,0,'H') == 0x102
        return info[0x10]  # IOFBDPLinkConfig.maxBitRate

    def do_link_training(self, port, rate, lanes, *, fast=False):
        if self.do_train is None:
            native = self.native
            self.do_train = native.function(DO_TRAIN,U32,PTR,PTR,PTR)
            self.port_list = (U64 * 1)()
            put(native.mem,native.symbols['__ZN14AppleIntelPort6fPortsE'],C.addressof(self.port_list))
            put(native.mem,native.symbols['__ZN14AppleIntelPort10fPortCountE'],1,'I')
            self.port_methods = (U64 * 40)()
            # Model HPD and the two hardware stop operations on a retrain.
            self.port_methods[0x130//8] = self.callback(None,(PTR,),lambda _: None)
            native.override('__ZN14AppleIntelPort8isHPDLowEv',
                            self.callback(C.c_bool,(PTR,),lambda _: False))
            native.override('__ZN31AppleIntelFramebufferController13disableClocksEP14AppleIntelPortS1_',
                            self.callback(None,(PTR,PTR,PTR),lambda *_: None))
        self.port_list[0] = port
        put(self.port,0,C.addressof(self.port_methods))
        request = bytearray(0x50)
        put(request,0,1,'I')
        request[0xa] = rate
        request[0x13] = lanes
        return self.run_training(port,fast=fast,request=request)

    def run_training(self, port, *, fast=False, phase_result=0, fast_result=0, request=None):
        self.phase_result = phase_result
        self.fast_result = fast_result
        self.lookups.clear()
        self.native_calls.clear()
        self.native_branch = None
        # Keep the exact native normal/fast prefixes and their AUX calls. End
        # after that call using the donor's own unwind. At this boundary the
        # hardware clock recovery and channel equalization have not executed.
        self.port[0x14] = int(fast)
        self.platform[0xf8] = (self.platform[0xf8] & ~1) | int(not fast)
        for label, at, end in [('normal',0x1bc2f,0x1c71d),('fast',0x1c82e,0x1cc4b)]:
            hook = self.callback(U32,(U32,),lambda code, branch=label: self.leave_training(branch,code))
            target = self.native.jump(hook)
            instructions = b'\x89\xc7\xe8' + struct.pack('<i',target-(self.native.base+at+7))
            instructions += b'\xe9' + struct.pack('<i',end-(at+12))
            self.native.mem[at:at+len(instructions)] = instructions
        if request is None:
            result = self.train(port,0)
        else:
            output = bytearray(0x50)
            result = self.do_train(self.addr(self.controller),self.addr(request),self.addr(output))
        self.check_callbacks()
        return result

    def leave_training(self, branch, aux_result):
        self.native_branch = (branch, aux_result)
        self.native_calls.append(self.native_branch)
        return self.phase_result if branch == 'normal' else self.fast_result

    def baud(self):
        # The native donor's controller reference selection is 24 MHz. Read
        # the raw register operands before WEX's existing address relocation.
        divider = 0x164000 if 0x164000 in self.registers else 0x164080
        cfg0, cfg1 = self.registers[divider],self.registers[divider+4]
        p = {1:2,2:3,4:5,8:7}[(cfg1>>2)&15]
        k = {1:1,2:2,4:3}[(cfg1>>6)&7]
        q = (cfg1>>10)&255 if cfg1&0x200 else 1
        return round(24000*((cfg0&1023)+((cfg0>>10)&32767)/32768)/(5*p*q*k))*10


DELL = (8100,10800,12150,13500)
SHARP = (8100,10800,12150,13500,16200,18900,21600,27000)
SPARSE = (8100,12150,27000)


def expect_link(replay, table, line_rate, index, lanes, **opts):
    port = replay.prepare(table,**opts.get('caps',{}))
    assert replay.probe(port) == 0, 'valid panel capability selection failed'
    code, planned_lanes, symbol_hz = replay.source(port,opts.get('request'),bpp=opts.get('bpp',24))
    assert (code*270000,planned_lanes,symbol_hz) == (line_rate,lanes,line_rate*100), (
        'native source plan rate/lane mismatch',code,planned_lanes,symbol_hz,line_rate,lanes)
    assert replay.baud() == line_rate, ('programmed transmitter rate mismatch',replay.mmio)
    if 'training_table' in opts:
        table = opts['training_table']
        replay.sink[0x10:0x20] = struct.pack('<8H',*table,*([0]*(8-len(table))))
    replay.aux.clear()
    phase = opts.get('phase_result',0)
    fast = opts.get('fast',False)
    assert replay.run_training(port,fast=fast,phase_result=phase) == phase
    assert replay.lookups == [(True,())]*(2 if fast else 1), replay.lookups
    assert replay.native_branch == ('fast' if fast else 'normal',0), replay.native_branch
    assert (replay.sink[SELECT]&7) == index, ('sink selected wrong rate table slot',replay.aux)
    assert replay.sink[BANK_WIDTH] == 0 and replay.sink[BANK_LANES]&31 == lanes, (
        'sink bandwidth or lanes did not match the source',replay.aux)
    assert not any(reg == BANK_WIDTH and value[0] for _,reg,value in replay.aux if isinstance(value,bytes)), (
        'legacy bandwidth write escaped after optional negotiation',replay.aux)
    # A raw observer neither obtains capabilities from the active selector nor
    # receives a substituted current rate.
    result = C.c_uint8()
    assert replay.raw_read(port,BANK_WIDTH,C.addressof(result),1) == 0 and result.value == 0
    print(f'PASS source/sink {line_rate} kbit/s x{lanes}: slot {index}, {replay.native_branch[0]}, result {phase:#x}')


class ChangingPlanReplay(Replay):
    def update_plan(self, stage):
        if stage == self.change_at:
            put(self.port,0x128,0x06,'I')
            self.change_at = None

    def lookup_path(self, port):
        self.update_plan('lookup')
        return super().lookup_path(port)

    def read_aux(self, port, reg, data, length):
        if reg == SELECT:
            self.update_plan('readback' if self.after_write else 'before write')
        return super().read_aux(port,reg,data,length)


def check_plan_changes(product, donor):
    replay = ChangingPlanReplay(product,donor)
    replay.change_at = None
    for stage in ('lookup','before write','readback'):
        port = replay.prepare(DELL,stale=0x14)
        assert replay.probe(port) == 0 and replay.source(port,0x0a) == (0x0a,2,270000000)
        replay.aux.clear()
        replay.change_at = stage
        assert replay.run_training(port) == IO_ERROR
        assert replay.change_at is None and not replay.native_calls, replay.aux
        writes = [op for op in replay.aux if op[0] == 'W']
        expected = [('W',BANK_WIDTH,b'\x00\x02'),('W',SELECT,b'\xa3')] if stage == 'readback' else []
        assert writes == expected, (stage,replay.aux)
    print('PASS a changed native plan cannot authorize new receiver settings or training patterns')


def check_table_cache(product, donor):
    replay = Replay(product, donor)
    plan = (0x14,1,540000000)
    for extended in (None, 0):
        port = replay.prepare(SHARP,alternate_reset=True,ext=extended)
        assert replay.probe(port) == 0
        assert (replay.port[0x115],replay.port[0x0f],replay.source(port)) == (1,0x14,plan)
        replay.aux.clear()
        replay.fail = ('R',0x10)
        result = replay.probe(port)
        observed = (result,replay.port[0x115],replay.port[0x0f],replay.source(port),replay.aux)
        assert observed == (0,1,0x14,plan,[]), (extended,observed)

        # Invalidation ends the qualification even on the same port object.
        replay.port[0x115] = 0
        assert replay.probe(port) == AUX_ERROR and ('R',0x10,16) in replay.aux
        replay.fail = None
        assert replay.probe(port) == 0 and replay.source(port) == plan

        # HBR2 moved from slot 7 to slot 2 without changing the source plan.
        replay.sink[0x10:0x20] = struct.pack('<8H',*SPARSE,*([0]*(8-len(SPARSE))))
        replay.aux.clear()
        assert replay.run_training(port,fast=extended is not None) == 0
        assert replay.aux[0] == ('R',0x10,16) and replay.sink[SELECT]&7 == 2
    print('PASS table-only cache hits preserve HBR2 without AUX; invalidation and both writers read the live table')

    for change, plan in (('board',(0x0c,2,324000000)), ('platform',(0x0a,2,270000000)),
                         ('config',(0x14,1,540000000))):
        port = replay.prepare(SHARP,ext=0)
        assert replay.probe(port) == 0 and replay.source(port) == (0x14,1,540000000)
        if change == 'platform':
            replay.platform[0xf8] = 0x40
        else:
            replacement = bytearray(replay.config)
            replacement[0x15] = int(change == 'board')
            put(replay.port,0x548,replay.addr(replacement))
        replay.fail = ('R',0x10)
        replay.aux.clear()
        assert replay.probe(port) == AUX_ERROR and replay.port[0x0f] == 0
        assert replay.aux == [('R',0x10,16)], replay.aux
        replay.fail = None
        assert replay.probe(port) == 0 and replay.source(port) == plan
    print('PASS changed board, platform or configuration requires fresh table qualification')

    port = replay.prepare(SHARP,ext=0,lanes=4,ext_lanes=2)
    replay.fail = ('R',0x2200)
    assert replay.probe(port) == 0 and replay.source(port) == (0x14,1,540000000)
    replacement = bytearray(replay.config)
    replacement[0x15] = 1
    put(replay.port,0x548,replay.addr(replacement))
    replay.fail = ('R',0x10)
    replay.aux.clear()
    assert replay.probe(port) == AUX_ERROR and replay.port[0x0f] == 0
    assert ('R',0x2200,16) in replay.aux and ('R',0x10,16) in replay.aux
    assert not any(op[0] == 'W' for op in replay.aux), replay.aux
    replay.fail = None
    assert replay.probe(port) == 0 and replay.port[0x11] == 2
    assert replay.source(port) == (0x0c,2,324000000)
    print('PASS failed extended refresh cannot restore a rate qualified for a different configuration')

    class ChangedOwnerReplay(Replay):
        def read_aux(self, port, reg, data, length):
            result = super().read_aux(port,reg,data,length)
            if reg == 0x10:
                put(self.port,0x548,self.addr(self.replacement_config))
            return result

    changed = ChangedOwnerReplay(product, donor)
    port = changed.prepare(SHARP,alternate_reset=False)
    changed.replacement_config = bytearray(changed.config)
    assert changed.probe(port) == NOT_READY and changed.port[0x0f] == 0, changed.aux
    print('PASS table qualification rejects a port configuration replaced during AUX')


def check_native_table_retries(product, donor):
    replay = Replay(product, donor)
    high = (0x14,1,540000000)
    low = (0x0a,2,270000000)
    explicit = (0x06,2,162000000)
    initial = (8100,13500,27000)
    lower_table = struct.pack('<8H',8100,13500,0,0,0,0,0,0)
    for extended in (None, 0):
        for fast in (False, True):
            for fail_first in (False, True):
                port = replay.prepare(initial,ext=extended)
                assert replay.probe(port) == 0 and replay.source(port) == high
                replay.sink[0x10:0x20] = lower_table
                for attempt in range(2):
                    replay.aux.clear()
                    fail = fail_first and attempt == 0
                    replay.fail = ('W',SELECT) if fail else None
                    result = replay.do_link_training(port,0x06,2,fast=fast)
                    assert result == (AUX_ERROR if fail else 0), (hex(result),replay.aux)
                    assert replay.source_plan() == explicit and replay.baud() == 1620000
                    assert replay.port[0x0f] == 0x0a and replay.port[0x115] == 1
                    assert replay.sink[SELECT]&7 == (5 if fail else 0)
                    assert [op for op in replay.aux if op[0] == 'W'] == [
                        ('W',BANK_LANES,b'\x02'),('W',SELECT,b'\xa0')]
                    assert replay.native_calls == ([] if fail else [('fast' if fast else 'normal',0)])
                    assert not any(op[0] == 'R' and op[1] in (0,0x2200,0x700) for op in replay.aux)

            for probe in (False, True):
                port = replay.prepare(initial,ext=extended)
                assert replay.probe(port) == 0 and replay.source(port) == high
                replay.sink[0x10:0x20] = lower_table
                replay.aux.clear()
                assert replay.run_training(port,fast=fast) == UNSUPPORTED
                assert replay.aux == [('R',0x10,16)] and not replay.native_calls
                assert replay.source_plan() == high and replay.port[0x0f] == 0x0a
                replay.aux.clear()
                if probe:
                    assert replay.probe(port) == 0 and replay.aux == [('R',0x10,16)]
                assert replay.source(port) == low and replay.baud() == 2700000
                assert replay.run_training(port,fast=fast) == 0 and replay.sink[SELECT]&7 == 1

            for unusable in (0, 10800):
                port = replay.prepare(initial,ext=extended)
                assert replay.probe(port) == 0 and replay.source(port) == high
                replay.sink[0x10:0x20] = struct.pack('<8H',unusable,0,0,0,0,0,0,0)
                for _ in range(2):
                    replay.aux.clear()
                    assert replay.do_link_training(port,0x06,2,fast=fast) == UNSUPPORTED
                    assert ('R',0x10,16) in replay.aux and not any(op[0] == 'W' for op in replay.aux)
                    assert replay.port[0x0f] == 0 and replay.port[0x115] == 1
                    assert replay.source_plan() == explicit and replay.baud() == 1620000
                replay.sink[0x10:0x20] = lower_table
                replay.aux.clear()
                assert replay.do_link_training(port,0x06,2,fast=fast) == 0
                assert [op for op in replay.aux if op[0] == 'W'] == [
                    ('W',BANK_LANES,b'\x02'),('W',SELECT,b'\xa0')]
                assert replay.port[0x0f] == 0x0a and replay.port[0x115] == 1
                assert replay.source_plan() == explicit and replay.baud() == 1620000
                assert replay.set_config(port,0) == 0
                assert replay.source(port) == low and replay.baud() == 2700000
                assert replay.run_training(port,fast=fast) == 0 and replay.sink[SELECT]&7 == 1

            port = replay.prepare((),ext=extended)
            assert replay.probe(port) == UNSUPPORTED
            replay.sink[0x10:0x20] = lower_table
            replay.aux.clear()
            assert replay.do_link_training(port,0x06,2,fast=fast) == NOT_READY
            assert not any(op[0] == 'W' for op in replay.aux)
            assert replay.probe(port) == 0
            assert replay.do_link_training(port,0x06,2,fast=fast) == 0
            print(f'PASS native retraining, lower automatic plan and empty-table retry (extended={extended}, fast={fast})')


def check_table_maximum_recovery(product, donor):
    replay = Replay(product,donor)
    high = (0x14,1,540000000)
    low = (0x0a,2,270000000)
    initial = (8100,13500,27000)
    higher_table = struct.pack('<8H',*initial,0,0,0,0,0)
    lower_table = struct.pack('<8H',8100,13500,0,0,0,0,0,0)
    for extended in (None, 0):
        for fast in (False, True):
            for recovery in ('probe','explicit','refresh fault'):
                port = replay.prepare(initial,ext=extended)
                assert replay.probe(port) == 0 and replay.source(port) == high
                replay.sink[0x10:0x20] = lower_table
                replay.aux.clear()
                assert replay.run_training(port,fast=fast) == UNSUPPORTED
                assert replay.aux == [('R',0x10,16)] and not replay.native_calls
                assert replay.probe(port) == 0 and replay.source(port) == low
                assert replay.run_training(port,fast=fast) == 0 and replay.sink[SELECT]&7 == 1

                replay.sink[0x10:0x20] = higher_table
                if recovery == 'refresh fault':
                    replay.after_write = False
                    replay.fail = ('R',0x10)
                    replay.aux.clear()
                    assert replay.probe(port) == 0 and replay.aux == [('R',0x10,16)]
                    assert replay.port[0x0f] == 0x0a and replay.source(port) == low
                    replay.fail = None
                if recovery != 'explicit':
                    replay.aux.clear()
                    assert replay.probe(port) == 0
                    assert replay.port[0x0f] == 0x14 and replay.source(port) == high
                    assert replay.aux == [('R',0x10,16)]
                replay.aux.clear()
                assert replay.do_link_training(port,0x14,1,fast=fast) == 0
                assert replay.source_plan() == high and replay.baud() == 5400000
                assert replay.port[0x0f] == 0x14 and replay.sink[SELECT]&7 == 2
                assert [op for op in replay.aux if op[0] == 'W'] == [
                    ('W',BANK_LANES,b'\x01'),('W',SELECT,b'\xa2')]

            # A live read while training the lower plan can discover a higher
            # maximum. The next plan uses it while this write stays at HBR.
            port = replay.prepare(initial[:2],ext=extended)
            assert replay.probe(port) == 0 and replay.source(port) == low
            replay.sink[0x10:0x20] = higher_table
            assert replay.run_training(port,fast=fast) == 0
            assert replay.source_plan() == low and replay.sink[SELECT]&7 == 1
            assert replay.probe(port) == 0 and replay.source(port) == high
            print(f'PASS live and probed HBR2 recovery, including a transient refresh fault (extended={extended}, fast={fast})')


def check_live_table_qualification(product, donor):
    replay = Replay(product, donor)
    high = (0x14,1,540000000)
    for extended in (None, 0):
        for fast in (False, True):
            port = replay.prepare(SHARP,ext=extended)
            assert replay.probe(port) == 0 and replay.source(port) == high
            replay.fail = ('R',0x10)
            replay.aux.clear()
            assert replay.run_training(port,fast=fast) == AUX_ERROR and replay.aux == [('R',0x10,16)]
            replay.aux.clear()
            assert replay.probe(port) == 0 and replay.source(port) == high and not replay.aux
            replay.fail = None
            assert replay.run_training(port,fast=fast) == 0 and replay.sink[SELECT]&7 == 7
            replay.sink[0x10:0x20] = struct.pack('<8H',*SPARSE,0,0,0,0,0)
            replay.aux.clear()
            assert replay.run_training(port,fast=fast) == 0 and replay.sink[SELECT]&7 == 2
            replay.aux.clear()
            assert replay.probe(port) == 0 and replay.source(port) == high and not replay.aux
            print(f'PASS table slot movement and AUX retry (extended={extended}, fast={fast})')


class ChangingQualificationReplay(Replay):
    event = None
    fail_table_read = 0

    def change_at(self, stage):
        if self.event and stage == self.event[0]:
            _, change = self.event
            self.event = None
            if change == 'ceiling':
                self.platform[0xf8] |= 0x40
            elif change == 'invalid':
                self.port[0x115] = 0
            elif change == 'ddi':
                put(self.replacement_config,0,1,'I')
                put(self.port,0x548,self.addr(self.replacement_config))
                put(self.port,0x120,1,'I')
            elif change == 'access':
                access = C.addressof(self.replacement_access)
                put(self.port,0x578,access)
                put(self.controller,0xc40,access)
            else:
                put(self.port,0x548,self.addr(self.replacement_config))

    def read_aux(self, port, reg, data, length):
        if (reg,length) == (0x10,16) and self.fail_table_read:
            self.fail_table_read -= 1
            if not self.fail_table_read:
                self.aux.append(('R',reg,length))
                C.memset(data,0,length)
                return AUX_ERROR
        result = super().read_aux(port,reg,data,length)
        self.change_at((reg,length))
        return result

    def write_aux(self, port, reg, data, length):
        result = super().write_aux(port,reg,data,length)
        if reg == BANK_LANES:
            self.change_at('lane write')
        return result

    def lookup_path(self, port):
        self.change_at('path lookup')
        return super().lookup_path(port)

    def leave_training(self, branch, result):
        self.change_at('native continuation')
        return super().leave_training(branch,result)


def check_staged_table_retry(product, donor):
    replay = Replay(product,donor)
    for fast in (False, True):
        port = replay.prepare(SHARP,ext=0,lanes=4,ext_lanes=2)
        replay.fail = ('R',0x2200)
        assert replay.probe(port) == 0 and replay.source(port) == (0x14,1,540000000)

        replay.sink[0x10:0x20] = struct.pack('<8H',*DELL,0,0,0,0)
        replay.fail = ('R',0x90)
        replay.aux.clear()
        assert replay.probe(port) == AUX_ERROR
        assert ('R',0x10,16) in replay.aux and ('R',0x90,1) in replay.aux
        assert (replay.port[0x0f],replay.port[0x11],replay.port[0x115]) == (0,4,1)
        assert not any(op[0] == 'W' for op in replay.aux)

        replay.aux.clear()
        assert replay.do_link_training(port,0x06,2,fast=fast) == 0
        assert replay.source_plan() == (0x06,2,162000000) and replay.baud() == 1620000
        assert replay.port[0x0f] == 0x0a and replay.sink[SELECT]&7 == 0
        assert replay.aux[0] == ('R',0x10,16)
        assert not any(op[0] == 'R' and op[1] in (0,0x90,0x2200) for op in replay.aux)
        assert [op for op in replay.aux if op[0] == 'W'] == [
            ('W',BANK_LANES,b'\x02'),('W',SELECT,b'\xa0')]
        assert replay.native_calls == [('fast' if fast else 'normal',0)]
    print('PASS failed staged DSC read retires absent HBR2 and preserves direct native RBR retry')


def check_ceiling_refresh_retry(product, donor):
    replay = ChangingQualificationReplay(product,donor)
    hbr = (0x0a,2,270000000)
    for change, table, old_cap, new_cap in (
        ('same',SHARP,0x40,0x40), ('raised',SHARP,0x40,0), ('lowered',DELL,0,0x40),
    ):
        for fault in ('one-shot', 'persistent'):
            for fast in (False,True):
                port = replay.prepare(table,ext=0,cap=old_cap,lanes=4,ext_lanes=2)
                replay.fail = ('R',0x2200)
                assert replay.probe(port) == 0 and replay.source(port) == hbr
                replay.platform[0xf8] = new_cap
                replay.fail = ('R',0x10) if fault == 'persistent' else None
                # Inject the one-shot at WEX qualification after the staged
                # native decode has already observed the same receiver table.
                replay.fail_table_read = 2 if fault == 'one-shot' else 0
                replay.aux.clear()
                assert replay.probe(port) == 0, (change,fault,replay.aux)
                assert replay.aux.count(('R',0x10,16)) == 2 and not replay.fail_table_read
                assert not any(op == 'W' for op,_,_ in replay.aux)
                assert (replay.port[0x0f],replay.port[0x11],replay.port[0x115]) == (0x0a,4,1)
                assert replay.source(port) == hbr and replay.baud() == 2700000

                replay.fail = None
                replay.aux.clear()
                assert replay.do_link_training(port,0x0a,2,fast=fast) == 0, (change,fault,replay.aux)
                assert replay.source_plan() == hbr and replay.baud() == 2700000
                assert replay.native_calls == [('fast' if fast else 'normal',0)]
                assert replay.aux[0] == ('R',0x10,16) and replay.aux.count(('R',SELECT,1)) == 2
                assert not any(op == 'R' and reg in (0,0x2200) for op,reg,_ in replay.aux)
                assert [op for op in replay.aux if op[0] == 'W'] == [
                    ('W',BANK_LANES,b'\x02'),('W',SELECT,b'\xa3')]
        print(f'PASS staged HBR x2 after a one-shot or persistent table fault and direct normal/fast retry ({change} ceiling)')


def check_ceiling_requalification(product, donor):
    replay = ChangingQualificationReplay(product,donor)
    # The warm cache and a staged failure after observing the live table
    # both preserve the old plan. A later probe must still discover HBR2.
    for extended in (None,0):
        port = replay.prepare(SHARP,ext=extended,cap=0x40,lanes=4,ext_lanes=2)
        replay.fail = ('R',0x2200) if extended is not None else None
        assert replay.probe(port) == 0 and replay.source(port) == (0x0a,2,270000000)
        replay.platform[0xf8] = 0
        replay.fail = ('R',0x10 if extended is None else 0x90)
        for _ in range(2):
            replay.aux.clear()
            assert replay.probe(port) == 0 and replay.source(port) == (0x0a,2,270000000)
            assert ('R',0x10,16) in replay.aux and not any(op == 'W' for op,_,_ in replay.aux)
        replay.fail = None
        replay.aux.clear()
        assert replay.probe(port) == 0 and replay.source(port) == (0x14,1,540000000)
        assert ('R',0x10,16) in replay.aux
    print('PASS a retained HBR after warm or staged requalification failure leaves HBR2 discovery pending')

    for staged, remove_hbr in ((False,False),(True,False),(True,True)):
        for fast in (False,True):
            port = replay.prepare(SHARP,ext=0 if staged else None,cap=0x40 if remove_hbr else 0,
                                  lanes=4,ext_lanes=2)
            replay.fail = ('R',0x2200) if staged else None
            assert replay.probe(port) == 0 and replay.port[0x0f] == (0x0a if remove_hbr else 0x14)
            replay.platform[0xf8] = 0 if remove_hbr else 0x40
            if remove_hbr:
                replay.sink[0x10:0x20] = struct.pack('<8H',8100,0,0,0,0,0,0,0)
            replay.fail = ('R',0x90 if staged else 0x10)
            replay.aux.clear()
            assert replay.probe(port) == AUX_ERROR and replay.port[0x0f] == 0
            assert replay.port[0x115] == 1 and ('R',0x10,16) in replay.aux
            assert not any(op == 'W' for op,_,_ in replay.aux)

            replay.fail = None
            replay.aux.clear()
            assert replay.do_link_training(port,0x0a if remove_hbr else 0x14,2,fast=fast) == UNSUPPORTED
            assert not any(op == 'W' for op,_,_ in replay.aux) and not replay.native_calls
            assert (('R',0x10,16) in replay.aux) == remove_hbr
            replay.aux.clear()
            assert replay.do_link_training(port,0x06,2,fast=fast) == 0
            assert replay.source_plan() == (0x06,2,162000000) and replay.baud() == 1620000
            assert not any(op == 'R' and reg in (0,0x2200) for op,reg,_ in replay.aux)
            assert [op for op in replay.aux if op[0] == 'W'] == [
                ('W',BANK_LANES,b'\x02'),('W',SELECT,b'\xa0')]
            assert replay.port[0x0f] == (0x06 if remove_hbr else 0x0a)
    print('PASS a ceiling-excluded or absent automatic rate is retired and a direct live RBR retry works')

    port = replay.prepare(SHARP,cap=0x40)
    assert replay.probe(port) == 0 and replay.source(port) == (0x0a,2,270000000)
    replay.platform[0xf8] = 0
    replay.event = ((0x10,16),'ceiling')
    replay.aux.clear()
    assert replay.probe(port) == NOT_READY and replay.aux == [('R',0x10,16)]
    assert replay.port[0x0f] == 0x0a and replay.event is None
    replay.aux.clear()
    assert replay.do_link_training(port,0x0a,2) == 0
    assert replay.source_plan() == (0x0a,2,270000000) and replay.sink[SELECT]&7 == 3
    assert replay.aux[0] == ('R',0x10,16)
    print('PASS a ceiling change during table verification preserves the in-limit plan for a direct retry')


def check_canceled_probe_ownership(product, donor):
    replay = ChangingQualificationReplay(product,donor)
    for prior_probe, legacy in ((False,0x0a),(True,0x0a),(True,0)):
        port = replay.prepare(SHARP if not legacy else (),legacy=legacy)
        if prior_probe:
            assert replay.probe(port) == 0
            replay.port[0x115] = 0
        replay.replacement_config = bytearray(replay.config)
        replay.fail = ('R',0)
        replay.event = ((0,16),'owner')
        assert replay.probe(port) == AUX_ERROR and replay.event is None
        replay.fail = None
        replay.port[0x11] = 2 # Lane limit consumed by the native AGDC request.
        replay.aux.clear()
        status = replay.do_link_training(port,0x0a,2)
        writes = [op for op in replay.aux if op[0] == 'W']
        assert ('R',0x10,16) not in replay.aux
        if legacy:
            assert status == 0 and replay.source_plan() == (0x0a,2,270000000)
            assert writes == [('W',BANK_WIDTH,b'\x0a\x02')]
        else:
            assert status == NOT_READY and not writes and not replay.native_calls
            assert replay.set_config(port,0) == 0
            assert replay.probe(port) == 0 and replay.source(port) == (0x14,1,540000000)
            assert replay.run_training(port) == 0 and replay.sink[SELECT]&7 == 7
    print('PASS config switch during failed base read cancels training only for confirmed table ownership')


def check_qualification_boundaries(product, donor):
    replay = ChangingQualificationReplay(product,donor,panel_mask=3)
    for extended in (None, 0):
        for cold in (True, False):
            for change in ('ceiling','invalid','owner','access'):
                put(replay.controller,0xc40,C.addressof(replay.access))
                port = replay.prepare(SHARP,ext=extended,alternate_reset=False)
                replay.replacement_config = bytearray(replay.config)
                replay.replacement_access = C.c_uint64(replay.access.value)
                if not cold:
                    assert replay.probe(port) == 0 and replay.source(port) == (0x14,1,540000000)
                    replay.sink[0x10:0x20] = bytes(16)
                    assert replay.run_training(port) == UNSUPPORTED
                    assert replay.port[0x0f] == 0 and replay.port[0x115] == 1
                    replay.sink[0x10:0x20] = struct.pack('<8H',*SHARP)
                replay.event = ((0x10,16),change)
                assert replay.probe(port) == NOT_READY and replay.port[0x0f] == 0, (
                    extended,cold,change,replay.port[0x115],replay.aux)
                assert replay.event is None
                assert replay.probe(port) == 0
                expected = (0x0a,2,270000000) if change == 'ceiling' else (0x14,1,540000000)
                assert replay.source(port) == expected
                print(f'PASS qualification interrupted by {change} (extended={extended}, cold={cold})')

    put(replay.controller,0xc40,C.addressof(replay.access))
    for ready in (False, True):
        for change in ('ceiling','invalid','owner'):
            port = replay.prepare(SHARP,ext=0,lanes=4,ext_lanes=2)
            replay.replacement_config = bytearray(replay.config)
            replay.fail = ('R',0x2200)
            assert replay.probe(port) == 0 and replay.source(port) == (0x14,1,540000000)
            if ready:
                replay.fail = ('R',0x10)
            replay.event = ((0x2200,16),change)
            replay.aux.clear()
            result = replay.probe(port)
            if not ready and change != 'owner':
                # The new ceiling or cold cache can qualify from a fresh read.
                expected = 0x0a if change == 'ceiling' else 0x14
                assert (result,replay.port[0x0f]) == (0,expected) and ('R',0x10,16) in replay.aux, replay.aux
            else:
                assert result != 0, (ready,change,replay.aux)
                if change != 'owner':
                    assert replay.port[0x0f] == 0, replay.aux
            replay.fail = None
            assert replay.probe(port) == 0
            expected = (0x0a,2,270000000) if change == 'ceiling' else (0x14,1,540000000)
            assert replay.source(port) == expected
            print(f'PASS extended refresh with {change} (inputs ready={ready})')


    for change in ('table','ceiling','invalid','owner'):
        # A failed staged refresh must neither resurrect a disproved table
        # maximum nor publish the speculative replacement for a changed owner.
        port = replay.prepare(SHARP,ext=0,lanes=4,ext_lanes=2,alternate_reset=change == 'table')
        replay.replacement_config = bytearray(replay.config)
        replay.fail = ('R',0x2200)
        assert replay.probe(port) == 0 and replay.source(port) == (0x14,1,540000000)
        if change == 'table':
            replay.sink[0x10:0x20] = struct.pack('<8H',*DELL,0,0,0,0)
            replay.fail = ('R',0x90)
        else:
            replay.fail = ('R',0x10) if change == 'ceiling' else None
            replay.event = ((0x10,16),change)
        replay.aux.clear()
        result = replay.probe(port)
        assert result != 0 and replay.port[0x0f] == 0, (change,hex(result),replay.aux)
        assert ('R',0x10,16) in replay.aux and not any(op[0] == 'W' for op in replay.aux)
        if change == 'invalid':
            assert replay.port[0x115] == 0
        if change == 'ceiling':
            replay.fail = None
            replay.aux.clear()
            assert replay.do_link_training(port,0x06,2) == 0
            assert replay.source_plan() == (0x06,2,162000000) and replay.sink[SELECT]&7 == 0
            assert ('R',0x10,16) in replay.aux and ('R',0,16) not in replay.aux
            assert replay.set_config(port,0) == 0
        elif change != 'table':
            replay.aux.clear()
            assert replay.do_link_training(port,0x06,2) == NOT_READY and not replay.native_calls
            assert not any(op[0] == 'W' for op in replay.aux)
            assert replay.set_config(port,0) == 0
        replay.fail = None
        assert replay.probe(port) == 0
        expected = (0x0a,2,270000000) if change in ('table','ceiling') else (0x14,1,540000000)
        assert replay.source(port) == expected
        print(f'PASS staged refresh cannot restore the old maximum after {change}')


    for ext in (None, 0x14):
        port = replay.prepare(SHARP,legacy=0x14,ext=ext)
        replay.replacement_config = bytearray(replay.config)
        if ext:
            replay.fail = ('R',0x2200)
            assert replay.probe(port) == 0
            replay.fail = None
        replay.event = ((0x90,1),'owner')
        assert replay.probe(port) == 0 and replay.port[0x0f] == 0x14
        assert replay.event is None
    old_port, old_config = replay.port, replay.config
    newer = replay.prepare(SHARP,legacy=0x14)
    assert replay.probe(newer) == 0 and replay.source(newer) == (0x14,1,540000000)
    replay.port, replay.config = old_port, old_config
    replay.port[0x115] = 0
    assert replay.source(port) == (0x14,1,540000000)
    replay.aux.clear()
    assert replay.run_training(port) == 0 and replay.aux == [('W',BANK_WIDTH,b'\x14\x81')]
    print('PASS explicit-capability probes and unowned legacy training preserve native behavior')

    for ext in (None, 0):
        for change in ('owner','ddi'):
            port = replay.prepare(SHARP,ext=ext)
            replay.replacement_config = bytearray(replay.config)
            if ext is not None:
                replay.fail = ('R',0x2200)
                assert replay.probe(port) == 0
                replay.fail = None
            replay.event = ((0x90,1),change)
            assert replay.probe(port) == NOT_READY and replay.event is None
            replay.aux.clear()
            assert replay.run_training(port) == NOT_READY and not replay.aux
            assert replay.probe(port) == 0 and ('R',0,16) in replay.aux
            assert replay.source(port) == (0x14,1,540000000)
            assert replay.run_training(port) == 0 and replay.sink[SELECT]&7 == 7
    port = replay.prepare(SHARP)
    assert replay.probe(port) == 0 and replay.source(port) == (0x14,1,540000000)
    replay.replacement_config = bytearray(replay.config)
    replay.event = ('before training','ddi')
    replay.change_at('before training')
    replay.aux.clear()
    assert replay.run_training(port) == NOT_READY and not replay.aux
    assert replay.probe(port) == 0 and ('R',0,16) in replay.aux
    assert replay.source(port) == (0x14,1,540000000)
    assert replay.run_training(port) == 0 and replay.sink[SELECT]&7 == 7
    print('PASS config or DDI replacement retries through the table writer')

    port = replay.prepare(SHARP)
    assert replay.probe(port) == 0 and replay.source(port) == (0x14,1,540000000)
    replay.replacement_access = C.c_uint64(replay.access.value)
    replay.event = ('before training','access')
    replay.change_at('before training')
    replay.sink[0x700] = 2
    replay.aux.clear()
    assert replay.run_training(port) == NOT_READY and not replay.aux
    assert replay.probe(port) == UNSUPPORTED and ('R',0x700,1) in replay.aux
    assert replay.port[0x0f] == 0
    print('PASS replacing AUX access requires the new receiver revision before table training')


def check_writer_qualification(product, donor):
    replay = ChangingQualificationReplay(product,donor)
    for fast in (False, True):
        port = replay.prepare(SHARP)
        assert replay.probe(port) == 0 and replay.source(port) == (0x14,1,540000000)
        replay.platform[0xf8] |= 0x40
        replay.aux.clear()
        assert replay.run_training(port,fast=fast) == UNSUPPORTED and not replay.aux
        assert replay.probe(port) == 0 and replay.source(port) == (0x0a,2,270000000)
        assert replay.run_training(port,fast=fast) == 0

        for stage, change in (('before training','owner'), ('before training','invalid'),
                              ('path lookup','owner'), ('lane write','invalid'),
                              ((0x10,16),'ceiling'), ('lane write','ceiling')):
            port = replay.prepare(SHARP)
            replay.replacement_config = bytearray(replay.config)
            assert replay.probe(port) == 0 and replay.source(port) == (0x14,1,540000000)
            replay.aux.clear()
            replay.event = (stage,change)
            if stage == 'before training':
                replay.change_at(stage)
            assert replay.run_training(port,fast=fast) == NOT_READY
            assert replay.event is None and replay.sink[SELECT]&7 == 5, replay.aux
            writes = [op for op in replay.aux if op[0] == 'W']
            assert writes == ([('W',BANK_LANES,b'\x81')] if stage == 'lane write' else []), replay.aux
            if change == 'ceiling':
                assert replay.port[0x0f] == 0 and replay.port[0x115] == 1
                replay.aux.clear()
                assert replay.do_link_training(port,0x0a,2,fast=fast) == 0
                assert replay.source_plan() == (0x0a,2,270000000) and replay.sink[SELECT]&7 == 3
                assert ('R',0x10,16) in replay.aux and ('R',0,16) not in replay.aux

        port = replay.prepare((8100,13500),cap=0x40)
        assert replay.probe(port) == 0 and replay.port[0x0f] == 0x0a
        replay.sink[0x10:0x20] = struct.pack('<8H',8100,27000,0,0,0,0,0,0)
        assert replay.do_link_training(port,0x06,2,fast=fast) == 0
        assert replay.port[0x0f] == 0x06 and replay.sink[SELECT]&7 == 0

        for change in ('owner','invalid','ceiling'):
            port = replay.prepare((8100,13500,27000))
            replay.replacement_config = bytearray(replay.config)
            assert replay.probe(port) == 0 and replay.port[0x0f] == 0x14
            replay.sink[0x10:0x20] = struct.pack('<8H',8100,13500,40500,0,0,0,0,0)
            # The receiver accepted RBR, but the native continuation can
            # change the owner, source ceiling or cache lifetime before exit.
            replay.event = ('native continuation',change)
            assert replay.do_link_training(port,0x06,2,fast=fast) == 0
            assert replay.event is None and replay.sink[SELECT]&7 == 0
            assert replay.port[0x0f] == (0 if change == 'ceiling' else 0x14), (change,replay.aux)
    print('PASS writer refuses a stale ceiling or owner and stops writes on native invalidation')


def check_published_automatic_rate(product, donor):
    replay = ChangingQualificationReplay(product,donor)
    for fast in (False,True):
        for keep_hbr in (True,False):
            port = replay.prepare((8100,13500,27000),stale=0)
            assert replay.probe(port) == 0 and replay.connection_max_rate(port) == 0x14
            replay.sink[0x10:0x20] = struct.pack('<8H',8100,13500,0,0,0,0,0,0)
            assert replay.do_link_training(port,0x06,2,fast=fast) == 0
            assert replay.source_plan() == (0x06,2,162000000)
            assert replay.connection_max_rate(port) == 0x0a

            replay.sink[0x10:0x20] = struct.pack('<8H',8100,13500 if keep_hbr else 0,0,0,0,0,0,0)
            replay.event = ((0x10,16),'ceiling')
            replay.aux.clear()
            assert replay.do_link_training(port,0x06,2,fast=fast) == NOT_READY
            assert replay.event is None and replay.aux.count(('R',0x10,16)) == 1, replay.aux
            assert all(op == 'R' and reg not in (0,0x2200) for op,reg,_ in replay.aux), replay.aux
            assert replay.connection_max_rate(port) == (0x0a if keep_hbr else 0)

            if not keep_hbr:
                assert replay.do_link_training(port,0x06,2,fast=fast) == 0
                assert replay.connection_max_rate(port) == 0x06
                continue
            assert replay.set_config(port,0) == 0 and replay.source(port) == (0x0a,2,270000000)
            assert replay.run_training(port,fast=fast) == 0 and replay.sink[SELECT]&7 == 1
    print('PASS native link attribute sees the same published maximum as automatic planning between requests')


def run_cases(product, donor):
    check_table_cache(product,donor)
    check_staged_table_retry(product,donor)
    check_ceiling_refresh_retry(product,donor)
    check_ceiling_requalification(product,donor)
    check_table_maximum_recovery(product,donor)
    check_canceled_probe_ownership(product,donor)
    check_native_table_retries(product,donor)
    check_live_table_qualification(product,donor)
    check_qualification_boundaries(product,donor)
    check_writer_qualification(product,donor)
    check_published_automatic_rate(product,donor)
    replay = Replay(product,donor)
    expect_link(replay,DELL,2700000,3,2,caps={'stale':0x14,'old_selector':0xa3})
    expect_link(replay,SHARP,5400000,7,1,fast=True,caps={'old_selector':0xa0})
    expect_link(replay,SPARSE,5400000,2,1,caps={'alternate_reset':False},phase_result=PHASE_ERROR)
    expect_link(replay,SPARSE,1620000,0,2,request=0x06)
    expect_link(replay,SPARSE,5400000,7,1,training_table=SHARP)
    expect_link(replay,SHARP,2700000,3,2,caps={'cap':0x40})
    expect_link(replay,SHARP,3240000,4,2,caps={'board_rate':True},bpp=30)
    expect_link(replay,(16200,),3240000,0,2)
    expect_link(replay,SHARP,5400000,7,1,caps={'legacy':0x14,'ext':0})
    expect_link(replay,(8100,40500),8100000,1,1)

    for fast in (False, True):
        port = replay.prepare(DELL,stale=0x14)
        assert replay.probe(port) == 0 and replay.source(port,0x0a) == (0x0a,2,270000000)
        replay.aux.clear()
        replay.path_results = [False]
        state = bytes(replay.sink)
        assert replay.run_training(port,fast=fast) == PHASE_ERROR
        assert replay.lookups == [(False,())], replay.lookups
        assert not replay.aux and not replay.native_calls and bytes(replay.sink) == state, replay.aux
    print('PASS native path rejection preserves stale bandwidth and selector with zero training AUX traffic')

    for fast_path, fast_result in ((False,0),(True,PHASE_ERROR)):
        port = replay.prepare(DELL,stale=0x14)
        assert replay.probe(port) == 0 and replay.source(port,0x0a) == (0x0a,2,270000000)
        replay.aux.clear()
        replay.path_results = [True,fast_path]
        assert replay.run_training(port,fast=True,fast_result=fast_result) == 0
        assert replay.lookups == [(True,()),(fast_path,())], replay.lookups
        assert replay.native_calls == ([('fast',0)] if fast_path else [])+[('normal',0)]
        assert [op for op in replay.aux if op[0] == 'W'] == [
            ('W',BANK_WIDTH,b'\x00\x02'),('W',SELECT,b'\xa3')]
    print('PASS fast refusal defers setting to normal fallback; fast failure reuses a committed setting')

    for fast in (False, True):
        port = replay.prepare(DELL,stale=0x14)
        assert replay.probe(port) == 0 and replay.source(port,0x0a) == (0x0a,2,270000000)
        replay.aux.clear()
        replay.fail = ('W',SELECT)
        assert replay.run_training(port,fast=fast) == AUX_ERROR
        assert not replay.native_calls, replay.native_calls
        assert [op for op in replay.aux if op[0] == 'W'] == [
            ('W',BANK_WIDTH,b'\x00\x02'),('W',SELECT,b'\xa3')]
    print('PASS table write failure exits either training path without fallback writes or training patterns')
    check_plan_changes(product,donor)

    for opts in ({'legacy':0x14},{'ext':0x14},{'legacy':0x14,'ddi':1,'port_type':1}):
        port = replay.prepare(SHARP,**opts)
        assert replay.probe(port) == 0
        replay.source(port)
        replay.aux.clear()
        assert replay.run_training(port) == 0
        assert replay.aux == [('W',BANK_WIDTH,b'\x14\x81')], ('legacy path changed',replay.aux)
        replay.fail = ('W',BANK_WIDTH)
        replay.aux.clear()
        assert replay.run_training(port) == 0
        assert replay.native_calls == [('normal',AUX_ERROR)]
        assert replay.aux == [('W',BANK_WIDTH,b'\x14\x81')], replay.aux
    port = replay.prepare(SHARP,ddi=1,port_type=1)
    replay.probe(port)
    replay.source(port)
    replay.aux.clear()
    replay.run_training(port)
    assert len(replay.aux) == 1 and replay.aux[0][:2] == ('W',BANK_WIDTH), replay.aux
    print('PASS existing legacy eDP, extended legacy caps and external DP bypass')

    # Native explicit HBR is usable before a capability probe, and a failed
    # probe does not make a subsequent native HBR request table-dependent.
    for failed_probe in (False, True):
        port = replay.prepare((),legacy=0x0a)
        if failed_probe:
            replay.fail = ('R',0)
            result = replay.probe(port)
            assert result == AUX_ERROR, (hex(result),replay.aux)
            replay.fail = None
        replay.port[0x11] = 2 # Lane limit consumed by the native AGDC request.
        replay.aux.clear()
        assert replay.do_link_training(port,0x0a,2) == 0
        assert replay.source_plan() == (0x0a,2,270000000) and replay.baud() == 2700000
        assert [op for op in replay.aux if op[0] == 'W'] == [('W',BANK_WIDTH,b'\x0a\x02')]
    print('PASS native explicit HBR before and after a failed probe')

    for table, opts in (((10800,12150),{}), ((8100,0,27000),{'cap':0x40}),
                        (SHARP,{'edp_revision':2})):
        port = replay.prepare(table,**opts)
        result = replay.probe(port)
        if table == (8100,0,27000):
            assert result == 0 and replay.port[0x0f] == 6, 'native cap included a slot after the terminator'
        else:
            assert result == UNSUPPORTED and replay.port[0x0f] == 0, ('unsupported panel advertised',result)
    for reg in (0x700,0x10):
        port = replay.prepare(DELL,alternate_reset=False)
        replay.fail = ('R',reg)
        assert replay.probe(port) == AUX_ERROR and replay.port[0x115] == 1, ('optional probe failure',reg,replay.aux)
        replay.fail = None
        replay.aux.clear()
        assert replay.probe(port) == 0 and ('R',reg,1 if reg == 0x700 else 16) in replay.aux, (
            'cached native probe did not recover after AUX failure',reg,replay.aux)
        assert replay.source(port) == (0x0a,2,270000000)
        assert replay.run_training(port) == 0 and replay.sink[SELECT]&7 == 3
    print('PASS cached native probe retries a failed eDP revision or rate-table read')

    for base, extended in ((0x14,0),(0,0x14)):
        port = replay.prepare(DELL,legacy=base,ext=extended,lanes=4,ext_lanes=2)
        replay.fail = ('R',0x2200)
        assert replay.probe(port) == 0 and replay.port[0x11] == 4, ('native base fallback',replay.aux)
        fallback = (0x14,1,540000000) if base else (0x0a,2,270000000)
        assert replay.source(port) == fallback
        replay.fail = None
        replay.aux.clear()
        assert replay.probe(port) == 0 and ('R',0x2200,16) in replay.aux and replay.port[0x11] == 2, (
            'cached native probe did not rebuild extended capabilities',base,extended,replay.aux)
        plan = (0x14,1,540000000) if extended else (0x0a,2,270000000)
        assert replay.source(port) == plan and replay.baud() == plan[0]*270000
        assert replay.run_training(port) == 0
        expected = (5,0x14) if extended else (3,0)
        assert (replay.sink[SELECT]&7,replay.sink[BANK_WIDTH]) == expected

        replay.after_write = False
        replay.fail = ('R',0x2200)
        replay.aux.clear()
        assert replay.probe(port) == 0
        assert replay.source(port) == plan and replay.baud() == plan[0]*270000, (
            'known extended capabilities changed after another AUX failure',base,extended,replay.aux)
        assert replay.run_training(port) == 0
        assert (replay.sink[SELECT]&7,replay.sink[BANK_WIDTH]) == expected, (
            'known extended capabilities changed the receiver wire format',base,extended,replay.aux)
    print('PASS stale base fallback refreshes in both directions; verified extended caps survive a later AUX fault')

    for base, extended, faults in (
        (0x14, 0x14, (0, 0x2200, 0x90)),
        (0x14, 0, (0x700, 0x10)),
        (0, 0x14, (0, 0x90)),
    ):
        port = replay.prepare(DELL, legacy=base, ext=extended, lanes=4, ext_lanes=2,
                              alternate_reset=False)
        replay.fail = ('R', 0x2200)
        assert replay.probe(port) == 0 and replay.port[0x115] == 1
        fallback = replay.source(port)
        old_cache = bytes(replay.port[0x0c:0x114])
        for reg in faults:
            replay.fail = ('R', reg)
            replay.aux.clear()
            assert replay.probe(port) == 0, ('working base lost on refresh failure', base, extended, reg, replay.aux)
            assert replay.port[0x115] == 1 and bytes(replay.port[0x0c:0x114]) == old_cache
            assert replay.source(port) == fallback
            assert not any(op[0] == 'W' for op in replay.aux), ('refresh wrote to receiver', replay.aux)
            if reg == 0:
                assert replay.aux == [('R', 0, 16)], replay.aux
            if reg == 0x2200:
                assert replay.aux == [('R', 0, 16), ('R', 0x2200, 16)], replay.aux
        replay.fail = None
        replay.aux.clear()
        assert replay.probe(port) == 0 and replay.port[0x11] == 2
        assert replay.aux.count(('R', 0, 16)) == replay.aux.count(('R', 0x2200, 16)) == 1
        assert replay.source(port) == ((0x14, 1, 540000000) if extended else (0x0a, 2, 270000000))
    print('PASS failed refresh preserves the usable native cache and a successful retry updates the link plan')

    class InvalidatedCacheReplay(Replay):
        invalidate = False

        def read_aux(self, port, reg, data, length):
            if self.invalidate and reg == 0:
                self.port[0x115] = 0
                self.invalidate = False
            return super().read_aux(port, reg, data, length)

    invalidated = InvalidatedCacheReplay(product, donor)
    port = invalidated.prepare(DELL, legacy=0x14, ext=0x14)
    invalidated.fail = ('R', 0x2200)
    assert invalidated.probe(port) == 0 and invalidated.port[0x115] == 1
    invalidated.invalidate = True
    invalidated.fail = ('R', 0x90)
    assert invalidated.probe(port) == AUX_ERROR and invalidated.port[0x115] == 0
    print('PASS a native invalidation during AUX I/O cannot reinstate the old cache')

    class RefreshAuxReplay(Replay):
        late_faults = ()
        transient_fault = None

        def read_aux(self, port, reg, data, length):
            if (reg, length) == self.transient_fault:
                self.transient_fault = None
                self.aux.append(('R', reg, length))
                C.memset(data, 0, length)
                return AUX_ERROR
            if (reg, length) in self.late_faults:
                self.aux.append(('R', reg, length))
                return AUX_ERROR
            return super().read_aux(port, reg, data, length)

    for board, fault in ((0, (0x60, 16)), (0x20, None)):
        late = RefreshAuxReplay(product, donor)
        port = late.prepare(DELL, legacy=0x14, ext=0x0a, lanes=4, ext_lanes=2, cap=board)
        late.sink[0x60:0x62] = b'\x01\x21'
        late.late_faults = ((0x2200, 16),)
        assert late.probe(port) == 0 and late.port[0x115] == 1 and late.port[0x108] == 0x11
        expected = late.source(port)
        prior_caps = bytes(late.port[0x0c:0x114])
        late.late_faults = (fault,) if fault else ()
        if board:
            late.sink[0x600] = 2  # D0 has not been observed for this refresh.
        late.aux.clear()
        assert late.probe(port) == 0 and late.port[0x115] == 1
        assert not any(op[0] == 'W' for op in late.aux), late.aux
        assert bytes(late.port[0x0c:0x114]) == prior_caps
        assert late.source(port) == expected
        if fault:
            assert ('R', *fault) in late.aux and ('R', 0x90, 1) in late.aux, late.aux
            late.late_faults = ()
        else:
            assert ('R', 0x600, 1) in late.aux
            late.sink[0x600] = 1  # Native can now verify D0 without a write.
            late.transient_fault = (0x600, 1)
        late.aux.clear()
        assert late.probe(port) == 0 and late.port[0x0f] == 0x0a and late.port[0x11] == 2
        assert not any(op[0] == 'W' for op in late.aux), late.aux
        if board:
            assert late.aux.count(('R', 0x600, 1)) == 2
    print('PASS speculative refresh preserves DSC on a new read error and does not rewrite verified D0')

    optional = RefreshAuxReplay(product, donor)
    port = optional.prepare(DELL, legacy=0x14, ext=0x0a, lanes=4, ext_lanes=2)
    optional.late_faults = ((0x2200, 16), (0x2210, 1))
    assert optional.probe(port) == 0 and optional.port[0x115] == 1 and optional.port[0x11] == 4
    optional.late_faults = ((0x2210, 1), (0x2210, 4))
    optional.aux.clear()
    assert optional.probe(port) == 0 and optional.port[0x115] == 1 and optional.port[0x11] == 2, optional.aux
    assert optional.port[0x0f] == 0x0a and ('R', 0x2210, 4) in optional.aux
    print('PASS repeated unavailable reads and a missing extended detail with no native stores permit refresh')

    no_dsc = RefreshAuxReplay(product, donor)
    port = no_dsc.prepare(DELL, legacy=0x14, ext=0x0a, lanes=4, ext_lanes=2)
    no_dsc.sink[0] = 0x12
    no_dsc.late_faults = ((0x2200, 16),)
    assert no_dsc.probe(port) == 0 and no_dsc.port[0x105] == 0
    assert ('R', 0x60, 16) not in no_dsc.aux
    no_dsc.late_faults = ((0x60, 16),)
    no_dsc.aux.clear()
    assert no_dsc.probe(port) == 0 and no_dsc.port[0x105] == 0 and no_dsc.port[0x11] == 2, no_dsc.aux
    assert ('R', 0x60, 1) in no_dsc.aux and ('R', 0x60, 16) in no_dsc.aux
    assert no_dsc.source(port) == (0x0a, 2, 270000000)
    print('PASS a missing DSC detail read can leave DSC unavailable when a fresh one-byte read confirms it')

    for fault in ((0x700, 1), (0x10, 16)):
        explicit = RefreshAuxReplay(product, donor)
        port = explicit.prepare(DELL, legacy=0x14, ext=0x0a, lanes=4, ext_lanes=2)
        explicit.sink[13] = 0  # Only the extended block asks for a rate table.
        explicit.late_faults = ((0x2200, 16),)
        assert explicit.probe(port) == 0 and ('R', 0x10, 16) not in explicit.aux
        assert explicit.source(port) == (0x14, 1, 540000000)
        explicit.late_faults = (fault,)
        explicit.aux.clear()
        assert explicit.probe(port) == 0 and ('R', *fault) in explicit.aux
        assert explicit.source(port) == (0x0a, 2, 270000000)
    print('PASS optional table inputs can be unavailable when neither explicit rate depends on them')

    table_selected = RefreshAuxReplay(product, donor)
    port = table_selected.prepare(DELL, legacy=0x06, ext=0x06, lanes=4, ext_lanes=2)
    table_selected.late_faults = ((0x2200, 16),)
    assert table_selected.probe(port) == 0 and table_selected.port[0x0f] == 0x0a
    established = table_selected.source(port)
    table_selected.late_faults = ((0x10, 16),)
    assert table_selected.probe(port) == 0 and table_selected.port[0x11] == 4
    assert table_selected.source(port) == established
    table_selected.late_faults = ()
    assert table_selected.probe(port) == 0 and table_selected.port[0x0f] == 0x0a
    assert table_selected.port[0x11] == 2
    print('PASS a missing rate table cannot drop an explicit rate previously raised by the table')

    for fault in ((0x700, 1), (0x10, 16)):
        recovered = RefreshAuxReplay(product, donor)
        port = recovered.prepare(SHARP, legacy=0, ext=0x0a, lanes=4, ext_lanes=2)
        recovered.late_faults = ((0x2200, 16),)
        recovered.transient_fault = fault
        assert recovered.probe(port) == 0 and recovered.source(port) == (0x14, 1, 540000000)
        assert recovered.aux.count(('R', *fault)) == 2
        prior_caps = bytes(recovered.port[0x0c:0x114])

        recovered.late_faults = ()
        recovered.transient_fault = fault
        recovered.aux.clear()
        assert recovered.probe(port) == 0 and ('R', *fault) in recovered.aux
        assert bytes(recovered.port[0x0c:0x114]) == prior_caps
        assert recovered.source(port) == (0x14, 1, 540000000)
        assert recovered.probe(port) == 0 and recovered.port[0x11] == 2
    print('PASS matching native failures preserve the old plan qualified by a successful WEX reread')

    no_plan = RefreshAuxReplay(product, donor)
    port = no_plan.prepare((), legacy=0, ext=0x0a, lanes=4, ext_lanes=2)
    no_plan.late_faults = ((0x2200, 16),)
    assert no_plan.probe(port) == UNSUPPORTED and no_plan.port[0x115] == 1
    assert no_plan.source(port) == (0, 0, 0)
    no_plan.late_faults = ((0x10, 16),)
    no_plan.aux.clear()
    assert no_plan.probe(port) == 0 and ('R', 0x10, 16) in no_plan.aux
    assert no_plan.source(port) == (0x0a, 2, 270000000)
    print('PASS a native cache with no usable rate admits a newly available explicit rate')

    for fault in ((0x700, 1), (0x10, 16)):
        new_table = RefreshAuxReplay(product, donor)
        port = new_table.prepare(DELL, legacy=0x14, ext=0, lanes=4, ext_lanes=2)
        new_table.late_faults = ((0x2200, 16),)
        assert new_table.probe(port) == 0 and new_table.source(port) == (0x14, 1, 540000000)
        prior_caps = bytes(new_table.port[0x0c:0x114])

        new_table.late_faults = (fault,)
        new_table.aux.clear()
        assert new_table.probe(port) == 0 and new_table.aux.count(('R', *fault)) == 2
        assert bytes(new_table.port[0x0c:0x114]) == prior_caps
        assert new_table.source(port) == (0x14, 1, 540000000)

        new_table.late_faults = ()
        new_table.transient_fault = fault
        new_table.aux.clear()
        assert new_table.probe(port) == 0 and new_table.port[0x11] == 2
        assert new_table.aux.count(('R', *fault)) == 2
        assert new_table.source(port) == (0x0a, 2, 270000000)
    print('PASS a new table-only plan requires successful WEX revision and rate-table reads')

    for reg in (0,0x90):
        port = replay.prepare(DELL)
        replay.fail = ('R',reg)
        assert replay.probe(port) == AUX_ERROR and replay.port[0x115] == 0, ('native probe failure',reg,replay.aux)
        replay.fail = None
        assert replay.probe(port) == 0 and replay.source(port) == (0x0a,2,270000000)
        assert replay.run_training(port) == 0 and replay.sink[SELECT]&7 == 3
    print('PASS native probe failures remain retryable around the capability reads')


    for fault in ('missing-rate','lane-overflow','source-mismatch','read','write','readback'):
        port = replay.prepare(SPARSE)
        assert replay.probe(port) == 0
        replay.source(port,0x0a if fault == 'missing-rate' else None)
        if fault == 'lane-overflow':
            put(replay.port,0x124,4,'I')
        if fault == 'source-mismatch':
            replay.port[0x114] = 0
            put(replay.port,0x128,6,'I')
        if fault == 'read':
            replay.fail = ('R',0x10)
        if fault == 'write':
            replay.fail = ('W',SELECT)
        replay.bad_readback = fault == 'readback'
        replay.aux.clear()
        result = replay.run_training(port)
        expected = AUX_ERROR if fault in ('read','write') else IO_ERROR if fault == 'readback' else UNSUPPORTED
        assert result == expected and replay.native_branch is None, (fault,hex(result),replay.aux)
        assert not any(op == 'W' for op,_,_ in replay.aux) or fault in ('write','readback'), (fault,replay.aux)
    replay.bad_readback = replay.after_write = False
    replay.aux.clear()
    assert replay.run_training(port) == 0
    assert replay.native_branch == ('normal',0) and replay.sink[SELECT]&7 == 2
    print('PASS invalid rate/lane/source and AUX failures stopped before pattern programming; retry committed')

    expect_link(Replay(product,donor,installation='far-route',panel_mask=2),
                DELL,2700000,3,2,caps={'ddi':1})
    expect_link(Replay(product,donor,installation='retarget-counter'),
                SHARP,5400000,7,1)
    print('PASS DDI B panel, route with no rel32 reach, and relocated instrumentation counter')

    for condition in ('wrong-callee','no-probe-route','fail-fast-patch'):
        negative = Replay(product,donor,installation=condition)
        assert negative.native.mem[0x1bc1d:0x1bc20] == b'\x4c\x89\xef'
        port = negative.prepare(SHARP,legacy=0x14)
        assert negative.probe(port) == 0
        negative.source(port)
        negative.aux.clear()
        # Do not execute a deliberately corrupted fast writer.
        assert negative.run_training(port) == 0
        assert negative.aux == [('W',BANK_WIDTH,b'\x14\x81')]
    print('PASS rejected or unavailable adapters preserve the otherwise valid legacy route')


def run_predecessor(product, donor):
    old = Replay(product,donor,baseline=True)
    for alternate_reset, code, selector in ((False,0,0xa5),(True,0x14,0xa5)):
        port = old.prepare(SHARP,alternate_reset=alternate_reset)
        assert old.probe(port) == 0
        observed_code = old.source(port)[0]
        assert observed_code == code and any(reg == 0x164000 for reg,_ in old.mmio) == bool(code)
        old.run_training(port)
        assert old.aux[-1][0:2] == ('W',BANK_WIDTH) and old.sink[SELECT] == selector
        assert old.aux[-1][2][0] == code
        print(f'OBSERVED predecessor selected {code:#04x}, legacy BW write {old.aux[-1][2].hex()}, selector remained {selector:#04x}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('donor',type=Path)
    parser.add_argument('--source',type=Path,default=SOURCE)
    parser.add_argument('--baseline-source',type=Path,help='optional kern_xe.cpp from the common-base checkout')
    args = parser.parse_args()
    assert hashlib.sha256(args.donor.read_bytes()).hexdigest() in DONORS, 'unqualified framebuffer donor'
    with tempfile.TemporaryDirectory(prefix='wex-edp-training-') as tmp:
        run_cases(build_product(Path(tmp)/'candidate',args.source.resolve()),args.donor)
        if args.baseline_source:
            run_predecessor(build_product(Path(tmp)/'predecessor',args.baseline_source.resolve(),baseline=True),args.donor)


if __name__ == '__main__':
    main()
