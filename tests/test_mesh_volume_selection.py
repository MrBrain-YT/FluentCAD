"""Exact mesh/box contact, owned-mesh placement and viewport selection."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from uuid import uuid4

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.mesh_publication import publish_mesh_collection
from UI.main.mesh_scene import MeshScene
from UI.main.model_browser import ModelBrowser
from UI.main.select_boundary import select_boundary_command
from UI.main.select_named import select_named_command
from UI.main.selection_sets import SelectionSets
from UI.model.ActionManager import ActionManager
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.feature_graph import Feature
from UI.model.mesh_attachment import IDENTITY_MESH_FRAME, MeshPlacementFrame
from UI.model.mesh_boundary_query import MeshDisplayWitness, MeshVolumeTargets, mesh_dimensions, triangles_touch_box
from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.user_coordinate_system import USER_FRAME
from UI.model.volume_boundary_query import SelectionVolume
from test_component_placement import fixture, placed
from test_mesh_component_document import mesh_at, move_rigid
from test_volume_selection_topology import select_settings


_IDENTITY = tuple(np.eye(4).ravel())


def open_triangle(points, indices=((0, 1, 2),), *, name='Patch'):
    vertices = np.asarray(points, dtype='<f8')
    faces = np.asarray(indices, dtype='<u4')
    return MeshBody(uuid4().hex, name, TriangleGeometry(vertices.tobytes(), faces.tobytes()))


def witness(mesh, matrix=_IDENTITY):
    return MeshDisplayWitness(mesh, None, None, 0, matrix)


class MeshTriangleVolumeTest(unittest.TestCase):
    def test_overlap_uses_separating_axes_instead_of_triangle_bounds_or_inside_vertices(self):
        points = np.array([((0., 0., 0.), (4., 0., 0.), (0., 4., 0.))])
        self.assertFalse(triangles_touch_box(points, (3., 3., -.1), (3.4, 3.4, .1)))
        self.assertTrue(triangles_touch_box(points, (1., 1., -.1), (1.1, 1.1, .1)))
        self.assertTrue(triangles_touch_box(points, (2., 2., 0.), (2.1, 2.1, .1)))
        self.assertFalse(triangles_touch_box(points, (2., 2., .0002), (2.1, 2.1, .1)))

    def test_oblique_triangle_plane_can_miss_a_box_with_overlapping_bounds_on_all_axes(self):
        # x + y + z == 4 for each vertex. The query near (2,2,2)
        # intersects the AABB but lies wholly above the triangle plane.
        points = np.array([((4., 0., 0.), (0., 4., 0.), (0., 0., 4.))])
        self.assertFalse(triangles_touch_box(points, (1.9, 1.9, 1.9), (2.1, 2.1, 2.1)))
        self.assertTrue(triangles_touch_box(points, (1.2, 1.2, 1.2), (1.4, 1.4, 1.4)))
        self.assertTrue(triangles_touch_box(points, (1., 1., 2.), (1.1, 1.1, 2.1)))

    def test_unused_vertices_do_not_change_any_reviewed_mesh_result(self):
        mesh = open_triangle(((0., 0., 0.), (4., 0., 0.), (0., 4., 0.), (600., 900., 1300.)))
        query = MeshVolumeTargets([witness(mesh)])
        self.assertEqual(query.envelopes()[0].max, (4., 4., 0.))
        box = SelectionVolume((0., 0., -.1), (4., 4., .1))
        self.assertEqual(tuple(query.match(box, crossing=False)), (mesh.identity,))
        partial = SelectionVolume((1., 1., -.1), (1.1, 1.1, .1))
        self.assertFalse(tuple(query.match(partial, crossing=False)))
        self.assertEqual(tuple(query.match(partial, crossing=True)), (mesh.identity,))

    def test_query_on_displayed_pose_respects_different_ucs_without_retessellation(self):
        left = open_triangle(((0., 0., 0.), (4., 0., 0.), (0., 2., 0.)))
        location = cad.Pos(40., 25., -10.) * cad.Rot(20., -15., 37.)
        pose = MeshPlacementFrame.from_location(location)
        frame = cad.Plane(origin=tuple(pose.origin), x_dir=tuple(pose.axes[:, 0]), z_dir=tuple(pose.axes[:, 2]))
        query = MeshVolumeTargets([witness(left, IDENTITY_MESH_FRAME.matrix_to(pose))])
        tight = SelectionVolume((0., 0., -.2), (4., 2., .2), frame=frame)
        self.assertEqual(tuple(query.match(tight, crossing=False)), (left.identity,))
        empty_corner = SelectionVolume((3.5, 1.5, -.2), (4., 2., .2), frame=frame)
        self.assertFalse(tuple(query.match(empty_corner, crossing=True)))
        opposite = SelectionVolume((0., 0., -.2), (4., 2., .2))
        self.assertFalse(tuple(query.match(opposite, crossing=True)))

    def test_mesh_dimensions_skip_loose_points_and_ignore_a_distant_translation(self):
        mesh = open_triangle(((0., 0., 0.), (4., 0., 0.), (0., 2., 0.), (800., 500., 200.)))
        pose = MeshPlacementFrame.from_location(cad.Pos(9.e8, -9.e8, 9.e8) * cad.Rot(0., 0., 90.))
        proof = witness(mesh, IDENTITY_MESH_FRAME.matrix_to(pose))
        np.testing.assert_allclose(mesh_dimensions(proof), (2., 4., 0.), atol=1e-12)
        frame = cad.Plane(origin=(50, -120, 650), x_dir=(0., 1., 0.), z_dir=(0., 0., 1.))
        np.testing.assert_allclose(mesh_dimensions(proof, frame), (4., 2., 0.), atol=1e-12)

    def test_box_inside_watertight_mesh_is_not_a_triangle_contact(self):
        mesh = mesh_at((0., 0., 0.))
        query = MeshVolumeTargets([witness(mesh)])
        self.assertFalse(tuple(query.match(SelectionVolume((.2, .2, .2), (.3, .3, .3)), crossing=True)))
        self.assertEqual(tuple(query.match(SelectionVolume((0., .2, .2), (.3, .3, .3)), crossing=True)),
                         (mesh.identity,))

    def test_chunk_boundary_does_not_skip_the_only_contact_triangle(self):
        points, faces = [], []
        for i in range(8200):
            x = 200. if i < 8199 else 0.
            points.extend(((x, 0., 0.), (x + 2., 0., 0.), (x, 2., 0.)))
            faces.append((3 * i, 3 * i + 1, 3 * i + 2))
        mesh = open_triangle(points, faces)
        query = MeshVolumeTargets([witness(mesh)])
        narrow = SelectionVolume((.1, .1, -.1), (.2, .2, .1))
        self.assertEqual(tuple(query.match(narrow, crossing=True)), (mesh.identity,))
        self.assertFalse(tuple(query.match(narrow, crossing=False)))


class MeshVolumeViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = self.plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(self.plotter.close)
        self.manager = owner.action_manager = ActionManager(self.plotter)
        self.scene = owner.mesh_scene = MeshScene(self.plotter)
        self.browser = owner.model_browser = ModelBrowser(owner.window)
        owner.window.setCentralWidget(self.browser)
        self.browser.refresh(self.manager)
        owner.report_status = Mock()
        owner.documents = SimpleNamespace(current=object(), refresh=Mock())
        owner.panel_inputs = SimpleNamespace(active_dialog=None)
        owner.selection_sets = SelectionSets(owner)
        self.browser.mesh_visibility_requested.connect(owner.set_mesh_visibility)
        self.browser.mesh_group_visibility_requested.connect(owner.set_mesh_group_visibility)

    def publish(self, *meshes):
        if any(mesh.attachment is not None for mesh in meshes):
            self.scene.refresh_component_frames(self.manager.parametric_graph)
        publish_mesh_collection(self.owner, self.scene, self.scene.meshes, meshes)

    def choose(self, lower, upper, *, crossing=True, after=None, cancel=False, frame=None):
        output = []

        def drive(dialog):
            select_settings(dialog, 'mesh', lower, upper, crossing=crossing)
            self.assertEqual(dialog.kind.currentData(), 'mesh')
            if frame is not None:
                self.assertGreaterEqual(dialog.frame.findData(frame), 0)
                dialog.frame.setCurrentIndex(dialog.frame.findData(frame))
            self.assertIsNotNone(dialog.preview)
            self.assertFalse(dialog.preview.GetPickable())
            self.assertFalse(dialog.preview.GetUseBounds())
            if cancel:
                dialog.reject()
            else:
                dialog.accept()
            output.append((dialog.matches, dialog.message.text(), dialog.preview))
            if after is not None:
                after(dialog)
            return dialog.result()
        self.owner.panel_inputs.exec_dialog = drive
        select_boundary_command(self.owner)
        matches, message, preview = output[0]
        self.assertNotIn(preview, self.plotter.actors.values())
        return matches, message

    def test_mesh_only_tab_selects_real_browser_row_without_making_actor_pickable_or_touching_cad(self):
        a = open_triangle(((0., 0., 0.), (4., 0., 0.), (0., 2., 0.)))
        b = open_triangle(((20., 0., 0.), (24., 0., 0.), (20., 2., 0.)))
        self.publish(a, b)
        self.assertIsNone(self.manager.current_part)
        self.browser.groups['Mesh Bodies'].setExpanded(False)
        bounds = (3.5, 1.8, -.1), (4., 2., .1)
        self.assertFalse(self.choose(*bounds)[0])
        bounds = (.1, .1, -.1), (.2, .2, .1)
        self.assertFalse(self.choose(*bounds, crossing=False)[0])
        self.assertEqual(self.choose(*bounds)[0], (a.identity,))
        self.assertEqual(self.browser.selectedItems(), [self.browser.mesh_item(a.identity)])
        self.assertTrue(self.browser.groups['Mesh Bodies'].isExpanded())
        key = 'mesh', a.identity
        self.assertEqual(self.manager.project_selection.keys(), {key})
        outline = self.manager.project_selection.outlines[key]
        self.assertFalse(outline.GetPickable())
        self.assertFalse(outline.GetUseBounds())
        self.assertFalse(self.scene.actors[a.identity].GetPickable())
        self.assertFalse(self.manager.selected_face_ids)
        self.assertFalse(self.manager.graph_undo)
        self.choose(*bounds, cancel=True)
        self.assertEqual(self.manager.project_selection.keys(), {key})

    def test_hide_or_matrix_change_during_confirmation_leaves_unrelated_selection_intact(self):
        first = open_triangle(((0., 0., 0.), (4., 0., 0.), (0., 2., 0.)))
        other = open_triangle(((20., 0., 0.), (24., 0., 0.), (20., 2., 0.)))
        self.publish(first, other)
        self.owner.select_project_objects([('mesh', other.identity)])
        stable = self.manager.project_selection.outlines['mesh', other.identity]
        bounds = (.1, .1, -.1), (.2, .2, .1)

        def altered(dialog):
            self.assertEqual(dialog.matches, (first.identity,))
            self.scene.actors[first.identity].SetPosition(3, 0, 0)
        self.choose(*bounds, after=altered)
        self.owner.report_status.assert_called_with('The visible mesh bodies changed. Reopen Select by Boundary.')
        self.assertIs(self.manager.project_selection.outlines['mesh', other.identity], stable)
        self.scene.actors[first.identity].SetPosition(0, 0, 0)

        def hide(_dialog):
            self.browser.mesh_item(first.identity).setCheckState(0, QtCore.Qt.Unchecked)
        self.choose(*bounds, after=hide)
        self.owner.report_status.assert_called_with('The visible mesh bodies changed. Reopen Select by Boundary.')
        self.assertEqual(self.manager.project_selection.keys(), {('mesh', other.identity)})
        self.assertFalse(self.scene.actors[first.identity].GetVisibility())

    def test_world_query_tracks_owned_mesh_pose_and_saved_ucs_before_commit(self):
        graph, component, _ = fixture()
        owner_id = graph.results[component.id].occurrence.identity
        motion = RootRigidMotion((40., 60., 4.), (0, 0, 90))
        graph, _ = move_rigid(graph, owner_id, motion)
        ucs = Feature.create('Jig plane', 'datum_plane', {
            'method': USER_FRAME, 'references': [{'kind': 'coordinates', 'point': [0., 0., 0.]}],
            'angles': [0., 0., 90.], 'offsets': [60., -40., 4.]})
        graph = graph.inserting(len(graph.features), [ucs])
        self.manager.install_parametric_graph(graph, record=False)
        self.browser.refresh(self.manager)
        mesh = attach_mesh_import(open_triangle(((0., 0., 0.), (4., 0., 0.), (0., 2., 0.))),
                                  owner_id, MeshComponentFrames(graph))
        self.publish(mesh)
        expect = self.choose((-.1, -.1, -.1), (4.1, 2.1, .1), crossing=False, frame=ucs.id)
        self.assertEqual(expect[0], (mesh.identity,))
        outline = self.manager.project_selection.outlines['mesh', mesh.identity]
        np.testing.assert_allclose(outline.GetMatrix().MultiplyPoint((1., 2., 0., 1.)), (38., 61., 4., 1.))
        self.assertFalse(self.choose((-.1, -.1, -.1), (4.1, 2.1, .1))[0])
        current, _ = placed(graph, component, (30., 0., 0.))
        self.manager.install_parametric_graph(current)
        self.owner.sync_mesh_component_frames()
        self.assertFalse(self.manager.project_selection.keys())
        self.assertFalse(self.choose((-.1, -.1, -.1), (4.1, 2.1, .1), crossing=False, frame=ucs.id)[0])
        self.assertEqual(self.choose((37.9 + 30., 59.9, 3.9), (40.1 + 30., 64.1, 4.1), crossing=False)[0],
                         (mesh.identity,))

    def test_select_by_name_matches_mesh_browser_names_and_excludes_hidden_ones(self):
        a = open_triangle(((0., 0., 0.), (4., 0., 0.), (0., 2., 0.)), name='Панель α')
        b = open_triangle(((20., 0., 0.), (25., 0., 0.), (20., 2., 0.)), name='Панель β')
        self.publish(a, b)
        self.browser.mesh_item(b.identity).setCheckState(0, QtCore.Qt.Unchecked)

        def drive(dialog):
            dialog.query.setText('ПАНЕЛЬ')
            self.assertEqual([item.key for item in dialog.matches], [('mesh', a.identity)])
            self.assertFalse(self.manager.project_selection.keys())
            return QtWidgets.QDialog.Accepted
        self.owner.panel_inputs.exec_dialog = drive
        select_named_command(self.owner, 'name')
        self.assertEqual(self.manager.project_selection.keys(), {('mesh', a.identity)})

    def test_select_by_size_rechecks_owned_mesh_after_named_axis_review(self):
        graph, component, _ = fixture()
        owner_id = graph.results[component.id].occurrence.identity
        graph, _ = move_rigid(graph, owner_id, RootRigidMotion((60., 40., 4.), (0, 0, 90.)))
        ucs = Feature.create('Jig plane', 'datum_plane', {
            'method': USER_FRAME, 'references': [{'kind': 'coordinates', 'point': [0., 0., 0.]}],
            'angles': [0., 0., 90.], 'offsets': [40., -60., 4.]})
        graph = graph.inserting(len(graph.features), [ucs])
        self.manager.install_parametric_graph(graph, record=False)
        self.browser.refresh(self.manager)
        a = attach_mesh_import(open_triangle(((0., 0., 0.), (4., 0., 0.), (0., 2., 0.),
                                              (400., 400., 400.)), name='Rotated mesh'),
                               owner_id, MeshComponentFrames(graph))
        b = open_triangle(((0., 0., 0.), (4., 0., 0.), (0., 2., 0.)), name='Unrotated mesh')
        self.publish(a, b)
        self.owner.select_project_objects([('mesh', b.identity)])

        def drive(dialog, *, invalidate=True):
            dialog.kind.setCurrentIndex(dialog.kind.findData('Mesh bodies'))
            dialog.comparison.setCurrentIndex(dialog.comparison.findData('between'))
            dialog.first.setValue(3.9999)
            dialog.last.setValue(4.0001)
            self.assertEqual([item.key for item in dialog.matches], [('mesh', b.identity)])
            dialog.frame.setCurrentIndex(1)
            self.assertEqual(dialog.current_frame().identity, ucs.id)
            self.assertEqual([item.key for item in dialog.matches], [('mesh', a.identity)])
            self.assertIn('4 × 2 × 0', dialog.preview.item(0).text())
            if invalidate:
                self.scene.actors[a.identity].SetPosition(3, 0, 0)
            return QtWidgets.QDialog.Accepted
        self.owner.panel_inputs.exec_dialog = drive
        select_named_command(self.owner, 'size')
        self.owner.report_status.assert_called_with('Objects or the active document changed. Open the selection tool again.')
        self.assertEqual(self.manager.project_selection.keys(), {('mesh', b.identity)})
        self.scene.actors[a.identity].SetPosition(0, 0, 0)
        self.owner.panel_inputs.exec_dialog = lambda dialog: drive(dialog, invalidate=False)
        select_named_command(self.owner, 'size')
        self.assertEqual(self.manager.project_selection.keys(), {('mesh', a.identity)})

    def test_mesh_set_reopen_refers_to_mesh_identity_and_never_reveals_hidden_meshes(self):
        a = open_triangle(((0., 0., 0.), (4., 0., 0.), (0., 2., 0.)))
        self.publish(a)
        self.assertTrue(self.choose((-.1, -.1, -.1), (4.1, 2.1, .1))[0])
        self.owner.panel_inputs.getText = Mock(return_value=('Selected mesh', True))
        sets = self.owner.selection_sets
        sets.save_selected()
        self.assertEqual(sets.sets, {'Selected mesh': [['mesh', a.identity]]})
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'standalone.fcad'
            save_snapshot(path, None, [], [], meshes=self.scene.meshes, view={'sets': sets.sets})
            view, embedded = load_snapshot(path, include_view=True, include_meshes=True)[-2:]
        self.scene.install(embedded)
        self.browser.set_mesh_rows(self.scene.meshes)
        sets.sets = view['sets']
        sets.select('Selected mesh')
        self.assertEqual(self.manager.project_selection.keys(), {('mesh', a.identity)})
        self.browser.mesh_item(a.identity).setCheckState(0, QtCore.Qt.Unchecked)
        sets.select('Selected mesh')
        self.assertFalse(self.scene.actors[a.identity].GetVisibility())
        self.assertFalse(self.manager.project_selection.keys())
