#!/usr/bin/env python3
"""Replay production AUX registration and its fixed donor callers.

The kernel translation unit depends on Lilu and IOKit. Compile its named
top-level method definitions with the fixture's kernel interfaces. Extraction
expects each definition's closing brace at column zero.
"""
from pathlib import Path
import hashlib,re,subprocess,sys,tempfile
from production_source import read_source
r=Path(__file__).resolve().parents[1];s=read_source(r/'WhateverXe/kern_xe.cpp')

def method(name):
    pattern=rf'^[ \t]*[\w:]+(?:[ \t]*\*[ \t]*|[ \t]+)XE::{name}[ \t]*\(.*?^\}}'
    match=re.search(pattern,s,re.M|re.S)
    if not match:
        raise ValueError(f'missing production method XE::{name}')
    return match[0]

functions='\n'.join(method(name) for name in [
 'display13SSTPort', 'display13HDMIPort', 'display13MainLinkAUX',
 'wrapDisplay13EnablePort', 'wrapDisplay13DisablePort',
 'wrapDisplay13SignalLevels', 'wrapDisplay13TrainingPattern',
 'processDisplay13FramebufferAUX', 'display13AUXReady', 'readDisplay13AUX',
 'wrapDisplay13ReadAUX', 'wrapDisplay13WriteAUX', 'wrapDisplay13I2CAUX', 'wrapDisplay13RunAUX'])
binding=re.search(r'static TGLFBBinding::Readout adlnInspectPathBinding\(.*?\n\}',s,re.S).group()
objects=(r/'tests/tgl_fb_binding.cpp').read_text().split('int main()')[0].replace('port[0x580]','port[0x700]')
base=(r/'tests/display13_sst_fixture.cpp').read_text().split('int main(')[0]
base=base.replace('// NATIVE_OBJECTS',objects).replace('// BINDING',binding).replace('// FUNCTIONS',functions)
base=base.replace('struct OSObject {','void *nativePortObject=nullptr;\nstruct OSObject {').replace('return size;','return this==nativePortObject?0x700:size;')
base=base.replace('bool adlnWriterMappingBound()', 'void adlnFault(bool &fault,unsigned){fault=true;}\nbool adlnWriterMappingBound()')
base='#include "kern_display13_handoff.hpp"\n'+base
base=base.replace('struct Context {','struct Context {\n bool bootPanel=false;struct {unsigned refKHz=24000;}clock;')
base=base.replace('struct Display13FBSSTIO {','using Display13FBBootIO=Display13FBPowerIO;\nstruct Display13FBSSTIO {')
header=(r/'WhateverXe/kern_xe.hpp').read_text()
extra=header[header.index(' bool display13FBAUXHooksReady'):header.index(' mach_vm_address_t orgDisplay13TrainingPattern')]
base=base.replace('struct XE {',r'''
using mach_vm_address_t=uintptr_t;
template<class T,size_t N> constexpr size_t arrsize(const T (&)[N]) { return N; }
struct KernelPatcher {
 uintptr_t image;
 struct RouteRequest {
  const char *symbol;
  uintptr_t replacement;
  uintptr_t &original;
  template<class F> RouteRequest(const char *name,F hook,uintptr_t &saved)
      : symbol(name),replacement(reinterpret_cast<uintptr_t>(hook)),original(saved) {}
 };
 struct SavedRoute {uint8_t *entry;uint8_t bytes[12];};
 std::vector<SavedRoute> installed {};
 template<class T> T solveSymbol(size_t,const char *name,uintptr_t,size_t) {
  static const std::map<std::string,unsigned> symbols={
   {"__ZN14AppleIntelPort7readAUXEjPvj",0x1cc72},{"__ZN14AppleIntelPort8writeAUXEjPvj",0x1ceb0},
   {"__ZN14AppleIntelPort13runI2COverAUXENS_11AUX_CommandEPjjh",0x1d2b6},
   {"__ZN17AppleIntelPortHAL13runAUXCommandEN14AppleIntelPort11AUX_CommandEPjjb",0x61748},
   {"_gController",0x138ba8}
  };
  return image+symbols.at(name);
 }
 void clearError(){}
 bool routeMultiple(size_t,RouteRequest *,size_t,uintptr_t,size_t);
 ~KernelPatcher();
};
struct XE {
 bool display13FBABIReady=true,display13FBPowerReferencesReady=true;
'''+extra)
code=base+(r/'tests/display13_aux_fixture.cpp').read_text()
assert 'c.bridge.suspend(io)' in s
engine=s[s.index('void XE::wrapAlderLakeNEngineDisable('):s.index('void XE::wrapAlderLakeNPowerOverride(')]
assert '!c.bridge.auxBusy()' in engine
if len(sys.argv)>1:
 b=Path(sys.argv[1]).read_bytes();assert hashlib.sha256(b).hexdigest()=='c004fc1ac9ee4157e2e12736f40fa6639bde025a279326beeb9dd48c9b445731'
 install=method('processDisplay13FramebufferAUX')
 entry=bytes(int(x,0) for x in re.search(r'entry\[\]=\{([^}]+)',install).group(1).split(','))
 for off in [0x1cc72,0x1ceb0,0x1d2b6,0x61748]:assert b[off:off+len(entry)]==entry
 # AUX bank coordinates in both native Combo init branches.
 for start,ctl in [(0x5f0e2,0x64010),(0x5f2c2,0x64110)]:
  assert (ctl.to_bytes(4,'little')) in b[start:start+130]
 print('PASS exact donor AUX hooks, Combo bank coordinates and runtime suspend wiring')
with tempfile.TemporaryDirectory(prefix='display13-aux-') as d:
 p=Path(d);(p/'test.cpp').write_text(code)
 subprocess.run(['clang++','-arch','x86_64','-std=c++17','-O1','-g','-fsanitize=address,undefined','-I'+str(r/'WhateverXe'),str(p/'test.cpp'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')]+sys.argv[1:],check=True)
