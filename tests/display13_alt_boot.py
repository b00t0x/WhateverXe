#!/usr/bin/env python3
"""Run the retained SST handoff and external peer retirement through the production adapters and optional TGL calls."""
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from production_source import read_source

root = Path(__file__).resolve().parents[1]
s = read_source(root/'WhateverXe/kern_xe.cpp')
tests = root/'tests'

def function(signature):
    return re.search(re.escape(signature)+r'.*?\n\}', s, re.S)[0]

def section(begin, end, source=s):
    i = source.index(begin)
    return source[i:source.index(end, i)]

# Preserve the caller decisions around alternative GT, DSI and SysMem work.
bootstrap = section('bool bootstrapReady=!board.dsi', 'pci->setProperty("N97DisplayReadoutStatus"')
bootstrap += section('    if(displayRequested) {\n        AlderLakeN::readDisplay(io,barReady,result);',
                     'if (gtTest && checkKernelArgument("-wex-adln-gpu")')
inspect = function('static Display13FBMemory::Readout display13FBInspectMemory(')
inspect = inspect[:inspect.index('if(Display13FBMemory::field<uintptr_t>(fb,0x4348))')] + inspect[inspect.index('struct IO {'):]
code = (tests/'display13_alt_boot_fixture.cpp').read_text()
code = code.replace('// IRQ_MODEL', 'namespace IRQModel { using namespace Display13FBIRQ;\n'+
                    section('struct IO {','int main()', (tests/'display13_fb_irq.cpp').read_text())+'} IRQModel::IO irqIO;')
code = code.replace('// OBJECTS', (tests/'tgl_fb_binding.cpp').read_text().split('int main()')[0].replace('port[0x580]', 'port[0x700]'))
code = code.replace('// BOOTSTRAP', bootstrap)
code = code.replace('// POWER_IO', section('struct Display13FBTCAuxIO {','// Panel adapter may') +
                    section('struct Display13FBBootIO :','// Only used after native object/BAR binding'))
# Sample the boot BAR independently of the TC adapter's access.
power = section('struct Display13FBPowerIO {','// Panel adapter may')
raw = '*reinterpret_cast<volatile uint32_t *>(map->getVirtualAddress()+r)'
# Instrument just the volatile load, whether returned immediately or
# sampled in a local. The following writer targets the same BAR.
read = section('uint32_t read(uint32_t r) const', 'void write(', power)
assert read.count(raw) == 1 and code.count(power) == 1
code = code.replace(power, power.replace(read, read.replace(raw, 'bootRead(r,'+raw+')')))
tc = section('struct Display13FBTCAuxIO {', 'void write(')
assert tc.count(raw) == 1 and code.count(tc) == 1
code = code.replace(tc, tc.replace(raw, 'linkRead(r,'+raw+')'))
code = code.replace("// SST_IO", section("struct Display13FBSSTIO {","struct Display13FBDBUFIO {"))
code = code.replace('// INSPECT', inspect)
methods = [
    'bool XE::xelpBindProbe(', 'uint32_t XE::wrapDisplay13ProbeMode(',
    'XELP::DisplayContract::Mask XE::display13Available(', 'bool XE::display13PortReady(',
    'static void abandonAltBoot(', 'bool XE::prepareDisplay13BootScanout(', 'bool XE::wrapDisplay13FramebufferStart(',
    'XELP::LinkRequirements XE::framebufferLinkRequirements(', 'unsigned XE::display13TCTarget(',
    'uint32_t XE::wrapDisplay13TCMode(',
    'void XE::wrapAlderLakeNPowerInit(', 'void XE::wrapAlderLakeNSetupWorkLoop(',
    'bool XE::display13DeferClock(', 'bool XE::display13HDMIPort(', 'bool XE::display13MainLinkAUX(',
    'uint32_t XE::wrapDisplay13DisablePort(', 'void XE::wrapDisplay13TCDisableClocks(',
    'bool XE::display13StopTranscoder(', 'uint8_t *XE::display13SSTPort(', 'bool XE::prepareDisplay13RGBMode(',
    'bool XE::display13AUXReady(', 'uint32_t XE::readDisplay13AUX(', 'uint32_t XE::wrapDisplay13RunAUX(',
    'uint32_t XE::wrapBootModeCompare(', 'uint32_t XE::selectBootMode(',
    'uint32_t XE::wrapDisplay13TCSetMode(', 'void *XE::wrapBootResourceInit(',
    'static bool display13WriteScanout(', 'static bool display13ModeStatus(',
    'uint32_t XE::wrapAltSetupBoot(', 'bool XE::altModeRejected(',
    'uint32_t XE::wrapAltLogicalBuffer(', 'uint32_t XE::wrapAltSetDisplay(',
    'bool XE::processDisplay13AltBoot(', 'bool XE::processDisplay13FramebufferTC(']
code = code.replace('// METHODS', section('struct Display13DeferredClock {', 'bool XE::display13DeferClock(') + '\n'.join(map(function, methods)))
code = code.replace('// REGISTER', section('    if(display13FBOutputHooksReady && (!adlnOutputWiring.dsi',
                                          '    if(adlnOutputWiring.panel)processDisplay13Panel') +
                    section('    display13FBTCHooksReady=processDisplay13FramebufferTC(', '    if(processDisplay13Training('))
with tempfile.TemporaryDirectory(prefix='alt-boot-') as d:
    tmp = Path(d)
    args = []
    flags = ['-fsanitize=address,undefined','-fno-sanitize-recover=all']
    if len(sys.argv)>1:
        path = Path(sys.argv[1])
        b = path.read_bytes()
        assert hashlib.sha256(b).hexdigest()=='c004fc1ac9ee4157e2e12736f40fa6639bde025a279326beeb9dd48c9b445731'
        symbols = {line.split()[-1]:int(line.split()[0],16) for line in
                   subprocess.check_output(['nm','-n',str(path)],text=True).splitlines()
                   if re.match('^[0-9a-fA-F]+ . ',line)}
        (tmp/'symbols').write_text(''.join(f'{name} {offset}\n' for name,offset in symbols.items()))
        for at, target in [(0x3ff44,0x4360a),(0x4fca1,0x4f044),(0x50ef2,0x4f044),
                           (0x3118c,0x693ec),(0x31194,0x31726),(0x695a7,0x4f9d4),
                           (0x310d9,0x68900),(0x68a88,0x4d34c),(0x4d5bb,0x1e4c),(0x4dbba,0x6da26)]:
            assert b[at]==0xe8 and at+5+int.from_bytes(b[at+1:at+5],'little',signed=True)==target,hex(at)
        args=[path,tmp/'symbols']
        flags=['-arch','x86_64']
    (tmp/'test.cpp').write_text(code)
    subprocess.run(['clang++','-std=c++17','-O1','-g',*flags,'-I'+str(root/'WhateverXe'),'-I'+str(tests),
                    str(tmp/'test.cpp'),'-o',str(tmp/'test')],check=True)
    subprocess.run([tmp/'test',*args],check=True)
