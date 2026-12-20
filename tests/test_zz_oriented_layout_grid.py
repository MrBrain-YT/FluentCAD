"""Finite CAD grids per camera, transactional settings, and portable display views."""

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from zipfile import ZipFile

import vtk
from PySide6 import QtCore, QtWidgets

import test_display_and_named_views as baseline
import test_rendered_multiview as rendered
from UI.main.layout_grid import LayoutGridDialog, SecondaryLayoutGrid, grid_frustum, layout_grid_plan
from UI.main.named_views_dialog import NamedViewsDialog
from UI.model.document_view import validate_document_view
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.layout_grid import DEFAULT_LAYOUT_GRID, MAX_GRID_LINES
from UI.model.layout_grid_plane import GridFrame, grid_plane_bounds, origin_grid_frame
from UI.model.named_views import NamedViewDraft
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.viewport_layout import viewport_camera_defaults


def grid(kind, **kwargs):
    return {'mode': 'fixed', 'major_mm': 20., 'subdivisions': 4, 'plane': {'kind': kind, **kwargs}}


def renderer(viewport=(0., 0., 1., 1.)):
    ren = vtk.vtkRenderer()
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(True)
    window.SetSize(900, 600)
    window.AddRenderer(ren)
    ren.SetViewport(*viewport)
    camera = ren.GetActiveCamera()
    camera.SetPosition(6., 8., 50.)
    camera.SetFocalPoint(6., 8., 0.)
    camera.SetViewUp(0., 1., 0.)
    camera.SetParallelProjection(True)
    camera.SetParallelScale(20.)
    camera.SetClippingRange(1., 200.)
    return window, ren


