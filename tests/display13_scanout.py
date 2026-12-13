#!/usr/bin/env python3
"""Replay the RELEASE Display13 installer and the two original TGL memory callers."""
import argparse
from collections import Counter
import ctypes as C
import gc
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from native_macho import Image, address, get, put

ROOT = Path(__file__).resolve().parents[1]
P, I, Q, S = C.c_void_p, C.c_uint32, C.c_uint64, C.c_char_p
FB = 'c004fc1ac9ee4157e2e12736f40fa6639bde025a279326beeb9dd48c9b445731'
GPU = 'bd1a21f5e622aadabdab6441f6b5c38ed73fa3053c783fdf0fb7e4b309f273d0'
INSTALL = '__ZN2XE27processDisplay13FramebufferER13KernelPatchermym'
# Complete leading instructions before the first RIP-relative access.
ROUTES = {0x67e8e: 5, 0x68fbc: 5, 0x67cdc: 6, 0x68c92: 6, 0x56e76: 6, 0x570a6: 6,
          0x30f10: 6, 0x31726: 6}


def compile_layout(out, source):
    sys.path.insert(0, str(ROOT/'tools'))
    from build import compile_targets
    _, _, commands = next(compile_targets((ROOT/'MacKernelSDK').resolve(),
        (ROOT/'Lilu.kext/Contents/Resources').resolve(), out, True))
    src, obj, cmd = next(entry for entry in commands if entry[0].name == 'kern_xe.cpp')
    fixture = ROOT/'tests/display13_scanout_fixture.cpp'
    cmd = [fixture if a == src else out/'layout.o' if a == obj else
           '-I'+str(source/'WhateverXe') if a == '-I'+str(src.parent) else a for a in cmd]
    subprocess.run(cmd+['-fno-access-control'], cwd=ROOT, check=True)
    subprocess.run(['xcrun','ld','-arch','x86_64','-kext','-undefined','dynamic_lookup',
                    '-no_fixup_chains','-macos_version_min','10.6','-dead_strip',
                    '-exported_symbol','_fixture*','-o',out/'layout',out/'layout.o'], check=True)
    return out/'layout'


def jump(at, target, opcode=0xe9):
    return struct.pack('<Bi', opcode, target-at-5)


class Pair(C.Structure):
    _fields_ = [('status',I),('controller',P)]


