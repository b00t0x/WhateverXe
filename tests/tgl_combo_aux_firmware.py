#!/usr/bin/env python3
"""Replay OpRegion acquisition through the released WEX AUX lifetime and native port enable."""
import argparse
import ctypes as C
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from native_macho import Image, address, get, put
from tgl_edp_training_rate import ROOT, DONORS, OBSERVATIONS, Replay, PTR, U32, U64, absolute_jump

# The other four published Graphics donor images carry the same qualified
# framebuffer code. Keep the bare input boundary limited to known images.
FRAMEBUFFER_DONORS = DONORS | {
    '4ff7988d89bb9d29673120906d51a8c8f850cae1894e86e8addfec2090774723',  # Big Sur
    'd60562c8c6314c4c120c239f335dd738b7ebe3d4a5e8ac8b0d7ce9713188d5d9',  # Monterey
    'f3bb3146d9d3a2f0073e70e31adb75ef0e5137c47e23cc402acb9f052cc85a64',  # Ventura
    'd6d2dfa6d18eda452b959c7823272d84aff99c2da39a9f2b25f26152991866a9',  # Sonoma
}

START = '__ZN31AppleIntelFramebufferController5startEP9IOService'
ENABLE = '__ZN17AppleIntelPortHAL10enablePortEv'
DISABLE = '__ZN17AppleIntelPortHAL11disablePortEv'
PORT_READ = '__ZN14AppleIntelPort14readRegister32Ej'
PORT_WRITE = '__ZN14AppleIntelPort15writeRegister32Ejj'
REG_READ = '__ZN31AppleIntelRegisterAccessManager14ReadRegister32Em'
GET_AUX = '__ZN19AppleIntelPowerWell18enablePowerWellAuxEj'
PUT_AUX = '__ZN19AppleIntelPowerWell19disablePowerWellAuxEj'
SOLVE = OBSERVATIONS | {START, ENABLE, DISABLE, REG_READ, '_gController',
    '__ZN14AppleIntelPort11setPortModeENS_8PortModeE',
    '__ZN14AppleIntelPort18enablePowerWellAuxEv', '__ZN14AppleIntelPort19disablePowerWellAuxEv',
    '__ZN19AppleIntelPowerWell21hwSetPowerWellStatePGEbj',
    '__ZN19AppleIntelPowerWell17enablePowerWellPGEj', '__ZN19AppleIntelPowerWell18disablePowerWellPGEj',
    '__ZN14AppleIntelPort12getPortByDDIEj',
}
AUX_POWER, DDI_IO, DDI_BUFFER = 0x45444, 0x45454, 0x64000


