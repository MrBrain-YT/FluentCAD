"""Model clipping and caps use genuine offscreen VTK props, face IDs and picks."""
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import unittest

import build123d as cad
import numpy as np
import pyvista as pv
from vtkmodules.vtkCommonDataModel import vtkPlane
from vtkmodules.vtkRenderingCore import vtkCellPicker

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.section_visual import SectionBody, SectionVisual
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.multi_view_scene import MultiViewScene
from UI.model.section_analysis import SectionBook, SectionParameters, SectionPlane
from UI.model.snapshot import load_snapshot, save_snapshot


class SectionSnapshotTest(unittest.TestCase):
    def test_analysis_is_saved_as_view_without_touching_graph_or_brep(self):
        shape = cad.Box(4, 6, 8)
        book = (SectionBook().add(SectionPlane.principal('YZ'),
                                  SectionParameters(offset=1., angle_y=23., color_mode='custom', color='#2030da'))
                .add(SectionPlane.principal('XY'), SectionParameters(hatch=False)))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'section.fcad'
            save_snapshot(path, shape, [], [], view={'section_analyses': book.serialize()})
            snapshot = load_snapshot(path, include_view=True)
        self.assertAlmostEqual(snapshot[0].volume, shape.volume)
        self.assertEqual(SectionBook.load(snapshot[-1]['section_analyses']), book)


