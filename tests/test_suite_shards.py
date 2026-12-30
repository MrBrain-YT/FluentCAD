"""All CI shards together must run the same processes as local discovery."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest import TestCase


ROOT = Path(__file__).resolve().parents[1]
spec = spec_from_file_location('cad_runner', ROOT / 'scripts' / 'run_test_suite.py')
runner = module_from_spec(spec)
spec.loader.exec_module(runner)


class SuiteShardsTest(TestCase):
    def test_exact_coverage_and_native_isolation(self):
        names = sorted(path.stem for path in (ROOT / 'tests').glob('test*.py') if path.stem.isidentifier())
        cohorts = list(runner.test_cohorts(names))
        for count in (1, 6):
            collected = [batch for index in range(1, count + 1)
                         for batch in runner.select_cohorts(cohorts, index, count)]
            self.assertEqual(sorted(collected), list(enumerate(cohorts)))
            self.assertEqual([name for _, group in sorted(collected) for name in group], names)
            for name in runner.ISOLATED_NATIVE_MODULES:
                self.assertIn([name], cohorts)

    def test_invalid_or_empty_shards_cannot_pass_silently(self):
        for args in ((0, 1), (2, 1), (1, 0), (1, 2)):
            with self.assertRaises(ValueError):
                runner.select_cohorts([['test_case']], *args)
