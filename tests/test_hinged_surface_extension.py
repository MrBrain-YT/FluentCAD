"""Extend two native hinged rectangles without moving their exact planar supports."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.offset_surface_dialog import ExtendHingedSurfaceDialog
from UI.model.feature_graph import Feature
from UI.model.hinged_surface_extension import HINGED_SURFACE_ARCHIVE, extend_hinged_surface, hinged_surface_choices
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTEND_HINGED_SURFACE_KIND, unstitch_selection, unstitch_surface_face
from test_round_face_modifications import _brep
from test_zz_split_body_native_partition import roof_graph
import test_zz_split_body_native_partition as viewport_fixture


def hinge_edges(sheet):
    a, b = sheet.source_faces
    return tuple(edge for edge in a.edges() if any(edge.is_same(other) for other in b.edges()))


class HingedSurfaceModelTest(unittest.TestCase):
    def assert_supports(self, source, result):
        self.assertEqual(source.source_ids, result.source_ids)
        for before, after in zip(source.source_faces, result.source_faces, strict=True):
            normal = before.normal_at()
            self.assertLess((normal - after.normal_at()).length, 1.e-8)
            self.assertAlmostEqual((before.center() - after.center()).dot(normal), 0., places=8)
        self.assertEqual(len(result.free_edges), 6)

    def test_selected_outer_edge_adds_only_one_planar_strip_without_moving_hinge(self):
        graph, _, roof = roof_graph(width=4., depth=2.)
        source = graph.results[roof.id]
        choices = hinged_surface_choices(source)
        self.assertEqual([len(edges) for edges, _ in choices], [1, 1, 4])
        exact_before = _brep(source.shell)
        for i, (_, key) in enumerate(choices[:2]):
            with self.subTest(panel=i):
                result, (band,) = extend_hinged_surface(source, key, 3.)
                self.assert_supports(source, result)
                self.assertAlmostEqual(band.area, 12.)
                self.assertAlmostEqual(result.source_faces[i].area, source.source_faces[i].area + band.area)
                self.assertAlmostEqual(result.source_faces[1-i].area, source.source_faces[1-i].area)
                original, = hinge_edges(source)
                new, = hinge_edges(result)
                self.assertAlmostEqual(new.length, original.length)
                self.assertLess((new.center() - original.center()).length, 1.e-8)
                for identity in result.source_ids:
                    self.assertTrue(unstitch_surface_face(result, unstitch_selection(result, identity)).face.is_valid)
        self.assertEqual(_brep(source.shell), exact_before)

    def test_both_ends_extend_symmetrically_and_revalidate_part_identity(self):
        graph, _, roof = roof_graph(width=4., depth=2.)
        source = graph.results[roof.id]
        result, bands = extend_hinged_surface(source, {'side': 'both_ends'}, 1.25)
        self.assert_supports(source, result)
        self.assertEqual(len(bands), 4)
        original, = hinge_edges(source)
        new, = hinge_edges(result)
        self.assertAlmostEqual(new.length - original.length, 2.5)
        self.assertLess((new.center() - original.center()).length, 1.e-8)
        for selection, distance in (({'side': 'outer', 'panel': 'not-part-of-sheet'}, 2.),
                                    ({'side': 'both_ends'}, -2.), ({'side': 'both_ends', 'panel': 'unknown'}, 1.)):
            with self.assertRaises(ValueError):
                extend_hinged_surface(source, selection, distance)

    def test_revision_replays_original_id_and_only_the_outer_panel_distance(self):
        graph, _, roof = roof_graph(width=4., depth=2.)
        graph.set_parameters({'roofheight': '0 mm', 'reach': '1 mm'})
        selected = {'side': 'outer', 'panel': graph.results[roof.id].source_ids[1]}
        step = Feature.create('Extend outer face', EXTEND_HINGED_SURFACE_KIND,
                              {'edge': selected, 'distance': 'reach'}, roof.id)
        built = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'extend-hinge.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            m = json.loads(files['manifest.json'])
            self.assertEqual(m['version'], HINGED_SURFACE_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id), step)
            self.assert_supports(loaded.results[roof.id], loaded.results[step.id])
            before = [f.area for f in loaded.results[step.id].source_faces]
            loaded.set_parameters({'roofheight': '1 mm', 'reach': '2 mm'})
            after = [f.area for f in loaded.results[step.id].source_faces]
            self.assertAlmostEqual(after[0], before[0])
            self.assertAlmostEqual(after[1] - before[1], 4.)
            m['version'] = 315
            files['manifest.json'] = json.dumps(m)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'native surface'):
                load_snapshot(file)


class HingedSurfaceViewportTest(unittest.TestCase):
    setUp = viewport_fixture.NativeSplitViewportTest.setUp
    close_dialog = viewport_fixture.NativeSplitViewportTest.close_dialog

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_extension_form_previews_selected_edge_reopens_and_undoes(self):
        from UI.main.surface_body_scene import SurfaceBodyScene

        graph, _, roof = roof_graph(width=4., depth=2.)
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        owner.plotter = manager.plotter
        owner.surface_body_scene = SurfaceBodyScene(owner.plotter)
        owner.surface_body_scene.sync(graph)

        def apply(dialog):
            self.assertIsInstance(dialog, ExtendHingedSurfaceDialog)
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertEqual(dialog.edge.count(), 4)
            self.assertEqual(dialog.edge.itemText(3), 'Both hinge ends')
            dialog.edge.setCurrentIndex(3)
            dialog.distance.setText('2')
            dialog.update_preview()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertFalse(owner.plotter.actors['extend-surface-band-preview'].GetPickable())
            self.assertIs(manager.parametric_graph, graph)
            dialog.accept()
            return dialog.result()

        with patch.object(owner, 'exec_viewport_tool', side_effect=apply):
            self.assertTrue(owner.open_extend_surface(surface_id=roof.id))
        current = manager.parametric_graph
        step = current.features[-1]
        self.assertEqual(step.kind, EXTEND_HINGED_SURFACE_KIND)
        self.assertEqual(step.parameters['edge'], {'side': 'both_ends'})

        def cancel(dialog):
            self.assertEqual(dialog.edge.currentIndex(), 3)
            dialog.distance.setText('9')
            dialog.update_preview()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            dialog.reject()
            return dialog.result()

        with patch.object(owner, 'exec_viewport_tool', side_effect=cancel):
            self.assertFalse(owner.open_extend_surface(edit_id=step.id))
        self.assertIs(manager.parametric_graph, current)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
