"""World-volume selection must resolve native topology, not a body's bounding box."""

import math
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets
from vtkmodules.util.numpy_support import vtk_to_numpy

from UI.main.select_boundary import select_boundary_command
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import component_occurrence_projection, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.volume_boundary_query import NativeVolumeTargets, SelectionVolume, broad_envelope


def select_settings(dialog, kind, lower, upper, crossing=True):
    dialog.kind.setCurrentIndex(dialog.kind.findData(kind))
    for target, values in ((dialog.lower, lower), (dialog.upper, upper)):
        for spin, value in zip(target, values, strict=True):
            spin.setValue(value / dialog.scale)
    dialog.crossing.setChecked(crossing)


class NativeVolumeQueryTest(unittest.TestCase):
    def test_exact_trimmed_face_does_not_hit_the_hole_or_a_curved_corner(self):
        cylinder = cad.Cylinder(5., 8.) - cad.Cylinder(3., 8.)
        face = max(cylinder.faces().filter_by(cad.GeomType.PLANE), key=lambda f: f.center().Z)
        self.assertAlmostEqual(face.area, math.pi * 16)
        native = NativeVolumeTargets((face,), (), lambda i: ((), ()), {})
        for lower, upper in [
                ((-1, -1, 3.9), (1, 1, 4.1)),       # through the hole
                ((4.8, 4.8, 3.9), (5, 5, 4.1)),     # AABB, not face
                ((3.2, -.5, -12), (4.8, .5, 3.99)),  # below the face
        ]:
            with self.subTest(lower=lower):
                box = SelectionVolume(lower, upper)
                self.assertEqual(list(native.match('face', frozenset({0}), box, crossing=True)), [])
        tangent = SelectionVolume((5, -.5, 4), (6, .5, 5))
        self.assertEqual(list(native.match('face', frozenset({0}), tangent, crossing=True)), [0])
        self.assertEqual(list(native.match('face', frozenset({0}), tangent, crossing=False)), [])
        inside = SelectionVolume((-5, -5, 4), (5, 5, 5))
        self.assertEqual(list(native.match('face', frozenset({0}), inside, crossing=False)), [0])

    def test_model_circle_is_not_hit_by_a_box_through_its_centre_or_a_bound_corner(self):
        circle = cad.Edge.make_circle(3.)
        planar = lambda box: SelectionVolume((*box[0], -.1), (*box[1], .1))
        native = NativeVolumeTargets((), (circle,), lambda _: ((0,), ()), {})
        bounds = broad_envelope(circle)
        self.assertLessEqual(bounds.min[0], -3.)
        self.assertGreaterEqual(bounds.max[1], 3.)
        for box in (((-1., -1.), (1., 1.)), ((2.5, 2.5), (3.1, 3.1))):
            self.assertEqual(list(native.match('edge', frozenset({0}), planar(box), crossing=True)), [])
        for box in (((2.8, -.2), (3.1, .2)), ((3., -.2), (3.1, .2))):
            self.assertEqual(list(native.match('edge', frozenset({0}), planar(box), crossing=True)), [0])
            self.assertEqual(list(native.match('edge', frozenset({0}), planar(box), crossing=False)), [])
        self.assertEqual(list(native.match('edge', frozenset({0}), planar(((-3., -3.), (3., 3.))),
                                          crossing=False)), [0])

    def test_vertices_on_closed_box_and_exact_member_semantics(self):
        corner, outside = (-2., 2., 2.), (-2., 2., 2.001)
        native = NativeVolumeTargets((), (), lambda i: ((), (corner, outside) if i == 0 else (corner,)), {
            'assembly': {0, 1}, 'nested': {2}, 'unrelated': {3}})
        box = SelectionVolume((-2., 1., 1.), (-1., 2., 2.))
        for crossing in (False, True):
            self.assertEqual(list(native.match('vertex', frozenset({0, 1}), box, crossing=crossing)), [corner])
        self.assertEqual(list(native.components({0, 2}, {0, 1, 2}, crossing=False)), ['nested'])
        self.assertEqual(list(native.components({0, 2}, {0, 1, 2}, crossing=True)), ['assembly', 'nested'])
        self.assertEqual(list(native.components({0, 2}, {0, 2}, crossing=False)), ['assembly', 'nested'])
        self.assertEqual(list(native.components({0, 2}, {0}, crossing=True)), ['assembly'])
        self.assertEqual(list(native.components({0, 2}, set(), crossing=True)), [])
        corners = set(box.corners)
        self.assertEqual(len(corners), 8)
        self.assertIn(corner, corners)

    def test_invalid_nonfinite_inverted_or_flat_volume_is_refused_up_front(self):
        for lower, upper in [
                ((0., 0.), (2., 2.)), ((0., 3., 0.), (3., 2., 4.)),
                ((0., 0., 0.), (1., 0., 1.)), ((0., math.nan, 0.), (1., 1., 1.)),
                ((-1.e308, 0., 0.), (1.e308, 1., 1.)),
        ]:
            with self.subTest(lower=lower), self.assertRaises(ValueError):
                SelectionVolume(lower, upper)


class NativeVolumeCommandTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        blank = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([
            cad.Box(4, 4, 4), cad.Pos(12, 0, 0) * cad.Box(4, 4, 4), cad.Pos(22, 0, 0) * cad.Box(4, 4, 4)]))})
        base = FeatureGraph([blank])
        names = base.body_names[blank.id]
        parent = Feature.create('Parent', 'component_create', new_component_parameters('Parent'))
        child = Feature.create('Child', 'component_create', new_component_parameters('Child', parent=parent.id))
        assigned = [
            Feature.create('Parent Bodies', 'component_assign', {'body_ids': list(names[:2]), 'destination': parent.id},
                           blank.id),
            Feature.create('Child Body', 'component_assign', {'body_ids': [names[2]], 'destination': child.id}, blank.id)]
        self.graph = base.inserting(1, [parent, child, *assigned])
        records, _, _ = component_occurrence_projection(self.graph)
        self.parent = records[parent.id].occurrence.identity
        self.child = records[child.id].occurrence.identity
        self.manager.install_parametric_graph(self.graph, record=False)
        self.plotter.show(auto_close=False)
        self.browser = SimpleNamespace(hidden_bodies=set())
        self.owner = SimpleNamespace(action_manager=self.manager, model_browser=self.browser, window=None,
                                     panel_inputs=SimpleNamespace(), report_status=Mock(),
                                     documents=SimpleNamespace(current=object()),
                                     select_project_objects=self.manager.project_selection.select)
        self.manager.project_selection.changed = Mock()

    def choose(self, kind, lower, upper, *, crossing=True, after=None, accept=True):
        observed = []
        def run(dialog):
            self.assertEqual(dialog.kind.currentData(), 'body')
            self.assertIsNotNone(dialog.preview)
            self.assertFalse(dialog.preview.GetPickable())
            self.assertFalse(dialog.preview.GetUseBounds())
            self.assertEqual(dialog.preview.GetMapper().GetInput().GetNumberOfLines(), 12)
            select_settings(dialog, kind, lower, upper, crossing)
            observed.append(dialog.preview)
            dialog.show_preview.click()
            self.assertIsNone(dialog.preview)
            self.assertNotIn(observed[-1], self.plotter.actors.values())
            dialog.show_preview.click()
            observed.append(dialog.preview)
            if accept:
                dialog.accept()
            else:
                dialog.reject()
            if after is not None:
                after(dialog)
            return dialog.result()
        self.owner.panel_inputs.exec_dialog = run
        select_boundary_command(self.owner)
        self.assertTrue(all(actor not in self.plotter.actors.values() for actor in observed))
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.graph_undo)

    def test_actual_face_selection_overrides_click_priority_and_keeps_canonical_ids(self):
        self.manager.scene_priority = 'component'
        self.choose('face', (1.8, -1., -1.), (2.1, 1., 1.))
        expected = {i for i, face in enumerate(self.manager.current_part.faces())
                    if math.isclose(face.center().X, 2.) and abs(face.normal_at().X) > .99}
        self.assertEqual(len(expected), 1)
        self.assertEqual(self.manager.selected_face_ids, expected)
        self.assertEqual(self.manager.scene_priority, 'component')
        self.assertFalse(self.manager.project_selection.components)
        data = self.manager.highlight_actor.GetMapper().GetInput().GetCellData()
        self.assertEqual(set(vtk_to_numpy(data.GetArray('face_id'))), expected)
        self.manager.project_selection.changed.assert_called_once()

    def test_actual_edge_selection_requires_contact_and_vertex_can_touch(self):
        self.choose('edge', (1.8, 1.8, -.1), (2.1, 2.1, .1))
        self.assertEqual(len(self.manager.selected_edge_indices), 1)
        i = next(iter(self.manager.selected_edge_indices))
        edge = self.manager.current_part.edges()[i]
        self.assertAlmostEqual(edge.center().X, 2.)
        self.assertAlmostEqual(edge.center().Y, 2.)
        self.assertAlmostEqual(edge.length, 4.)
        self.assertFalse(self.manager.selected_face_ids)
        self.assertEqual(len(self.manager.edge_selection_actors), 1)
        self.choose('vertex', (1.9, 1.9, 1.9), (2., 2., 2.), crossing=False)
        self.assertEqual(set(self.manager.selected_vertices), {(2., 2., 2.)})
        self.assertFalse(self.manager.selected_edge_indices)
        self.assertFalse(self.manager.edge_selection_actors)

    def test_native_component_selection_does_not_select_nested_or_unmatched_bodies(self):
        self.choose('component', (-2.5, -2.5, -2.5), (2.5, 2.5, 2.5), crossing=True)
        self.assertEqual(self.manager.project_selection.components, {self.parent})
        self.assertFalse(self.manager.selected_face_ids)
        self.assertFalse(self.manager.project_selection.outlines)
        self.choose('component', (19.5, -2.5, -2.5), (24.5, 2.5, 2.5), crossing=False)
        self.assertEqual(self.manager.project_selection.components, {self.child})
        # Both visible parent bodies participate in containment. No hit must
        # preserve the previous selection instead of silently clearing it.
        self.choose('component', (-2.5, -2.5, -2.5), (2.5, 2.5, 2.5), crossing=False,
                    after=lambda dialog: self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected))
        self.assertEqual(self.manager.project_selection.components, {self.child})

    def test_stale_document_after_successful_dialog_never_replaces_selection(self):
        self.choose('vertex', (1.9, 1.9, 1.9), (2., 2., 2.))
        initial = dict(self.manager.selected_vertices)
        def switch(dialog):
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            self.owner.documents.current = object()
        self.choose('face', (1.8, -1., -1.), (2.1, 1., 1.), after=switch)
        self.assertEqual(self.manager.selected_vertices, initial)
        self.assertFalse(self.manager.selected_face_ids)
        self.assertIn('visible solids changed', self.owner.report_status.call_args.args[0])

    def test_hidden_body_does_not_provide_faces_edges_or_vertices(self):
        # Remove body 1 from the actual displayed mesh, not just the dialog's
        # object list; the catalog consults both evidence sources.
        hidden_faces = self.manager.solid_body_face_ids(1)
        actor = self.plotter.actors['main_part']
        shown = self.manager._face_cache.present_faces(actor.mapper.dataset)
        visible = self.manager._face_mesh(set(shown) - hidden_faces, actor)
        actor.mapper.dataset = visible
        self.browser.hidden_bodies = {1}
        for kind in ('face', 'edge', 'vertex'):
            with self.subTest(kind=kind):
                def refused(dialog):
                    self.assertFalse(dialog.matches)
                    self.assertIn('No visible objects', dialog.message.text())
                self.choose(kind, (9.5, -2.5, -2.5), (14.5, 2.5, 2.5), after=refused)
        self.assertFalse(self.manager.selected_face_ids)
        self.assertFalse(self.manager.selected_edge_indices)
        self.assertFalse(self.manager.selected_vertices)


