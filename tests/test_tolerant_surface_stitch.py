"""Verified OCC tolerance sewing of an explicit orthogonal rectangular hinge."""
from dataclasses import replace
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
from PySide6 import QtCore, QtWidgets

from test_planar_patch_surface import _brep
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.tolerant_stitch_dialog import TolerantStitchDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import (PATCH_KIND, TOLERANT_OPEN_SHELL_KIND, SurfaceBody,
                                   UNSTITCH_SURFACE_KIND, planar_extend_edge_references, planar_thicken,
                                   unstitch_selection, unstitch_surface_face)
from UI.model.tolerant_surface_stitch import sew_open_shell_with_tolerance
from UI.model.surface_body_pattern import SURFACE_PATTERN_KIND


def model():
    horizontal = Feature.create('XY', 'datum_plane', {})
    lifted = Feature.create('YZ', 'datum_plane', {
        'origin': [3., 0., 'lift'], 'x_dir': [0., 1., 0.], 'normal': [1., 0., 0.],
    })
    sketches = [Feature.create('Rectangle', 'planar_sketch', {
        'points': {'a': [0., 0.], 'b': [width, 0.], 'c': [width, height], 'd': [0., height]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, datum.id) for datum, width, height in ((horizontal, 3., 4.), (lifted, 4., 3.))]
    graph = FeatureGraph([horizontal, lifted, *sketches], {'lift': '.01'})
    surfaces = [Feature.create('Panel', PATCH_KIND, {'profile_key': graph.results[item.id].profile_keys[0]}, item.id)
                for item in sketches]
    return graph.inserting(len(graph.features), surfaces), surfaces


def hinge_refs(first, second, a, b):
    ra = next(ref for edge, ref in planar_extend_edge_references(first, a) if edge.center().X > 2.999)
    rb = min(planar_extend_edge_references(second, b), key=lambda item: item[0].center().Z)[1]
    return ra, rb


def make_feature(graph, first, second, maximum='.02'):
    a, b = (graph.results[feature.id] for feature in (first, second))
    ra, rb = hinge_refs(a, b, first.id, second.id)
    return Feature.create('Tolerant Sew', TOLERANT_OPEN_SHELL_KIND, {
        'first_edge': ra, 'second_edge': rb, 'second_surface_id': second.id, 'max_gap': maximum,
    }, first.id)


class TolerantStitchModelTest(unittest.TestCase):
    def test_extract_tolerant_face_uses_its_own_trim_after_shell_translation(self):
        graph, (first, second) = model()
        sewn = make_feature(graph, first, second, '.02')
        moved = Feature.create('Shift sewn shell', SURFACE_PATTERN_KIND,
                               {'offset': [20., 3., 1.], 'shell_copy': True}, sewn.id)
        draft = graph.inserting(len(graph.features), [sewn, moved])
        proofs = ((sewn, first, (0., 0., 0.)), (moved, second, (20., 3., 1.)))
        steps = [Feature.create('Unstitch', UNSTITCH_SURFACE_KIND,
                                unstitch_selection(draft.results[base.id], original.id), base.id)
                 for base, original, _ in proofs]
        result = draft.inserting(len(draft.features), steps)
        for (_, original, offset), step in zip(proofs, steps, strict=True):
            separated = result.results[step.id].face
            expected = graph.results[original.id].face.moved(cad.Pos(*offset))
            self.assertAlmostEqual(separated.area, expected.area)
            self.assertAlmostEqual((separated.center() - expected.center()).length, 0., places=7)
            self.assertTrue(all(BRep_Tool.Tolerance_s(edge.wrapped) <= 1.e-6 for edge in separated.edges()))
            for edge in separated.edges():
                self.assertLess(expected.outer_wire().distance_to(cad.Vertex(*edge.position_at(.5))), 1.e-7)
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc, 'unstitch-tolerance.fcad')
            save_snapshot(path, None, [], [], feature_graph=result)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 208)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertAlmostEqual(reopened.results[steps[1].id].face.bounding_box().min.Z, 1.01)
        self.assertEqual(len(reopened.results[moved.id].shell.faces()), 2)

    def test_shell_face_barriers_use_the_tolerant_native_seam_after_copy_and_reopen(self):
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.native_surface_selection import SurfaceDisplaySource
        from UI.model.shell_face_region import OpenShellTopology

        graph, (first, second) = model()
        sewn = make_feature(graph, first, second, '.02')
        copied = Feature.create('Shift sewn shell', SURFACE_PATTERN_KIND, {
            'offset': [20., 3., 1.], 'shell_copy': True,
        }, sewn.id)
        built = graph.inserting(len(graph.features), [sewn, copied])

        def topology(graph, feature):
            body = graph.results[feature.id]
            mesh = b123d_to_pro_mesh(body.shell)
            return OpenShellTopology(SurfaceDisplaySource(feature.id, body, actor=None, mesh=mesh))

        exact = topology(built, sewn)
        selected = exact.region_from_faces(exact.face_sources.index(first.id),
                                           {exact.face_sources.index(second.id)})
        self.assertEqual(selected.source_face_ids, (first.id,))
        self.assertEqual(selected.edges, exact.seams)
        bounds = exact.mesh_for(selected.faces).bounds
        self.assertAlmostEqual(bounds.z_min, 0.)
        shifted = topology(built, copied)
        selected = shifted.region_from_faces(shifted.face_sources.index(second.id),
                                             {shifted.face_sources.index(first.id)})
        bookmark = shifted.bookmark(selected)
        self.assertEqual(bookmark.shell, copied.id)
        self.assertEqual(bookmark.faces, (second.id,))
        self.assertEqual(selected.edges, shifted.seams)
        with self.assertRaisesRegex(ValueError, 'same source faces'):
            exact.restore(bookmark)

        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc, 'shell-face-barrier.fcad')
            save_snapshot(path, None, [], [], feature_graph=built)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        topology_after_reopen = topology(reopened, copied)
        recovered = topology_after_reopen.restore(bookmark)
        self.assertEqual(recovered.source_face_ids, (second.id,))
        bounds = topology_after_reopen.mesh_for(recovered.faces).bounds
        self.assertAlmostEqual(bounds.x_min, 23.)
        self.assertGreaterEqual(bounds.z_min, 1. - 1.e-6)
        self.assertLessEqual(bounds.z_min, 1.01 + 1.e-6)
        body = reopened.results[copied.id]
        extracted = unstitch_surface_face(body, unstitch_selection(body, recovered.source_face_ids[0]))
        self.assertAlmostEqual(extracted.face.bounding_box().min.Z, 1.01, places=6)
        self.assertEqual(recovered.edges, topology_after_reopen.seams)

    def test_native_edge_topology_original_trims_and_measured_bounds_after_reopen(self):
        graph, (first, second) = model()
        inputs = tuple(graph.results[item.id].face for item in (first, second))
        evidence = tuple(_brep(face) for face in inputs)
        step = make_feature(graph, first, second, '.01')
        built = graph.inserting(len(graph.features), [step])
        result = built.results[step.id]
        self.assertEqual(feature_dependencies(step), {first.id, second.id})
        self.assertTrue(result.shell.is_valid)
        self.assertFalse(result.shell.wrapped.Closed())
        self.assertEqual(len(result.shell.faces()), 2)
        self.assertEqual(len(result.free_edges), 6)
        self.assertIsNone(built.latest_solid)
        a, b = result.source_faces
        seam = next(edge for edge in a.edges() if any(edge.is_same(item) for item in b.edges()))
        self.assertAlmostEqual(BRep_Tool.Tolerance_s(seam.wrapped), .0105)
        self.assertAlmostEqual(result.seam_gap_mm, .01)
        self.assertAlmostEqual(result.geometric_bound_mm, .01)
        self.assertAlmostEqual(result.kernel_tolerance_mm, .0105)
        for face, height in ((a, 0.), (b, .01)):
            self.assertAlmostEqual(face.area, 12.)
            curve = BRepAdaptor_Curve2d(seam.wrapped, face.wrapped)
            surface = BRepAdaptor_Surface(face.wrapped)
            for fraction in (0., .3, .77, 1.):
                uv = curve.Value(curve.FirstParameter() + fraction * (curve.LastParameter() - curve.FirstParameter()))
                self.assertAlmostEqual(surface.Value(uv.X(), uv.Y()).Z(), height)
        self.assertEqual(tuple(_brep(face) for face in inputs), evidence)
        self.assertIs(built.results[first.id].face, inputs[0])
        self.assertIs(built.results[second.id].face, inputs[1])
        with self.assertRaisesRegex(ValueError, 'does not belong'):
            unstitch_surface_face(result, {'source_face_id': first.id})
        with self.assertRaisesRegex(ValueError, 'planar surface'):
            planar_thicken(result, 1.)

        widened = built.replacing(replace(step, parameters={**step.parameters, 'max_gap': '.04'}))
        widened.set_parameters({'lift': '.03'})
        measured = widened.results[step.id]
        self.assertAlmostEqual(measured.seam_gap_mm, .03)
        self.assertAlmostEqual(measured.kernel_tolerance_mm, .0315)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'tolerant.fcad'
            save_snapshot(path, None, [], [], feature_graph=widened,
                          graph_history={'undo': [built.to_data()], 'redo': []})
            downgraded = Path(directory) / 'Downgraded.fcad'
            with ZipFile(path) as source, ZipFile(downgraded, 'w') as destination:
                manifest = json.loads(source.read('manifest.json'))
                self.assertEqual(manifest['version'], 18)
                for name in source.namelist():
                    data = json.dumps({**manifest, 'version': 5}) if name == 'manifest.json' else source.read(name)
                    destination.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'tolerant Stitch data version'):
                load_snapshot(downgraded)
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertAlmostEqual(reopened.results[step.id].geometric_bound_mm, .03)
        self.assertEqual(history['undo'], [built.to_data()])

    def test_reject_out_of_budget_wrong_edges_additional_seam_and_kernel_tolerance(self):
        graph, (first, second) = model()
        step = make_feature(graph, first, second)
        built = graph.inserting(len(graph.features), [step])
        with self.assertRaisesRegex(ValueError, 'within the maximum gap'):
            built.replacing(replace(step, parameters={**step.parameters, 'max_gap': '.005'}))
        with self.assertRaisesRegex(ValueError, 'between'):
            built.replacing(replace(step, parameters={**step.parameters, 'max_gap': '.2'}))
        other_ref = next(ref for edge, ref in planar_extend_edge_references(graph.results[second.id], second.id)
                         if edge.center().Z > 3.)
        with self.assertRaisesRegex(ValueError, 'within the maximum gap'):
            built.replacing(replace(step, parameters={**step.parameters, 'second_edge': other_ref}))
        flat = SurfaceBody(cad.Face(cad.Wire.make_polygon([(2.99, 0., 0.), (3., 0., 0.),
                                                         (3., 4., 0.), (2.99, 4., 0.)])))
        standing = SurfaceBody(cad.Face(cad.Wire.make_polygon([(3., 0., .01), (3., 4., .01),
                                                             (3., 4., .02), (3., 0., .02)])))
        ra, rb = hinge_refs(flat, standing, 'A', 'B')
        # For the first chosen edge explicitly take the hinge, not left edge.
        ra = max(planar_extend_edge_references(flat, 'A'), key=lambda item: item[0].center().X)[1]
        with self.assertRaisesRegex(ValueError, 'Other edges'):
            sew_open_shell_with_tolerance(flat, standing, 'A', {
                'first_edge': ra, 'second_edge': rb, 'second_surface_id': 'B', 'max_gap': .03,
            }, float)
        with patch('UI.model.tolerant_surface_stitch.BRep_Tool') as kernel:
            kernel.Tolerance_s.return_value = .04
            with self.assertRaisesRegex(ValueError, 'declared geometric allowance'):
                graph.inserting(len(graph.features), [step])


class TolerantStitchRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_explicit_real_edges_status_inspection_edit_and_undo(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 480))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = plotter
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        owner.report_status = Mock()
        browser.command_requested.connect(owner.run_browser_command)

        def cleanup():
            browser.command_requested.disconnect()
            manager.timeline_callback = lambda: None
            owner.window.close()
            owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(owner.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(cleanup)
        graph, (first, second) = model()

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        plotter.render()
        src = (scene.actors[first.id], scene.actors[second.id])
        menu = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        self.addCleanup(menu.deleteLater)
        create = next(item for item in menu.actions() if item.text() == 'Stitch Two Faces with Gap Tolerance…')
        refs = hinge_refs(graph.results[first.id], graph.results[second.id], first.id, second.id)
        previews = ('tolerant-stitch-edge-first', 'tolerant-stitch-edge-second')

        def accept(gap, *, initial=False, cancel=False):
            def interact(dialog):
                button = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
                if initial:
                    button.click()
                    self.assertIsNone(dialog.candidate)
                    self.assertIn('Select one complete outer edge', dialog.message.text())
                    dialog.second_face.setCurrentIndex(dialog.second_face.findData(second.id))
                    dialog.first_edge.setCurrentIndex(next(i for i in range(dialog.first_edge.count())
                                                          if dialog.first_edge.itemData(i) == refs[0]))
                    dialog.second_edge.setCurrentIndex(next(i for i in range(dialog.second_edge.count())
                                                           if dialog.second_edge.itemData(i) == refs[1]))
                for name, z in zip(previews, (0., .01)):
                    actor = plotter.actors[name]
                    self.assertFalse(actor.GetPickable())
                    self.assertAlmostEqual(actor.GetMapper().GetInput().GetCenter()[2], z)
                if cancel:
                    return QtWidgets.QDialog.Rejected
                dialog.gap.setText(gap)
                button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                return dialog.result()
            return interact

        with patch.object(TolerantStitchDialog, 'exec', accept('.02', initial=True, cancel=True)):
            create.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(any(name in plotter.actors for name in previews))
        with patch.object(TolerantStitchDialog, 'exec', accept('.02', initial=True)):
            create.trigger()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, TOLERANT_OPEN_SHELL_KIND)
        self.assertEqual((scene.actors[first.id], scene.actors[second.id]), src)
        self.assertIn('Measured gap: 0.01 mm', owner.report_status.call_args.args[0])
        self.assertIn('OCC topology tolerance: 0.0105 mm', owner.report_status.call_args.args[0])
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())

        output = browser._object_menu(browser.groups['Surface Bodies'].child(2))
        self.addCleanup(output.deleteLater)
        actions = {item.text(): item for item in output.actions()}
        self.assertEqual(set(actions), {'Inspect Open Shell…', 'Edit Tolerant Stitch…', 'Select Shell Region…',
                                        'Unstitch Faces as Copies…', 'Surface Body Pattern…'})
        with patch.object(QtWidgets.QMessageBox, 'information') as report:
            actions['Inspect Open Shell…'].trigger()
        self.assertIn('6 open boundary', report.call_args.args[2])
        self.assertIn('geometric seam deviation: 0.01 mm', report.call_args.args[2])
        with patch.object(TolerantStitchDialog, 'exec', accept('.03')):
            actions['Edit Tolerant Stitch…'].trigger()
        self.assertEqual(manager.parametric_graph.features[-1].parameters['max_gap'], '.03')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].parameters['max_gap'], '.02')