class RenderedSectionTest(unittest.TestCase):
    def setUp(self):
        p = self.plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(p.close)
        body = cad.Box(20, 15, 8) - cad.Cylinder(3, 10)
        self.solid, = body.solids()
        mesh = self.mesh = b123d_to_pro_mesh(body)
        self.actor = p.add_mesh(mesh, name='main_part', color='#84a56a', lighting=False)
        self.source = SectionBody(0, mesh, '#84a56a')
        self.visual = SectionVisual(p)
        self.addCleanup(lambda: self.visual.clear(render=False))
        self.basis = SectionPlane.principal('XY')
        self.options = SectionParameters(offset=0.5)
        p.set_background('#182028')
        p.camera.position = (0., 0., 28.)
        p.camera.focal_point = (0., 0., 0.)
        p.camera.up = (0., 1., 0.)
        p.camera.parallel_projection = True
        p.camera.parallel_scale = 12.
        p.reset_camera_clipping_range()

    def screen_pick(self, point):
        ren = self.plotter.renderer
        ren.SetWorldPoint(*point, 1.)
        ren.WorldToDisplay()
        pixel = ren.GetDisplayPoint()[:2]
        picker = vtkCellPicker()
        picker.PickFromListOn()
        picker.AddPickList(self.actor)
        if picker.Pick(*pixel, 0., ren):
            cell = picker.GetCellId()
            return cell, tuple(picker.GetPickPosition())
        return -1, None

    def test_clip_caps_do_not_replace_main_mesh_and_no_foreign_clipping_plane_is_removed(self):
        mapper = self.actor.GetMapper()
        before = mapper.GetInput()
        external = vtkPlane()
        external.SetOrigin(-100, 0, 0)
        external.SetNormal(1, 0, 0)
        mapper.AddClippingPlane(external)
        params = self.options
        oriented = params.orient(self.basis)
        self.plotter.show(auto_close=False)
        cell_top, point_top = self.screen_pick((6., 0., 0.))
        self.assertGreaterEqual(cell_top, 0)
        self.assertAlmostEqual(point_top[2], 4.)
        self.assertTrue(self.visual.refresh(self.actor, [self.source], oriented, params))
        self.assertFalse(self.visual.refresh(self.actor, [self.source], oriented, params))
        self.assertIs(mapper.GetInput(), before)
        self.assertIsNotNone(mapper.GetInput().GetCellData().GetArray('face_id'))
        self.assertEqual(mapper.GetNumberOfClippingPlanes(), 2)
        cap = self.plotter.actors['section_cap_0']
        self.assertFalse(cap.GetPickable())
        self.assertFalse(cap.GetUseBounds())
        self.assertFalse(self.plotter.actors['section_hatch_0'].GetPickable())
        image = self.plotter.screenshot(return_img=True)
        # Camera looks straight down the through-hole; center stays background.
        np.testing.assert_array_equal(image[220, 300, :3], image[2, 2, :3])
        self.assertGreater(np.count_nonzero(image[190:257, 364:422, 1] > 70), 100)
        changed = replace(params, offset=-1., hatch=False, color_mode='custom', color='#d17b3d')
        self.visual.refresh(self.actor, [self.source], changed.orient(self.basis), changed)
        self.assertIs(self.plotter.actors['section_cap_0'], cap)
        self.assertNotIn('section_hatch_0', self.plotter.actors)
        self.visual.clear()
        self.assertEqual(mapper.GetNumberOfClippingPlanes(), 1)
        self.assertEqual(mapper.GetClippingPlanes().GetItemAsObject(0).GetAddressAsString(''),
                         external.GetAddressAsString(''))
        self.assertIs(mapper.GetInput(), before)

    def test_nonpickable_caps_and_model_clipping_follow_promoted_viewports(self):
        scene = MultiViewScene(self.plotter)
        self.addCleanup(scene.close)
        scene.set_layout('quad')
        self.visual.refresh(self.actor, [self.source], self.options.orient(self.basis), self.options)
        self.plotter.show(auto_close=False)
        for key in ('model', 'top', 'front'):
            scene.activate(key)
            scene.sync()
            for pane in scene.secondary.values():
                cap = pane.mirror.actor('section_cap_0')
                self.assertIsNotNone(cap)
                self.assertFalse(cap.GetPickable())
                self.assertEqual(pane.mirror.actor('main_part').GetMapper().GetNumberOfClippingPlanes(), 1)
        self.visual.clear()
        scene.sync()
        for pane in scene.secondary.values():
            self.assertIsNone(pane.mirror.actor('section_cap_0'))
            self.assertEqual(pane.mirror.actor('main_part').GetMapper().GetNumberOfClippingPlanes(), 0)

    def test_multiple_solids_without_face_ids_keep_separate_visible_sections(self):
        from types import SimpleNamespace
        from UI.main.body_coloring import BodyTopology
        from UI.main.section_controller import SectionController

        model = cad.Compound([self.solid, cad.Pos(20, 0, 0) * cad.Box(4, 6, 8)])
        mesh = b123d_to_pro_mesh(model)
        ids = mesh.cell_data['face_id'].copy()
        del mesh.cell_data['face_id']
        self.actor.GetMapper().SetInputData(mesh)
        topology = BodyTopology.from_part(model, list(model.solids()))
        browser = SimpleNamespace(body_topology=lambda: topology, hidden_bodies=set())
        manager = SimpleNamespace(current_part=model, plotter=self.plotter)
        controller = SectionController(SimpleNamespace(action_manager=manager, model_browser=browser))

        def refresh():
            bodies = controller._visible_bodies(self.actor)
            self.visual.refresh(self.actor, bodies, self.options.orient(self.basis), self.options, render=False)

        refresh()
        self.assertEqual(set(self.visual.parts), {0, 1})
        first = self.visual.parts[0].cap_data
        self.assertAlmostEqual(first.area, 300. - np.pi * 9., delta=.03)
        self.assertAlmostEqual(self.visual.parts[1].cap_data.area, 24., delta=.01)
        refresh()
        self.assertIs(self.visual.parts[0].cap_data, first)
        browser.hidden_bodies.add(1)
        refresh()
        self.assertEqual(set(self.visual.parts), {0})
        self.assertNotIn('section_cap_1', self.plotter.actors)
        browser.hidden_bodies.clear()
        refresh()
        self.assertEqual(set(self.visual.parts), {0, 1})
        # A renderer can restore face IDs on the same VTK object.
        mesh.cell_data['face_id'] = ids
        refresh()
        self.assertTrue(all(p.pipeline._closed for p in self.visual.parts.values()))
        self.assertAlmostEqual(self.visual.parts[1].cap_data.area, 24., delta=.01)

    def test_native_solid_recovers_split_display_seam_without_covering_the_bore(self):
        broken = self.mesh.extract_cells(np.arange(1, self.mesh.n_cells)).extract_surface(
            algorithm='dataset_surface')
        self.actor.GetMapper().SetInputData(broken)
        body = SectionBody(0, broken, '#84a56a', self.solid)
        before = self.solid.volume
        def refresh(params):
            self.visual.refresh(self.actor, [body], params.orient(self.basis), params, render=False)

        refresh(self.options)
        props = self.visual.parts[0]
        self.assertFalse(props.pipeline._closed)
        cap = props.cap_data
        self.assertAlmostEqual(cap.area, 300. - np.pi * 9., delta=.03)
        self.assertTrue(np.all(np.linalg.norm(props.hatch_data.points[:, :2], axis=1) > 2.98))
        self.assertFalse(props.surface.GetPickable())
        refresh(replace(self.options, hatch=False))
        self.assertIs(props.cap_data, cap)
        self.assertIsNone(props.lines)
        self.plotter.remove_actor(props.surface, render=False)
        refresh(self.options)
        self.assertTrue(self.plotter.renderer.HasViewProp(props.surface))
        self.assertIsNotNone(props.lines)
        # A vertical section through the hole must show two independent islands.
        self.basis = SectionPlane.principal('XZ')
        for flip in (False, True):
            refresh(replace(self.options, offset=0., flip=flip))
            self.assertAlmostEqual(props.cap_data.area, (20. - 6.) * 8., delta=.02)
            self.assertTrue(np.all(np.abs(props.hatch_data.points[:, 0]) >= 2.99))
        refresh(replace(self.options, offset=100.))
        self.assertIsNone(props.surface)
        self.assertIsNone(props.lines)
        self.assertAlmostEqual(self.solid.volume, before)