def saved_sketches():
    plane = Feature.create('Sketch plane', 'datum_plane', {})
    left = Feature.create('Circle sketch', 'planar_sketch', {
        'points': {'o': [0., 0.]}, 'entities': [{'type': 'circle', 'center': 'o', 'radius': 3.}]}, plane.id)
    right = Feature.create('Other circle', 'planar_sketch', {
        'points': {'o': [10., 0.]}, 'entities': [{'type': 'circle', 'center': 'o', 'radius': 2.}]}, plane.id)
    return FeatureGraph([plane, left, right]), left.id, right.id


class SketchVolumeCommandTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.graph, self.left, self.right = saved_sketches()
        self.plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        self.manager.install_parametric_graph(self.graph, allow_empty=True, record=False)
        self.manager.show_parametric_profiles(self.left, append=True)
        self.manager.show_parametric_profiles(self.right, append=True)
        self.plotter.show(auto_close=False)
        self.owner = SimpleNamespace(action_manager=self.manager, model_browser=SimpleNamespace(hidden_bodies=set()),
                                     window=None, panel_inputs=SimpleNamespace(), report_status=Mock())

    def test_selects_exact_sketch_curve_at_outer_rim_in_a_sketch_only_document(self):
        self.assertIsNone(self.manager.current_part)
        self.manager.scene_priority = 'component'
        def run(dialog):
            self.assertEqual(dialog.kind.currentData(), 'sketch_curve')
            self.assertEqual(dialog.kind.findData('body'), -1)
            lo, hi = dialog.volume().lower, dialog.volume().upper
            self.assertLess(lo[2], 0.)
            self.assertGreater(hi[2], 0.)
            self.assertLessEqual(lo[0], -3.)
            self.assertGreaterEqual(hi[0], 12.)
            self.assertIsNotNone(dialog.preview)
            select_settings(dialog, 'sketch_curve', (-1, -1, -.1), (1, 1, .1))
            dialog.accept()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
            self.assertFalse(dialog.matches)
            select_settings(dialog, 'sketch_curve', (3, -.3, -.1), (3.2, .3, .1))
            dialog.accept()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            return dialog.result()
        self.owner.panel_inputs.exec_dialog = run
        select_boundary_command(self.owner)
        profiles, curves = self.manager.selected_sketch_operation_inputs()
        self.assertEqual(profiles, [])
        self.assertEqual(len(curves), 1)
        self.assertEqual(curves[0][0], self.left)
        self.assertEqual(self.manager.project_selection.keys(), {('sketch', self.left)})
        self.assertEqual(self.manager.scene_priority, 'component')
        self.assertFalse(self.manager.graph_undo)

    def test_profile_interior_is_selectable_while_hidden_sketches_are_excluded(self):
        def run(dialog):
            select_settings(dialog, 'sketch_profile', (-1, -1, -.1), (1, 1, .1))
            dialog.accept()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            return dialog.result()
        self.owner.panel_inputs.exec_dialog = run
        select_boundary_command(self.owner)
        self.assertEqual(self.manager.selected_sketch_operation_inputs(), ([(self.left, 0)], []))
        self.assertFalse(self.manager.selected_scene_actors)
        self.assertEqual(self.manager.project_selection.keys(), {('sketch', self.left)})
        for actor in (*self.manager.sketch_spatial_by_feature[self.left],
                      self.plotter.actors[self.manager.profiles[0]['name']]):
            self.manager.object_visibility.set(actor, 'sketch', False)
        def refused(dialog):
            self.assertGreater(dialog.volume().lower[0], 7.)
            select_settings(dialog, 'sketch_profile', (-1, -1, -.1), (1, 1, .1))
            dialog.accept()
            self.assertFalse(dialog.matches)
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
            return dialog.result()
        self.owner.panel_inputs.exec_dialog = refused
        select_boundary_command(self.owner)
        self.assertNotIn(('sketch', self.left), self.manager.project_selection.keys())
        self.assertFalse(self.manager.graph_undo)

    def test_hiding_a_curve_after_confirmation_invalidates_the_snapshot(self):
        chosen = next(actor for actor, (source, _) in self.manager.sketch_curve_sources.items() if source == self.left)
        def run(dialog):
            select_settings(dialog, 'sketch_curve', (3, -.3, -.1), (3.2, .3, .1))
            dialog.accept()
            self.assertEqual(dialog.matches, (chosen,))
            self.manager.object_visibility.set(chosen, 'sketch', False)
            return dialog.result()
        self.owner.panel_inputs.exec_dialog = run
        select_boundary_command(self.owner)
        self.assertFalse(self.manager.selected_scene_actors)
        self.assertIn('visible sketches changed', self.owner.report_status.call_args.args[0])

    def test_native_sketch_picks_from_a_real_docked_panel(self):
        # The real nested Qt event loop and OpenGL widget need their own
        # QApplication lifetime; avoid draining other tests' deferred widgets.
        root = Path(__file__).resolve().parents[1]
        paths = (str(root / 'app'), str(root / 'tests'), os.environ.get('PYTHONPATH', ''))
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(part for part in paths if part))
        outcome = subprocess.run(
            [sys.executable, '-X', 'faulthandler', '-m', 'unittest',
             'test_volume_selection_topology.SketchVolumeCommandTest._check_native_docked_selection'],
            capture_output=True, text=True, timeout=45, env=env, cwd=root)
        self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)

    def _check_native_docked_selection(self):
        from PySide6 import QtCore
        from UI.main.content import LayoutManager
        from test_parts_list import host_viewport_forms
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        host_viewport_forms(owner)
        owner.action_manager, owner.plotter = self.manager, self.plotter
        owner.report_status = Mock()
        owner.model_browser.refresh(self.manager)
        errors, verified = [], []

        def drive():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIsNotNone(dialog)
                self.app.processEvents()
                self.assertFalse(dialog.isWindow())
                self.assertGreater(owner.operation_panel.y(), owner.navigation_cube.geometry().bottom())
                self.assertFalse(owner.operation_panel.footer.isHidden())
                self.assertTrue(dialog.show_preview.isVisible())
                select_settings(dialog, 'sketch_curve', (3, -.3, -.1), (3.2, .3, .1))
                self.assertFalse(self.manager.selected_scene_actors)
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                verified.append(dialog.result())
            except Exception as exc:
                errors.append(exc)
            finally:
                if dialog is not None and dialog.result() != QtWidgets.QDialog.Accepted:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, drive)
        select_boundary_command(owner)
        if errors:
            raise errors[0]
        self.assertEqual(verified, [QtWidgets.QDialog.Accepted])
        self.assertIsNone(owner.panel_inputs.active_dialog)
        self.assertTrue(owner.operation_panel.isHidden())
        self.assertEqual(self.manager.project_selection.keys(), {('sketch', self.left)})
        self.assertEqual(owner.model_browser.selected_object_keys(), [('sketch', self.left)])
        self.assertIs(self.manager.parametric_graph, self.graph)
        owner.report_status.assert_not_called()
