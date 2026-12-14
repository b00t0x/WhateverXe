#!/usr/bin/env python3
"""Observe Media submissions after the compiled accelerator entry runs."""
import argparse
from contextlib import ExitStack, contextmanager
import ctypes as C
import hashlib
import mmap
import os
from pathlib import Path
import platform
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
PROBE_GUARD = '__ZN2XE23wrapTGLAcceleratorProbeEP9IOServiceS1_Pi'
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
DSI_READY = 'WEXDSIBackingHooksReady'
FIRST_ADMISSION_LOOKUP = (
    '__ZN21IntelMTLBlitFunctions7executeEN12IntelMTLBlit7eTokensER19IGAccelCommandQueue'
    'R26IGAccelSegmentResourceListRK20IOAccelKernelCommandR24IGAccelCommandDescriptor'
    'R13IGHeapsAccessR22IOGraphicsAccelerator2R17IGHardwareContextR12IOAccelEvent'
)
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
# Scheduler input sampled at the sites exercised by tgl_push_wait_native.
# Supply its native layout so prepare can report either readiness state.
SCHEDULER_GUARDED = {
    0x38c52: '554889e54157415641554154534883ec2844894dc8448945cc894dd08955d4488975c0',
    0x38c75: '488b86b80000004863402048897db84c8bbcc7a00a00004d8bb74840000041ffc64181e6ff010000bba8610000',
    0x38cb5: '4c89e731f6ba64000000b9e8030000e80000000031ffe80000000048ffcb75d4eb7b',
    0x38d3b: '4d89b7484000000fb6736c488b7db8e88df1ffff',
    0x3b5f1: '49c1e6054e8da43300140000',
    0x3b66a: '4a8dbc33081400008b070fbae010726a',
    0x3b749: ('48897c24104c89542428488b4310488bb05001000089ca488d7c2440e8f0cafcff'
              '8b442440423b84330c1400007824'),
    0x2abdb: '4889d948c1e106448b2c084539ac9c78140000',
    0x8248: '554889e5488bbf880200005de907890000',
    0x38d8a: '4c8b7f10498b8700130000',
    0x3c920: '488b4310f7809011000000800100',
    0x3c9e9: '488b7b204489eee80bbeffff',
}
DSI_BACKING = {
    '__ZN18IGAccelDisplayPipe21allocateScanoutMemoryEP19IntelScaledModeDataj':
        (0x7e5b2, '554889e54157415641554154534883ec'),
    '__ZN18IGAccelDisplayPipe23deallocateScanoutMemoryEP19IntelScaledModeDataj':
        (0x7e772, '554889e54156538b463885c074624989'),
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


def build_product(directory, source, instrumented=False):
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
    instrumentation = []
    if instrumented:
        # The RAM loader runs no image initializers. ASan's host runtime
        # tracks stack and heap accesses without guest global registration.
        instrumentation = ['-fsanitize=address,undefined', '-fno-sanitize=vptr',
                           '-fno-sanitize-recover=undefined', '-mllvm', '-asan-globals=0']
    compile_object([source if arg == unit else arg for arg in command] + instrumentation)

    shim = ROOT/'tests/tgl_vdenc_fixture.cpp'
    shim_obj = directory/'fixture.o'
    shim_command = [shim if arg == unit else shim_obj if arg == obj else arg for arg in command]
    compile_object([*shim_command, '-fno-access-control'])
    binary = directory/'WhateverXe-for-replay'
    subprocess.run(['xcrun', 'ld', '-arch', 'x86_64', '-kext', '-undefined', 'dynamic_lookup',
                    '-no_fixup_chains', '-macos_version_min', '10.6', '-o', binary, obj, shim_obj],
                   check=True, cwd=ROOT)
    return binary


def run_instrumented(directory, source):
    class DlInfo(C.Structure):
        _fields_ = [('filename', C.c_char_p), ('base', C.c_void_p),
                    ('symbol', C.c_char_p), ('address', C.c_void_p)]

    info = DlInfo()
    dladdr = C.CDLL(None).dladdr
    dladdr.argtypes = [C.c_void_p, C.POINTER(DlInfo)]
    dladdr.restype = C.c_int
    require(dladdr(C.pythonapi.Py_BytesMain, C.byref(info)) and info.filename,
            'cannot locate the current Python library for the sanitizer host')
    launcher = directory/'sanitizer-host'
    compile_object(['xcrun', 'clang++', '-arch', 'x86_64', '-fsanitize=address,undefined',
                    '-Wl,-export_dynamic', ROOT/'tests/tgl_vdenc_sanitizer_fixture.cpp', '-o', launcher])
    env = os.environ | {
        'ASAN_OPTIONS': 'abort_on_error=0:detect_leaks=0:exitcode=1',
        'UBSAN_OPTIONS': 'halt_on_error=1:exitcode=1',
    }
    result = subprocess.run([launcher, os.fsdecode(info.filename), sys.executable,
                             Path(__file__).resolve(), '--source', source, '--instrumented'], env=env)
    require(result.returncode >= 0, f'instrumented replay terminated by signal {-result.returncode}')
    require(result.returncode == 0, 'instrumented replay failed')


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
        self.symbols = {BASE: 0x775f2, MAIN: 0x36a6c, MEDIA: 0x40d62, PROBE: 0x238e2,
                        SCHEDULER: 0x38c52, GET_STAMPS: 0x8248}
        for offset, value in (GUARDED | SCHEDULER_GUARDED).items():
            body = bytes.fromhex(value)
            self.mem[offset:offset + len(body)] = body
        for name, (offset, value) in DSI_BACKING.items():
            self.symbols[name] = offset
            self.mem[offset:offset + 16] = bytes.fromhex(value)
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
    def __init__(self, product, driver, instrumented=False):
        self.product = product
        self.driver = driver
        self.callback_error = None
        self.native = isinstance(driver, Image)
        self.instrumented = instrumented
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
        if self.instrumented:
            for name in ('memcpy', 'memmove', 'memset'):
                bindings['_' + name] = C.cast(getattr(self.libc, '__asan_' + name), C.c_void_p).value
            for _, _, name in product.external:
                if name.startswith(('___asan_', '___ubsan_')) and name not in bindings:
                    bindings[name] = C.cast(getattr(self.libc, name[1:]), C.c_void_p).value
            self.allocate = self.libc.fixtureSanitizedAlloc
            self.allocate.argtypes = [C.c_size_t]
            self.allocate.restype = C.c_void_p
            self.release = self.libc.fixtureSanitizedFree
            self.release.argtypes = [C.c_void_p]
            self.release.restype = None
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

    @contextmanager
    def buffer(self, kind):
        if self.instrumented:
            address = self.allocate(C.sizeof(kind))
            require(address, 'instrumented stream allocation failed')
            try:
                yield kind.from_address(address)
            finally:
                self.release(address)
        else:
            yield kind()

    def unexpected_registry_call(self):
        raise CheckFailed('unexpected IOKit registry method')

    def lookup(self, index, symbol):
        name = symbol.decode()
        require(index in (0, INDEX), f'unexpected Lilu lookup index {index}')
        if name == FIRST_ADMISSION_LOOKUP and self.media_ready_at_admission is None:
            self.media_ready_at_admission = MEDIA_READY in self.properties
        if name == MEDIA:
            self.lookups += 1
            if self.failure == 'lookup':
                return 0
        supported = name in FINALIZER_SLOTS or name == PROBE or name in DSI_BACKING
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
        if name in DSI_BACKING:
            require(count == 2 and bool(original), 'expected both native DSI backing delegates')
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
        if name in (SCHEDULER_READY, MEDIA_READY, ADMISSION, GUARD_READY, DSI_READY):
            require(name not in self.properties, f'duplicate {name} publication')
            self.properties[name] = value
        return True

    def initialize(self, failure=None, size=None, requested=True, adln=False, scheduler_ready=False):
        self.size = len(self.driver.mem) if size is None else size
        self.failure = failure
        self.lookups = 0
        self.media_ready_at_admission = None
        self.scheduler_ready = scheduler_ready
        self.requests = []
        self.routes = {}
        self.properties = {}
        with ExitStack() as stack:
            if scheduler_ready:
                # Model KXLD's direct BRANCH bindings on the driver image.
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
    storage_type = C.c_uint32 * (words + 32)
    info_type = C.c_char * 64

    def __init__(self, variant, storage, info):
        self.storage = storage
        self.info = info
        self.start = self.offset // 4
        self.storage[self.start - 1] = 0x11223344
        self.storage[self.start + self.words] = 0xaabbccdd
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
    with replay.buffer(Stream.storage_type) as storage, replay.buffer(Stream.info_type) as info:
        check_submission(replay, owner, Stream(variant, storage, info), variant, converted)


def check_submission(replay, owner, stream, variant, converted):
    before = stream.snapshot()
    original_info = stream.info.raw
    context = 0x1234
    calls = []

    def native_end(received_context, info):
        calls.append((received_context, info, stream.snapshot(), stream.info.raw))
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
    submitted, submitted_info = calls[0][2:]
    end = stream.start + stream.count
    require(submitted_info == original_info and submitted[:stream.start] == before[:stream.start]
            and submitted[end:] == before[end:], f'{label} consumer: descriptor or neighboring segments changed')
    mode = submitted[stream.start]
    if converted:
        require(mode == 0x70800004, f'{label} consumer: submitted mode {mode:#010x}, expected 0x70800004 (Gen12)')
        # The fixture expands to mode, surface, pipe, walker and MMIO store.
        at = stream.start + 6
        for header, length in ((0x70810004, 6), (0x70840045, 71), (0x70870019, 27)):
            require(submitted[at] == header,
                    f'{label} consumer: unexpected Gen12 packet at dword {at - stream.start}')
            at += length
        store = (0x12080002, 0x8a0, 0xabcde018, 0x12345678)
        require(submitted[at:at + 4] == store, f'{label} consumer: adapted MMIO store missing at packet boundary')
        require(not any(submitted[at + 4:end]), f'{label} consumer: unexpected padding or trailer')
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
    require(replay.media_ready_at_admission is True,
            'Media readiness was not published before accelerator admission began')
    require(GUARD_READY not in replay.properties, 'framebuffer-only guard ran during acceleration')
    keys = tuple(replay.properties)
    require(ADMISSION in replay.properties
            and keys.index(SCHEDULER_READY) < keys.index(MEDIA_READY) < keys.index(ADMISSION),
            'VDEnc readiness was not published between scheduler and admission')
    if adln:
        require(replay.properties.get(DSI_READY) is True
                and keys.index(DSI_READY) < keys.index(SCHEDULER_READY), 'DSI backing was not ready before scheduler')
    else:
        require(DSI_READY not in keys, 'unexpected DSI backing path')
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


def run_replay(product, donor, instrumented=False):
    driver = fixed_driver(donor) if donor else SyntheticDriver()
    replay = Replay(Image(product), driver, instrumented)
    for scheduler_ready in (False, True):
        for adln in (False, True):
            replay.initialize(adln=adln, scheduler_ready=scheduler_ready)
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
        if failure is None:
            require(replay.routes.get(replay.driver.ptr(PROBE)) == replay.product.ptr(PROBE_GUARD),
                    'framebuffer-only probe guard replacement changed')
    print('PASS production accelerator entry: Media and Main consumer, scheduler ready/unready, '
          'optional failures, framebuffer-only guard')
    if donor:
        for start, contents in GUARDED.items():
            for offset in range(start, start + len(bytes.fromhex(contents))):
                with replace_bytes(driver, offset, bytes([driver.mem[offset] ^ 1])):
                    replay.initialize()
                check_media(replay, False)
        print('PASS fixed Tahoe donor: Media/Main vtable dispatch and all 69 guarded bytes')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('accelerator', type=Path, nargs='?')
    parser.add_argument('--source', type=Path, default=ROOT/'WhateverXe/kern_xe.cpp')
    parser.add_argument('--instrumented', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    require(sys.platform == 'darwin' and platform.machine() == 'x86_64',
            'VDEnc registration replay requires an x86-64 macOS process')
    with tempfile.TemporaryDirectory(prefix='tgl-vdenc-') as temp:
        directory = Path(temp)
        source = args.source.resolve()
        binary = build_product(directory, source, args.instrumented)
        run_replay(binary, args.accelerator, args.instrumented)
        if args.instrumented:
            print('PASS ASan/UBSan: accelerator registration and routed descriptor/stream accesses')
        elif not args.accelerator:
            run_instrumented(directory, source)


if __name__ == '__main__':
    try:
        main()
    except CheckFailed as error:
        sys.exit(f'FAIL {error}')
