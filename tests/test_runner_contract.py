#!/usr/bin/env python3
"""Check omissions, failure stages and output isolation in the real runner."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools'))
import test as runner


class RunnerContract(unittest.TestCase):
    def args(self):
        return argparse.Namespace(donor=None,accelerator=None,ioaccel=None,kernels={},host=[],hde_source=None,ccs_records=None,outer_source=None,linux_tables=None,pcode_donor=None,wex_release=None)

    def test_every_registered_script_exists_and_names_are_unique(self):
        jobs = runner.make_jobs(self.args(),ROOT,Path('unused'))
        self.assertEqual(len(jobs),len({j.name for j in jobs}))
        for job in jobs:
            for stage,command in job.steps:
                if stage == 'script':
                    self.assertTrue(Path(command[1]).is_file(),job.name)
        # Every Python test has an explicit execution mode. These modules
        # are shared source/ABI helpers exercised by registered callers.
        scripts = {Path(c[1]).name for j in jobs for stage,c in j.steps if stage == 'script'}
        helpers = {'production_source.py','pmap_kernel_contract.py','compat_test_support.py','native_macho.py','tgl_recovery_adapter.py'}
        self.assertEqual({p.name for p in (ROOT/'tests').glob('*.py')},scripts|helpers)
        native = next(j for j in jobs if j.name == 'tgl_gt2_urb_native')
        self.assertEqual(runner.missing_inputs(native,self.args()),['accelerator'])
        self.assertEqual(next(j for j in jobs if j.name == 'xelp_forcewake_irq').kind,'source-lint')
        self.assertEqual(next(j for j in jobs if j.name == 'host_power_native').requires,('host','hde_source'))
        # These used to overwrite each other's log and dict entry. Inventory
        # must retain the core state-machine test as well as the adapter test.
        for name in ['tgl_start_order','xelp_forcewake_irq']:
            self.assertIn(name,{j.name for j in jobs})
            self.assertIn(name+'_cpp',{j.name for j in jobs})
        cpp = [j for j in jobs if j.steps[0][0] == 'compile']
        self.assertEqual(len(cpp),sum(not p.stem.endswith('_fixture') for p in (ROOT/'tests').glob('*.cpp')))

    def test_missing_required_replay_is_failure_not_success(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            output = Path(tmp)/'run'
            rc = runner.main(['--only','tgl_gt2_urb_native','--require','tgl_gt2_urb_native','--output',str(output)])
            report = json.loads((output/'results.json').read_text())
            self.assertEqual(rc,1)
            self.assertEqual(report['jobs']['tgl_gt2_urb_native']['status'],'skipped')
            self.assertEqual(report['summary']['passed'],0)
            self.assertFalse(report['summary']['fully_executed'])

    def test_optional_replay_is_visible_even_without_inputs(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            output = Path(tmp)/'run'
            self.assertEqual(runner.main(['--only','host_power_native','--output',str(output)]),0)
            report = json.loads((output/'results.json').read_text())
            self.assertEqual(report['summary']['skipped']['host_power_native'],['host','hde_source'])
            self.assertFalse(report['summary']['fully_executed'])

    def test_failed_compile_never_runs_stale_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp);sentinel = output/'stale-executed'
            job = runner.Job('broken','cpu',[
                ('compile',[sys.executable,'-c','raise SystemExit(7)']),
                ('execute',[sys.executable,'-c',f'open({str(sentinel)!r},"w").close()'])])
            _, result = runner.run_job(job,output)
            self.assertEqual(result['failed_stage'],'compile')
            self.assertEqual(result['stages'],[{'stage':'compile','returncode':7}])
            self.assertFalse(sentinel.exists())

    def test_execution_failure_is_distinguished(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, result = runner.run_job(runner.Job('bad-run','cpu',[
                ('compile',[sys.executable,'-c','pass']),
                ('execute',[sys.executable,'-c','raise SystemExit(9)'])]),Path(tmp))
            self.assertEqual(result['failed_stage'],'execute')

    @unittest.skipUnless(sys.platform == 'darwin' and shutil.which('xcrun'), 'requires Apple Clang')
    def test_production_comparison_observes_the_compiled_input(self):
        if subprocess.run(['xcrun', '--find', 'clang++'], capture_output=True).returncode:
            self.skipTest('Apple Clang toolchain unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            unit = ROOT/'AppleIntelTGLCompat/AppleIntelTGLCompat.cpp'
            headers = directory/'test-headers'
            headers.mkdir()
            (headers/'wex_production_selection_probe.hpp').write_text('#define TEST_ROUTE 29\n')
            source = directory/'control.cpp'
            source.write_text('''
#if __has_include(<wex_production_selection_probe.hpp>)
#include <wex_production_selection_probe.hpp>
#endif
namespace Probe {
int entry() {
#ifdef DISABLE_ROUTE
    return 0;
#elif defined(TEST_ROUTE)
    return TEST_ROUTE;
#else
    return 17;
#endif
}
int consumer() { return entry(); }
}
''')
            fixture = directory/'fixture.cpp'
            fixture.write_text('int main() { return 0; }\n')
            wrong_source = directory/'unobserved.cpp'
            wrong_source.write_text(source.read_text())
            for name, selected_source, flags, environment, expected in [
                ('match', source, [], '', 'matched'),
                ('difference', source, ['-DDISABLE_ROUTE'], '', 'different'),
                ('inherited-cpath', source, [], f'os.environ["CPATH"] = {str(headers)!r}', 'different'),
                ('explicit-cpath', source, [], f'env = dict(os.environ, CPATH={str(headers)!r})', 'different'),
                ('insufficient', wrong_source, [], '', 'insufficient'),
            ]:
                with self.subTest(name=name):
                    command = ['xcrun', 'clang++', *flags, source.name, fixture.name, '-o', name+'-exe']
                    script = directory/(name+'.py')
                    script.write_text(f'import os\nimport subprocess\nenv = None\n{environment}\n'
                                      f'os.chdir({str(directory.parent)!r})\n'
                                      f'subprocess.run({command!r}, cwd={directory.name!r}, env=env, check=True)\n')
                    job = runner.Job(name, 'cpu', [('script', [sys.executable, str(script)])])
                    production = (unit, selected_source.resolve(), ['Probe::entry', 'Probe::consumer'])
                    _, result = runner.run_job(job, directory, production)
                    report = result['production_selection']
                    self.assertEqual(report['status'], expected)
                    self.assertEqual(result['status'], 'passed' if expected == 'matched' else 'failed')
                    if expected == 'different':
                        self.assertFalse((directory/(name+'-exe')).exists())
                        self.assertEqual(report['comparisons'][0]['functions'],
                                         {'Probe::entry': 'different', 'Probe::consumer': 'matched'})
                    if environment:
                        log = (directory/name/'test.log').read_text()
                        self.assertRegex(log, r'(?m)^-\s+return 17;$')
                        self.assertRegex(log, r'(?m)^\+\s+return 29;$')

    def test_existing_output_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp);marker = output/'results.json';marker.write_text('previous run')
            with self.assertRaises(FileExistsError), contextlib.redirect_stdout(io.StringIO()):
                runner.main(['--only','host_power_native','--output',str(output)])
            self.assertEqual(marker.read_text(),'previous run')

    def test_list_does_not_create_output(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as stdout:
            output = Path(tmp)/'absent'
            self.assertEqual(runner.main(['--list','--output',str(output)]),0)
            self.assertFalse(output.exists())
            jobs = json.loads(stdout.getvalue())['jobs']
            self.assertIn('tgl_gt2_urb_native',{j['name'] for j in jobs})


if __name__ == '__main__':
    unittest.main()
