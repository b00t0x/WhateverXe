#!/usr/bin/env python3
"""Observe Media submissions after the compiled accelerator entry runs."""
import argparse
from contextlib import ExitStack, contextmanager
import ctypes as C
import hashlib
import mmap
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from native_macho import Image, address, get, put

ROOT = Path(__file__).resolve().parents[1]
DONOR_SHA256 = '6c8ab6cce50b9529679ee4fdf5b1c37d091677d945076f41cb4b7f8196c51449'
INDEX = 17
END_SUFFIX = '16endCommandStreamER24IOAccelCommandStreamInfo'
BASE, MAIN, MEDIA = ('__ZN' + owner + END_SUFFIX for owner in
                     ('19IGAccelVideoContext', '23IGAccelVideoContextMain', '24IGAccelVideoContextMedia'))
PROBE = '__ZN16IntelAccelerator5probeEP9IOServicePi'
SCHEDULER = '__ZN12IGScheduler54pushEP17IGHardwareContextjjbb'
GET_STAMPS = '__ZNK11IGAccelTask9getStampsEv'
SCHEDULER_IMPORTS = {'_assert_wait_timeout': 0x38cc4, '_thread_block': 0x38ccb}
FINALIZER_SLOTS = {
    BASE: '__ZTV19IGAccelVideoContext',
    MAIN: '__ZTV23IGAccelVideoContextMain',
    MEDIA: '__ZTV24IGAccelVideoContextMedia',
}
SCHEDULER_READY = 'TGLSchedulerPushWaitReady'
MEDIA_READY = 'TGLVDEncReady'
ADMISSION = 'TGLAcceleratorAdmissionReady'
GUARD_READY = 'WhateverXeNoAccelGuardReady'
NATIVE_RESULT = 0xfedcba9876543210
END = C.CFUNCTYPE(C.c_uint64, C.c_void_p, C.c_void_p)
GUARDED = {
    0x40d62: '554889e5488d05c39609005dffa0480a0000',
    0x775f2: '554889e5415741564155415453504989f64989fd',
    0x7771d: '418b5e3089d883e0fc49034608',
    0x77751: '418b463483c0fe894130',
    0xdae78: '0000000000000000',
}


