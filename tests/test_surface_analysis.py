"""Serialized surface inspections and strict geometry references."""
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from vtkmodules.vtkRenderingCore import vtkCamera

from UI.model.document_view import validate_document_view
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_analysis import AXES, DraftSettings, StripeFrame, SurfaceBook, ZebraSettings, has_custom_zebra_manifest
from UI.model.surface_fields import DraftScale


class SurfaceSettingsTest(unittest.TestCase):
    def test_roundtrip_keeps_one_active_color_analysis_without_history(self):
        shape = cad.Box(10, 4, 3).solids()[0]
        draft = DraftSettings((0, 3, 0), DraftScale(-15., 30., .2), .64, True, False)
        camera = vtkCamera()
        camera.SetPosition(16., 4., 23.)
        camera.SetFocalPoint(3., 1., 0.)
        camera.SetViewUp(0., 0., 1.)
        frame = StripeFrame.capture(camera)
        one = SurfaceBook().add('draft', ['a-body'], draft)
        self.assertIsNone(one.active)
        one = one.show(one.entries[0].identity)
        book = one.add('zebra', ['a-body'], ZebraSettings(False, 100, .75, True, frame))
        self.assertEqual(book.active, one.active)
        book = book.show(book.entries[-1].identity)
        self.assertEqual(book.entries[0].settings.direction, (0., -1., 0.))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'surface.fcad'
            save_snapshot(path, shape, [], [], view={'surface_analyses': book.serialize()})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 1)
            snapshot = load_snapshot(path, include_view=True)
            saved = SurfaceBook.load(snapshot[-1]['surface_analyses'])
            self.assertEqual(saved, book)
            self.assertAlmostEqual(snapshot[0].volume, shape.volume)
        edited = book.edit(book.entries[0].identity, name='Draft side').show(book.entries[0].identity)
        self.assertEqual(edited.find(edited.active).name, 'Draft side')
        self.assertEqual(edited.remove(edited.active).active, None)

    def test_custom_angle_roundtrips_for_active_and_hidden_analysis_but_legacy_presets_stay_unchanged(self):
        shape = cad.Sphere(4.).solids()[0]
        legacy = ZebraSettings(False, 11)
        self.assertEqual(set(legacy.serialize()), {'vertical', 'repeats', 'opacity', 'quality', 'locked'})
        self.assertEqual(ZebraSettings.load(legacy.serialize()), legacy)
        frame = StripeFrame.capture(vtkCamera())
        for settings in (ZebraSettings(angle=-37.5), ZebraSettings(locked=frame, angle=26.125)):
            book = SurfaceBook().add('zebra', ['sphere'], legacy).add('zebra', ['sphere'], settings)
            for shown in (book, book.show(book.entries[-1].identity)):
                view = {'surface_analyses': shown.serialize()}
                self.assertTrue(has_custom_zebra_manifest({'view': view}))
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / 'angled-zebra.fcad'
                    save_snapshot(path, shape, [], [], view=view)
                    forged = Path(directory) / 'old-zebra.fcad'
                    with ZipFile(path) as archive, ZipFile(forged, 'w') as output:
                        for name in archive.namelist():
                            value = archive.read(name)
                            if name == 'manifest.json':
                                manifest = json.loads(value)
                                self.assertEqual(manifest['version'], 29)
                                manifest['version'] = 1
                                value = json.dumps(manifest)
                            output.writestr(name, value)
                    with self.assertRaisesRegex(ValueError, 'custom Zebra Angle'):
                        load_snapshot(forged)
                    current, _undo, _redo, view = load_snapshot(path, include_view=True)
                self.assertEqual(SurfaceBook.load(view['surface_analyses']), shown)
                self.assertAlmostEqual(current.volume, shape.volume)
        for invalid in (True, -91., 90.1, '45', float('nan'), None, float('inf')):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ZebraSettings.load({**legacy.serialize(), 'angle': invalid})
        self.assertFalse(has_custom_zebra_manifest({'view': {'surface_analyses': {'entries': [None]}}}))
        self.assertFalse(has_custom_zebra_manifest({'view': {'surface_analyses': SurfaceBook().add(
            'zebra', ['sphere'], legacy).serialize()}}))

    def test_mean_curvature_archive_gate_preserves_hidden_and_active_analysis(self):
        from UI.model.surface_analysis import CurvatureSettings

        with self.assertRaises(ValueError):
            CurvatureSettings('mean', 0.)
        settings = CurvatureSettings('mean', .35, bands=True)
        self.assertEqual(settings.unit, '1/mm')
        shapes = cad.Sphere(4.)
        base = SurfaceBook().add('curvature', ['sphere'], settings)
        for book in (base, base.show(base.entries[0].identity)):
            with self.subTest(active=bool(book.active)), tempfile.TemporaryDirectory() as loc:
                path = Path(loc) / 'mean.fcad'
                save_snapshot(path, shapes, [], [], view={'surface_analyses': book.serialize()})
                self.assertEqual(SurfaceBook.load(load_snapshot(path, include_view=True)[-1]['surface_analyses']), book)
                with ZipFile(path) as old:
                    contents = {name: old.read(name) for name in old.namelist()}
                manifest = json.loads(contents['manifest.json'])
                self.assertEqual(manifest['version'], 111)
                manifest['version'] = 100
                altered = Path(loc) / 'downgraded.fcad'
                with ZipFile(altered, 'w') as archive:
                    for name, value in contents.items():
                        archive.writestr(name, json.dumps(manifest) if name == 'manifest.json' else value)
                with self.assertRaisesRegex(ValueError, 'mean curvature'):
                    load_snapshot(altered)

    def test_invalid_settings_rejected_and_zero_tolerance_is_continuous(self):
        for args in ({'low': -91.}, {'high': 0.}, {'tolerance': 3.}, {'low': float('nan')}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                DraftScale(**args)
        colors = DraftScale(tolerance=0.).colors([-1e-8, 0., 1e-8])
        np.testing.assert_array_equal(colors, [[250, 221, 130]] * 3)
        for settings in ({'repeats': 101}, {'repeats': True}, {'opacity': 1.1}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                ZebraSettings(**settings)
        with self.assertRaises(ValueError):
            StripeFrame((1, 1, 1), AXES['Z'], AXES['Z'], AXES['Y'], True)
        with self.assertRaises(ValueError):
            validate_document_view({'surface_analyses': {'entries': [], 'active': 'stale'}})
        with self.assertRaises(ValueError):
            SurfaceBook().add('draft', ['x'], ZebraSettings())

    def test_stable_lineage_and_duplicate_targets(self):
        a, b = [cad.Box(length, 5, 6).solids()[0] for length in (4, 12)]
        entry = SurfaceBook().add('draft', ['b', 'a'], DraftSettings()).entries[0]
        self.assertEqual(entry.resolve([a, b], ['a', 'b']), (1, 0))
        self.assertEqual(entry.resolve([b, a], ['b', 'a']), (0, 1))
        with self.assertRaises(ValueError):
            entry.resolve([b, a], ['a', 'a'])
        duplicate = SurfaceBook().add('zebra', ['a', 'a'], ZebraSettings()).entries[0]
        with self.assertRaises(ValueError):
            duplicate.resolve([a, b], ['a', 'b'])

    def test_environment_view_round_trips_and_requires_v75_even_if_hidden(self):
        from UI.model.reflection_environment import EnvironmentSettings
        from UI.model.surface_analysis import has_environment_analysis_manifest

        shape = cad.Sphere(4.).solids()[0]
        book = SurfaceBook().add('zebra', ['sphere'], ZebraSettings(angle=31.))
        book = book.add('environment', ['sphere'], EnvironmentSettings('warm', -130., 1.5, False, .65))
        with tempfile.TemporaryDirectory() as folder:
            for book in (book, book.show(book.entries[-1].identity)):
                view = {'surface_analyses': book.serialize()}
                self.assertTrue(has_environment_analysis_manifest({'view': view}))
                file = Path(folder) / 'reflections.fcad'
                save_snapshot(file, shape, [], [], view=view)
                with ZipFile(file) as archive:
                    raw = json.loads(archive.read('manifest.json'))
                    self.assertEqual(raw['version'], 75)
                    forged = Path(folder) / 'wrong-version.fcad'
                    with ZipFile(forged, 'w') as modified:
                        for name in archive.namelist():
                            modified.writestr(name, json.dumps({**raw, 'version': 74}) if name == 'manifest.json'
                                              else archive.read(name))
                with self.assertRaisesRegex(ValueError, 'Environment Map Analysis data version'):
                    load_snapshot(forged)
                loaded, _, _, settings = load_snapshot(file, include_view=True)
                self.assertAlmostEqual(loaded.volume, shape.volume)
                self.assertEqual(SurfaceBook.load(settings['surface_analyses']), book)
        self.assertFalse(has_environment_analysis_manifest({'view': {'surface_analyses': {'entries': [None]}}}))
