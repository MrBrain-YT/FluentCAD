"""Run every unittest module in deterministic, bounded native-graphics processes."""
import os
from pathlib import Path
import subprocess
import sys


TESTS_PER_PROCESS = 24


def main():
    root = Path(__file__).resolve().parents[1]
    tests = root / 'tests'
    modules = sorted(path.stem for path in tests.glob('test*.py') if path.stem.isidentifier())
    if not modules:
        raise SystemExit('No unittest modules found.')
    if any(path.parent != tests for path in tests.rglob('test*.py')):
        raise SystemExit('Nested unittest modules are not yet supported; update the runner before adding them.')
    env = os.environ.copy()
    # Some modules import UI directly instead of amending sys.path.
    # Start every cohort with the source root, independent of import order.
    paths = [str(tests), str(root / 'app')]
    if extra_paths := env.get('PYTHONPATH'):
        paths.append(extra_paths)
    env['PYTHONPATH'] = os.pathsep.join(paths)
    count = (len(modules) + TESTS_PER_PROCESS - 1) // TESTS_PER_PROCESS
    # Qt/VTK/OCCT use native objects and platform-specific graphics contexts.
    # Limit their lifetime without skipping tests or retrying failed batches.
    for index in range(count):
        start = index * TESTS_PER_PROCESS
        names = modules[start:start + TESTS_PER_PROCESS]
        print(f'Unittest process {index + 1}/{count}: {len(names)} modules ({names[0]} through {names[-1]})',
              flush=True)
        status = subprocess.run([sys.executable, '-X', 'faulthandler', '-m', 'unittest', '-v', *names],
                                cwd=root, env=env, check=False).returncode
        if status:
            print(f'Unittest process {index + 1}/{count} failed (exit {status}).', flush=True)
            return status if status > 0 else 1
    print(f'All {len(modules)} unittest modules passed.', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
