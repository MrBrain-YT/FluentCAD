"""Exact native surface selection and transfer to the Browser and modeling tools."""
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.select_boundary import select_boundary_command
from UI.main.seed_boundary import select_seed_boundary
from UI.main.selection_sets import SelectionSets
from UI.main.shell_face_region import ShellSeedBoundaryDialog, select_shell_region
from UI.main.unstitch_surface_dialog import UnstitchSurfaceDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.surface_ribbon import _invoke
from UI.main.timeline_preview import TimelinePreview
from UI.model.ActionManager import ActionManager
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_view import validate_document_view
from UI.model.feature_graph import Feature
from UI.model.native_surface_selection import NativeSurfaceVolumeTargets, SurfaceDisplaySource
from UI.model.shell_face_region import OpenShellTopology
from UI.model.shell_region_bookmark import SHELL_REGION_SET_ARCHIVE_VERSION, SHELL_REGION_SET_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import UNSTITCH_SURFACE_KIND, SurfaceBody, sew_open_shell
from UI.model.user_coordinate_system import USER_FRAME
from UI.model.volume_boundary_query import SelectionVolume
from test_open_shell_stitch import face, model, sew
from test_planar_patch_surface import _brep
from test_volume_selection_topology import select_settings


class NativeSurfaceVolumeQueryTest(unittest.TestCase):
    def fixtures(self):
        outer = cad.Wire.make_circle(5.)
        inner = cad.Wire.make_circle(3.)
        ring = SurfaceBody(cad.Face(outer, [inner]))
        foot = face([(0, 0, 0), (3, 0, 0), (3, 4, 0), (0, 4, 0)])
        side = face([(3, 0, 0), (3, 4, 0), (3, 4, 3), (3, 0, 3)])
        return ring, sew_open_shell(foot, side)

    def test_face_contacts_use_native_rim_without_filling_trimmed_hole(self):
        ring, _ = self.fixtures()
        targets = NativeSurfaceVolumeTargets([SurfaceDisplaySource('ring', ring, None, None)])
        recipes = {
            'bore': ((-1, -1, -.1), (1, 1, .1), (), ()),
            'outside actual arc': ((4.8, 4.8, -.1), (5, 5, .1), (), ()),
            'offset from native support': ((3.2, -.5, .02), (4.8, .5, .1), (), ()),
            'tangent on rim': ((5, -.5, 0), (6, .5, .1), ('ring',), ()),
            'crosses partly': ((4, -.5, -.1), (6, .5, .1), ('ring',), ()),
            'exact full extent': ((-5, -5, -.1), (5, 5, .1), ('ring',), ('ring',)),
        }
        for label, (lo, hi, touching, contained) in recipes.items():
            volume = SelectionVolume(lo, hi)
            with self.subTest(case=label):
                self.assertEqual(tuple(targets.match(volume, crossing=True)), touching)
                self.assertEqual(tuple(targets.match(volume, crossing=False)), contained)

    def test_fold_is_not_a_volume_and_containment_requires_all_faces(self):
        _, shell = self.fixtures()
        targets = NativeSurfaceVolumeTargets([SurfaceDisplaySource('fold', shell, None, None)])
        self.assertAlmostEqual(shell.shell.area, 24.)
        cases = {
            'empty space in fold': ((.5, 1., 1.), (1.5, 2., 2.), (), ()),
            'touch floor only': ((.5, 1., -.1), (1.5, 2., 0.), ('fold',), ()),
            'touch side only': ((3., 1., 1.), (3.4, 2., 2.), ('fold',), ()),
            'wrap first face only': ((0., 0., -.2), (3., 4., .1), ('fold',), ()),
            'full shell': ((0., 0., -.2), (3., 4., 3.), ('fold',), ('fold',)),
        }
        for label, (lo, hi, touching, contained) in cases.items():
            with self.subTest(case=label):
                volume = SelectionVolume(lo, hi)
                self.assertEqual(tuple(targets.match(volume, crossing=True)), touching)
                self.assertEqual(tuple(targets.match(volume, crossing=False)), contained)

    def test_rotated_volume_uses_new_local_native_bounds_not_prior_frame_projection(self):
        plate = face([(0., 0., 0.), (8., 0., 0.), (8., 2., 0.), (0., 2., 0.)])
        long_axis = (.6, .8, 0.)
        plane = cad.Plane(origin=(6, 8, 5), x_dir=long_axis, z_dir=(0., 0., 1.))
        moved = SurfaceBody(plane.from_local_coords(plate.face))
        targets = NativeSurfaceVolumeTargets([SurfaceDisplaySource('plate', moved, None, None)])
        volume = SelectionVolume((0., 0., -.2), (8., 2., .2), frame=plane)
        self.assertEqual(tuple(targets.match(volume, crossing=False)), ('plate',))
        flipped = cad.Plane(origin=(6, 8, 5), x_dir=(-.8, .6, 0.), z_dir=(0., 0., 1.))
        other = SelectionVolume((0., 0., -.2), (8., 2., .2), frame=flipped)
        self.assertFalse(tuple(targets.match(other, crossing=False)))
        self.assertEqual(tuple(targets.match(other, crossing=True)), ('plate',))
        self.assertEqual(tuple(targets.match(volume, crossing=False)), ('plate',))


class SurfaceVolumeCommandTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        plotter = self.plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = plotter
        self.manager = manager = owner.action_manager = ActionManager(plotter)
        self.scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        self.browser = owner.model_browser = ModelBrowser(owner.window)
        owner.window.setCentralWidget(self.browser)
        self.browser.surface_body_visibility_requested.connect(owner.set_surface_body_visibility)
        self.browser.refresh(manager)
        owner.report_status = Mock()
        owner.panel_inputs = SimpleNamespace(active_dialog=None)
        owner.selection_sets = SelectionSets(owner)
        self.graph, self.panels = model()
        self.shell = sew(*self.panels[:2])
        self.ucs = Feature.create('Rotated coordinates', 'datum_plane', {
            'method': USER_FRAME, 'references': [{'kind': 'coordinates', 'point': [0., 0., 0.]}],
            'angles': [0., 0., 53.13], 'offsets': [5., 6., 1.]})
        self.graph = self.graph.inserting(len(self.graph.features), [self.shell, self.ucs])
        manager.install_parametric_graph(self.graph, record=False, allow_empty=True)
        owner.sync_surface_bodies()
        self.browser.refresh(manager)
        self.owner.documents = SimpleNamespace(current=object(), refresh=Mock())
        self.addCleanup(self.browser.close)

    def item(self, identity):
        return self.browser.item_for_object_key(('surface_body', identity))

    def show(self, *identities):
        allowed = set(identities)
        for key in (self.shell.id, *(panel.id for panel in self.panels)):
            self.item(key).setCheckState(0, QtCore.Qt.Checked if key in allowed else QtCore.Qt.Unchecked)

    def choose(self, lo, hi, *, crossing=True, action=True, after=None, kind='surface_body'):
        results = []
        def interact(dialog):
            select_settings(dialog, kind, lo, hi, crossing=crossing)
            self.assertEqual(dialog.kind.currentData(), kind)
            if action:
                self.assertFalse(dialog.preview.GetPickable())
                self.assertFalse(dialog.preview.GetUseBounds())
                dialog.accept()
            else:
                dialog.reject()
            results.append((dialog.matches, dialog.message.text(), dialog.preview))
            if after is not None:
                after(dialog)
            return dialog.result()
        self.owner.panel_inputs.exec_dialog = interact
        select_boundary_command(self.owner)
        matches, message, preview = results[0]
        self.assertNotIn(preview, self.plotter.actors.values())
        return matches, message

    def test_surface_only_model_confirm_is_browser_selection_that_ribbon_reads(self):
        self.show(self.shell.id)
        self.assertIsNone(self.manager.current_part)
        self.assertFalse(self.scene.actors[self.shell.id].GetPickable())
        self.browser.groups['Surface Bodies'].setExpanded(False)
        lower, upper = (2.9, 1., 1.), (3.1, 2., 2.)
        self.assertEqual(self.choose(lower, upper, crossing=False)[0], ())
        self.assertEqual(self.choose(lower, upper)[0], (self.shell.id,))
        key = 'surface_body', self.shell.id
        self.assertEqual(self.manager.project_selection.keys(), {key})
        self.assertTrue(self.browser.groups['Surface Bodies'].isExpanded())
        self.assertEqual(self.browser.selectedItems(), [self.item(self.shell.id)])
        chosen = self.manager.project_selection.outlines[key]
        self.assertFalse(chosen.GetPickable())
        self.assertFalse(chosen.GetUseBounds())
        self.assertEqual(chosen.GetMapper().GetInput(), self.scene.actors[self.shell.id].GetMapper().GetInput())
        with patch.object(self.owner, 'inspect_open_shell', return_value=True) as inspect:
            self.assertTrue(_invoke(self.owner, 'inspect_open_shell', 'positional'))
            inspect.assert_called_once_with(self.shell.id)
        self.choose(lower, upper, action=False)
        self.assertEqual(self.manager.project_selection.keys(), {key})
        self.assertFalse(self.manager.graph_undo)

    def test_box_matches_multiple_visible_sources_in_timeline_order_without_waking_hidden_body(self):
        a, b, hidden = self.panels
        self.show(a.id, b.id, self.shell.id)
        expected = a.id, b.id, self.shell.id
        self.assertEqual(self.choose((-.5, -.5, -.5), (5, 6, 4), crossing=False)[0], expected)
        self.assertEqual(set(self.browser.selectedItems()), {self.item(key) for key in expected})
        self.assertFalse(self.scene.actors[hidden.id].GetVisibility())
        self.assertFalse(any(self.scene.actors[key].GetPickable() for key in expected))
        self.manager.clear_scene_selection()
        self.assertFalse(self.manager.project_selection.keys())

    def test_visibility_change_or_replaced_actor_prevents_confirmed_result_from_reaching_tree(self):
        a, b, hidden = self.panels
        self.show(a.id, b.id)
        self.owner.select_project_objects([('surface_body', a.id)])
        bounds = (2.9, 1., 1.), (3.1, 2., 2.)
        self.choose(*bounds, after=lambda dialog: self.item(b.id).setCheckState(0, QtCore.Qt.Unchecked))
        self.owner.report_status.assert_called_with('The visible surfaces changed. Reopen Select by Boundary.')
        self.assertEqual(self.manager.project_selection.keys(), {('surface_body', a.id)})
        self.show(a.id, b.id)
        def replace_display(_dialog):
            name = self.scene.prefix + b.id
            previous = self.scene.actors[b.id]
            # Same triangles and name are insufficient: this is another rendered source.
            self.plotter.add_mesh(pv.wrap(previous.GetMapper().GetInput()).copy(), name=name,
                                  pickable=False, reset_camera=False, render=False)
        self.choose(*bounds, after=replace_display)
        self.owner.report_status.assert_called_with('The visible surfaces changed. Reopen Select by Boundary.')
        self.assertEqual(self.manager.project_selection.keys(), {('surface_body', a.id)})

    def test_surface_identity_via_view_setting_roundtrip_and_selection_set_resolves_after_rename(self):
        a, b, _ = self.panels
        self.show(a.id, b.id)
        self.choose((-.5, -.5, -.5), (4., 5., 4.))
        self.owner.panel_inputs.getText = Mock(return_value=('Working surfaces', True))
        sets = self.owner.selection_sets
        sets.save_selected()
        expected = {('surface_body', a.id), ('surface_body', b.id)}
        self.assertEqual({tuple(key) for key in sets.sets['Working surfaces']}, expected)
        renamed = self.graph.replacing(replace(a, name='Changed after selection set'))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'working.fcad'
            save_snapshot(path, None, [], [], feature_graph=renamed,
                          view={'sets': sets.sets, 'hidden_surface_bodies': sorted(self.scene.hidden)})
            _, _, _, reopened, view = load_snapshot(path, include_view=True, include_feature_graph=True)
        self.assertEqual(view['sets'], sets.sets)
        self.manager.install_parametric_graph(reopened, allow_empty=True)
        self.owner.sync_surface_bodies()
        self.browser.refresh(self.manager)
        sets.sets = view['sets']
        sets.select('Working surfaces')
        self.assertEqual(self.item(a.id).text(0), 'Changed after selection set')
        self.assertEqual(self.manager.project_selection.keys(), expected)
        self.item(b.id).setCheckState(0, QtCore.Qt.Unchecked)
        sets.select('Working surfaces')
        self.assertEqual(self.manager.project_selection.keys(), {('surface_body', a.id)})
        self.owner.report_status.assert_called_with('1 saved objects are unavailable in this model.')

    def test_timeline_roll_back_hides_selected_surface_overlay_without_changing_tree_or_scene_actor(self):
        self.show(self.shell.id)
        self.owner.select_project_objects([('surface_body', self.shell.id)])
        key = 'surface_body', self.shell.id
        highlight = self.manager.project_selection.outlines[key]
        original = self.scene.actors[self.shell.id]
        preview = TimelinePreview(self.manager, surfaces=self.scene)
        try:
            preview.show(1)
            self.assertFalse(original.GetVisibility())
            self.assertFalse(highlight.GetVisibility())
            self.assertEqual(self.manager.project_selection.keys(), {key})
        finally:
            preview.close()
        self.assertIs(self.scene.actors[self.shell.id], original)
        self.assertTrue(highlight.GetVisibility())
        self.assertEqual(self.manager.project_selection.keys(), {key})

    def test_fit_box_includes_native_surface_bounds_when_there_are_no_solids_or_sketch_actors(self):
        self.show(self.shell.id)
        def interact(dialog):
            self.assertGreaterEqual(dialog.frame.findData(self.ucs.id), 0)
            dialog.frame.setCurrentIndex(dialog.frame.findData(self.ucs.id))
            dialog.fit.click()
            volume = dialog.volume()
            surface = self.graph.results[self.shell.id].shell
            self.assertTrue(all(volume.includes(tuple(vertex.center())) for vertex in surface.vertices()))
            self.assertEqual(dialog.preview.GetMapper().GetInput().GetNumberOfLines(), 12)
            dialog.reject()
            return dialog.result()
        self.owner.panel_inputs.exec_dialog = interact
        select_boundary_command(self.owner)
        self.assertFalse(self.manager.project_selection.keys())

    def shell_topology(self):
        return OpenShellTopology(self.scene.selection_source(self.graph, self.shell.id))

    def test_exact_shell_region_maps_seam_to_either_traced_native_face(self):
        self.show(self.shell.id)
        topology = self.shell_topology()
        seam, = topology.seams
        free = set(range(len(topology.edges))) - {seam}
        self.assertEqual(len(free), 6)
        indices = [topology.face_sources.index(step.id) for step in self.panels[:2]]
        self.assertEqual(set(indices), {0, 1})
        original = self.graph.results[self.shell.id]
        before = _brep(original.shell)
        for i in indices:
            with self.subTest(face=i):
                region = topology.region(i, {seam})
                self.assertEqual(region.faces, {i})
                self.assertEqual(region.edges, {seam})
                self.assertEqual(region.source_face_ids, (topology.face_sources[i],))
                result = topology.mesh_for(region.faces)
                self.assertEqual(set(result.cell_data['face_id']), {i})
                self.assertGreater(result.n_cells, 0)
        for invalid in (free, set(), free | {seam}):
            with self.subTest(edges=invalid), self.assertRaisesRegex(ValueError, 'shared edge'):
                topology.region(indices[0], invalid)
        with self.assertRaisesRegex(ValueError, 'seeds the region'):
            topology.region(-1, {seam})
        self.assertEqual(_brep(original.shell), before)

    def test_shell_face_barriers_use_native_seams_and_keep_source_bookmarks(self):
        self.show(self.shell.id)
        topology = self.shell_topology()
        seam, = topology.seams
        for inside, outside in ((0, 1), (1, 0)):
            with self.subTest(seed=inside):
                region = topology.region_from_faces(inside, {outside})
                self.assertEqual(region.faces, {inside})
                self.assertEqual(region.edges, {seam})
                self.assertEqual(region.source_face_ids, (topology.face_sources[inside],))
                self.assertEqual(topology.restore(topology.bookmark(region)), region)
                self.assertEqual(topology.region(inside, {seam}), region)
        for faces in (set(), {0}, {0, 1}):
            with self.subTest(barriers=faces), self.assertRaisesRegex(ValueError, 'different boundary face'):
                topology.region_from_faces(0, faces)
        with self.assertRaisesRegex(ValueError, 'visible shell'):
            topology.region_from_faces(0, {2})
        with self.assertRaisesRegex(ValueError, 'seeds the region'):
            topology.region_from_faces(2, {0})

    def test_shell_face_dialog_keeps_independent_drafts_and_commits_reviewed_faces(self):
        self.show(self.shell.id)
        graph, manager = self.graph, self.manager
        self.owner.select_project_objects([('surface_body', self.shell.id)])

        def inspect(dialog):
            face, barrier = 0, 1
            seam, = dialog.topology.seams
            dialog.seed.setCurrentIndex(dialog.seed.findData(face))
            dialog.edge_rows[seam].setCheckState(QtCore.Qt.Checked)
            self.assertTrue(dialog.ok.isEnabled())
            dialog.boundary_kind.setCurrentIndex(dialog.boundary_kind.findData('faces'))
            self.assertFalse(dialog.ok.isEnabled())
            self.assertTrue(dialog.edge_list.isHidden())
            self.assertFalse(dialog.face_list.isHidden())
            if dialog.pick is None:
                dialog.boundaries.button.click()
            with patch.object(dialog.picker, 'face_at_pointer', return_value=face):
                dialog.scene_click()
            self.assertEqual(dialog.barriers, set())
            with patch.object(dialog.picker, 'face_at_pointer', return_value=barrier):
                dialog.scene_click()
            self.assertEqual(dialog.region.faces, {face})
            self.assertEqual(dialog.region.edges, {seam})
            self.assertTrue(dialog.ok.isEnabled())
            self.assertTrue(all(not actor.GetPickable() for actor in dialog.actors))
            self.assertIsNone(manager.project_selection.shell_region())
            count = len(dialog.actors)
            dialog.preview.setChecked(False)
            self.assertEqual(len(dialog.actors), count - 1)
            self.assertTrue(dialog.ok.isEnabled())
            dialog.boundaries.clear_button.click()
            self.assertFalse(dialog.ok.isEnabled())
            self.assertEqual(dialog.edges, {seam})
            self.assertEqual(dialog.seed.currentData(), face)
            dialog.boundary_kind.setCurrentIndex(dialog.boundary_kind.findData('edges'))
            self.assertTrue(dialog.ok.isEnabled())
            dialog.boundary_kind.setCurrentIndex(dialog.boundary_kind.findData('faces'))
            dialog.face_rows[barrier].setCheckState(QtCore.Qt.Checked)
            dialog.accept()
            return dialog.result()

        with patch.object(ShellSeedBoundaryDialog, 'exec', inspect):
            self.assertTrue(select_seed_boundary(self.owner))
        region = manager.project_selection.shell_region(self.shell.id)
        self.assertEqual(region.faces, {0})
        self.assertEqual(region.source_face_ids, (self.shell_topology().face_sources[0],))
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        self.assertFalse(manager.interaction_locked)
        self.assertIsNone(manager.operation_scene_click)

    def test_browser_selects_middle_of_three_native_loft_spans_without_offering_unstitch(self):
        from UI.model.ruled_surface_loft import RULED_LOFT_KIND, prepare_ruled_loft
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        from test_surface_path_extensions import _profiles

        graph, sections, picks = _profiles(curved=True)
        step = Feature.create('Reviewed loft', RULED_LOFT_KIND, prepare_ruled_loft(picks, graph.results), sections[0].id)
        graph = graph.inserting(len(graph.features), [step])
        self.assertIsNot(self.manager.install_parametric_graph(graph, allow_empty=True, record=False), False)
        self.owner.sync_surface_bodies()
        self.browser.refresh(self.manager)
        row = self.item(step.id)
        menu = self.browser._object_menu(row)
        self.addCleanup(dispose_viewport_test_widget, menu)
        actions = {action.text(): action for action in menu.actions()}
        self.assertIn('Select Shell Region…', actions)
        self.assertNotIn('Unstitch Faces as Copies…', actions)
        self.browser.command_requested.connect(self.owner.run_browser_command)
        selected = self.manager.project_selection

        def inspect(dialog):
            topology = dialog.topology
            keys = graph.results[step.id].region_face_ids
            low, middle, high = map(topology.face_sources.index, keys)
            dialog.seed.setCurrentIndex(dialog.seed.findData(middle))
            self.assertEqual(dialog.seed.currentText(), 'Loft span 2')
            dialog.boundary_kind.setCurrentIndex(dialog.boundary_kind.findData('faces'))
            dialog.face_rows[low].setCheckState(QtCore.Qt.Checked)
            self.assertEqual(set(dialog.region.source_face_ids), set(keys[1:]))
            dialog.face_rows[high].setCheckState(QtCore.Qt.Checked)
            self.assertEqual(dialog.region.source_face_ids, (keys[1],))
            self.assertEqual(dialog.region.edges, topology.seams)
            self.assertIsNone(selected.shell_region())
            dialog.accept()
            return dialog.result()

        with patch.object(ShellSeedBoundaryDialog, 'exec', inspect):
            actions['Select Shell Region…'].trigger()
        self.assertEqual(selected.shell_region(step.id).source_face_ids, (graph.results[step.id].region_face_ids[1],))
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)
        self.assertFalse(self.manager.interaction_locked)
        self.owner.report_status.assert_called_with('Selected 1 ruled loft face(s).')

    def test_browser_selects_issued_extrusion_spans_and_labels_them_separately(self):
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        from test_surface_extrude_chain import design

        graph, _, step = design()
        graph = graph.inserting(len(graph.features), [step])
        self.assertIsNot(self.manager.install_parametric_graph(graph, allow_empty=True, record=False), False)
        self.owner.sync_surface_bodies()
        self.browser.refresh(self.manager)
        menu = self.browser._object_menu(self.item(step.id))
        self.addCleanup(dispose_viewport_test_widget, menu)
        actions = {action.text(): action for action in menu.actions()}
        self.assertIn('Select Shell Region…', actions)
        self.assertIn('Edit Extrude Surface…', actions)
        self.assertNotIn('Unstitch Faces as Copies…', actions)
        self.browser.command_requested.connect(self.owner.run_browser_command)

        def inspect(dialog):
            keys = graph.results[step.id].region_face_ids
            low, center, high = map(dialog.topology.face_sources.index, keys)
            dialog.seed.setCurrentIndex(dialog.seed.findData(center))
            self.assertEqual(dialog.seed.currentText(), 'Extrusion span 2')
            dialog.boundary_kind.setCurrentIndex(dialog.boundary_kind.findData('faces'))
            dialog.face_rows[low].setCheckState(QtCore.Qt.Checked)
            dialog.face_rows[high].setCheckState(QtCore.Qt.Checked)
            self.assertEqual(dialog.region.source_face_ids, (keys[1],))
            dialog.accept()
            return dialog.result()

        with patch.object(ShellSeedBoundaryDialog, 'exec', inspect):
            actions['Select Shell Region…'].trigger()
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertEqual(len(self.manager.project_selection.shell_region(step.id).faces), 1)
        self.assertFalse(self.manager.graph_undo)
        self.assertFalse(self.manager.interaction_locked)
        self.owner.report_status.assert_called_with('Selected 1 extruded shell face(s).')

    def test_extruded_shell_region_prefills_non_destructive_span_extraction_with_one_undo(self):
        from UI.model.surface_body import EXTRACT_GENERATED_SPAN_KIND
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        from test_surface_extrude_chain import design

        graph, _, step = design()
        graph = graph.inserting(len(graph.features), [step])
        self.assertIsNot(self.manager.install_parametric_graph(graph, allow_empty=True, record=False), False)
        self.owner.sync_surface_bodies()
        self.browser.refresh(self.manager)
        source = self.scene.selection_source(graph, step.id)
        topology = OpenShellTopology(source)
        keys = graph.results[step.id].region_face_ids
        a, center, b = map(topology.face_sources.index, keys)
        region = topology.region_from_faces(center, {a, b})
        self.assertTrue(self.manager.project_selection.select_shell_region(region, topology))
        menu = self.browser._object_menu(self.item(step.id))
        self.addCleanup(dispose_viewport_test_widget, menu)
        actions = {action.text(): action for action in menu.actions()}
        self.assertNotIn('Unstitch Faces as Copies…', actions)
        self.assertIn('Extract Shell Spans as Copies…', actions)
        self.browser.command_requested.connect(self.owner.run_browser_command)

        def copy(dialog):
            self.assertEqual(dialog.windowTitle(), 'Extract Shell Spans as Copies')
            self.assertEqual([box.isChecked() for box in dialog.faces], [False, True, False])
            overlays = [actor for name, actor in self.manager.plotter.actors.items()
                        if name.startswith('generated-span-preview-')]
            self.assertEqual(len(overlays), 1)
            self.assertFalse(overlays[0].GetPickable())
            self.assertFalse(overlays[0].GetUseBounds())
            dialog.faces[0].setChecked(True)
            self.assertFalse(self.manager.graph_undo)
            dialog.accept()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            return dialog.result()

        with patch.object(UnstitchSurfaceDialog, 'exec', copy):
            actions['Extract Shell Spans as Copies…'].trigger()
        installed = self.manager.parametric_graph
        copies = installed.features[-2:]
        self.assertEqual([clone.kind for clone in copies], [EXTRACT_GENERATED_SPAN_KIND] * 2)
        self.assertEqual([clone.parameters['span'] for clone in copies], list(keys[:2]))
        self.assertIs(installed.results[step.id], graph.results[step.id])
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertFalse(any(name.startswith('generated-span-preview-') for name in self.manager.plotter.actors))
        self.assertTrue(self.manager.undo_solid())
        self.assertTrue(all(clone.id not in self.manager.parametric_graph.results for clone in copies))
        self.assertIn(step.id, self.manager.parametric_graph.results)

    def test_closed_extrusion_shell_thicken_menu_reviews_symmetric_solid_and_edits(self):
        from UI.main.axial_surface_wall import AxialSurfaceWallDialog
        from UI.model.axial_surface_wall import AXIAL_WALL_KIND
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        from test_surface_extrude_chain import design

        graph, _, step = design(closed=True)
        graph = graph.inserting(len(graph.features), [step])
        self.assertIsNot(self.manager.install_parametric_graph(graph, allow_empty=True, record=False), False)
        self.owner.sync_surface_bodies()
        self.browser.refresh(self.manager)
        menu = self.browser._object_menu(self.item(step.id))
        self.addCleanup(dispose_viewport_test_widget, menu)
        actions = {action.text(): action for action in menu.actions()}
        self.assertIn('Thicken Extruded Shell…', actions)
        self.browser.command_requested.connect(self.owner.run_browser_command)

        def apply(dialog):
            dialog.distance.setText('.5')
            dialog.side.setCurrentIndex(dialog.side.findData('symmetric'))
            dialog.preview_button.click()
            self.assertTrue(dialog.preview_button.isChecked(), dialog.message.text())
            actors = [a for name, a in self.manager.plotter.actors.items() if name.startswith('axial-shell-wall-preview-')]
            self.assertEqual(len(actors), 1)
            self.assertFalse(actors[0].GetPickable())
            self.assertFalse(actors[0].GetUseBounds())
            self.assertIs(self.manager.parametric_graph, graph)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(AxialSurfaceWallDialog, 'exec', apply):
            actions['Thicken Extruded Shell…'].trigger()
        built = self.manager.parametric_graph
        wall = built.features[-1]
        self.assertEqual(wall.kind, AXIAL_WALL_KIND)
        self.assertAlmostEqual(built.latest_solid.volume, 50., places=6)
        self.assertIs(built.results[step.id], graph.results[step.id])

        def edit(dialog):
            self.assertEqual(dialog.side.currentData(), 'symmetric')
            dialog.side.setCurrentIndex(dialog.side.findData('inward'))
            dialog.distance.setText('.5')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(AxialSurfaceWallDialog, 'exec', edit):
            self.assertTrue(self.owner.timeline_feature_editor(wall, built)())
        self.assertAlmostEqual(self.manager.parametric_graph.latest_solid.volume, 45., places=6)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.parametric_graph.latest_solid.volume, 50., places=6)
        self.assertTrue(self.manager.undo_solid())
        self.assertIsNone(self.manager.parametric_graph.latest_solid)

    def test_open_extruded_shell_thicken_uses_chain_sides_and_can_cancel_without_new_body(self):
        from UI.main.axial_surface_wall import AxialSurfaceWallDialog
        from UI.model.axial_open_wall import OPEN_AXIAL_WALL_MODE
        from test_axial_surface_wall import open_axial_graph
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        graph, step = open_axial_graph()
        self.assertIsNot(self.manager.install_parametric_graph(graph, allow_empty=True, record=False), False)
        self.owner.sync_surface_bodies()
        self.browser.refresh(self.manager)
        menu = self.browser._object_menu(self.item(step.id))
        self.addCleanup(dispose_viewport_test_widget, menu)
        action = next(action for action in menu.actions() if action.text() == 'Thicken Extruded Shell…')
        self.browser.command_requested.connect(self.owner.run_browser_command)

        def inspect(dialog, commit):
            self.assertEqual([dialog.side.itemText(i) for i in range(dialog.side.count())],
                             ['Right of chain', 'Left of chain', 'Symmetric'])
            dialog.side.setCurrentIndex(dialog.side.findData('inward'))
            dialog.distance.setText('.5')
            dialog.preview_button.click()
            self.assertTrue(dialog.preview_button.isChecked(), dialog.message.text())
            self.assertIs(self.manager.parametric_graph, graph)
            if commit:
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            else:
                dialog.reject()
            return dialog.result()

        with patch.object(AxialSurfaceWallDialog, 'exec', lambda dialog: inspect(dialog, False)):
            action.trigger()
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)
        self.assertFalse(any(name.startswith('axial-shell-wall-preview-') for name in self.manager.plotter.actors))
        with patch.object(AxialSurfaceWallDialog, 'exec', lambda dialog: inspect(dialog, True)):
            action.trigger()
        final = self.manager.parametric_graph
        self.assertEqual(final.features[-1].parameters['section'], OPEN_AXIAL_WALL_MODE)
        self.assertAlmostEqual(final.latest_solid.volume, 4.75 * 5., places=6)
        self.assertTrue(self.manager.undo_solid())
        self.assertIsNone(self.manager.parametric_graph.latest_solid)

    def test_axial_shell_range_reviews_both_rims_invalidates_and_can_edit_with_undo(self):
        from UI.main.axial_surface_range import AxialSurfaceRangeDialog
        from UI.model.axial_surface_range import AXIAL_SURFACE_RANGE_KIND
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        from test_surface_extrude_chain import design
        from test_surface_extrude_extent import end_stations

        graph, sketch, step = design(closed=True)
        graph = graph.inserting(len(graph.features), [step])
        self.assertIsNot(self.manager.install_parametric_graph(graph, allow_empty=True, record=False), False)
        self.owner.sync_surface_bodies()
        self.browser.refresh(self.manager)
        menu = self.browser._object_menu(self.item(step.id))
        self.addCleanup(dispose_viewport_test_widget, menu)
        action = next(action for action in menu.actions() if action.text() == 'Adjust Extruded Shell Rims…')
        self.browser.command_requested.connect(self.owner.run_browser_command)

        def review(dialog):
            dialog.distance.setText('-3')
            dialog.end.setText('-3')
            dialog.preview_button.click()
            self.assertIn('remain in order', dialog.message.text())
            self.assertIsNone(dialog.preview.actor)
            dialog.distance.setText('2')
            dialog.end.setText('-1')
            dialog.preview_button.click()
            self.assertTrue(dialog.preview_button.isChecked(), dialog.message.text())
            self.assertIsNotNone(dialog.preview.actor)
            self.assertFalse(dialog.preview.actor.GetPickable())
            dialog.end.setText('1')
            self.assertIsNone(dialog.preview.actor)
            self.assertIsNone(dialog.candidate)
            self.assertIs(self.manager.parametric_graph, graph)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(AxialSurfaceRangeDialog, 'exec', review):
            action.trigger()
        installed = self.manager.parametric_graph
        adjusted = installed.features[-1]
        self.assertEqual(adjusted.kind, AXIAL_SURFACE_RANGE_KIND)
        self.assertEqual(end_stations(installed.results[adjusted.id].shell, installed.results[sketch.id]), [-6., 2.])
        self.assertIs(installed.results[step.id], graph.results[step.id])
        def edit(dialog):
            self.assertEqual(dialog.distance.text(), '2')
            self.assertEqual(dialog.end.text(), '1')
            dialog.end.setText('-1')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(AxialSurfaceRangeDialog, 'exec', edit):
            self.assertTrue(self.owner.timeline_feature_editor(adjusted, installed)())
        edited = self.manager.parametric_graph
        self.assertEqual(end_stations(edited.results[adjusted.id].shell, edited.results[sketch.id]), [-4., 2.])
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), installed.to_data())

    def test_shell_wall_cut_requires_explicit_body_and_previews_only_removed_volume(self):
        from UI.main.axial_surface_wall import AxialSurfaceWallDialog
        from test_axial_wall_boolean import wall_stock
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        graph, shell, stock, _ = wall_stock()
        self.assertIsNot(self.manager.install_parametric_graph(graph, allow_empty=True, record=False), False)
        self.owner.sync_surface_bodies()
        self.browser.refresh(self.manager)
        menu = self.browser._object_menu(self.item(shell.id))
        self.addCleanup(dispose_viewport_test_widget, menu)
        action = next(action for action in menu.actions() if action.text() == 'Thicken Extruded Shell…')
        self.browser.command_requested.connect(self.owner.run_browser_command)
        options = graph.body_names[stock.id]

        def pick(dialog):
            self.assertFalse(dialog.layout().isRowVisible(dialog.target))
            dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
            self.assertTrue(dialog.layout().isRowVisible(dialog.target))
            self.assertIsNone(dialog.target.currentData())
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIn('one named solid', dialog.message.text())
            dialog.distance.setText('.5')
            dialog.target.setCurrentIndex(dialog.target.findData(options[1]))
            dialog.preview_button.click()
            self.assertIn('positive volume', dialog.message.text())
            dialog.target.setCurrentIndex(dialog.target.findData(options[0]))
            dialog.preview_button.click()
            self.assertTrue(dialog.preview_button.isChecked(), dialog.message.text())
            actor, = [value for name, value in self.manager.plotter.actors.items()
                      if name.startswith('axial-shell-wall-preview-')]
            xmin, xmax, ymin, ymax, zmin, zmax = actor.GetBounds()
            self.assertAlmostEqual(xmax - xmin, 4., places=5)
            self.assertAlmostEqual(ymax - ymin, .5, places=5)
            self.assertAlmostEqual(zmax - zmin, 3., places=5)
            self.assertIs(self.manager.parametric_graph, graph)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(AxialSurfaceWallDialog, 'exec', pick):
            action.trigger()
        built = self.manager.parametric_graph
        self.assertEqual(built.features[-1].parameters['target_body'], options[0])
        self.assertAlmostEqual(built.latest_solid.solids()[0].volume, 26., places=6)
        self.assertTrue(built.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.parametric_graph.latest_solid.solids()[0].volume, 32., places=6)

    def test_axial_shell_offset_menu_previews_copy_and_reopens_signed_edit(self):
        from UI.main.axial_surface_range import AxialSurfaceOffsetDialog
        from UI.model.axial_surface_offset import AXIAL_SURFACE_OFFSET_KIND
        from test_axial_surface_wall import concave_axial_graph
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        graph, _, step = concave_axial_graph()
        self.assertIsNot(self.manager.install_parametric_graph(graph, allow_empty=True, record=False), False)
        self.owner.sync_surface_bodies()
        self.browser.refresh(self.manager)
        menu = self.browser._object_menu(self.item(step.id))
        self.addCleanup(dispose_viewport_test_widget, menu)
        action = next(action for action in menu.actions() if action.text() == 'Offset Extruded Shell…')
        self.browser.command_requested.connect(self.owner.run_browser_command)
        def stage(dialog):
            dialog.distance.setText('0')
            dialog.preview_button.click()
            self.assertTrue(dialog.preview_button.isChecked(), dialog.message.text())
            self.assertIsNotNone(dialog.preview.actor)
            self.assertIs(self.manager.parametric_graph, graph)
            dialog.distance.setText('.5')
            self.assertIsNone(dialog.preview.actor)
            self.assertIsNone(dialog.candidate)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(AxialSurfaceOffsetDialog, 'exec', stage):
            action.trigger()
        built = self.manager.parametric_graph
        feature = built.features[-1]
        self.assertEqual(feature.kind, AXIAL_SURFACE_OFFSET_KIND)
        self.assertAlmostEqual(built.results[feature.id].shell.area, 180., places=6)
        self.assertIs(built.results[step.id], graph.results[step.id])
        def edit(dialog):
            dialog.distance.setText('-.5')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(AxialSurfaceOffsetDialog, 'exec', edit):
            self.assertTrue(self.owner.timeline_feature_editor(feature, built)())
        self.assertAlmostEqual(self.manager.parametric_graph.results[feature.id].shell.area, 140., places=6)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.parametric_graph.results[feature.id].shell.area, 180., places=6)

    def test_shell_region_refuses_stale_or_incomplete_tessellation_provenance(self):
        self.show(self.shell.id)
        topology = self.shell_topology()
        source = self.scene.selection_source(self.graph, self.shell.id)
        self.assertTrue(topology.current(source))
        values = pv.wrap(source.mesh).cell_data['face_id']
        old = values.copy()
        try:
            values[:] = 0
            values.VTKObject.Modified()
            source.mesh.Modified()
            self.assertFalse(topology.current(self.scene.selection_source(self.graph, self.shell.id)))
            with self.assertRaisesRegex(ValueError, 'absent from the displayed face map'):
                self.shell_topology()
        finally:
            values[:] = old
        rebuilt = self.shell_topology()
        self.assertNotEqual(rebuilt.source.mesh_time, source.mesh_time)
        self.assertFalse(source.corresponds(rebuilt.source))

    def test_clip_aware_canvas_pick_does_not_tunnel_through_opaque_solid(self):
        self.show(self.shell.id)
        self.plotter.show(auto_close=False)
        camera = self.plotter.camera
        camera.SetPosition(1.5, 2., 18.)
        camera.SetFocalPoint(1.5, 2., 0.)
        camera.SetViewUp(0, 1, 0)
        camera.SetParallelProjection(True)
        camera.SetParallelScale(3.2)
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        foot = self.panels[0].id
        top = self.shell_topology()
        foot_index = top.face_sources.index(foot)
        source_actor = self.scene.actors[self.shell.id]

        def position(x, y, z):
            renderer = self.plotter.renderer
            renderer.SetWorldPoint(x, y, z, 1.)
            renderer.WorldToDisplay()
            self.plotter.iren.interactor.SetEventPosition(*tuple(map(round, renderer.GetDisplayPoint()[:2])))

        def live(dialog):
            self.assertTrue(self.manager.interaction_locked)
            self.assertFalse(source_actor.GetPickable())
            blocker = self.plotter.add_mesh(b123d_to_pro_mesh(cad.Pos(1., 2., 2.) * cad.Box(1.5, 2, 1.)),
                                            name='main_part', pickable=False, reset_camera=False, render=False)
            try:
                position(1., 2., 0.)
                self.manager._on_click()
                self.assertIsNone(dialog.seed.currentData())
                self.assertFalse(source_actor.GetPickable())
                self.assertFalse(blocker.GetPickable())
                blocker.GetProperty().SetOpacity(.45)
                self.manager._on_click()
                self.assertEqual(dialog.seed.currentData(), foot_index)
                self.assertEqual(dialog.pick, 'edges')
                # A position on the open lower rim is not an allowed stop.
                position(.15, .12, 0.)
                self.manager._on_click()
                self.assertFalse(dialog.edges)
                position(2.94, 2., 0.)
                self.manager._on_click()
                self.assertEqual(dialog.edges, top.seams)
                self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
                self.assertFalse(any(actor.GetPickable() for actor in dialog.actors))
                dialog.preview.click()
                self.assertEqual(len(dialog.actors), 2)
                dialog.preview.click()
                self.assertEqual(len(dialog.actors), 3)
                dialog.accept()
                return dialog.result()
            finally:
                self.plotter.remove_actor(blocker, render=False)
        self.owner.select_project_objects([('surface_body', self.shell.id)])
        with patch.object(ShellSeedBoundaryDialog, 'exec', live):
            self.assertTrue(select_seed_boundary(self.owner))
        self.assertFalse(self.manager.interaction_locked)
        self.assertIsNone(self.manager.operation_scene_click)
        self.assertFalse(source_actor.GetPickable())
        result = self.manager.project_selection.shell_region(self.shell.id)
        self.assertEqual(result.source_face_ids, (foot,))
        self.assertEqual(result.faces, {foot_index})
        self.assertTrue(self.item(self.shell.id).isSelected())
        self.assertEqual(set(self.manager.project_selection.outlines), {('surface_body', self.shell.id)})
        self.assertEqual(self.manager.selected_face_ids, set())
        self.assertFalse(self.manager.graph_undo)

    def test_review_cancellation_or_model_switch_preserves_original_region_and_does_not_create_faces(self):
        self.show(self.shell.id, self.panels[0].id)
        a = self.panels[0].id
        top = self.shell_topology()
        self.owner.select_project_objects([('surface_body', a)])
        previous = self.manager.project_selection.outlines['surface_body', a]

        def perform(dialog, *, accept, switch=False):
            index = top.face_sources.index(a)
            dialog.seed.setCurrentIndex(dialog.seed.findData(index))
            seam, = top.seams
            dialog.edge_rows[seam].setCheckState(QtCore.Qt.Checked)
            self.assertTrue(dialog.ok.isEnabled())
            dialog.boundaries.clear_button.click()
            self.assertFalse(dialog.ok.isEnabled())
            self.assertEqual(dialog.edges, set())
            dialog.edge_rows[seam].setCheckState(QtCore.Qt.Checked)
            self.assertTrue(dialog.ok.isEnabled())
            if accept:
                dialog.accept()
            else:
                dialog.reject()
            if switch:
                self.owner.documents.current = object()
            return dialog.result()
        with patch.object(ShellSeedBoundaryDialog, 'exec', lambda d: perform(d, accept=False)):
            self.assertFalse(select_shell_region(self.owner, self.shell.id))
        self.assertIs(self.manager.project_selection.outlines['surface_body', a], previous)
        with patch.object(ShellSeedBoundaryDialog, 'exec', lambda d: perform(d, accept=True, switch=True)):
            self.assertFalse(select_shell_region(self.owner, self.shell.id))
        self.assertIs(self.manager.project_selection.outlines['surface_body', a], previous)
        self.assertIsNone(self.manager.project_selection.shell_region())
        self.assertFalse(self.manager.graph_undo)
        self.assertIs(self.manager.parametric_graph, self.graph)

    def test_unstitch_prefills_exact_region_face_and_commit_copies_only_it_with_one_undo(self):
        self.show(self.shell.id)
        top = self.shell_topology()
        a, b = [item.id for item in self.panels[:2]]
        initial = top.region(top.face_sources.index(b), top.seams)
        self.assertTrue(self.manager.project_selection.select_shell_region(initial, top))
        self.browser.sync_scene_selection()
        self.assertTrue(self.item(self.shell.id).isSelected())
        before = _brep(self.graph.results[self.shell.id].shell)

        def inspect(dialog):
            self.assertEqual(dialog.identities, (a, b))
            self.assertEqual([box.isChecked() for box in dialog.faces], [False, True])
            actor = self.plotter.actors['unstitch-second-face-preview']
            self.assertFalse(actor.GetPickable())
            dialog.accept()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            return dialog.result()
        with patch.object(UnstitchSurfaceDialog, 'exec', inspect):
            self.assertTrue(self.owner.open_unstitch_surface(self.shell.id))
        current = self.manager.parametric_graph
        self.assertEqual(len(current.features), len(self.graph.features) + 1)
        copied = current.features[-1]
        self.assertEqual(copied.kind, UNSTITCH_SURFACE_KIND)
        self.assertEqual(copied.input_id, self.shell.id)
        self.assertEqual(copied.parameters['source_face_id'], b)
        self.assertIsNone(self.manager.current_part)
        self.assertEqual(_brep(current.results[self.shell.id].shell), before)
        self.assertAlmostEqual(current.results[copied.id].face.area, self.graph.results[b].face.area)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertNotIn(copied.id, self.manager.parametric_graph.results)

    def test_shell_region_set_travels_with_document_and_recalls_native_provenance_after_rebuild(self):
        self.show(self.shell.id)
        topology = self.shell_topology()
        selected_face = self.panels[1].id
        chosen = topology.region(topology.face_sources.index(selected_face), topology.seams)
        self.assertTrue(self.manager.project_selection.select_shell_region(chosen, topology))
        owner, sets = self.owner, self.owner.selection_sets
        owner.panel_inputs.getText = Mock(return_value=('Weld inspection', True))
        sets.save_selected()
        recorded = sets.sets['Weld inspection']
        expected = [[SHELL_REGION_SET_KIND, {'shell': self.shell.id, 'seed': selected_face, 'faces': [selected_face]}]]
        self.assertEqual(recorded, expected)
        view = {'sets': sets.sets}
        with tempfile.TemporaryDirectory() as folder:
            original = Path(folder) / 'region.fcad'
            downgrade = Path(folder) / 'downgrade.fcad'
            missing = Path(folder) / 'missing.fcad'
            save_snapshot(original, None, [], [], feature_graph=self.graph, view=view)
            with ZipFile(original) as src:
                stored = {name: src.read(name) for name in src.namelist()}
            manifest = json.loads(stored['manifest.json'])
            self.assertEqual(manifest['version'], SHELL_REGION_SET_ARCHIVE_VERSION)
            def altered(path, manifest):
                with ZipFile(path, 'w') as archive:
                    for name, value in stored.items():
                        archive.writestr(name, json.dumps(manifest) if name == 'manifest.json' else value)
            altered(downgrade, {**manifest, 'version': SHELL_REGION_SET_ARCHIVE_VERSION - 1})
            altered(missing, {**manifest, 'view': {}})
            for bad in (downgrade, missing):
                with self.subTest(path=bad.name), self.assertRaisesRegex(ValueError, 'shell region selection'):
                    load_snapshot(bad)
            _, _, _, graph, saved = load_snapshot(original, include_feature_graph=True, include_view=True)
        graph.set_parameters({'sweep': '5', 'rise': '4'})
        self.assertAlmostEqual(graph.results[self.shell.id].shell.area, 35.)
        self.manager.install_parametric_graph(graph, allow_empty=True)
        owner.sync_surface_bodies()
        self.browser.refresh(self.manager)
        sets.sets = saved['sets']
        self.assertTrue(sets.select('Weld inspection'))
        restored = self.manager.project_selection.shell_region(self.shell.id)
        self.assertEqual(restored.source_face_ids, (selected_face,))
        self.assertFalse(self.manager.selected_face_ids)
        self.assertEqual(self.browser.selected_object_keys(), [('surface_body', self.shell.id)])
        self.assertIs(restored.source.native, graph.results[self.shell.id])
        self.assertFalse(restored.source.corresponds(chosen.source))
        self.item(self.shell.id).setCheckState(0, QtCore.Qt.Unchecked)
        owner.select_project_objects([])
        self.assertFalse(sets.select('Weld inspection'))
        self.assertFalse(self.scene.actors[self.shell.id].GetVisibility())
        self.assertIsNone(self.manager.project_selection.shell_region())

    def test_selection_set_reference_payload_rejects_mixed_invalid_and_substituted_source_faces(self):
        shell, seed = self.shell.id, self.panels[0].id
        good = {'shell': shell, 'seed': seed, 'faces': [seed]}
        for bad in (
                {**good, 'faces': [seed, seed]},
                {**good, 'faces': [self.panels[1].id]},
                {**good, 'shell': seed},
                {**good, 'seed': '\u0000'},
                {**good, 'edges': [0]},
                {**good, 'faces': seed},
        ):
            with self.subTest(payload=bad), self.assertRaisesRegex(ValueError, 'Invalid shell region'):
                validate_document_view({'sets': {'Cut': [[SHELL_REGION_SET_KIND, bad]]}})
        with self.assertRaisesRegex(ValueError, 'cannot include unrelated'):
            validate_document_view({'sets': {'Cut': [[SHELL_REGION_SET_KIND, good], ['body', 0]]}})

        self.show(shell, self.panels[2].id)
        self.owner.select_project_objects([('surface_body', self.panels[2].id)])
        self.owner.selection_sets.sets = {'Changed input': [
            [SHELL_REGION_SET_KIND, {'shell': shell, 'seed': self.panels[2].id, 'faces': [self.panels[2].id]}]]}
        self.assertFalse(self.owner.selection_sets.select('Changed input'))
        self.owner.report_status.assert_called_with('The saved shell region no longer has the same source faces.')
        self.assertEqual(self.manager.project_selection.keys(), {('surface_body', self.panels[2].id)})

    def test_region_command_runs_in_actual_docked_panel_and_then_releases_navigation(self):
        self._docked_region_case('_check_region_panel')

    def test_face_boundaries_run_in_actual_docked_panel_and_release_navigation(self):
        self._docked_region_case('_check_docked_face_boundaries')

    def _docked_region_case(self, test_method):
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(str(part) for part in (root / 'app', root / 'tests')))
        finished = subprocess.run(
            [sys.executable, '-X', 'faulthandler', '-m', 'unittest',
             f'test_surface_volume_selection.SurfaceVolumeCommandTest.{test_method}'],
            cwd=root, env=env, capture_output=True, text=True, timeout=40)
        self.assertEqual(finished.returncode, 0, finished.stdout + finished.stderr)

    def _check_docked_face_boundaries(self):
        self._check_region_panel('faces')

    def _check_region_panel(self, mode='edges'):
        from test_parts_list import host_viewport_forms
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        self.show(self.shell.id)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        host_viewport_forms(owner)
        owner.window.resize(960, 720)
        owner.action_manager, owner.plotter = self.manager, self.plotter
        owner.report_status = Mock()
        owner.surface_body_scene = self.scene
        owner.model_browser.refresh(self.manager)
        owner.sync_surface_bodies()
        owner.select_project_objects([('surface_body', self.shell.id)])
        expected = self.panels[0].id
        failed, reached = [], []
        def check_live():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.app.processEvents()
                self.assertIsInstance(dialog, ShellSeedBoundaryDialog)
                self.assertFalse(dialog.isWindow())
                self.assertGreater(owner.operation_panel.y(), owner.navigation_cube.geometry().bottom())
                self.assertIs(dialog.buttons.parentWidget(), owner.operation_panel.footer)
                self.assertTrue(self.manager.interaction_locked)
                face = dialog.topology.face_sources.index(expected)
                dialog.seed.setCurrentIndex(dialog.seed.findData(face))
                dialog.boundary_kind.setCurrentIndex(dialog.boundary_kind.findData(mode))
                if mode == 'faces':
                    barrier, = set(dialog.face_rows) - {face}
                    self.assertTrue(dialog.edge_list.isHidden())
                    dialog.face_rows[barrier].setCheckState(QtCore.Qt.Checked)
                else:
                    seam, = dialog.topology.seams
                    dialog.edge_rows[seam].setCheckState(QtCore.Qt.Checked)
                self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
                dialog.ok.click()
                reached.append(dialog.result())
            except Exception as exc:
                failed.append(exc)
            finally:
                if dialog is not None and dialog.result() != QtWidgets.QDialog.Accepted:
                    dialog.reject()
        QtCore.QTimer.singleShot(0, check_live)
        accepted = select_seed_boundary(owner)
        if failed:
            raise failed[0]
        self.assertTrue(accepted)
        self.assertEqual(reached, [QtWidgets.QDialog.Accepted])
        self.assertIsNone(owner.panel_inputs.active_dialog)
        self.assertTrue(owner.operation_panel.isHidden())
        self.assertIsNone(self.manager.operation_scene_click)
        self.assertFalse(self.manager.interaction_locked)
        self.assertEqual(self.manager.project_selection.shell_region(self.shell.id).source_face_ids, (expected,))

    def test_select_names_from_mixed_objects_with_explicit_surface_filter(self):
        from UI.main.select_named import select_named_command

        self.show(self.shell.id, self.panels[0].id)
        graph, browser = self.graph, self.browser
        self.assertIn(('datum', self.ucs.id), browser.object_rows)

        def review(dialog):
            dialog.query.setText('o')
            self.assertTrue(any(item.key == ('datum', self.ucs.id) for item in dialog.matches))
            self.assertTrue(any(item.key == ('surface_body', self.shell.id) for item in dialog.matches))
            dialog.kind.setCurrentIndex(dialog.kind.findData('Surface bodies'))
            self.assertEqual({entry.key for entry in dialog.matches}, {('surface_body', self.shell.id)})
            self.assertNotIn(('surface_body', self.panels[1].id), [item.key for item in dialog.objects])
            dialog.accept()
            return dialog.result()
        self.owner.panel_inputs.exec_dialog = review
        select_named_command(self.owner, 'name')
        self.assertEqual(self.manager.project_selection.keys(), {('surface_body', self.shell.id)})
        self.assertIs(self.manager.parametric_graph, graph)

    def test_select_by_native_surface_size_with_document_units_and_final_visibility_guard(self):
        from UI.main.select_named import select_named_command

        self.show(self.shell.id, self.panels[0].id, self.panels[1].id)
        self.manager.document_units = 'cm'
        self.owner.select_project_objects([('surface_body', self.panels[1].id)])

        def choose_planar(dialog, hide=False):
            self.assertEqual(dialog.kind.count(), 2)
            dialog.axis.setCurrentIndex(2)  # world Z of a planar patch
            dialog.comparison.setCurrentIndex(dialog.comparison.findData('at_most'))
            dialog.first.setValue(0.)
            self.assertEqual([item.key for item in dialog.matches], [('surface_body', self.panels[0].id)])
            self.assertEqual(dialog.preview.count(), 1)
            dialog.accept()
            if hide:
                self.item(self.panels[0].id).setCheckState(0, QtCore.Qt.Unchecked)
            return dialog.result()
        self.owner.panel_inputs.exec_dialog = lambda dialog: choose_planar(dialog, hide=True)
        select_named_command(self.owner, 'size')
        self.owner.report_status.assert_called_with('Objects or the active document changed. Open the selection tool again.')
        self.assertEqual(self.manager.project_selection.keys(), {('surface_body', self.panels[1].id)})
        self.item(self.panels[0].id).setCheckState(0, QtCore.Qt.Checked)
        self.owner.panel_inputs.exec_dialog = choose_planar
        select_named_command(self.owner, 'size')
        self.assertEqual(self.manager.project_selection.keys(), {('surface_body', self.panels[0].id)})

    def test_name_query_cannot_confirm_against_another_tab_even_if_the_graph_is_shared(self):
        from UI.main.select_named import select_named_command

        self.show(self.shell.id, self.panels[0].id)
        self.owner.select_project_objects([('surface_body', self.panels[0].id)])

        def switch(dialog):
            dialog.query.setText('open shell sew')
            self.assertEqual(dialog.preview.count(), 1)
            dialog.accept()
            self.owner.documents.current = object()
            return dialog.result()
        self.owner.panel_inputs.exec_dialog = switch
        select_named_command(self.owner, 'name')
        self.assertEqual(self.manager.project_selection.keys(), {('surface_body', self.panels[0].id)})
        self.owner.report_status.assert_called_with('Objects or the active document changed. Open the selection tool again.')

    def test_select_size_can_use_saved_frame_while_preserving_limits_and_world_policy(self):
        from UI.main.select_named import select_named_command

        self.show(self.shell.id)
        self.manager.document_units = 'cm'
        bounds_mm = (4.9, 5.1)

        def review(dialog):
            dialog.comparison.setCurrentIndex(dialog.comparison.findData('between'))
            dialog.first.setValue(bounds_mm[0] / 10.)
            dialog.last.setValue(bounds_mm[1] / 10.)
            dialog.axis.setCurrentIndex(0)
            self.assertEqual(dialog.axis_label.text(), 'World axis')
            self.assertFalse(dialog.matches)  # world X width is 3 mm
            self.assertGreaterEqual(dialog.frame.count(), 2)
            dialog.frame.setCurrentIndex(1)
            self.assertEqual(dialog.current_frame().identity, self.ucs.id)
            self.assertEqual(dialog.axis_label.text(), 'Local axis')
            self.assertEqual((dialog.first.value(), dialog.last.value()), (.49, .51))
            self.assertEqual([item.key for item in dialog.matches], [('surface_body', self.shell.id)])
            self.assertIn('0.5', dialog.preview.item(0).text())
            dialog.frame.setCurrentIndex(0)
            self.assertFalse(dialog.matches)
            dialog.frame.setCurrentIndex(1)
            dialog.accept()
            return dialog.result()

        self.owner.panel_inputs.exec_dialog = review
        select_named_command(self.owner, 'size')
        self.assertEqual(self.manager.project_selection.keys(), {('surface_body', self.shell.id)})

    def test_changed_named_frame_after_accept_is_not_a_valid_size_selection_snapshot(self):
        from UI.main.select_named import select_named_command

        self.show(self.shell.id, self.panels[0].id)
        self.owner.select_project_objects([('surface_body', self.panels[0].id)])

        def change(dialog):
            dialog.frame.setCurrentIndex(1)
            dialog.first.setValue(4.9)
            self.assertGreater(dialog.preview.count(), 0)
            self.assertTrue(any(item.key == ('surface_body', self.shell.id) for item in dialog.matches))
            dialog.accept()
            before = self.graph.results[self.ucs.id]
            # Change only the frame result, not the document or graph wrapper;
            # even a stale review with an identical feature ID must fail.
            self.graph.results[self.ucs.id] = cad.Plane(origin=before.origin, z_dir=(0., 0., 1.))
            return dialog.result()

        self.owner.panel_inputs.exec_dialog = change
        select_named_command(self.owner, 'size')
        self.owner.report_status.assert_called_with('Objects or the active document changed. Open the selection tool again.')
        self.assertEqual(self.manager.project_selection.keys(), {('surface_body', self.panels[0].id)})