class FirmwareReplay(Replay):
    def __init__(self, build, donor, firmware, opregion, *, reacquire=False, native_delay=None):
        self.product, self.shim, self.native = (Image(path) for path in (*build, donor))
        self.callbacks_error = None
        self.registers = {AUX_POWER: 0, DDI_IO: 3, DDI_BUFFER: 0x80}
        self.events = []
        self.installed = []
        self.online, self.asls_reads = True, 0
        self.reacquire = reacquire
        self.properties = {}
        self.boolean_properties = {}
        self.controller, self.power = bytearray(0x2000), bytearray(0x100)
        self.access, self.port, self.config = bytearray(0x100), bytearray(0x800), bytearray(0x40)
        self.port_methods = (U64 * 64)()
        self.port_methods[0x140//8] = self.callback(U32, (), lambda: 0)
        put(self.port, 0, C.addressof(self.port_methods))
        put(self.port, 0x548, address(self.config))
        put(self.port, 0x550, 1, 'I')
        put(self.port, 0x124, 2, 'I')
        put(self.port, 0x590, DDI_BUFFER, 'I')
        put(self.port, 0x594, DDI_BUFFER+0x10, 'I')
        put(self.controller, 0xc8, address(self.power))
        put(self.controller, 0xc40, address(self.access))
        put(self.power, 0x10, address(self.controller))
        put(self.power, 0x78, address(self.access))
        put(self.access, 0x50, address(self.controller))
        put(self.access, 0x60, 0x200000, 'I')
        put(self.port, 0x578, address(self.access))
        put(self.port, 0x590, DDI_BUFFER, 'I')
        put(self.port, 0x124, 2, 'I')
        put(self.controller, 0xc8, address(self.power))
        put(self.controller, 0xc40, address(self.access))
        put(self.power, 0x10, address(self.controller))
        put(self.power, 0x78, address(self.access))
        put(self.access, 0x50, address(self.controller))
        put(self.access, 0x60, 0x200000, 'I')

        self.kernel_objects = []
        io_slot = self.shim.function('_fixtureFirmwareSlot', C.c_size_t, U32)
        prop_slots = {
            io_slot(8): self.callback(C.c_bool, (PTR, C.c_char_p, C.c_bool), self.publish_bool),
            io_slot(9): self.callback(C.c_bool, (), lambda: True),
            io_slot(6): self.callback(C.c_bool, (PTR, C.c_char_p, PTR, U32), self.publish),
            io_slot(7): self.callback(C.c_bool, (), lambda: True),
        }
        self.registry = self.object(prop_slots)
        self.pci = self.object(prop_slots)
        self.maps = {}
        self.release = self.callback(None, (), lambda: None)
        self.data_object = self.object({io_slot(5): self.release})
        self.physical = {0x100000: opregion, 0x102000: firmware}
        for physical, memory in self.physical.items():
            mapping = self.object({
                io_slot(3): self.callback(U64, (), lambda memory=memory: address(memory)),
                io_slot(4): self.callback(U64, (), lambda memory=memory: len(memory)),
                io_slot(5): self.release,
            })
            self.maps[physical] = self.object({
                io_slot(2): self.callback(PTR, (), lambda mapping=mapping: mapping),
                io_slot(5): self.release,
            })

        libc = C.CDLL(None)
        bindings = {name: C.cast(getattr(libc, name[1:]), PTR).value for name in
                    ('_memcmp', '_memset', '_memcpy', '_bzero', '_bcmp', '_snprintf')}
        bindings['___bzero'] = bindings['_bzero']
        for key in ('_kprintf', '_lilu_os_log', '_lilu_os_log_dbg', '_IOLog', '_IODelay', '_IOSleep'):
            bindings[key] = self.callback(None, (), lambda: None)
        for key in ('_IOSimpleLockAlloc', '_IORecursiveLockAlloc', '_IOLockAlloc'):
            bindings[key] = self.callback(PTR, (), lambda: None)
        clock = C.POINTER(U64)
        bindings['_clock_get_uptime'] = self.callback(None, (clock,), lambda out: out.__setitem__(0, 1))
        bindings['_absolutetime_to_nanoseconds'] = self.callback(None, (U64, clock), lambda v, out: out.__setitem__(0, v))
        bindings['_current_thread'] = self.callback(PTR, (), lambda: 0x12340)
        bindings['_PE_parse_boot_argn'] = self.callback(C.c_bool, (), lambda: False)
        bindings['__ZN15IORegistryEntry15getRegistryRootEv'] = self.callback(PTR, (), lambda: self.registry)
        bindings['__ZN11IOPCIDevice20extendedConfigRead32Ey'] = self.callback(U32, (PTR, U64), self.read_asls)
        bindings['__ZN15IORegistryEntry18getRegistryEntryIDEv'] = self.callback(U64, (), lambda: 1)
        bindings['__ZN18IOMemoryDescriptor19withPhysicalAddressEyyj'] = self.callback(
            PTR, (U64, U64, U32), self.map_physical)
        bindings['__ZN6OSData9withBytesEPKvj'] = self.callback(PTR, (), lambda: self.data_object)
        bindings['_fixtureLookup'] = self.callback(U64, (C.c_size_t, C.c_char_p), self.lookup)
        bindings['_fixtureRoute'] = self.callback(
            C.c_bool, (C.c_size_t, C.c_char_p, U64, C.POINTER(U64), U64, C.c_size_t, C.c_size_t, C.c_bool),
            self.route_native)
        bindings['_fixtureWriteBlock'] = self.callback(C.c_bool,(U64,PTR,C.c_size_t),self.write_block)
        if native_delay is not None:
            bindings['_IODelay'] = self.callback(None, (U32,), native_delay)
        self.product.link((self.shim,), bindings=bindings)
        self.shim.link((self.product,), bindings=bindings)
        self.native.link(bindings=bindings)
        for site, relocation, name in self.native.external:
            if name in ('_IODelay', '_IOSleep') and relocation >> 28 == 2:
                # Match the kernel collection's RIP-relative import stub.
                thunk = site + 4 + get(self.native.mem, site, 'i')
                stub = absolute_jump(bindings[name])
                self.native.mem[thunk:thunk+len(stub)] = stub
        put(self.native.mem, self.native.symbols['_gController'], address(self.controller))
        self.native_ports = (U64 * 1)(address(self.port))
        put(self.native.mem, self.native.symbols['__ZN14AppleIntelPort6fPortsE'], C.addressof(self.native_ports))
        put(self.native.mem, self.native.symbols['__ZN14AppleIntelPort10fPortCountE'], len(self.native_ports), 'I')
        self.native.override(PORT_READ, self.callback(U32, (PTR, U32), self.read_register))
        self.native.override(PORT_WRITE, self.callback(None, (PTR, U32, U32), self.write_register))
        self.native.override(REG_READ, self.callback(U32, (PTR, U64), self.read_register))
        # Physical power/ACK leaf. The native port AUX get/put and DDI
        # buffer enable/disable bodies still run, including lane-width selection.
        self.native.override(GET_AUX, self.callback(None, (PTR, U32), self.get_aux))
        self.native.override(PUT_AUX, self.callback(None, (PTR, U32), self.put_aux))

        install = self.shim.function('_fixtureInstallComboAUX', C.c_bool, C.c_size_t, U64, C.c_size_t, PTR)
        ready = install(17, self.native.base, len(self.native.mem), address(self.controller))
        self.check_callbacks()
        assert ready and {ENABLE, DISABLE, REG_READ}.issubset(self.installed), self.installed
        capture = self.shim.function('_fixtureCaptureFirmware', None, PTR)
        capture(self.pci)
        self.online = False
        capture(self.pci)
        self.check_callbacks()
        self.enable = self.native.function(ENABLE, U32, PTR)
        self.disable = self.native.function(DISABLE, U32, PTR)

    def object(self, slots):
        table = (U64 * 512)()
        for slot, callback in slots.items():
            table[slot] = callback
        obj = U64(C.addressof(table))
        self.kernel_objects.extend((table, obj))
        return C.addressof(obj)

    def publish(self, _, key, data, size):
        self.properties[key.decode()] = C.string_at(data, size)
        return True

    def publish_bool(self, _, key, value):
        self.boolean_properties[key.decode()] = value
        return True

    def read_asls(self, _, offset):
        assert offset == 0xfc
        self.asls_reads += 1
        return 0x100000 if self.online or self.reacquire else 0

    def map_physical(self, physical, size, _):
        assert size == len(self.physical[physical]), (physical, size)
        if self.reacquire and physical == 0x102000 and self.asls_reads == 1:
            return 0
        return self.maps[physical]

    def lookup(self, _, symbol):
        name = symbol.decode()
        return self.native.ptr(name) if name in SOLVE and name in self.native.symbols else 0

    def route_native(self, index, symbol, replacement, original, base, size, count, short_only):
        name = symbol.decode()
        if name == START:
            return True  # Native start does not run in this fixture.
        if name not in (ENABLE, DISABLE, REG_READ):
            return False
        assert index == 17 and base == self.native.base and size == len(self.native.mem)
        self.installed.append(name)
        offset = self.native.symbols[name]
        length = {ENABLE: 13, DISABLE: 9, REG_READ: 12}[name]
        trampoline = self.native.thunk
        self.native.thunk += 32
        copied = self.native.mem[offset:offset+length] + absolute_jump(base+offset+length)
        self.native.mem[trampoline:trampoline+len(copied)] = copied
        original[0] = base+trampoline
        near = self.native.jump(replacement)
        self.native.mem[offset:offset+5] = b'\xe9' + struct.pack('<i', near-(base+offset+5))
        return True

    def write_block(self, address, data, length):
        offset = address-self.native.base
        if offset not in (0x1c369,0x1dfc9,0x1e964):
            return False
        self.native.mem[offset:offset+length] = C.string_at(data,length)
        return True

    def read_register(self, _, reg):
        return self.registers.get(reg, 0)

    def write_register(self, _, reg, value):
        assert reg == DDI_BUFFER
        self.events.append(('buffer', 'on' if value>>31 else 'off'))
        self.registers[reg] = value & ~0x81 if value>>31 else value | 0x80

    def get_aux(self, power, ddi):
        assert power == address(self.power) and ddi == 0
        self.events.append(('AUX power', 'get'))
        assert not self.registers[DDI_BUFFER]>>31
        put(self.power, 0x54, get(self.power, 0x54)+1, 'I')
        self.registers[AUX_POWER] = 3

    def put_aux(self, power, ddi):
        assert power == address(self.power) and ddi == 0
        self.events.append(('AUX power', 'put'))
        assert not self.registers[DDI_BUFFER]>>31
        put(self.power, 0x54, get(self.power, 0x54)-1, 'I')
        self.registers[AUX_POWER] = 0

    def exercise(self, expect_hold, label):
        assert self.enable(address(self.port)) == 0
        self.check_callbacks()
        assert (self.registers[DDI_BUFFER]&0x8000000e) == 0x80000002, 'wrong native width/enable'
        aux_response = self.registers[AUX_POWER] == 3
        self.events.append(('AUX after enable', 'request and ACK' if aux_response else 'no hold'))
        assert self.disable(address(self.port)) == 0
        self.check_callbacks()
        expected = [('buffer', 'on'), ('AUX after enable', 'request and ACK' if expect_hold else 'no hold'), ('buffer', 'off')]
        if expect_hold:
            expected = [('AUX power', 'get'), *expected, ('AUX power', 'put')]
        print(f'{label}: {self.events}', flush=True)
        assert self.events == expected, 'native transmitter did not get the expected AUX lifetime'
        assert not self.registers[AUX_POWER] and not get(self.power, 0x54), 'leaked AUX reference'
        expected_reads = 1 if label == 'normal' else 2
        assert self.asls_reads == expected_reads, 'incorrect firmware snapshot lifetime'


def build_fixture(directory, product_source_root):
    sys.path.insert(0, str(ROOT/'tools'))
    from build import compile_targets
    (directory/'WhateverXe').mkdir()
    sdk = (ROOT/'MacKernelSDK').resolve()
    lilu = (ROOT/'Lilu.kext/Contents/Resources').resolve()
    _, _, commands = next(compile_targets(sdk, lilu, directory, release=True))
    source, obj, command = next(entry for entry in commands if entry[0].name == 'kern_xe.cpp')
    fixture = ROOT/'tests/tgl_combo_aux_firmware_fixture.cpp'
    command = [('-I'+str(product_source_root/'WhateverXe')) if x == '-I'+str(ROOT/'WhateverXe')
               else fixture if x == source else x for x in command]
    result = subprocess.run(command + ['-fno-access-control'],
                            cwd=ROOT, capture_output=True, text=True)
    if result.returncode:
        sys.stderr.write(result.stderr)
        result.check_returncode()
    library = directory/'boundaries'
    subprocess.run(['xcrun', 'ld', '-arch', 'x86_64', '-kext', '-undefined', 'dynamic_lookup',
                    '-no_fixup_chains', '-macos_version_min', '10.6', '-o', library, obj], check=True)
    return library


def synthetic_input():
    # Intel BDB General Definitions: Combo A eDP and two distinct descriptions
    # of external B. The two DVO encoding namespaces converge on physical B.
    vbt = bytearray(8704)
    vbt[:4] = b'$VBT'
    put(vbt, 22, 48, 'H')
    put(vbt, 24, 195, 'H')
    put(vbt, 28, 48, 'I')
    vbt[48:64] = b'BIOS_DATA_BLOCK '
    struct.pack_into('<HHH', vbt, 64, 236, 22, 147)
    struct.pack_into('<BH', vbt, 70, 2, 122)
    vbt[77] = 39
    for at, handle, kind, dvo, aux in ((78,8,0x1806,10,0x40),
                                        (117,4,0x60d2,1,0x10),
                                        (156,0x40,0x60d6,7,0x10)):
        struct.pack_into('<HH', vbt, at, handle, kind)
        vbt[at+16], vbt[at+25] = dvo, aux
    op = bytearray(8192)
    op[:16] = b'IntelGraphicsMem'
    put(op, 16, 8, 'I')
    op[22:24] = bytes([1, 2])
    put(op, 0x58, 0x14, 'I')
    struct.pack_into('<QI', op, 0x3ba, 8192, len(vbt))
    return vbt, op


def firmware_inputs(firmware, opregion, label):
    vbt = bytearray(firmware)
    bdb = get(vbt, 28)
    pos = bdb + get(vbt, bdb+18, 'H')
    while vbt[pos] != 2:
        pos += 3 + get(vbt, pos+1, 'H')
    stride = vbt[pos+7]
    rows = {vbt[i+16]: i for i in range(pos+8, pos+3+get(vbt, pos+1, 'H'), stride)}
    assert all(dvo in rows for dvo in (10,1,7)), 'unexpected VBT connector records'
    if label == 'normal':
        put(vbt, rows[1]+2, 0, 'H')  # Remove the conflicting HDMI-B description.
    if label == 'same-DDI':
        vbt[rows[7]+16] = 10
    if label == 'same-AUX':
        vbt[rows[7]+25] = 0x40
    if label == 'wrong-AUX':
        vbt[rows[10]+25] = 0x10
    if label == 'reordered':
        panel, external = rows[10], rows[7]
        vbt[panel:panel+stride], vbt[external:external+stride] = vbt[external:external+stride], vbt[panel:panel+stride]
    vbt[26] = (vbt[26]-sum(vbt[:get(vbt,24,'H')]))&0xff
    return vbt, bytearray(opregion)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('donor', type=Path)
    parser.add_argument('--product', type=Path, required=True)
    parser.add_argument('--opregion', type=Path)
    parser.add_argument('--vbt', type=Path)
    parser.add_argument('--product-source-root', type=Path, default=ROOT,
                        help="use matching headers when comparing an older release build")
    cases = ('normal', 'original', 'same-DDI', 'same-AUX', 'wrong-AUX', 'reordered',
             'other-index', 'wrong-port', 'wrong-register', 'snapshot-upgrade')
    parser.add_argument('--case', choices=cases)
    args = parser.parse_args()
    assert hashlib.sha256(args.donor.read_bytes()).hexdigest() in FRAMEBUFFER_DONORS
    if bool(args.vbt) != bool(args.opregion):
        parser.error('--vbt and --opregion are supplied together')
    raw, region = (args.vbt.read_bytes(), args.opregion.read_bytes()) if args.vbt else synthetic_input()
    with tempfile.TemporaryDirectory(prefix='wex-tgl-edp-aux-') as tmp:
        build = (args.product, build_fixture(Path(tmp), args.product_source_root.resolve()))
        for label in ([args.case] if args.case else cases):
            upgrade = label == 'snapshot-upgrade'
            if upgrade:
                partial_vbt, embedded_opregion = synthetic_input()
                size = get(partial_vbt,24,'H')
                embedded_opregion[0x400:0x400+size] = partial_vbt[:size]
                data, op = firmware_inputs(partial_vbt,embedded_opregion,'normal')
            else:
                data, op = firmware_inputs(raw,region,label)
            replay = FirmwareReplay(build,args.donor,data,op,reacquire=upgrade)
            if upgrade:
                summary = replay.properties['WhateverXeFirmwarePorts']
                assert struct.unpack_from('<II',summary,4) == (1,2), 'complete RVDA was hidden by the inline snapshot'
            if label == 'other-index':
                put(replay.port, 0x120, 1, 'I')
            if label == 'wrong-port':
                put(replay.native.mem,replay.native.symbols['__ZN14AppleIntelPort10fPortCountE'],0,'I')
            if label == 'wrong-register':
                put(replay.port,0x594,DDI_BUFFER+0x110,'I')
            replay.exercise(label in ('normal','original','reordered','other-index','snapshot-upgrade'),label)


if __name__ == '__main__':
    main()
