"""Atomic publication and geometry guards for single-file Fusion exports."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build123d as cad

from UI.model import fusion_f3d as f3d
from UI.model.fusion_archive import prepare_fusion_archive


def document():
    return {
        'ir_version': '11', 'units': {'length': 'millimeter'},
        'model': {'product_definitions': [{'id': 'root', 'bodies': ['compound']}]},
        'geometry': {
            'bodies': [{'id': 'compound', 'kind': 'solid'}],
            'regions': [{'body': 'compound', 'shells': ['outer', 'cavity']},
                        {'body': 'compound', 'shells': ['second']}],
        },
        'design': {},
    }


class FusionF3DTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.target = self.root / 'Копии.F3D'
        self.part = cad.Box(4, 5, 6)

    def test_f3d_entrypoint_publishes_only_one_file(self):
        with patch.object(f3d, '_write_design', side_effect=self.stage), \
                patch('UI.model.fusion_archive.prepare_fusion_script') as script:
            path = prepare_fusion_archive(self.part, self.target, 'f3d', russian=True)
        script.assert_not_called()
        self.assertEqual(path, self.target)
        self.assertEqual(list(self.root.iterdir()), [self.target])
        self.assertEqual(path.read_bytes(), b'checked result')

    @staticmethod
    def stage(folder, solids, russian):
        (folder / 'model.brep').touch()
        result = folder / 'design.f3d'
        result.write_bytes(b'checked result')
        return result

    def test_stale_review_or_failed_verification_preserves_old_file(self):
        self.target.write_bytes(b'original')

        def changed():
            raise ValueError('review expired')

        with patch.object(f3d, '_write_design', side_effect=self.stage):
            with self.assertRaisesRegex(ValueError, 'review expired'):
                f3d.export_f3d(self.part, self.target, verify_source=changed)
        with patch.object(f3d, '_convert', side_effect=ValueError('conversion failed')):
            with self.assertRaisesRegex(ValueError, 'conversion failed'):
                f3d.export_f3d(self.part, self.target)
        self.assertEqual(self.target.read_bytes(), b'original')
        self.assertEqual(list(self.root.iterdir()), [self.target])

    def test_empty_model_or_wrong_target_is_rejected_before_conversion(self):
        with patch.object(f3d, '_convert') as convert:
            for part, path in [(None, self.target), (self.part, self.root), (self.part, self.root / 'x.step')]:
                with self.assertRaises(ValueError):
                    f3d.export_f3d(part, path)
        convert.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_unsupported_spline_keeps_original_and_suggests_step(self):
        from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert

        spline = cad.Solid.cast(BRepBuilderAPI_NurbsConvert(self.part.solid().wrapped, True).Shape())
        self.target.write_bytes(b'original')
        with patch.object(f3d, '_convert') as convert, self.assertRaisesRegex(ValueError, 'STEP'):
            f3d.export_f3d(spline, self.target, russian=True)
        convert.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b'original')
        self.assertEqual(list(self.root.iterdir()), [self.target])

    def test_design_keeps_separate_bodies_and_inner_shells(self):
        ir = document()
        f3d._base_feature(ir, 2)
        regions = ir['geometry']['regions']
        ids = [region['body'] for region in regions]
        self.assertEqual(len(set(ids)), 2)
        self.assertEqual(regions[0]['shells'], ['outer', 'cavity'])
        self.assertEqual(ids, ir['model']['product_definitions'][0]['bodies'])
        self.assertEqual(ids, ir['design']['scopes'][0]['current'][0]['bodies'])
        self.assertEqual(ir['design']['features'][0]['definition']['operation']['kind'], 'stored')

    def test_rejects_lost_regions_non_solid_and_rescaled_models(self):
        with self.assertRaises(ValueError):
            f3d._base_feature(document(), 3)
        ir = document()
        ir['units']['length'] = 'inch'
        with self.assertRaises(ValueError):
            f3d._base_feature(ir, 2)
        ir = document()
        ir['geometry']['bodies'][0]['kind'] = 'sheet'
        with self.assertRaises(ValueError):
            f3d._base_feature(ir, 2)

    def test_reordered_round_trip_matches_each_body_once_and_checks_pose(self):
        moved = cad.Pos(19, -4, 1) * self.part
        bodies = [self.part, moved]
        f3d._check_bodies(bodies, bodies[::-1], False)
        for restored in ([self.part], [moved, moved], [self.part, cad.Pos(19, -4, 2) * self.part],
                         [cad.Box(6, 5, 4), moved]):
            with self.assertRaises(ValueError):
                f3d._check_bodies(bodies, restored, False)

    def test_no_external_substitute_on_missing_codec_timeout_or_invalid_output(self):
        with patch.object(f3d, '_executable', return_value=self.root / 'missing'), \
                patch('subprocess.run') as run:
            with self.assertRaises(RuntimeError):
                f3d.export_f3d(self.part, self.target)
            run.assert_not_called()
        for result in (subprocess.TimeoutExpired('cadmpeg', 180), subprocess.CompletedProcess([], 0, stderr=b''),
                       subprocess.CompletedProcess([], 1, stderr=b'unsupported')):
            with patch.object(f3d, '_executable', return_value=Path(__file__)), \
                    patch('subprocess.run', side_effect=[result]) as run:
                with self.assertRaises(RuntimeError):
                    f3d.export_f3d(self.part, self.target)
                self.assertIn('--reject-empty', run.call_args.args[0])
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
