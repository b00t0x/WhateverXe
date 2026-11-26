"""Production installer and native dirty/replay/resolve blocks in CPU RAM.

Entry selection is an input. The exact donor consumes its dirty state and the
selected entry reaches the real depthStencilResolve adapter. Queue replay and
submitDepthResolve are recording leaves. No GPU, kernel write protection or
whole command decoder is executed here. GPU pixel tests cover those boundaries.
"""
import ctypes as C
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from native_macho import Image, address, put

root = Path(__file__).resolve().parents[1]
donor = Path(sys.argv[1])
assert hashlib.sha256(donor.read_bytes()).hexdigest() in {
    '6c8ab6cce50b9529679ee4fdf5b1c37d091677d945076f41cb4b7f8196c51449',
    'b4893d74f6a52ba01bcf7c18b019445c61f39b754a7cfab62d9d97ff5b5338a0',
    'bd1a21f5e622aadabdab6441f6b5c38ed73fa3053c783fdf0fb7e4b309f273d0',
}
source = (root/'WhateverXe/kern_xe.cpp').read_text()
installer = re.search(r'static bool installTGLHeapDepthResolve\(.*?\n}', source, re.S)[0]
if len(sys.argv) > 2:
    mutations = {
        'render_parent': ('0x83,0x7B,0x1C,0,0x90,0x90,0x90,0x90', '0x41,0x83,0xBF,0x9C,0x01,0,0,0'),
        'compute_parent': ('0x41,0x83,0x7E,0x1C,0,0x90,0x90', '0x83,0xBF,0x9C,0x01,0,0,0'),
        'wrong_entry_field': ('0x7E,0x1C', '0x7E,0x20'),
        'omit_rollback': ('if (!ready) {', 'if (false) {'),
    }
    before, after = mutations[sys.argv[2]]
    assert before in installer
    installer = installer.replace(before, after)
assert 'hizReady && installTGLHeapDepthResolve(patcher,currentGraphics,index,address,size)' in source
assert re.search(r'tglAcceleratorReady = .*&& heapDepthReady &&', source)

harness = r'''
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <map>
#include <string>
using mach_vm_address_t=uintptr_t;
struct KernelPatcher {
    struct KextInfo {};
    enum class Error {NoError,Failed};
    struct LookupPatch {void *info;const uint8_t *find,*replace;size_t size,count;};
    std::map<std::string,uintptr_t> symbols;
    Error error=Error::NoError;
    int writes=0,fail=0;bool afterWrite=false;
    template<class T> T solveSymbol(size_t,const char *name,uintptr_t,size_t) {return symbols[name];}
    void clearError() {error=Error::NoError;}
    Error getError() {return error;}
    void applyLookupPatch(LookupPatch *p,uint8_t *site,size_t range) {
        ++writes;
        if (range!=p->size+1 || memcmp(site,p->find,p->size)) {error=Error::Failed;return;}
        if (writes!=fail || afterWrite) memcpy(site,p->replace,p->size);
        if (writes==fail) error=Error::Failed;
    }
};
INSTALLER
static KernelPatcher patcher;
extern "C" void symbol(const char *name,uintptr_t value) {patcher.symbols[name]=value;}
extern "C" bool install(uintptr_t base,size_t size,int fail,bool afterWrite) {
    patcher.writes=0;patcher.fail=fail;patcher.afterWrite=afterWrite;
    return installTGLHeapDepthResolve(patcher,nullptr,0,base,size);
}
extern "C" __attribute__((naked)) void render(void*,void*,void*,void*) {
    asm("pushq %rbp\n pushq %rbx\n pushq %r12\n pushq %r13\n pushq %r14\n pushq %r15\n subq $0x28,%rsp\n"
        "movq %rdi,%rax\n movq %rcx,%rbp\n movq %rsi,%r15\n movq %rdx,%rbx\n jmpq *%rax");
}
extern "C" __attribute__((naked)) void compute(void*,void*,void*,void*) {
    asm("pushq %rbp\n pushq %rbx\n pushq %r12\n pushq %r13\n pushq %r14\n pushq %r15\n subq $0x28,%rsp\n"
        "movq %rdi,%rax\n movq %rcx,%rbp\n movq %rsi,%rdi\n movq %rdx,%r14\n"
        "leaq 0x100(%rbp),%r15\n movq %r15,%r10\n leaq 0x200(%rbp),%rdx\n leaq 0x300(%rbp),%r12\n jmpq *%rax");
}
'''.replace('INSTALLER', installer)

