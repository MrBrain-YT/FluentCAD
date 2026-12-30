"""Run every unittest module in deterministic, bounded native-graphics processes."""
import argparse
import os
from pathlib import Path
import subprocess
import sys


TESTS_PER_PROCESS = 24
# These modules enter real nested Qt event loops. Depending on the preceding
# VTK scene tests and native runtime, that can abort inside the allocator.
# Run every test in these modules in a fresh process, still failing on error.
ISOLATED_NATIVE_MODULES = frozenset({
    'test_sketch_origin_projection_preview',
    'test_sketch_redefine_plane',
    'test_sketch_text_selection',
})


def test_cohorts(modules):
    for start in range(0, len(modules), TESTS_PER_PROCESS):
        group = []
        for name in modules[start:start + TESTS_PER_PROCESS]:
            if name in ISOLATED_NATIVE_MODULES:
                if group:
                    yield group
                    group = []
                yield [name]
            else:
                group.append(name)
        if group:
            yield group


def select_cohorts(cohorts, shard, count):
    """Split only at process boundaries, preserving module order and isolation."""
    if not 1 <= shard <= count <= len(cohorts):
        raise ValueError('Expected 1 <= shard <= count <= number of unittest processes.')
    return list(enumerate(cohorts))[shard - 1::count]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shard', type=int, nargs=2, default=(1, 1), metavar=('INDEX', 'TOTAL'))
    parser.add_argument('--keep-going', action='store_true', help='Report all failed processes in one run.')
    args = parser.parse_args()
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
    cohorts = list(test_cohorts(modules))
    assert [name for names in cohorts for name in names] == modules
    count = len(cohorts)
    selected = select_cohorts(cohorts, *args.shard)
    failed = []
    # Qt/VTK/OCCT use native objects and platform-specific graphics contexts.
    # Limit their lifetime without skipping tests or retrying failed batches.
    for index, names in selected:
        print(f'Unittest process {index + 1}/{count}: {len(names)} modules ({names[0]} through {names[-1]})',
              flush=True)
        status = subprocess.run([sys.executable, '-X', 'faulthandler', '-m', 'unittest', '-v', *names],
                                cwd=root, env=env, check=False).returncode
        if status:
            print(f'Unittest process {index + 1}/{count} failed (exit {status}).', flush=True)
            if not args.keep_going:
                return status if status > 0 else 1
            failed.append(index + 1)
    if failed:
        print(f'Failed unittest processes: {failed}', flush=True)
        return 1
    print(f'All {sum(len(names) for _, names in selected)} unittest modules passed.', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
