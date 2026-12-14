"""Compare selected function definitions using the release and observed Clang commands."""
import argparse
from dataclasses import dataclass
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import sys

from build import ROOT, compile_targets


class EvidenceError(RuntimeError):
    pass


@dataclass
class CompilerCall:
    argv: list[str]
    cwd: Path
    executable: str | None = None
    env: dict | None = None

    def run(self, argv):
        return subprocess.run(argv, executable=self.executable, cwd=self.cwd,
                              env=self.env, capture_output=True, text=True)

    def frontend_commands(self, source):
        # Let the driver select inputs and frontend arguments. This also handles
        # compile-and-link invocations that list a fixture and the product TU.
        plan = self.run([*self.argv, '-###'])
        commands = []
        for line in plan.stderr.splitlines():
            if not line.lstrip().startswith('"'):
                continue
            command = shlex.split(line)
            if (command[1:2] == ['-cc1'] and '-emit-obj' in command
                    and (self.cwd / command[-1]).resolve() == source):
                commands.append(command)
        if commands and plan.returncode:
            raise EvidenceError('Clang could not plan the translation unit:\n' + plan.stderr)
        return commands


def release_call(unit, source, directory):
    sdk = (ROOT/'MacKernelSDK').resolve()
    lilu = (ROOT/'Lilu.kext').resolve()/'Contents/Resources'
    for _, _, commands in compile_targets(sdk, lilu, directory, release=True):
        for compiled_source, _, command in commands:
            if compiled_source == unit:
                # A fault control may supply a different file for this build input.
                argv = [str(source if arg == unit else arg) for arg in command]
                # The test can change the process environment before invoking
                # Clang. Keep the environment from before the test for RELEASE.
                return CompilerCall(argv, ROOT, env=os.environ.copy())
    raise EvidenceError(f'{unit} is not a translation unit in the release build')


def single_frontend(commands, label):
    if len(commands) != 1:
        raise EvidenceError(f'{label}: expected one object compilation of the selected source, found {len(commands)}')
    return commands[0]


def function_definition(command, call, function):
    # Keep the driver's resolved preprocessing and language arguments. Drop
    # file outputs while changing the frontend action to print its AST.
    file_outputs = {'-o', '-dependency-file', '-serialize-diagnostic-file',
                    '-stack-usage-file', '-dependency-dot'}
    frontend = []
    options = iter(command)
    for option in options:
        if option in file_outputs:
            next(options)
        elif option != '-emit-obj':
            frontend.append(option)
    result = subprocess.run([*frontend, '-ast-print', '-ast-dump-filter', function],
                            cwd=call.cwd, env=call.env, capture_output=True, text=True)
    if result.returncode:
        raise EvidenceError('Clang could not print the definition:\n' + result.stderr)

    printed = re.split(r'^Printing (.*):\n', result.stdout, flags=re.M)
    name = function.rsplit('::', 1)[-1]
    definitions = []
    for qualified, declaration in zip(printed[1::2], printed[2::2]):
        declaration = declaration.rstrip()
        signature = declaration.split(' {\n', 1)[0]
        if (qualified == function and declaration.endswith('\n}')
                and re.search(rf'(?<![\w:]){re.escape(name)}\s*\(', signature.replace(function, name))):
            definitions.append(declaration + '\n')
    if len(definitions) != 1:
        raise EvidenceError(f'{function}: expected one printed function definition, found {len(definitions)}')
    return definitions[0]