with tempfile.TemporaryDirectory(prefix='xe-heap-depth-') as temporary:
    directory = Path(temporary)
    (directory/'check.cpp').write_text(harness)
    subprocess.run(['clang++','-arch','x86_64','-std=c++17','-O1','-dynamiclib',
                    str(directory/'check.cpp'),'-o',str(directory/'check.dylib')], check=True)
    library = C.CDLL(str(directory/'check.dylib'))
    library.symbol.argtypes = [C.c_char_p,C.c_uint64]
    library.install.argtypes = [C.c_uint64,C.c_size_t,C.c_int,C.c_bool]
    library.install.restype = C.c_bool
    for path in ('render','compute'):
        getattr(library,path).argtypes = [C.c_void_p]*4

    def configured():
        image = Image(donor)
        for name, offset in image.symbols.items():
            library.symbol(name.encode(),image.base+offset)
        return image

    # Each guarded byte, either missing symbol, insufficient image and both
    # pre-write and post-write failures must preserve the entire input image.
    for site, length in ((0x500c1,10),(0x6c407,9)):
        for byte in range(length):
            image = configured()
            image.mem[site+byte] ^= 1
            before = image.mem[:]
            assert not library.install(image.base,len(image.mem),0,False)
            assert image.mem[:] == before
    for symbol in (name for name in image.symbols if 'Functions7execute' in name and ('Render' in name or 'Compute' in name)):
        image = configured()
        library.symbol(symbol.encode(),0)
        before = image.mem[:]
        assert not library.install(image.base,len(image.mem),0,False)
        assert image.mem[:] == before
    image = configured()
    before = image.mem[:]
    assert not library.install(image.base,0x6c44a,0,False)
    assert image.mem[:] == before
    for fail in (1,2):
        for after_write in (False,True):
            image = configured()
            before = image.mem[:]
            assert not library.install(image.base,len(image.mem),fail,after_write)
            assert image.mem[:] == before, (fail,after_write)
    print('PASS complete guards and transactional rollback')

    for patched in (False,True):
        for path in ('render','compute'):
            image = configured()
            before = image.mem[:]
            if patched:
                assert library.install(image.base,len(image.mem),0,False)
                changed = {i for i,(a,b) in enumerate(zip(before,image.mem[:])) if a!=b}
                assert changed <= set(range(0x500c1,0x500c9)) | set(range(0x6c407,0x6c40e))
                assert changed
            calls = []
            replay = image.callback(None,(),lambda: calls.append(('replay',)))
            resolve = image.callback(C.c_bool,(C.c_void_p,C.c_void_p),
                lambda resource,entry: calls.append(('resolve',resource,entry)) or True)
            # The donor has four local copies with the same symbol name.
            image.symbols['__ZN19IGAccelCommandQueue19replayKernelCommandEb'] = 0x53910 if path=='render' else 0x6d474
            image.override('__ZN19IGAccelCommandQueue19replayKernelCommandEb',replay)
            image.override('__ZN15IGAccelResource18submitDepthResolveEPNS_17ResourceInfoEntryER16IntelAcceleratorP11IGAccelTask17EIntelResolveTypehhtt',resolve)
            # Return from the selected native block through the shim epilogue.
            stop = 0x50115 if path=='render' else 0x6c44a
            epilogue = bytes.fromhex('4883c428415f415e415d415c5b5dc3')
            image.mem[stop:stop+len(epilogue)] = epilogue
            resource, entry, frame, container = [C.create_string_buffer(n) for n in (0x400,0x100,0x800,0x20)]
            frame_base = address(frame)+0x200
            put(frame,0x200-0x88,address(container))
            put(frame,0x200-0x78,address(container))
            put(frame,0x200-0x40,address(resource))
            put(frame,0x200+0x100+0x14,1,'I')
            for parent in (0,0x4000):
                for selected in (0,0x8000):
                    for dirty in (False,True):
                        calls.clear()
                        put(resource,0x19c,parent,'I')
                        put(entry,0x1c,selected,'I')
                        put(entry,0x4c,int(dirty),'I')
                        start = 0x500b5 if path=='render' else 0x6c3e2
                        getattr(library,path)(image.base+start,address(resource),address(entry),frame_base)
                        expected = bool(dirty and (selected if patched else parent))
                        assert calls == ([('replay',),('resolve',address(resource),address(entry))] if expected else []), (patched,path,parent,selected,dirty,calls)
            print('PASS native selected-entry dirty/replay/resolve',path,'patched',patched)