class LiveSectionPanelTest(unittest.TestCase):
    def setUp(self):
        # Reuse the editor's smallest real VTK + OperationPanel fixture.
        from test_rendered_measure import RenderedMeasureTest
        from types import SimpleNamespace
        from UI.main.display_edge_overlay import DisplayEdgeOverlay
        from UI.main.model_browser import ModelBrowser
        from UI.main.section_controller import SectionController

        RenderedMeasureTest.setUpClass()
        fixture = self.fixture = RenderedMeasureTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        layout = self.layout = fixture.layout
        self.manager = fixture.manager
        self.plotter = fixture.native
        layout.view_controls = SimpleNamespace(edge_overlay=DisplayEdgeOverlay(self.plotter.renderer),
                                              secondary_overlays={}, viewport_scene=None)
        self.browser = layout.model_browser = ModelBrowser(layout.window)
        self.browser.refresh(self.manager)
        self.sections = layout.section_analysis = SectionController(layout)
        self.manager.section_obscures_pick = self.sections.visual.obscures_pick
        self.browser.command_requested.connect(layout.run_browser_command)
        self.browser.body_visibility_changed.connect(self.sections.refresh)
        self.addCleanup(lambda: self.sections.visual.clear(render=False))
        self.addCleanup(fixture.close_active)
        self.plotter.show(auto_close=False)

    def test_real_panel_measures_visible_solids_and_travels_with_current_cut(self):
        status = self.layout.window.statusBar()
        status.showMessage('Select a planar face to create another sketch.')
        self.assertTrue(self.layout.inspect_solid_analysis('section'))
        dialog = self.layout.active_operation_dialog
        self.assertEqual(status.currentMessage(), dialog.message.text())
        graph = self.manager.parametric_graph
        original = self.manager.current_part
        dialog.set_plane(SectionPlane.principal('XY'), 'XY')
        self.assertEqual(status.currentMessage(), dialog.message.text())
        panel = dialog.measurement
        panel.setChecked(True)
        panel.compute.click()
        self.assertTrue(panel.copy.isEnabled())
        self.assertGreater(panel.results.rows[0].measurements.area_mm2, 0.)
        actor = self.plotter.actors['main_part']
        with_cut = actor.GetMapper().GetInput()
        dialog.hatch.setChecked(False)
        dialog.flush_preview()
        self.assertTrue(panel.copy.isEnabled())
        dialog.offset.setValue(20.)
        dialog.flush_preview()
        self.assertFalse(panel.copy.isEnabled())
        self.assertIsNone(panel.results)
        self.layout.cancel_selection()
        self.assertIsNone(self.layout.active_operation_dialog)
        self.assertFalse(status.currentMessage())
        self.assertEqual(self.sections.book.entries, ())
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertIs(self.manager.current_part, original)
        self.assertIs(actor.GetMapper().GetInput(), with_cut)
        self.assertFalse(self.manager.graph_undo)

    def test_center_of_mass_marker_follows_section_visibility_without_another_command(self):
        from PySide6 import QtCore, QtWidgets
        from UI.main.mass_controller import MassController

        mass = self.layout.mass_analysis = MassController(self.layout)
        self.addCleanup(lambda: mass.markers.assign({}))
        self.assertTrue(self.layout.inspect_solid_analysis('mass'))
        editor = self.layout.active_operation_dialog
        self.fixture.move((0., 0., 1.5))
        self.manager._on_click()
        editor.accept()
        identity = mass.book.entries[0].identity
        self.assertIn(identity, mass.markers.points)
        self.assertTrue(self.layout.inspect_solid_analysis('section'))
        section = self.layout.active_operation_dialog
        self.fixture.move((0., 0., 1.5))
        self.manager._on_click()
        section.offset.setValue(-2.)
        section.flush_preview()
        section.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        saved = self.sections.book.visible
        self.assertIsNotNone(saved)
        self.assertLess(self.sections.visual.plane.EvaluateFunction(self.fixture.center), 0)
        self.assertNotIn(identity, mass.markers.points)
        row = next(self.browser.groups['Analysis'].child(i)
                   for i in range(self.browser.groups['Analysis'].childCount())
                   if self.browser.groups['Analysis'].child(i).text(0) == saved.name)
        row.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertIn(identity, mass.markers.points)
        row.setCheckState(0, QtCore.Qt.Checked)
        self.assertNotIn(identity, mass.markers.points)
        state = self.sections.snapshot()
        self.browser.command_requested.emit('section_remove:' + saved.identity)
        self.assertIn(identity, mass.markers.points)
        self.sections.restore(state)
        self.assertNotIn(identity, mass.markers.points)
        self.sections.restore(None)
        self.assertIn(identity, mass.markers.points)

    def test_select_through_real_body_accept_edit_hide_and_delete_from_browser(self):
        from PySide6 import QtCore, QtWidgets

        self.assertTrue(self.layout.inspect_solid_analysis('section'))
        dialog = self.layout.active_operation_dialog
        self.assertIsNone(dialog.plane)
        self.assertFalse(any(name.startswith('section_') for name in self.plotter.actors))
        self.fixture.move((0., 0., 1.5))
        self.manager._on_click()
        self.assertIsNotNone(dialog.plane)
        dialog.offset.setValue(-1.5)
        dialog.flush_preview()
        handles = self.sections.handles.handles
        self.assertEqual(len(handles), 3)
        self.assertTrue(all(handle.widget.GetEnabled() for handle in handles))
        self.assertIn('section_cap_0', self.plotter.actors)
        self.assertFalse(self.sections.book.entries)
        self.fixture.move((0., 0., 0.))
        face, _ = self.manager._get_face_under_mouse()
        self.assertLess(face, 0, 'a visible cap must occlude the bottom face')
        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        entry = self.sections.book.visible
        self.assertIsNotNone(entry)
        self.assertIsNone(self.sections.handles)
        self.assertTrue(all(not handle.widget.GetEnabled() for handle in handles))
        self.assertIs(self.manager.parametric_graph, self.fixture.graph)
        self.assertFalse(self.manager.graph_undo or self.manager.undo_stack)
        row = self.browser.groups['Analysis'].child(0)
        self.assertEqual(row.text(0), 'Section 1')
        self.assertIn('section_cap_0', self.plotter.actors)
        row.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertIsNone(self.sections.book.visible)
        self.assertNotIn('section_cap_0', self.plotter.actors)
        row.setCheckState(0, QtCore.Qt.Checked)
        self.assertIn('section_cap_0', self.plotter.actors)
        self.browser.itemDoubleClicked.emit(row, 0)
        editing = self.layout.active_operation_dialog
        editing.offset.setValue(-.75)
        editing.flush_preview()
        self.assertNotEqual(editing.offset.value(), entry.settings.offset)
        self.layout.cancel_selection()
        self.assertEqual(self.sections.book.visible, entry)
        self.assertEqual(self.plotter.actors['section_cap_0'].GetMapper().GetInput().GetBounds()[-2], 0.)
        self.browser._set_object_checked(('body', 0), False)
        self.assertNotIn('section_cap_0', self.plotter.actors)
        self.browser._set_object_checked(('body', 0), True)
        self.assertIn('section_cap_0', self.plotter.actors)
        persisted = self.sections.snapshot()
        self.sections.restore(None)
        self.assertNotIn('section_cap_0', self.plotter.actors)
        self.sections.restore(persisted)
        self.assertEqual(self.sections.book.visible, entry)
        self.assertIn('section_cap_0', self.plotter.actors)
        self.browser.command_requested.emit('section_remove:' + entry.identity)
        self.assertIsNone(self.sections.snapshot())
        self.assertTrue(self.browser.groups['Analysis'].isHidden())
        self.assertNotIn('section_cap_0', self.plotter.actors)


if __name__ == '__main__':
    unittest.main()