class GridGeometryTest(TestCase):
    def test_frustum_works_in_nonzero_viewport_and_keeps_renderer_pick_coordinates(self):
        window, ren = renderer((.5, 0., 1., .5))
        ren.SetDisplayPoint(17., 30., .75)
        ren.SetWorldPoint(1., 3., 4., 1.)
        frame = origin_grid_frame('xy')
        points = grid_frustum(ren)
        center, half = grid_plane_bounds(frame, points)
        self.assertAlmostEqual(center[0], 6.)
        self.assertAlmostEqual(center[1], 8.)
        self.assertAlmostEqual(half[0], 30.)
        self.assertAlmostEqual(half[1], 20.)
        self.assertEqual(ren.GetDisplayPoint(), (17., 30., .75))
        self.assertEqual(ren.GetWorldPoint(), (1., 3., 4., 1.))
        self.assertEqual(window.GetRenderers().GetNumberOfItems(), 1)

    def test_perspective_footprint_changes_with_plane_distance_and_hides_beyond_clip(self):
        window, ren = renderer()
        camera = ren.GetActiveCamera()
        camera.ParallelProjectionOff()
        camera.SetViewAngle(40.)
        vertices = grid_frustum(ren)
        close = GridFrame((0., 0., 25.), (1., 0., 0.), (0., 1., 0.))
        far = GridFrame((0., 0., -50.), close.u, close.v)
        _, close_half = grid_plane_bounds(close, vertices)
        _, far_half = grid_plane_bounds(far, vertices)
        self.assertAlmostEqual(far_half[0] / close_half[0], 4.)
        self.assertAlmostEqual(far_half[1] / close_half[1], 4.)
        self.assertIsNone(grid_plane_bounds(GridFrame((0., 0., 100.), close.u, close.v), vertices))
        self.assertIsNone(grid_plane_bounds(GridFrame((0., 0., -500.), close.u, close.v), vertices))
        self.assertIsNotNone(window)

    def test_view_dependent_plane_matches_each_camera_and_model_up_axis(self):
        a_win, a = renderer()
        b_win, b = renderer()
        camera = b.GetActiveCamera()
        camera.SetPosition(6., -60., 0.)
        camera.SetViewUp(0., 0., 1.)
        state = SimpleNamespace(grid=True, layout_grid=grid('auto'), grid_preview=None)
        manager = SimpleNamespace(sketch_editing=False, modeling_orientation='Z up', document_units='mm')
        first, second = [layout_grid_plan(ren, state, manager) for ren in (a, b)]
        self.assertEqual(first.frame.normal, (0., 0., 1.))
        self.assertEqual(second.frame.normal, (0., -1., 0.))
        self.assertTrue(all(abs(p[1]) < 1.e-10 for line in second.segments() for p in line[:2]))
        manager.modeling_orientation = 'Y up'
        self.assertEqual(origin_grid_frame('auto', (1., 1., 1.), 'Y up').normal, (0., 1., 0.))
        state.layout_grid = grid('xy')
        self.assertIsNone(layout_grid_plan(b, state, manager))
        self.assertIsNotNone(a_win)
        self.assertIsNotNone(b_win)

    def test_named_plane_recomputes_and_suppression_hides_instead_of_falling_back(self):
        win, ren = renderer()
        datum = Feature.create('Datum', 'datum_plane', {'origin': [7., 8., 10.], 'normal': [.2, .3, 1.]})
        graph = FeatureGraph([datum])
        manager = SimpleNamespace(parametric_graph=graph, sketch_editing=False, document_units='mm')
        state = SimpleNamespace(grid=True, layout_grid=grid('datum', feature_id=datum.id), grid_lock_mm=5.)
        overlay = SecondaryLayoutGrid(ren)
        self.addCleanup(overlay.close)
        self.assertTrue(overlay.refresh(state, manager))
        first = overlay.last
        actor = overlay.actors['model_layout_grid']
        self.assertFalse(actor.GetPickable())
        self.assertFalse(actor.GetUseBounds())
        self.assertLessEqual(len(list(first.segments())), MAX_GRID_LINES)
        self.assertTrue(all(abs(first.frame.depth(p)) < 1.e-8 for line in first.segments() for p in line[:2]))
        manager.parametric_graph = graph.replacing(replace(datum, parameters={**datum.parameters, 'origin': [1., 2., 4.]}))
        self.assertTrue(overlay.refresh(state, manager))
        self.assertIs(overlay.actors['model_layout_grid'], actor)
        self.assertEqual(overlay.last.frame.origin, (1., 2., 4.))
        manager.parametric_graph = graph.with_suppression([datum.id], True)
        self.assertTrue(overlay.refresh(state, manager))
        self.assertFalse(actor.GetVisibility())
        manager.parametric_graph = graph
        self.assertTrue(overlay.refresh(state, manager))
        self.assertTrue(actor.GetVisibility())
        manager.sketch_editing = True
        self.assertTrue(overlay.refresh(state, manager))
        self.assertFalse(actor.GetVisibility())
        self.assertIsNotNone(win)

    def test_grid_plane_in_archive_and_rich_named_display_validation(self):
        graph = FeatureGraph([Feature.create('Base', 'primitive', {'type': 'box', 'dimensions': [3., 4., 5.]})])
        saved_grid = grid('xz')
        rich = {'camera': baseline.BASE, 'view_state':
                {'display': 'hidden', 'grid': True, 'layout_grid': saved_grid, 'hybrid': False}}
        layout = {'layout': 'quad', 'active': 'model', 'poses': viewport_camera_defaults('quad', baseline.BASE),
                  'pane_grids': {'right': {'visible': False, 'settings': grid('yz')}}}
        rich_quad = deepcopy(rich)
        rich_quad['view_state']['viewports'] = layout
        for value, version in (({'layout_grid': saved_grid}, 245),
                               ({'named': {'Legacy': baseline.BASE, 'Inspection': rich}}, 246),
                               ({'viewports': layout}, 247),
                               ({'named': {'Four views': rich_quad}}, 247)):
            with TemporaryDirectory() as loc:
                path, old = (Path(loc, name) for name in ('grid.fcad', 'old.fcad'))
                save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph, view=value)
                *_, restored = load_snapshot(path, include_view=True)
                for key in value:
                    self.assertEqual(restored[key], value[key])
                with ZipFile(path) as archive, ZipFile(old, 'w') as legacy:
                    manifest = json.loads(archive.read('manifest.json'))
                    self.assertEqual(manifest['version'], version)
                    for name in archive.namelist():
                        legacy.writestr(name, json.dumps({**manifest, 'version': 244})
                                        if name == 'manifest.json' else archive.read(name))
                with self.assertRaisesRegex(ValueError, 'archive version'):
                    load_snapshot(old, include_view=True)
        for plane in ({'kind': 'free'}, {'kind': 'datum'}, {'kind': 'xy', 'feature_id': 'a'},
                      {'kind': 'datum', 'feature_id': 'x' * 129}):
            with self.assertRaisesRegex(ValueError, 'layout grid plane'):
                validate_document_view({'layout_grid': {**DEFAULT_LAYOUT_GRID, 'plane': plane}})
        corrupted = deepcopy(rich)
        corrupted['view_state']['hybrid'] = 1
        with self.assertRaisesRegex(ValueError, 'named view display'):
            validate_document_view({'named': {'Bad': corrupted}})


