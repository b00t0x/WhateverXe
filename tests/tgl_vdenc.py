"""Run the production accelerator entry through the Media end route.

Compile the full entry, installer and wrapper. Only the surrounding accelerator
phases, Lilu/IOKit and the native submission leaf are modeled.
"""
import ctypes as C
import hashlib
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root/'WhateverXe/kern_xe.cpp').read_text()
donor_sha256 = '6c8ab6cce50b9529679ee4fdf5b1c37d091677d945076f41cb4b7f8196c51449'


def definition(declaration):
    # These top-level definitions close at column zero. Compile their original
    # bodies, including the accelerator entry's call and control flow.
    match = re.search(rf'^{re.escape(declaration)}.*?^}};?', source, re.M | re.S)
    if match is None:
        raise ValueError(f'missing production definition: {declaration}')
    return match[0]


def check_fixed_donor(library, path):
    from native_macho import Image

    assert hashlib.sha256(path.read_bytes()).hexdigest() == donor_sha256
    image = Image(path)
    # Native dispatch distinguishes the VCS Media owner from RCS Main. Both
    # original thin tails delegate to the base finalizer.
    for name, entry in [('__ZTV19IGAccelVideoContext', 0x775f2),
                        ('__ZTV23IGAccelVideoContextMain', 0x36a6c),
                        ('__ZTV24IGAccelVideoContextMedia', 0x40d62)]:
        slot = image.symbols[name] + 0xa48
        assert struct.unpack_from('<Q', image.mem, slot)[0] == image.base + entry

    lib = C.CDLL(str(library))
    for check in (lib.checkRegistration, lib.checkRejectedImage):
        check.argtypes = [C.c_uint64, C.c_size_t]
        check.restype = None
    lib.checkRegistration(image.base, len(image.mem))
    for start, length in [(0x40d62, 18), (0x775f2, 20), (0x7771d, 13),
                          (0x77751, 10), (0xdae78, 8)]:
        for offset in range(start, start + length):
            original = image.mem[offset]
            image.mem[offset] ^= 1
            try:
                lib.checkRejectedImage(image.base, len(image.mem))
            finally:
                image.mem[offset] = original

    calls = []

    def native_end(context, info):
        calls.append((context, info))
        return 0xfedcba9876543210

    native = image.callback(C.c_uint64, (C.c_void_p, C.c_void_p), native_end)
    signature = '16endCommandStreamER24IOAccelCommandStreamInfo'
    image.override('__ZN19IGAccelVideoContext' + signature, native)
    for owner in ['__ZN24IGAccelVideoContextMedia', '__ZN23IGAccelVideoContextMain']:
        function = image.function(owner + signature, C.c_uint64, C.c_void_p, C.c_void_p)
        assert function(0x1234, 0x5678) == 0xfedcba9876543210
    assert calls == [(0x1234, 0x5678), (0x1234, 0x5678)]
    print('PASS fixed donor: accelerator entry, all 69 guarded bytes and original Media/Main tails to base delegate')


with tempfile.TemporaryDirectory(prefix='tgl-vdenc-') as temp:
    build = Path(temp)
    (build/'production.inc').write_text('\n'.join([
        'static uintptr_t tglVDEncBaseEnd;',
        definition('static uintptr_t tglVDEncEnd('),
        definition('static void installTGLVDEnc('),
        definition('struct XE::TGLAcceleratorPreparation {'),
        definition('bool XE::processTGLAccelerator('),
        '',
    ]))
    command = ['clang++', '-std=c++17', '-O1', '-g', '-I' + str(root/'WhateverXe'),
               '-I' + str(build), str(root/'tests/tgl_vdenc_fixture.cpp')]
    if len(sys.argv) == 1:
        executable = build/'run'
        subprocess.run(command + ['-fsanitize=address,undefined', '-o', str(executable)], check=True)
        subprocess.run([str(executable)], check=True)
    else:
        library = build/'fixture.dylib'
        subprocess.run(command + ['-dynamiclib', '-o', str(library)], check=True)
        check_fixed_donor(library, Path(sys.argv[1]))
