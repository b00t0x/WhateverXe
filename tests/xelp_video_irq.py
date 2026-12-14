"""Run production host IRQ routes against a fixed Big Sur donor on the CPU.

The C++ fixture compiles the production registrar, class wrappers and bank
owner as a unit. MMIO, IOKit, Lilu routing, timers and forcewake are models.
"""
import hashlib
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

from native_macho import Image

ROOT = Path(__file__).resolve().parents[1]
PRODUCT = ROOT / 'WhateverXe'
FIXTURE = ROOT / 'tests/xelp_video_irq_fixture.cpp'
BANK = 'kern_xelp_video_irq.hpp'
OWNER = 'kern_tgl_host_irq.inc'
ATTACHMENT_FAILURE = 'fail-attachment'

DONORS = {
    'bd1a21f5e622aadabdab6441f6b5c38ed73fa3053c783fdf0fb7e4b309f273d0',
    'b4893d74f6a52ba01bcf7c18b019445c61f39b754a7cfab62d9d97ff5b5338a0',
}


def build(output, *includes):
    command = ['clang++', '-std=c++17', '-pthread']
    for include in includes:
        command += ['-I', str(include)]
    subprocess.run(command + [str(FIXTURE), '-o', str(output)], check=True)


def main(donor):
    assert hashlib.sha256(donor.read_bytes()).hexdigest() in DONORS
    image = Image(donor)
    with tempfile.TemporaryDirectory(prefix='xelp-video-irq-') as temp:
        directory = Path(temp)
        symbols = directory / 'symbols'
        symbols.write_text(''.join(f'{offset:x} {name}\n' for name, offset in image.symbols.items()))

        executable = directory / 'test'
        build(executable, PRODUCT)
        command = [str(executable), str(donor), str(symbols)]
        for extra in ([], [ATTACHMENT_FAILURE]):
            subprocess.run(command + extra, check=True, timeout=20)

        # Change only the two production files in an include overlay. A mutant
        # must compile, reach the normal entry, and fail the expected behavior.
        mutants = [
            ('lost_pending', BANK, 's.pending|=selectorBits[n];', '',
             'unresolved selector must retain a retry obligation'),
            ('wrong_consumer', BANK, 'dispatch(actual,identity,events);',
             'dispatch(n,identity,events);', 'foreign identity reaches its real consumer'),
            ('absent_engine_consumer', BANK,
             'if(actual>=0 && !(s.present&selectorBits[actual]))actual=-1;', '',
             'absent engine cannot notify'),
            ('missing_ack', BANK, 'io.write(Identity,Valid);++identities;', '++identities;',
             'acknowledge identity before releasing bank'),
            ('unmasked_storm', BANK, 'io.read(masks[n])|0xffffU', 'io.read(masks[n])',
             'quarantine masks the unresolved engine'),
            ('lost_retry_dispatch', OWNER, 'if(events)xelpIRQDispatch(bridge,&events);', '',
             'retry delivers acquired identity'),
            ('lost_fallback_retry', OWNER, 'thread_call_enter_delayed(xelpIRQCall,deadline);', '',
             'the delayed identity must have a scheduled retry'),
            ('native_gate_inversion', OWNER, 'else xelpIRQLoop->runAction(xelpIRQCancelTimer,nullptr);',
             'else (*reinterpret_cast<IOService **>(static_cast<uint8_t *>(bridge)+0x10))'
             '->getWorkLoop()->runAction(xelpIRQCancelTimer,nullptr);', 'native IOAccel gate inversion'),
            ('retry_after_stop', OWNER, 'if(xelpIRQEnabled) {', '{',
             'retry returning from forcewake after stop'),
            ('late_bank_after_stop', OWNER, '(master&2) && xelpIRQEnabled && xelpIRQBridge==bridge',
             'master&2', 'late IRQ during native disable delivers only bank 0'),
            ('missing_bank_route', OWNER, 'ready = patcher.routeMultiple(index,&videoIRQ,1,address,size);',
             'ready = true;', 'host class and bank reader routes'),
            ('disabled_timer_after_stop', OWNER, 'xelpIRQTimer->cancelTimeout();',
             'if (xelpIRQState.pending) xelpIRQTimer->disable();\n xelpIRQTimer->cancelTimeout();',
             'reconnected bridge must schedule retry'),
        ]
        originals = {name: (PRODUCT / name).read_text() for name in (BANK, OWNER)}
        for name, file, old, new, oracle in mutants:
            assert originals[file].count(old) == 1, name
            for include, original in originals.items():
                (directory / include).write_text(original.replace(old, new) if include == file else original)
            build(executable, directory, PRODUCT)
            extra = [ATTACHMENT_FAILURE] if name == 'lost_fallback_retry' else []
            result = subprocess.run(command + extra, capture_output=True, text=True, timeout=20)
            assert result.returncode == -signal.SIGABRT and oracle in result.stderr, (name, result)
            print(f'DETECTED {name}: {oracle}', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve())