class Observation:
    def __init__(self, unit, source, functions, directory):
        self.source = source
        self.functions = functions
        self.directory = directory
        self.checks = []
        self.error = None
        self.product = release_call(unit, source, directory)
        self.busy = False

    def audit(self, event, args):
        if event != 'subprocess.Popen' or self.busy:
            return
        executable, argv, cwd, env = args
        if isinstance(argv, (str, bytes)):
            return
        executable = os.fsdecode(executable)
        argv = [os.fsdecode(arg) for arg in argv]
        driver = Path(executable).name
        if driver == 'xcrun':
            driver = next((Path(arg).name for arg in argv[1:] if Path(arg).name in {'clang', 'clang++'}), '')
        if not re.fullmatch(r'clang(?:\+\+)?(?:-\d+)?', driver):
            return
        self.busy = True
        try:
            working_directory = Path.cwd()
            if cwd is not None:
                working_directory /= os.fsdecode(cwd)
            self.inspect(CompilerCall(argv, working_directory, executable, env))
        except (EvidenceError, OSError) as failure:
            self.error = str(failure)
            raise
        finally:
            self.busy = False

    def inspect(self, replay):
        replay_commands = replay.frontend_commands(self.source)
        if not replay_commands:
            return
        print(f'Production source: {self.source}', flush=True)
        print(f'RELEASE compiler in {self.product.cwd}: {shlex.join(self.product.argv)}', flush=True)
        print(f'Test compiler in {replay.cwd}: {shlex.join(replay.argv)}', flush=True)
        source_digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        product_command = single_frontend(self.product.frontend_commands(self.source), 'RELEASE')
        replay_command = single_frontend(replay_commands, 'Test')
        comparison = {'source_sha256': source_digest, 'functions': {}}
        self.checks.append(comparison)
        for function in self.functions:
            try:
                release_body = function_definition(product_command, self.product, function)
            except EvidenceError as error:
                comparison['functions'][function] = 'insufficient'
                print(f'RELEASE {function}: {error}', flush=True)
                continue
            try:
                test_body = function_definition(replay_command, replay, function)
            except EvidenceError as error:
                comparison['functions'][function] = 'insufficient'
                print(f'Test {function}: {error}', flush=True)
                continue
            status = 'matched' if release_body == test_body else 'different'
            comparison['functions'][function] = status
            print(f'{function}: {status}', flush=True)
            if status == 'different':
                print(''.join(difflib.unified_diff(release_body.splitlines(True), test_body.splitlines(True),
                                                 'RELEASE', 'test')), end='', flush=True)
        if hashlib.sha256(self.source.read_bytes()).hexdigest() != source_digest:
            raise EvidenceError('The translation unit changed during the comparison')
        if any(status != 'matched' for status in comparison['functions'].values()):
            raise EvidenceError('Production selection comparison failed')

    def report(self):
        error = self.error
        statuses = [status for check in self.checks for status in check['functions'].values()]
        if 'different' in statuses:
            status = 'different'
        elif error or not statuses or 'insufficient' in statuses:
            status = 'insufficient'
        else:
            status = 'matched'
        if not statuses and not error:
            error = f'No observed Clang object compilation of {self.source}'
        result = {'status': status, 'source': str(self.source), 'comparisons': self.checks}
        if error:
            result['detail'] = error
            print(error, flush=True)
        (self.directory/'production-selection.json').write_text(json.dumps(result, indent=2) + '\n')
        return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('unit', type=Path)
    parser.add_argument('source', type=Path)
    parser.add_argument('stage', choices=['compile', 'script'])
    parser.add_argument('--function', action='append', required=True)
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    observation = Observation(args.unit, args.source, args.function, args.directory)
    result = 0
    sys.addaudithook(observation.audit)
    try:
        if args.stage == 'compile':
            result = subprocess.run(args.command).returncode
        else:
            # Run the same Python job in this child so the audit sees its exact
            # subprocess arguments, cwd and environment, including temp files.
            sys.argv = args.command[1:]
            sys.path.insert(0, str(Path(sys.argv[0]).parent))
            runpy.run_path(sys.argv[0], run_name='__main__')
    except SystemExit as exit:
        result = exit.code
    except (EvidenceError, OSError):
        if not observation.error:
            raise
        result = 1
    finally:
        status = observation.report()
    return result or int(status != 'matched')


if __name__ == '__main__':
    sys.exit(main())