class Replay:
    def cb(self, result, args, body):
        def call(*values):
            try:
                return body(*values)
            except Exception:
                import traceback
                traceback.print_exc()
                os._exit(96)
        return self.product.callback(result, args, call)

    def obj(self, size, methods=None):
        table = (Q*512)()
        for slot, fn in {**self.common, **(methods or {})}.items():
            table[slot] = fn
        data = bytearray(size)
        put(data, 0, C.addressof(table))
        self.tables.append(table)
        self.objects[address(data)] = data
        return data

    def lookup(self, _, index, name):
        if index != 17:
            return self.kernel.get(name)
        off = self.fb.symbols.get(name.decode())
        if off == 0x68c92 and self.fault == 'symbol':
            return self.fb.base+off+1
        return self.fb.base+off if off else None

    def route(self, _, index, requests, count, base, size):
        for i in range(count):
            symbol, start, target, original = (Q*4).from_address(requests+32*i)
            off = self.fb.symbols[C.string_at(symbol).decode()] if symbol else start-base
            if off in ROUTES:
                assert off not in self.routes and base == self.fb.base and original
                if off == self.fault:
                    return False
                self.routes[off] = target
                b = self.fb.mem
                n = ROUTES[off]
                t = self.fb.thunk
                self.fb.thunk += 16
                b[t:t+n] = b[off:off+n]
                b[t+n:t+n+5] = jump(t+n, off+n)
                Q.from_address(original).value = base+t
                b[off:off+5] = jump(base+off, target)
            elif original:
                Q.from_address(original).value = base+off
        return True

    def write(self, _, dest, src, size):
        if (self.fault,dest-self.fb.base) in (('drop',0x3117f),('drop-logical',0x318cf)):
            return 0
        C.memmove(dest, src, size)
        return dest

    def patch(self, _, patch, dest, size):
        _, before, after, n, count = (Q*5).from_address(patch)
        data = C.string_at(dest, size)
        found = data.find(C.string_at(before, n))
        if found >= 0:
            C.memmove(dest+found, after, n)

    def reference(self, ptr, delta):
        self.refs[ptr] += delta

    def lock(self, ptr, delta):
        if ptr == 0x9000 and delta == 1:
            self.fb_locks += 1
        self.locks[ptr] += delta
        assert self.locks[ptr] >= 0
        if self.watch[7]:
            assert self.locks[self.watch[7]] <= 1

    def __init__(self, args, layout, fault=None, alt=False, single=False, dsi=False):
        self.fault = fault
        self.single = single
        self.product, self.fb, self.layout = Image(args.product), Image(args.donor), Image(layout)
        self.gpu = Image(args.accelerator)
        self.tables, self.objects, self.routes, self.props = [], {}, {}, {}
        self.locks, self.refs, self.events = Counter(), Counter(), []
        self.watch = (Q*8)()
        self.bar = bytearray(0x1000000)
        self.case = ''
        cb = self.cb
        self.kernel = {
            b'__ZNK10IOWorkLoop6inGateEv': cb(I, (), lambda: 0),
            b'__ZN10IOWorkLoop12tryCloseGateEv': cb(I, (), self.try_gate),
            b'__ZN10IOWorkLoop8openGateEv': cb(None, (), lambda: self.events.append('open')),
        }
        self.libc = C.CDLL(None)
        links = {name:C.cast(getattr(self.libc,name[1:]),P).value for name in
                 ('_memcpy','_memmove','_bcmp','_memcmp','_memset','_bzero','_snprintf','_strlen','_strcmp')}
        links['___bzero'] = links['_bzero']
        links.update({
            '__ZN13KernelPatcher11solveSymbolEmPKc': cb(P,(P,Q,S),self.lookup),
            '__ZN13KernelPatcher8getErrorEv': cb(I,(),lambda: 0),
            '__ZN13KernelPatcher10routeBlockEyPKhmbb': cb(P,(P,P,P,Q),self.write),
            '__ZN13KernelPatcher16applyLookupPatchEPKNS_11LookupPatchEPhm': cb(None,(P,P,P,Q),self.patch),
            '__ZN15IORegistryEntry15getRegistryRootEv': cb(P,(),lambda: address(self.registry)),
            '__ZN15OSMetaClassBase12safeMetaCastEPKS_PK11OSMetaClass': cb(P,(P,),lambda p:p),
            '__ZNK15OSMetaClassBase8metaCastEPKc': cb(P,(P,),lambda p:p),
            '__ZNK11OSMetaClass12getClassSizeEv': cb(I,(P,),lambda p:len(self.objects[p])),
            '__ZN11IOPCIDevice19extendedConfigRead8Ey': cb(I,(),lambda: 1),
            '__ZN11IOPCIDevice20extendedConfigRead16Ey': cb(I,(P,Q),lambda _,reg:{4:2,80:0x3c1}[reg]),
            '__ZN11IOPCIDevice20extendedConfigRead32Ey': cb(I,(P,Q),lambda _,reg:{0:0x46d18086,192:0x7a800001,196:0}[reg]),
            '_current_thread':cb(P,(),lambda: 0x9050),
            '_ml_set_interrupts_enabled':cb(I,(),lambda: 1),
            '_PE_parse_boot_argn':cb(I,(),lambda: 0),
            '_IOMalloc':cb(P,(Q,),self.pages),
            '_IOFree':cb(None,(P,Q),self.free),
            '__ZN24IOBufferMemoryDescriptor11withOptionsEjmm':cb(P,(I,Q,Q),self.buffer),
        })
        for name in ('13routeMultiple','18routeMultipleShort'):
            links['__ZN13KernelPatcher'+name+'EmPNS_12RouteRequestEmymbb'] = cb(I,(P,Q,P,Q,Q,Q),self.route)
        for name in ('_kprintf','_IOLog','_lilu_os_log','_lilu_os_log_dbg','_clock_get_uptime',
                     '_absolutetime_to_nanoseconds','__ZN13KernelPatcher10clearErrorEv'):
            links[name] = cb(None,(),lambda: None)
        locks = iter(range(0x1000,0x2000))
        for kind in ('_IOLock','_IORecursiveLock','_IOSimpleLock'):
            links[kind+'Alloc'] = cb(P,(),lambda: next(locks))
            links[kind+'Lock'] = cb(None,(P,),lambda p:self.lock(p,1))
            links[kind+'Unlock'] = cb(None,(P,),lambda p:self.lock(p,-1))
        if self.single:
            # Model a KPI entry in rel32 range of both images.
            links['_IOMalloc'] = self.fb.jump(links['_IOMalloc'])
        self.layout.link(bindings=links)
        self.product.link(bindings=links)
        self.fb.link(bindings=links)
        # KXLD can bind directly, or through a RIP-relative KC import slot.
        # The same allocation leaves serve WEX and the original driver.
        for site,info,name in self.fb.external:
            if info >> 28 != 2 or name not in ('_IOMalloc','_IOFree','_bzero'):
                continue
            target = links[name]
            if self.single and name == '_IOMalloc':
                put(self.fb.mem,site,target-(self.fb.base+site+4),'i')
                continue
            stub = site+4+get(self.fb.mem,site,'i')
            if (fault,site) in (('wrong-import',0x67d5d),('logical-import',0x31791)):
                # Other calls share the loader's IOMalloc thunk.
                stub = self.fb.jump(0)-self.fb.base
                put(self.fb.mem,site,stub-site-4,'i')
                target = links['_IOFree']
            self.fb.mem[stub:stub+14] = b'\xff\x25'+struct.pack('<IQ',0,target)
            if fault == 'bad-stub' and name == '_IOFree':
                self.fb.mem[stub] = 0

        slots = (Q*14)()
        self.layout.function('_fixtureSlots',None,P)(slots)
        (meta,retain,release,provider,prop,blob,boolean,number,memory,virt,length,
         self.size,self.physical,self.raw) = slots
        self.common = {
            meta:cb(P,(P,),lambda p:p),retain:cb(None,(P,),lambda p:self.reference(p,1)),
            release:cb(None,(P,),lambda p:self.reference(p,-1)),prop:cb(P,(),lambda: None),
            blob:cb(I,(),lambda: 1),number:cb(I,(),lambda: 1),boolean:cb(I,(P,S,I),self.publish)}
        self.registry = self.obj(128)
        self.aperture = self.obj(128,{self.size:cb(Q,(),lambda: 0x10000000)})
        self.map = self.obj(128,{virt:cb(P,(),lambda:address(self.bar)),length:cb(Q,(),lambda:len(self.bar))})
        self.pci = self.obj(128,{memory:cb(P,(),lambda:address(self.aperture))})
        self.ctl = self.obj(0x1c20,{provider:cb(P,(),lambda:address(self.pci))})
        self.loop = self.obj(128)
        self.screen = self.obj(0x4b90,{0x2a0//8:cb(None,(),lambda:None)})
        r = self.product.ptr
        self.xe = self.layout.function('_fixtureStart',P,P,P,P,I)(
            r('__ZL10xelpMemory'),r('__ZL13xelpMemoryGGC'),r('__ZL19xelpSelectedProfile'),2 if alt else 3 if dsi else int(single))
        assert self.xe
        Q.from_address(r('__ZN2XE10callbackXEE')).value = self.xe
        Q.from_address(r('__ZL15xelpSelectedGPU')).value = address(self.pci)
        if isinstance(fault,tuple):
            self.fb.mem[fault[0]] ^= 1
        patcher = bytearray(4096)
        assert self.product.function(INSTALL,I,P,P,Q,Q,Q)(
            self.xe,address(patcher),17,self.fb.base,len(self.fb.mem)) & 1
        if fault:
            key = 'N97FBLifecycleHooksReady' if fault == 0x68c92 else 'N97FBMemoryHooksReady'
            assert not self.props[key], fault
            return
        assert self.props['N97FBMemoryHooksReady'] and self.props['N97FBLifecycleHooksReady'],self.props
        assert set(ROUTES)-{0x30f10,0x31726,0x67e8e} <= self.routes.keys(),self.routes
        assert (0x67e8e in self.routes) == (not single)
        assert (0x31726 in self.routes) == alt, self.props

    def publish(self, _, key, value):
        self.props[key.decode()] = value & 1
        return 1

    def try_gate(self):
        self.events.append('gate')
        return self.case != 'gate'

    def pages(self, size):
        if size == 64:
            return self.logical_alloc(size) if 'mode' in self.events else self.allocate(size)
        assert size == 2048*8
        self.page_list = bytearray(size)
        return address(self.page_list)

    def free(self, ptr, size):
        if size == 64:
            assert ptr == address(self.surface)
            self.events.append('free')
        else:
            assert ptr == address(self.page_list) and size == len(self.page_list)
            self.events.append('pages')

    def buffer(self, options, size, align):
        self.events.append('sys')
        assert not self.locks[self.watch[7]] and size == 0x800000
        if self.case != "empty":
            self.reference(address(self.scatter),1)
            return address(self.scatter)
        return None

    def bind(self, flags=0):
        r = self.product.ptr
        ctx = [r('__ZN12_GLOBAL__N_1'+name+'E') for name in
               ('16display13FBPower','14display13FBIRQ','14display13FBGTT','17display13FBSysMem')]
        self.config = self.layout.function('_fixtureBind',P,*([P]*9),I,P)(
            *ctx,address(self.ctl),address(self.screen),address(self.map),address(self.bar),
            address(self.loop),flags,self.watch)
        assert self.config

    def redirect(self, image, off, fn):
        assert image.mem[off] == 0xe8
        image.mem[off:off+5] = jump(image.base+off,image.jump(fn),0xe8)

    def observe(self, off, length):
        # Replay a whole non-relative instruction after incrementing a RAM
        # counter. Counters distinguish even an idempotent base store.
        image = self.fb
        t = image.thunk
        image.thunk += 32
        b = image.mem
        b[t:t+7] = bytes.fromhex('48 ff 05 11 00 00 00')
        b[t+7:t+7+length] = b[off:off+length]
        b[t+7+length:t+12+length] = jump(t+7+length,off+length)
        b[off:off+5] = jump(off,t)
        return lambda:get(b,t+24,'Q')

    def physical_page(self, obj, offset, span):
        Q.from_address(span).value = 4096
        if obj == address(self.scratch):
            return 0x300000000
        if obj == address(self.descriptor):
            if not offset:
                self.walks += 1
                if self.case == 'post' and self.walks == 2:
                    return 0
            return 0x100000000+offset
        assert obj == address(self.scatter)
        self.physical_reads += 1
        # Change one page during installation, or once during inspection
        # after publication. Restoration must verify the original pages.
        if self.case == 'occupied' and self.physical_reads == 4097:
            put(self.bar,0x800000+8*0x6003,0x400000001)
        if (self.case == 'partial' and self.physical_reads == 2050 or
            self.case == 'inspect' and self.physical_reads == 4097):
            return 0
        return 0x200000000+offset

    def descriptor_object(self, size):
        data = bytearray(size)
        return self.obj(0x100,{
            self.size:self.cb(Q,(),lambda:size),
            self.raw:self.cb(P,(),lambda:address(data)),
            self.physical:self.cb(Q,(P,Q,P),self.physical_page)}),data

    def prepare_gpu(self):
        cb = self.cb
        self.acc = self.obj(0x1500,{0x6b8//8:cb(I,(P,Q,I,P),self.platform)})
        self.pipe = bytearray(0x1300)
        self.descriptor = self.obj(0x100,{self.size:cb(Q,(),lambda:0x10000000),
                                         self.physical:cb(Q,(P,Q,P),self.physical_page)})
        self.mapping = self.obj(0x128,{
            0x128//8:cb(Q,(),lambda:0x41400000),0x138//8:cb(I,(),lambda:1),
            0x140//8:cb(None,(),lambda:self.events.append('unmap'))})
        self.memory = self.obj(0x198,{0x138//8:cb(P,(),self.create_map)})
        self.manager = self.obj(0x100)
        prefix = 0x6002000 if self.single else 0x6802000
        C.c_byte.from_address(self.product.ptr('__ZL22adlnFixedSysMemEnabled')).value = int(not self.single)
        for obj, off, value in (
            (self.pipe,0x88,address(self.acc)),(self.acc,0x150,0x1234),
            (self.acc,0x1470,3),(self.acc,0x128c,1),(self.acc,0x1260,address(self.manager)),
            (self.acc,0x13c0,prefix),(self.manager,0x38,prefix),
            (self.manager,0xa8,prefix),(self.manager,0xb0,prefix),(self.manager,0xb8,0x10000000-prefix),
            (self.mapping,0x10,1),(self.mapping,0x18,address(self.memory)),
            (self.mapping,0x88,address(self.acc)),(self.mapping,0x90,0x1234),
            (self.memory,0x28,address(self.acc)),(self.memory,0x40,0x10000000),
            (self.memory,0xd0,address(self.descriptor))):
            put(obj,off,value)
        self.redirect(self.gpu,0x7f674,cb(P,(),self.alloc_gpu))
        self.page_size,self.task = Q(4096),Q()
        put(self.gpu.mem,0xc8238,C.addressof(self.page_size))
        put(self.gpu.mem,0xc8228,C.addressof(self.task))
        for i in range(22500):
            put(self.bar,0x800000+(0x41400000>>9)+8*i,0x100000001+4096*i)

    def alloc_gpu(self):
        self.events.append('gpu')
        if self.case != 'gpu':
            self.reference(address(self.memory),1)
            return address(self.memory)

    def create_map(self):
        self.events.append('map')
        if self.case != 'map':
            self.reference(address(self.mapping),1)
            return address(self.mapping)

    def platform(self, owner, selector, _, record):
        assert not self.locks[self.watch[7]]
        if selector == 3:
            self.events.append('logicalGPU')
            put(self.logical,0x2c,7680,'I')
            return 0
        assert owner == address(self.acc) and selector in (1,2)
        self.events.append('allocate' if selector == 1 else 'release')
        off = 0x7e5b2 if selector == 1 else 0x7e772
        return C.CFUNCTYPE(I,P,P,I)(self.gpu.base+off)(address(self.pipe),record,0)

    def allocate(self, size):
        assert size == 64 and not self.locks[self.watch[7]]
        assert get(self.screen,0x4288,'B') == 255
        self.events.append('record')
        return None if self.case == 'record' else address(self.surface)

    def logical_alloc(self, size):
        assert size == 64
        self.events.append('logicalRecord')
        return None if self.case in ('logical','nested') else address(self.logical)

    def mode(self, controller, fb, timing):
        assert controller == address(self.ctl) and fb == address(self.screen) and timing
        assert not any(self.locks.values())
        self.events.append('mode')
        if self.case == 'lost':
            Q.from_address(self.watch[6]).value = fb
        return 0xe00002bc if self.case == 'mode' else 0

    def notification(self, manager, phase):
        self.events.append(phase)
        assert manager == address(self.display) and not any(self.locks.values())
        if phase and self.case == 'nested':
            self.case = 'inner'
            self.screen[0x4b84] = 1
            assert not self.call(address(self.screen),1,0)
            self.screen[0x4b84] = 0
            assert not self.call(address(self.peer),1,0)
            self.case = 'nested'

    def prepare(self, case):
        self.case = case
        self.fb_locks = self.walks = 0
        flags = {'busy':2,'irq':4,'entry':8,'dsi':16}.get(case,0)
        self.prepare_gpu()
        self.physical_reads = 0
        self.surface,self.logical = bytearray(64),bytearray(64)
        self.scratch,scratch = self.descriptor_object(4096)
        self.scatter,self.storage = self.descriptor_object(0x800000)
        self.peer = self.obj(0x4b90)
        self.path,self.plane,self.port = self.obj(0x3730),self.obj(0x1c8),self.obj(0x580)
        f,c = self.screen,self.ctl
        cb = self.cb
        self.display = self.obj(128,{0x1d8//8:cb(None,(P,I),self.notification)})
        for obj,off,value in (
            (f,0x1d0,address(c)),(f,0x4220,0x9000),(f,0x4a08,address(self.path)),
            (f,0x4a40,0x5555),(f,0x4b00,1),(f,0x4b08,2),(f,0x4ad8,3),
            (self.peer,0x1d0,address(c)),(c,0xd60,address(f)),(c,0xd68,address(self.peer)),
            (c,0xc0,address(self.acc)),(c,0xd0,address(self.display)),(c,0xc40,0x5555),
            (c,0xc80,address(self.aperture)),(c,0xcb8,address(self.scratch)),
            (c,0xcc0,address(scratch)),(c,0xcc8,0x300000000),(c,0xd38,0x5678),
            (c,0xe00,address(self.loop)),(c,0xf58,address(self.plane)),
            (c,0x1a28,0x7a800000),(c,0xdd0,0x6000000),
            (self.path,0x32b0,address(f)),(self.path,0x32c8,address(self.plane)),
            (self.path,0x3648,address(self.port)),
            (self.plane,0x68,address(f)),(self.plane,0x70,address(self.path)),(self.plane,0x90,0x5555)):
            put(obj,off,value)
        for obj,off,value in (
            (f,0x420c,3),(f,0x4a00,1),(self.peer,0x1dc,1),(self.port,0x120,1),
            (self.path,0x3644,2),(self.plane,0x98,0x70180),(self.plane,0xa0,0x7027c),
            (self.plane,0xa4,0x7017c),(c,0xd5c,2),(c,0xdf0,1),(c,0xdf8,0x6002000),
            (c,0xdd8,8192),(c,0xde4,0x6000000),(c,0xde8,0x800000),(c,0x1a08,3),
            (c,0x1a10,1),(c,0x1a30,0x800000),(c,0x1a34,2048),(c,0x1a3c,0x6002000),
            (c,0x1a40,0x6002),(c,0x1a58,0x800000),(c,0x1a5c,2048),
            (self.bar,0x45404,0xfc0f),(self.bar,0x44200,0x80000000)):
            put(obj,off,value,'I')
        self.bind(flags)
        put(self.port,0x548,self.config)
        f[0x1e0] = self.peer[0x1e0] = self.peer[0x4b84] = 1
        self.peer[0x4288] = 255
        c[0xdf4],c[0xdf5] = 1,2
        for i in range(2048):
            put(self.bar,0x800000+8*i,0x7a800001+4096*i)
        for name,value,typ in (('15adlnSharedOwner',address(self.acc),Q),
                               ('18adlnSharedCallback',0x5678,Q),('20adlnSharedRegistered',1,C.c_byte)):
            typ.from_address(self.product.ptr('__ZN12_GLOBAL__N_1'+name+'E')).value = value
        b = self.fb.mem
        put(b,self.fb.symbols['_gController'],address(c))
        self.timing = bytearray(160)
        put(self.timing,0x40,1920,'I')
        put(self.timing,0x50,1080,'I')
        put(self.timing,0x28,148500000)
        if case in ('logical','logicalOK','nested'):
            self.timing[0x14] = 16
        def validate(_, mode, description, timing):
            Q.from_address(description).value = Q.from_address(timing).value = address(self.timing)
            return 0
        def disable():
            self.events.append('disable')
            if case == 'stop':
                put(self.bar,0x70008,0,'I')
        nop = cb(I,(),lambda:0)
        for off,fn in ((0x30fd2,cb(I,(P,I,P,P),validate)),(0x31166,nop),(0x32800,nop),
                       (0x3118c,cb(I,(P,P,P),self.mode)),(0x30f8e,nop),
                       (0x311ba,cb(None,(),lambda:self.events.append('txn'))),
                       (0x311c2,cb(None,(),lambda:self.events.append('caps')))):
            self.redirect(self.fb,off,fn)
        b[0x68900:0x68905] = jump(0x68900,self.fb.jump(cb(None,(),disable))-self.fb.base)
        # An old implementation can query 0xff. Record the selection
        # without ever indexing the native table with an invalid slot.
        def base(ctl, slot):
            if slot >= c[0xdf5]:
                self.events.append('invalid')
                return 0xdead0000
            return C.CFUNCTYPE(I,P,I)(self.fb.base+0x4aa94)(ctl,slot)
        self.redirect(self.fb,0x69049,cb(I,(P,I),base))
        self.select = self.observe(0x69023,7)
        self.store = self.observe(0x6904e,6)
        self.logical_calls = self.observe(0x3173b,8)
        self.call = C.CFUNCTYPE(I,P,I,I)(self.fb.base+0x30f10)

    def reverse(self, peer):
        f,c = self.screen,self.ctl
        f[0x4288],c[0xdf4],c[0xdf0] = 255,int(peer),int(peer)
        if peer:
            self.peer[0x4288] = 0
        put(f,0x4330,0x41400000,'I')
        assert C.CFUNCTYPE(C.c_bool,P)(self.fb.base+0x67cdc)(address(f))
        self.events.clear()
        self.fb_locks = 0
        put(f,0x420c,2,'I')
        if self.case in ('stop','running'):
            put(self.bar,0x70008,0xc0000000,'I')

    def initial(self, case):
        f,c,b = self.screen,self.ctl,self.fb.mem
        if case in ('existing','extra'):
            put(f,0x420c,2,'I')
            if case == 'existing':
                c[0xdf0],c[0xdf4],self.peer[0x4288] = 3,2,1
            else:
                f[0x4288],self.peer[0x4288] = 255,0
                self.case = 'empty'
        else:
            f[0x4288],c[0xdf0],c[0xdf4] = 255,0,0
        # Supply the successful cursor predecessor, preserving the real
        # 6770a call and installed 6770f branch. Record native cleanup.
        b[0x676f8:0x67707] = bytes.fromhex('41 55 41 56 53 49 89 fd 41 b6 01 90 90 90 90')
        leave = bytes.fromhex('44 89 f0 5b 41 5e 41 5d c3')
        for off in (0x67716,0x67813):
            b[off:off+len(leave)] = leave
        self.redirect(self.fb,0x6780b,self.cb(None,(),lambda:self.events.append('dispose')))
        result = C.CFUNCTYPE(I,P)(self.fb.base+0x676f8)(address(f))
        success = case in ('ok','existing')
        print('initial',case,self.events,result,flush=True)
        assert result == success and self.events.count('dispose') == int(not success)
        assert not any(self.locks.values())
        if case == 'existing':
            assert (f[0x4288],c[0xdf0],c[0xdf4]) == (0,3,2)
        elif case == 'extra':
            assert 'sys' in self.events and self.peer[0x4288] == 0
        else:
            assert self.events[:1] == ['record']
            assert ('gpu' in self.events) == (case != 'record')
            assert ('map' in self.events) == (case in ('ok','map'))


# Independent expectations from the TGL callers and the GPU reference
# contract. Tuples count base selection/store, mode, logical body and txn.
STOP = (0,0,0,0,0)
OK = (1,1,1,1,1)
CASES = {
    'recursive':(2,2,1,1,1), 'absent':STOP, 'occupied':STOP,
    'ok':OK, 'gpu':STOP, 'record':STOP, 'map':STOP, 'verify':STOP,
    'entry':STOP, 'busy':STOP, 'post':(1,1,0,0,0), 'same':OK,
    'logicalOK':OK, 'logical':(1,1,1,1,0), 'nested':(1,1,1,1,0), 'mode':OK,
    'reverse':OK, 'slot':OK, 'empty':STOP, 'partial':STOP, 'inspect':STOP,
    'irq':STOP, 'gate':STOP, 'stop':OK, 'running':STOP, 'lost':(1,1,1,0,0),
}
PEER = {'slot','empty','partial','inspect','occupied'}
REVERSE = PEER | {'reverse','irq','gate','stop','running'}
RETAIN = {'gate','running','irq'}
FORWARD = ['record','allocate','gpu','map']


def run_mode(r, case, single, alt):
    r.prepare(case)
    f,c = r.screen,r.ctl
    if case in REVERSE:
        r.reverse(case in PEER)
    if case == 'recursive':
        # Reenter the same mutex while the outer setup is deciding whether
        # to exchange. The inner request retains the existing aperture.
        def predicate(fb):
            if r.case == 'recursive':
                r.case = 'inner'
                put(f,0x420c,2,'I')
                assert Q.from_address(r.watch[0]).value == 0x9050
                pair = C.CFUNCTYPE(Pair,P)(r.fb.base+0x68fbc)(fb)
                assert not pair.status and pair.controller == address(c)
                assert Q.from_address(r.watch[0]).value == 0x9050
                assert r.select() == r.store() == 1
                put(f,0x420c,3,'I')
                r.case = 'outer'
            return C.CFUNCTYPE(C.c_bool,P)(r.fb.base+0x6905c)(fb)
        r.redirect(r.fb,0x68fcc,r.cb(C.c_bool,(P,),predicate))
    if case == 'absent':
        put(c,0xd0,0)
        r.case = 'gpu'
    if case == 'verify':
        put(r.bar,0x800000+(0x41400000>>9),0)
    if case == 'same':
        put(f,0x420c,2,'I')
    if case == 'dsi':
        # The panel mode owner bypasses native setup. A late shared writer
        # for a stopped panel must still be an intentional no-op.
        pair = C.CFUNCTYPE(Pair,P)(r.fb.base+0x68fbc)(address(f))
        assert not pair.status and pair.controller == address(c)
        assert not any(r.locks.values()) and not r.events and not r.select()
        assert not C.c_byte.from_address(r.watch[2]).value
        print('DSI stopped writer skipped')
        return
    expected = CASES[case]
    result = r.call(address(f),1,0)
    events = r.events
    counts = r.select(),r.store(),events.count('mode'),r.logical_calls(),events.count('txn')
    slot,mask,base = f[0x4288],c[0xdf0],get(f,0x4330)
    print('single' if single else 'alt' if alt else 'multi',case,events,counts,
          hex(base),slot,mask,hex(result),flush=True)
    assert counts == expected, (case,'selection/store/mode/logical/transaction',counts,expected)
    if expected[4]:
        assert result == 0
    elif case in ('logical','nested'):
        assert result == 0xe00002bd
    else:
        assert result != 0
    assert not any(r.locks.values()) and not Q.from_address(r.watch[0]).value
    assert not C.c_byte.from_address(r.watch[4]).value and not I.from_address(r.watch[5]).value
    assert get(r.bar,0x44200) == 0x80000000
    assert c[0xdf4] == mask.bit_count()
    assert r.peer[0x4288] == (0 if case in PEER else 255)
    assert get(r.bar,0x800000,'Q') == 0x7a800001
    assert not r.refs[address(r.path)]
    assert bool(C.c_byte.from_address(r.watch[2]).value) == (not expected[2])
    prefix = []
    if case in REVERSE:
        if not single:
            prefix.append('gate')
        if case in ('running','stop'):
            prefix.append('disable')
        if case not in RETAIN:
            prefix += ['release','unmap','free']
        if case in PEER:
            prefix.append('sys')
            if case in ('empty','inspect'):
                prefix.append('pages')
        if not single and case != 'gate':
            prefix.append('open')
    elif case not in ('same','busy','entry'):
        prefix += FORWARD[:{'record':1,'gpu':3,'absent':3}.get(case,4)]
        if case in ('post','verify'):
            prefix += ['release','unmap']
        if case in ('post','verify','gpu','map','absent'):
            prefix.append('free')
    if case in ('busy','irq'):
        # Setup and free take the recursive mutex. An attempted allocation
        # takes it a third time even when the persistent fault rejects it.
        assert r.fb_locks == 2
    if expected[2]:
        prefix.append('mode')
    if case in ('logical','logicalOK','nested'):
        assert get(f,0x4338)&0x30 == 0x10 and get(f,0x430c) == 1920 and get(f,0x4310) == 1080
        prefix.append('logicalRecord')
        if case == 'logicalOK':
            prefix.append('logicalGPU')
            assert get(f,0x4340,'Q') == address(r.logical)
        else:
            assert not get(f,0x4340,'Q')
    if expected[4]:
        prefix += ['txn','caps']
    sequence = prefix if case == 'absent' else [0,*prefix,1]
    assert events == sequence+([0,1,0,1] if case == 'nested' else [])
    gpu = case in RETAIN or (case not in REVERSE and expected[2] and case != 'same')
    assert get(f,0x4348,'Q') == Q.from_address(r.watch[1]).value == (address(r.surface) if gpu else 0)
    assert get(r.pipe,0x1298,'Q') == (address(r.memory) if gpu else 0)
    assert get(r.pipe,0x12a0,'Q') == (address(r.mapping) if gpu else 0)
    assert r.refs[address(r.memory)] == r.refs[address(r.mapping)] == int(gpu)
    held = case in ('slot','partial','occupied')
    assert r.refs[address(r.scatter)] == r.refs[address(r.scratch)] == r.refs[address(f)] == int(held)
    assert Q.from_address(r.watch[3]).value == (address(r.scatter) if held else 0)
    assert get(c,0x1a38) == (3 if case in ('slot','occupied') else 0)
    if case == 'occupied':
        assert get(r.bar,0x800000+8*0x6003,'Q') == 0x400000001
    if case in ('slot','partial','inspect','occupied'):
        assert get(r.bar,0x800000+8*0x6002,'Q') == (0x200000001 if held else 0x300000001)
    if case in ('same','entry','busy','reverse','stop'):
        assert (slot,mask,base) == (0,1,0)
    elif case in PEER:
        assert (slot,mask) == ((1,3) if held else (255,1))
        assert base == (0x6002000 if case == 'slot' else 0x41400000)
    else:
        assert (slot,mask) == (255,0)
        assert base == (0x41400000 if gpu or case == 'post' else 0)
    if case == 'nested':
        r.case = 'next'
        r.timing[0x14] = 0
        assert not r.call(address(f),1,0)
        assert events[-5:] == [0,'mode','txn','caps',1]


class LogicalLifetime(Replay):
    """Follow an actual logical allocation into the next mode or AGDC release."""
    def prepare_gpu(self):
        super().prepare_gpu()
        self.guard = Q(0x2345)
        put(self.gpu.mem,0xc8200,C.addressof(self.guard))
        self.machine = self.obj(128,{
            0x9f0//8:self.cb(I,(),lambda:int(self.case == 'invalidTiming')),
            0x9e8//8:self.cb(I,(),lambda:0)})
        self.redirect(self.gpu,0x7e318,C.cast(self.libc.bzero,P).value)
        self.redirect(self.gpu,0x7e320,self.cb(P,(),lambda:address(self.machine)))
        self.logical_map = self.obj(0x128,{
            0x128//8:self.cb(Q,(),lambda:0x48000000),0x138//8:self.cb(I,(),lambda:1),
            0x140//8:self.cb(None,(),lambda:self.events.append('logicalUnmap'))})
        self.logical_mem = self.obj(0x198,{0x138//8:self.cb(P,(),self.logical_mapping)})
        put(self.logical_map,0x10,1)

    def alloc_gpu(self):
        if 'logicalGPU' not in self.events:
            return super().alloc_gpu()
        self.events.append('logicalMemory')
        if self.case not in ('logicalNoGPU','otherOwner'):
            self.reference(address(self.logical_mem),1)
            return address(self.logical_mem)

    def logical_mapping(self):
        self.events.append('logicalMap')
        if self.case != 'logicalNoMap':
            self.reference(address(self.logical_map),1)
            return address(self.logical_map)

    def free(self, ptr, size):
        if ptr == address(self.logical):
            assert size == 64 and not get(self.logical,0x38)
            self.events.append('logicalFree')
            return
        super().free(ptr,size)

    def platform(self, owner, selector, flag, record):
        if selector not in (3,4):
            return super().platform(owner,selector,flag,record)
        assert owner == address(self.acc) and record == address(self.logical)
        self.events.append('logicalGPU' if selector == 3 else 'logicalRelease')
        fn = 0x7e2cc if selector == 3 else 0x7e4a0
        status = C.CFUNCTYPE(I,P,P)(self.gpu.base+fn)(address(self.pipe),record)
        if self.case == 'otherOwner':
            # A different request publishes while the failed record is private.
            assert status and selector == 3
            put(self.screen,0x4340,address(self.other))
        return status

    def retire(self):
        # Model stopped hardware and path removal only. Run the installed
        # multi-output loop or the native single-output loop and AGDC exit.
        f = self.screen
        def stop():
            self.events.append('stopped')
            put(self.path,0x3644,1,'I')
        def detach():
            self.events.append('detach')
            put(f,0x49e8,0,'I')
            put(f,0x49f0,0)
        nop = self.cb(None,(),lambda:None)
        Q.from_address(get(f,0,'Q')+0x288).value = nop
        self.redirect(self.fb,0x67eae,nop)
        self.redirect(self.fb,0x67eb8,self.cb(None,(),stop))
        self.redirect(self.fb,0x67eff,nop)
        self.fb.mem[0x68aae:0x68ab3] = jump(0x68aae,self.fb.jump(self.cb(None,(),detach))-self.fb.base)
        return C.CFUNCTYPE(I,P,P)(self.fb.base+0x6ba08)(address(self.ctl),C.byref(I(1)))

    def check_backing(self, scanout, logical):
        f = self.screen
        assert get(f,0x4348,'Q') == Q.from_address(self.watch[1]).value == (address(self.surface) if scanout else 0)
        for off,obj,held in ((0x1298,self.memory,scanout),(0x12a0,self.mapping,scanout),
                             (0x12b8,self.logical_mem,logical),(0x12c0,self.logical_map,logical)):
            assert self.refs[address(obj)] == int(held)
            assert get(self.pipe,off,'Q') == (address(obj) if held else 0)
        assert not any(self.locks.values()) and not C.c_byte.from_address(self.watch[2]).value

    def exercise(self, case, next_mode):
        self.prepare(case)
        self.timing[0x14] = 16
        f = self.screen
        put(f,0x4ae0,4)
        put(f,0x3fd8,-1,'i')
        put(f,0x49e8,1,'I')
        put(f,0x49f0,address(self.path))
        put(f,0x4a00,0,'I')
        put(self.ctl,0x9b8,0x9051)
        f[0x1e7] = 1
        self.other = bytearray(64)
        put(self.other,0x38,1,'I')
        peer_record = bytearray(64)
        put(self.peer,0x4340,address(peer_record))
        valid = case == 'logicalOK'
        expected = {'logical':0xe00002bd,'invalidTiming':0xe00002f0,'logicalOK':0}.get(case,0xe00002bc)
        result = self.call(address(f),1,0)
        e = self.events
        print('single' if self.single else 'multi',case,'next' if next_mode else 'immediate',hex(result),e,flush=True)
        assert result == expected and e[0] == 0 and e[-1] == 1 and e.count(0) == e.count(1) == 1
        assert e.count('mode') == self.logical_calls() == e.count('logicalRecord') == 1
        assert e.count('txn') == e.count('caps') == int(valid)
        assert e.count('logicalGPU') == int(case != 'logical')
        assert e.count('logicalMemory') == int(case not in ('logical','invalidTiming'))
        assert e.count('logicalMap') == int(case in ('logicalNoMap','logicalOK'))
        assert get(f,0x4330) == 0x41400000
        self.check_backing(True,valid)
        assert get(self.peer,0x4340,'Q') == address(peer_record) and get(self.other,0x38) == 1
        assert get(self.logical,0x38) == int(valid)
        if valid:
            assert get(f,0x4340,'Q') == address(self.logical) and 'logicalFree' not in e
            assert get(self.logical,0x28) == 1080*get(self.logical,0x2c) != 0
            assert get(self.logical,0x10,'Q') == address(self.logical_map)
            assert get(self.logical,0x18,'Q') == address(self.logical_mem)
        if case == 'otherOwner':
            assert get(f,0x4340,'Q') == address(self.other) and e.count('logicalFree') == 1
            return
        after_mode = get(f,0x4340,'Q')
        if next_mode:
            self.timing[0x14] = 0
            assert not self.call(address(f),1,0)
            assert e[-4:] == ['mode','txn','caps',1] and e.count(0) == e.count(1) == 2
            if valid:
                assert e.count('logicalRelease') == e.count('logicalUnmap') == 1
            self.check_backing(True,False)
        result = self.retire()
        print('retire',hex(result),e,'scanout',bool(get(f,0x4348,'Q')),
              'fault',C.c_byte.from_address(self.watch[2]).value,flush=True)
        assert not result and not f[0x1e7] and not get(f,0x49e8) and not get(f,0x49f0,'Q')
        assert not get(f,0x4340,'Q') and not get(self.logical,0x38)
        self.check_backing(False,False)
        assert e.count('release') == e.count('unmap') == e.count('free') == 1
        assert e.count('logicalFree') == int(case != 'logical')
        if not valid:
            assert not after_mode and ('logicalFree' not in e or e.index('logicalFree') < e.index(1))


def verify_inputs(args):
    digest = lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
    assert digest(args.donor) == FB and digest(args.accelerator) == GPU
    manifest = json.loads((args.product.parents[3]/'build-manifest.json').read_text())
    product = manifest['WhateverXe']
    assert product['configuration'] == 'RELEASE' and product['sha256'] == digest(args.product)
    for group in (product['source_sha256'],manifest['headers']):
        for name,expected in group.items():
            if name.startswith('WhateverXe/'):
                assert digest(args.source_root/name) == expected, name
    print('RELEASE',product['sha256'],flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('donor',type=Path)
    parser.add_argument('accelerator',type=Path)
    parser.add_argument('--product',type=Path,required=True)
    parser.add_argument('--source-root',type=Path,default=ROOT)
    parser.add_argument('--case',action='append',choices=[*CASES,'dsi','initial','lifetime'])
    args = parser.parse_args()
    verify_inputs(args)
    with tempfile.TemporaryDirectory() as tmp:
        layout = compile_layout(Path(tmp),args.source_root.resolve())
        run(args,layout)


def run(args, layout):
    if not args.case or 'lifetime' in args.case:
        for single in (False,True):
            for case in ('logical','logicalNoGPU','logicalNoMap','invalidTiming','logicalOK','otherOwner'):
                for next_mode in (False,True):
                    if (case == 'logicalOK' and not next_mode) or (case == 'otherOwner' and next_mode):
                        continue
                    LogicalLifetime(args,layout,single=single).exercise(case,next_mode)
                    gc.collect()
    for case in ('ok','record','gpu','map','existing','extra'):
        if not args.case or 'initial' in args.case:
            replay = Replay(args,layout)
            replay.prepare(case)
            replay.initial(case)
            del replay
            gc.collect()
    groups = [('multi',[case for case in CASES if case != 'lost']),('single',['ok','busy','reverse','verify']),
              ('alt',['ok','map','lost']),('dsi',['dsi'])]
    for group,cases in groups:
        for case in cases:
            if args.case and case not in args.case:
                continue
            run_mode(Replay(args,layout,alt=group=='alt',single=group=='single',dsi=group=='dsi'),
                     case,group=='single',group=='alt')
            gc.collect()
    if not args.case:
        # Independently damage a callee, the setup stack/consumer ABI,
        # the logical branch or the common exit. Also lose a write or route.
        for fault in ('symbol','wrong-import','logical-import','bad-stub','drop','drop-logical',
                      (0x3178c,),(0x3179c,),(0x318c5,),(0x318d9,),0x68fbc,0x68c92,(0x67db1,),(0x68fc1,),(0x69017,),(0x6901f,),
                      (0x3117b,),(0x31189,),(0x31199,),(0x31007,)):
            Replay(args,layout,fault=fault)
            gc.collect()
        print('PASS Display13 scanout routes, native exchange and mode exit')


if __name__ == '__main__':
    main()