class GridAndNamedViewControlsTest(TestCase):
    layout = baseline.DisplayAndNamedViewsTest.layout

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_grid_settings_preview_cancel_and_stale_document_never_commit(self):
        owner, controls = self.layout()
        default = deepcopy(controls.layout_grid)

        def interact(dialog, *, accept, switch=False):
            self.assertIsInstance(dialog, LayoutGridDialog)
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertEqual(controls.grid_preview, default)
            dialog.plane.setCurrentIndex(dialog.plane.findData({'kind': 'yz'}))
            self.assertEqual(controls.grid_preview['plane'], {'kind': 'yz'})
            self.assertEqual(controls.snapshot()['layout_grid'], default)
            self.assertFalse(controls.grid)
            if switch:
                owner.documents.current = object()
            return QtWidgets.QDialog.Accepted if accept else QtWidgets.QDialog.Rejected

        for accept, switch in ((False, False), (True, True)):
            owner.panel_inputs.exec_dialog.side_effect = lambda dlg: interact(dlg, accept=accept, switch=switch)
            self.assertFalse(controls.edit_grid_settings())
            self.assertEqual(controls.layout_grid, default)
            self.assertIsNone(controls.grid_preview)
        owner.panel_inputs.exec_dialog.side_effect = lambda dlg: interact(dlg, accept=True)
        self.assertTrue(controls.edit_grid_settings())
        self.assertEqual(controls.layout_grid['plane'], {'kind': 'yz'})
        self.assertFalse(controls.grid)
        self.assertIsNone(controls.grid_preview)
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)

    def test_rich_view_menu_applies_display_without_switching_sketch_snap_and_legacy_camera_isolation(self):
        owner, controls = self.layout()
        controls.apply_sketch_increment(.125)
        controls.set_projection(True)
        controls.set_display('hidden')
        controls.layout_grid = grid('xz')
        controls.set_grid(True)
        owner.panel_inputs.getText.return_value = ('Inspection', True)
        self.assertTrue(controls.save_view(with_display=True))
        self.assertEqual(controls.named['Inspection']['view_state']['layout_grid'], grid('xz'))
        controls.set_display('shaded')
        controls.set_grid(False)
        controls.layout_grid = DEFAULT_LAYOUT_GRID.copy()
        controls.set_projection(False)
        controls.named['Classic'] = baseline.BASE
        self.assertTrue(controls.apply_view('Inspection'))
        self.assertEqual(controls.display, 'hidden')
        self.assertTrue(controls.grid and controls.grid_action.isChecked())
        self.assertTrue(owner.plotter.camera.GetParallelProjection())
        self.assertEqual(controls.layout_grid, grid('xz'))
        self.assertAlmostEqual(owner.action_manager.grid_step, .125)
        self.assertTrue(controls.apply_view('Classic'))
        self.assertEqual(controls.display, 'hidden')
        self.assertEqual(controls.layout_grid, grid('xz'))
        draft = NamedViewDraft(controls.named)
        draft.duplicate('Inspection', 'Copy')
        draft.update('Copy', baseline.BASE)
        self.assertEqual(draft.view_state('Copy'), draft.view_state('Inspection'))
        self.assertEqual(draft.pose('Copy'), baseline.BASE)

    def test_named_dialog_camera_preview_and_stale_restore_keep_display_unchanged(self):
        owner, controls = self.layout()
        camera = {**baseline.BASE, 'position': [5., 1., 80.]}
        rich = {'camera': camera, 'view_state': {'display': 'hidden', 'grid': True,
                                                 'layout_grid': grid('xz'), 'hybrid': False}}
        allowed = [True]
        dialog = NamedViewsDialog(owner, {'Inspection': rich}, controls.camera,
                                  view_state=controls.named_view_display_snapshot(), current=lambda: allowed[0])
        self.addCleanup(self.close_dialog, dialog)
        dialog.preview()
        self.assertEqual(controls.camera.snapshot()['position'], camera['position'])
        self.assertEqual(controls.display, 'shaded')
        self.assertEqual(controls.layout_grid, DEFAULT_LAYOUT_GRID)
        allowed[0] = False
        controls.camera.restore({**camera, 'position': [5., 1., 100.]})
        dialog.reject()
        self.assertAlmostEqual(controls.camera.snapshot()['position'][2], 100.)

    @staticmethod
    def close_dialog(dialog):
        dialog.close()
        dialog.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)