class CheckFailed(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise CheckFailed(message)


def compile_object(command):
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    if result.returncode:
        sys.stderr.write(result.stdout)
        sys.stderr.write(result.stderr)
        raise CheckFailed('compilation failed')


def build_product(directory, source):
    sys.path.insert(0, str(ROOT/'tools'))
    from build import compile_targets

    sdk = (ROOT/'MacKernelSDK').resolve()
    lilu = (ROOT/'Lilu.kext').resolve()/'Contents/Resources'
    require((sdk/'Headers').is_dir() and (lilu/'Headers').is_dir(),
            'VDEnc registration replay requires the build SDK and Lilu headers')
    (directory/'WhateverXe').mkdir()
    _, _, commands = next(compile_targets(sdk, lilu, directory, release=True))
    unit = ROOT/'WhateverXe/kern_xe.cpp'
    _, obj, command = next(record for record in commands if record[0] == unit)
    compile_object([source if arg == unit else arg for arg in command])

    shim = ROOT/'tests/tgl_vdenc_fixture.cpp'
    shim_obj = directory/'fixture.o'
    shim_command = [shim if arg == unit else shim_obj if arg == obj else arg for arg in command]
    compile_object([*shim_command, '-fno-access-control'])
    binary = directory/'WhateverXe-for-replay'
    subprocess.run(['xcrun', 'ld', '-arch', 'x86_64', '-kext', '-undefined', 'dynamic_lookup',
                    '-no_fixup_chains', '-macos_version_min', '10.6', '-o', binary, obj, shim_obj],
                   check=True, cwd=ROOT)
    return binary


def jump_bytes(target):
    # Absolute jump without disturbing the native method's argument registers.
    return b'\xff\x25\0\0\0\0' + struct.pack('<Q', target)


@contextmanager
def replace_bytes(image, offset, replacement):
    before = image.mem[offset:offset + len(replacement)]
    image.mem[offset:offset + len(replacement)] = replacement
    try:
        yield
    finally:
        image.mem[offset:offset + len(replacement)] = before


class SyntheticDriver:
    def __init__(self):
        self.mem = mmap.mmap(-1, 0xdb000, prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC)
        self.base = address(self.mem)
        self.symbols = {BASE: 0x775f2, MAIN: 0x36a6c, MEDIA: 0x40d62, PROBE: 0x238e2}
        for offset, value in GUARDED.items():
            body = bytes.fromhex(value)
            self.mem[offset:offset + len(body)] = body
        probe = bytes.fromhex('554889e54157415641554154534883ec28')
        self.mem[0x238e2:0x238e2 + len(probe)] = probe
        put(self.mem, 0xdae78, self.base + self.symbols[BASE])

    def ptr(self, name):
        return self.base + self.symbols[name]


def fixed_driver(path):
    require(hashlib.sha256(path.read_bytes()).hexdigest() == DONOR_SHA256,
            'unexpected Tahoe accelerator SHA-256')
    image = Image(path)
    for method, vtable in FINALIZER_SLOTS.items():
        slot = image.symbols[vtable] + 0xa48
        require(get(image.mem, slot, 'Q') == image.ptr(method),
                f'wrong Tahoe endCommandStream vtable entry for {vtable}')
    return image


class Replay:
    def __init__(self, product, driver):
        self.product = product
        self.driver = driver
        self.callback_error = None
        self.native = isinstance(driver, Image)
        self.libc = C.CDLL(None)
        bindings = {name: C.cast(getattr(self.libc, name[1:]), C.c_void_p).value
                    for name in ('_memcmp', '_memset', '_memcpy', '_bzero', '_bcmp', '_memmove')}
        bindings['___bzero'] = bindings['_bzero']
        # Run the real preparation and admission paths. Unavailable unrelated
        # kernel services report absence, and unexpected calls fail in Image.link.
        for name, result in {
            '_PE_parse_boot_argn': C.c_bool,
            '_lilu_os_log': None,
            '_IOLog': None,
            '_current_thread': C.c_void_p,
            '__ZN12OSSerializer9forTargetEPvPFbS0_S0_P11OSSerializeES0_': C.c_void_p,
        }.items():
            bindings[name] = self.callback(result, (), lambda: 0)
        ticks = C.POINTER(C.c_uint64)
        bindings['_clock_get_uptime'] = self.callback(None, (ticks,), lambda out: out.__setitem__(0, 1))
        bindings['_absolutetime_to_nanoseconds'] = self.callback(
            None, (C.c_uint64, ticks), lambda value, out: out.__setitem__(0, value))
        self.version = C.create_string_buffer(b'Darwin Kernel Version 25.0.0')
        bindings['_version'] = C.addressof(self.version)
        self.scheduler_imports = {
            name: driver.base + 0x100 + index * 16 for index, name in enumerate(SCHEDULER_IMPORTS)
        }
        bindings.update(self.scheduler_imports)
        bindings['_fixtureLookup'] = self.callback(C.c_uint64, (C.c_size_t, C.c_char_p), self.lookup)
        bindings['_fixtureRoute'] = self.callback(
            C.c_bool, (C.c_size_t, C.c_char_p, C.c_uint64, C.POINTER(C.c_uint64),
                       C.c_uint64, C.c_size_t, C.c_size_t), self.route)
        bindings['__ZN15IORegistryEntry15getRegistryRootEv'] = self.callback(
            C.c_void_p, (), lambda: C.addressof(self.registry))
        product.link(bindings=bindings)

        registry_slot = product.function('_fixtureRegistrySlot', C.c_size_t, C.c_bool)
        boolean_slot, number_slot = registry_slot(False), registry_slot(True)
        require(boolean_slot < 256 and number_slot < 256 and boolean_slot != number_slot,
                'unsupported registry virtual member ABI')
        unexpected = self.callback(C.c_bool, (), self.unexpected_registry_call)
        self.methods = (C.c_uint64 * 256)(*[unexpected] * 256)
        self.methods[boolean_slot] = self.callback(C.c_bool, (C.c_void_p, C.c_char_p, C.c_bool), self.property)
        self.methods[number_slot] = self.callback(
            C.c_bool, (C.c_void_p, C.c_char_p, C.c_uint64, C.c_uint), lambda *_: True)
        self.registry = C.c_uint64(C.addressof(self.methods))
        self.entry = product.function('_fixtureAccelerator', C.c_int,
                                      C.c_size_t, C.c_uint64, C.c_size_t, C.c_bool, C.c_bool)

    def callback(self, result, args, body):
        def record(*values):
            try:
                return body(*values)
            except Exception as error:
                # Exceptions cannot cross a C callback. Report them after the
                # caller returns, with a defined failure result in the meantime.
                if self.callback_error is None:
                    self.callback_error = error
                return None if result is None else 0
        return self.product.callback(result, args, record)

    def unexpected_registry_call(self):
        raise CheckFailed('unexpected IOKit registry method')

    def lookup(self, index, symbol):
        name = symbol.decode()
        require(index in (0, INDEX), f'unexpected Lilu lookup index {index}')
        if name == MEDIA:
            self.lookups += 1
            if self.failure == 'lookup':
                return 0
        supported = name in FINALIZER_SLOTS or name == PROBE
        supported = supported or (self.scheduler_ready and name in (SCHEDULER, GET_STAMPS))
        return self.driver.ptr(name) if index == INDEX and supported else 0

    def route(self, index, symbol, target, original, base, size, count):
        name = symbol.decode()
        require((index, base, size) == (INDEX, self.driver.base, self.size),
                'unexpected Lilu route image')
        if name == SCHEDULER and self.scheduler_ready:
            require(count == 1 and bool(original), 'expected native scheduler delegate')
            original[0] = self.driver.ptr(name)
            return True
        if name not in FINALIZER_SLOTS and name != PROBE:
            return False
        require(count == 1 and self.product.base <= target <
                self.product.base + len(self.product.mem), f'invalid replacement for {name}')
        self.requests.append((name, bool(original), tuple(self.properties)))
        if self.failure == 'route':
            return False
        if original:
            original[0] = self.driver.ptr(name)
        self.routes[self.driver.ptr(name)] = target
        return True

    def property(self, registry, key, value):
        name = key.decode()
        if name in (SCHEDULER_READY, MEDIA_READY, ADMISSION, GUARD_READY, 'WEXDSIBackingHooksReady'):
            require(name not in self.properties, f'duplicate {name} publication')
            self.properties[name] = value
        return True

    def initialize(self, failure=None, size=None, requested=True, adln=False, scheduler_ready=False):
        self.size = len(self.driver.mem) if size is None else size
        self.failure = failure
        self.lookups = 0
        self.scheduler_ready = scheduler_ready
        self.requests = []
        self.routes = {}
        self.properties = {}
        with ExitStack() as stack:
            if scheduler_ready:
                # Model KXLD's direct BRANCH bindings on the pinned image.
                # The production installer compares these targets without
                # executing them. Restore the original operands before dispatch.
                for name, site in SCHEDULER_IMPORTS.items():
                    require(self.driver.mem[site] == 0xe8, f'missing scheduler import call for {name}')
                    displacement = self.scheduler_imports[name] - (self.driver.base + site + 5)
                    stack.enter_context(replace_bytes(self.driver, site + 1, struct.pack('<i', displacement)))
            result = self.entry(INDEX, self.driver.base, self.size, requested, adln)
        require(self.callback_error is None, f'fixture boundary: {self.callback_error}')
        require(result == int(requested or failure != 'route'),
                f'accelerator entry returned {result}')

    def dispatch(self, owner, context, info):
        if self.native:
            selected = get(self.driver.mem, self.driver.symbols[FINALIZER_SLOTS[owner]] + 0xa48, 'Q')
            require(selected == self.driver.ptr(owner), 'native finalizer slot changed')
            fallback = selected
        else:
            selected = self.driver.ptr(owner)
            fallback = self.driver.ptr(BASE)
        target = self.routes.get(selected, fallback)
        return END(target)(context, info)


class Stream:
    legacy_words = 55
    reserved_words = legacy_words * 7 + 4
    words = reserved_words + 3
    offset = 32

    def __init__(self, variant):
        self.storage = (C.c_uint32 * (self.words + 32))()
        self.info = C.create_string_buffer(64)
        self.start = self.offset // 4
        for index, value in {
            0: 0x70800000, 1: 2, 2: 0x70810004, 4: 1279 << 4, 5: 0x48000003,
            8: 0x70840023, 45: 0x70870002, 47: 45, 49: 0x12000002,
            50: 0x128a0, 51: 0xabcde018, 52: 0x12345678,
            self.reserved_words - 4: 0x185631, self.reserved_words - 3: self.legacy_words,
            self.reserved_words - 1: 0x185632,
        }.items():
            self.storage[self.start + index] = value
        if variant == 'unmarked':
            self.storage[self.start + self.reserved_words - 4] = 0
        self.count = 0 if variant == 'empty' else self.words
        capacity = self.words * 4 if variant == 'short capacity' else C.sizeof(self.storage)
        put(self.info, 8, C.addressof(self.storage))
        put(self.info, 0x10, capacity, 'I')
        struct.pack_into('<II', self.info, 0x30, self.offset, self.count)
        self.info[0x3c] = bytes([variant != 'not finalized'])

    def snapshot(self):
        return tuple(self.storage)


def check_stream(replay, owner, variant, converted):
    stream = Stream(variant)
    before = stream.snapshot()
    context = 0x1234
    calls = []

    def native_end(received_context, info):
        calls.append((received_context, info, stream.snapshot()))
        put(stream.info, 0x30, stream.offset + stream.count * 4, 'I')
        put(stream.info, 0x34, 0)
        return NATIVE_RESULT

    native_offset = replay.driver.symbols[BASE]
    # Keep the callback alive while its address is present in the donor image.
    callback = END(native_end)
    delegate = C.cast(callback, C.c_void_p).value
    with replace_bytes(replay.driver, native_offset, jump_bytes(delegate)):
        result = replay.dispatch(owner, context, C.addressof(stream.info))
    label = 'Media' if owner == MEDIA else 'Main'
    require(len(calls) == 1 and calls[0][:2] == (context, C.addressof(stream.info))
            and result == NATIVE_RESULT
            and get(stream.info, 0x30) == stream.offset + stream.count * 4
            and get(stream.info, 0x34) == 0, f'{label} consumer: native delegation or cleanup changed')
    submitted = calls[0][2]
    mode = submitted[stream.start]
    if converted:
        require(mode == 0x70800004, f'{label} consumer: submitted mode {mode:#010x}, expected 0x70800004 (Gen12)')
        store = (0x12080002, 0x8a0, 0xabcde018, 0x12345678)
        require(any(submitted[at:at + 4] == store
                    for at in range(stream.start, stream.start + stream.count - 3)),
                f'{label} consumer: adapted MMIO store missing')
    else:
        require(submitted == before, f'{label} consumer: {variant} stream changed before native finalization')


def check_media(replay, expected=True, adln=False):
    # Dispatch as the donor would, even when there is no replacement. The
    # mandatory failure for omitted registration is the legacy native batch.
    check_stream(replay, MEDIA, 'legacy marked', expected)
    check_stream(replay, MAIN, 'legacy marked', False)
    require(replay.properties.get(MEDIA_READY) == expected, 'wrong Media readiness')
    require(replay.properties.get(SCHEDULER_READY) == replay.scheduler_ready,
            'scheduler readiness did not match the supplied input')
    require(GUARD_READY not in replay.properties, 'framebuffer-only guard ran during acceleration')
    keys = tuple(replay.properties)
    require(ADMISSION in replay.properties
            and keys.index(SCHEDULER_READY) < keys.index(MEDIA_READY) < keys.index(ADMISSION),
            'VDEnc readiness was not published between scheduler and admission')
    require(('WEXDSIBackingHooksReady' in keys) == adln, 'unexpected DSI backing path')
    requests = replay.requests
    if expected or replay.failure == 'route':
        require(len(requests) == 1, f'expected one Media route, got {requests}')
        name, trampoline, previously_published = requests[0]
        require(name == MEDIA and not trampoline and SCHEDULER_READY in previously_published
                and MEDIA_READY not in previously_published and ADMISSION not in previously_published,
                'Media route violated timing, ownership or trampoline policy')
    else:
        require(not requests, f'rejected image still attempted a route: {requests}')
    if expected:
        for variant in ('not finalized', 'unmarked', 'short capacity', 'empty'):
            check_stream(replay, MEDIA, variant, False)


def run_replay(product, donor):
    driver = fixed_driver(donor) if donor else SyntheticDriver()
    replay = Replay(Image(product), driver)
    replay.initialize()
    check_media(replay)
    replay.initialize(adln=True)
    check_media(replay, adln=True)
    if donor:
        for adln in (False, True):
            replay.initialize(adln=adln, scheduler_ready=True)
            check_media(replay, adln=adln)
    for failure in ('lookup', 'route'):
        replay.initialize(failure)
        check_media(replay, False)
    for size in (0x7795e, 0xdae7f):
        replay.initialize(size=size)
        check_media(replay, False)
    for failure in (None, 'route'):
        replay.initialize(failure, requested=False)
        require(replay.properties == {GUARD_READY: failure is None} and not replay.lookups
                and replay.requests == [(PROBE, True, ())], 'framebuffer-only probe guard changed')
    print('PASS production accelerator entry: Media and Main consumer, optional failures, framebuffer-only guard')
    if donor:
        for start, contents in GUARDED.items():
            for offset in range(start, start + len(bytes.fromhex(contents))):
                with replace_bytes(driver, offset, bytes([driver.mem[offset] ^ 1])):
                    replay.initialize()
                check_media(replay, False)
        print('PASS fixed Tahoe donor: Media/Main vtable dispatch, scheduler ready/unready and all 69 guarded bytes')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('accelerator', type=Path, nargs='?')
    parser.add_argument('--source', type=Path, default=ROOT/'WhateverXe/kern_xe.cpp')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='tgl-vdenc-') as temp:
        binary = build_product(Path(temp), args.source.resolve())
        run_replay(binary, args.accelerator)


if __name__ == '__main__':
    try:
        main()
    except CheckFailed as error:
        sys.exit(f'FAIL {error}')
