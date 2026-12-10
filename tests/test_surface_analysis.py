"""Serialized surface inspections and strict geometry references."""
from pathlib import Path
import tempfile
import unittest

import build123d as cad
import numpy as np
from vtkmodules.vtkRenderingCore import vtkCamera

from UI.model.document_view import validate_document_view
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_analysis import AXES, DraftSettings, StripeFrame, SurfaceBook, ZebraSettings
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
            snapshot = load_snapshot(path, include_view=True)
            saved = SurfaceBook.load(snapshot[-1]['surface_analyses'])
            self.assertEqual(saved, book)
            self.assertAlmostEqual(snapshot[0].volume, shape.volume)
        edited = book.edit(book.entries[0].identity, name='Draft side').show(book.entries[0].identity)
        self.assertEqual(edited.find(edited.active).name, 'Draft side')
        self.assertEqual(edited.remove(edited.active).active, None)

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