class RenderedGridPresetTest(TestCase):
    setUp = rendered.RenderedMultiViewTest.setUp
    close_viewports = rendered.RenderedMultiViewTest.close_viewports

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_quad_auto_grid_and_saved_layout_restore_all_separate_panes(self):
        controls, scene, owner = self.controls, self.scene, self.owner
        controls.layout_grid = grid('auto')
        controls.set_grid(True)
        self.assertTrue(controls.set_viewport_layout('quad'))
        self.plotter.show(auto_close=False)
        self.assertTrue(scene.activate('front'))
        controls.set_display('wireframe')
        scene.set_synchronized(True)
        self.plotter.render()
        self.assertEqual(controls.grid_overlay.last.frame.normal, (0., -1., 0.))
        normals = {name: controls.secondary_grids[pane.renderer].last.frame.normal for name, pane in scene.secondary.items()}
        self.assertEqual(normals['right'], (1., 0., 0.))
        self.assertEqual(normals['top'], (0., 0., 1.))
        for pane in scene.secondary.values():
            self.assertFalse(controls.secondary_grids[pane.renderer].actors['model_layout_grid'].GetPickable())
        self.assertTrue(scene.activate('right'))
        self.assertTrue(controls.set_pane_grid_visible(False))
        self.assertFalse(controls.grid_configuration('right')[0])
        self.assertTrue(controls.grid_configuration('front')[0])
        self.assertTrue(controls.reset_pane_grid())
        self.assertTrue(controls.grid_configuration('right')[0])

        def choose_local(dialog, *, accept):
            self.assertIsNotNone(dialog.visibility)
            dialog.plane.setCurrentIndex(dialog.plane.findData({'kind': 'yz'}))
            dialog.major.setValue(30.)
            self.assertEqual(controls.grid_configuration('right')[1]['plane'], {'kind': 'yz'})
            self.assertEqual(controls.grid_configuration('front')[1]['plane'], {'kind': 'auto'})
            self.assertIsNone(controls.viewport_display.grid('right'))
            return QtWidgets.QDialog.Accepted if accept else QtWidgets.QDialog.Rejected

        owner.panel_inputs.exec_dialog.side_effect = lambda dialog: choose_local(dialog, accept=False)
        self.assertFalse(controls.edit_grid_settings(local=True))
        self.assertIsNone(controls.viewport_display.grid('right'))
        owner.panel_inputs.exec_dialog.side_effect = lambda dialog: choose_local(dialog, accept=True)
        self.assertTrue(controls.edit_grid_settings(local=True))
        self.assertIsNone(controls.grid_preview)
        self.assertEqual(controls.viewport_display.grid('right')['settings']['major_mm'], 30.)
        self.assertEqual(controls.layout_grid, grid('auto'))
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.assertTrue(scene.activate('front'))

        owner.panel_inputs.getText.return_value = ('Engineering', True)
        self.assertTrue(controls.save_view(with_display=True))
        named = deepcopy(controls.named['Engineering'])
        self.assertEqual(named['view_state']['viewports']['active'], 'front')
        self.assertTrue(named['view_state']['viewports']['synchronized'])
        self.assertEqual(named['view_state']['viewports']['styles']['front'], 'wireframe')
        local = named['view_state']['viewports']['pane_grids']['right']
        self.assertEqual(local['settings']['plane'], {'kind': 'yz'})
        self.assertEqual(local['settings']['major_mm'], 30.)
        self.assertTrue(controls.set_viewport_layout('single'))
        controls.set_display('edges')
        controls.set_grid(False)
        original = self.manager.current_part
        self.assertTrue(controls.apply_view('Engineering'))
        self.assertEqual(scene.layout, 'quad')
        self.assertEqual(scene.active, 'front')
        self.assertTrue(scene.synchronized)
        self.assertEqual(controls.display, 'wireframe')
        self.assertTrue(controls.grid)
        self.assertEqual(controls.layout_grid, grid('auto'))
        self.assertEqual(controls.viewport_display.grid('right'), local)
        self.assertEqual(scene.snapshot()['poses'], named['view_state']['viewports']['poses'])
        self.assertIs(self.manager.current_part, original)

        draft = NamedViewDraft(controls.named)
        updated = {**draft.pose('Engineering'), 'position': [5., -22., 14.]}
        draft.update('Engineering', updated)
        record = draft.data()['Engineering']
        self.assertEqual(record['view_state']['viewports']['poses']['front'], updated)
        self.assertEqual(record['view_state']['viewports']['poses']['top'],
                         named['view_state']['viewports']['poses']['top'])
