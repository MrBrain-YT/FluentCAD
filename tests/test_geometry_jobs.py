"""Only the latest exact STEP/extrusion transaction may reach the viewport."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets as W

from UI.main import geometry_jobs as jobs
from UI.main.extrude_dialog import ExtrudeDialog
from UI.model.ActionManager import ActionManager
from UI.model.ModelConverter import DisplayMesh, CAD_SOURCE
from UI.model.assembly_boolean import _checked_join
from UI.model.display_splice import assembled_mesh
from UI.model.display_patch import patch_source
from UI.model import display_splice
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_exchange import GeometryResult, receive, write_part
from UI.model.geometry_worker import Session
from UI.model.legacy_conversion import encode_body


def assembly():
    return cad.Compound([cad.Box(5, 6, 3), cad.Pos(20, 4, 0) * cad.Cylinder(2, 4)])


class GeometryJobsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])

    def test_isolated_step_and_face_preview_keep_editable_history(self):
        with TemporaryDirectory() as name:
            folder = Path(name)
            path = folder / 'тест.step'
            cad.export_step(assembly(), path)
            session = Session()
            info = session.run(folder, dict(kind='stream', path=str(path), has_part=False, mesh=False))
            stock = receive(folder, info, None)
            self.assertIs(stock.graph.latest_solid, stock.part)
            self.assertEqual(len(stock.part.solids()), 2)
            top = next(i for i, face in enumerate(stock.part.faces())
                       if face.normal_at().Z > .999 and abs(face.area - 30.) < 1e-6)
            task = dict(kind='extrude', args=[1., 'join', 0., 0., False, None, 'distance', None, False],
                        picks=[[top, None]], options={}, reuse='candidate')
            preview = receive(folder, session.run(folder, task), stock.graph)
            self.assertIs(preview.graph.latest_solid, preview.part)
            self.assertTrue(preview.display.matches(preview.part, .05))
            self.assertEqual(preview.display.mesh.field_data[CAD_SOURCE][0], id(preview.part))
            self.assertAlmostEqual(preview.part.volume, stock.part.volume + 30.)
            self.assertEqual(len(stock.graph.features), 1)
            replayed = FeatureGraph.from_data(preview.graph.to_data())
            self.assertEqual(preview.graph.body_names, replayed.body_names)
            self.assertAlmostEqual(preview.part.volume, replayed.latest_solid.volume)

    def test_patch_for_successive_extrusions_matches_complete_display(self):
        with TemporaryDirectory() as name:
            folder = Path(name)
            path = folder / 'assembly.step'
            cad.export_step(cad.Compound([assembly(), cad.Pos(-30, 0, 0) * cad.Box(5, 5, 2)]), path)
            session = Session()
            task = dict(kind='step', path=str(path), title='Import', has_part=False, mesh=False)
            stock = receive(folder, session.run(folder, task), None)
            for distance in (1., 2.):
                top = next(i for i, face in enumerate(stock.part.faces())
                           if face.normal_at().Z > .999 and abs(face.area - 30.) < 1e-6)
                previous = patch_source(stock.part, stock.display.mesh)
                self.assertIsNotNone(previous)
                request = dict(kind='extrude', args=[distance, 'join', 0., 0., False, None, 'distance', None, False],
                               picks=[[top, None]], options={}, reuse='candidate', patch=True)
                info = session.run(folder, request)
                self.assertIn('patch', info)
                updated = receive(folder, info, None, previous=previous)
                complete = updated.display.mesh
                self.assertLess(updated.display.changed_mesh.n_cells, complete.n_cells)
                self.assertNotIn(CAD_SOURCE, updated.display.changed_mesh.field_data)
                self.assertIsNone(patch_source(updated.part, stock.display.mesh))
                direct = DisplayMesh(updated.part).mesh
                np.testing.assert_array_equal(complete.points, direct.points)
                np.testing.assert_array_equal(complete.faces, direct.faces)
                for attr in ('cell_data', 'point_data'):
                    for key, values in getattr(direct, attr).items():
                        np.testing.assert_array_equal(values, getattr(complete, attr)[key])
                stock.display.mesh.GetPoints().Modified()
                with self.assertRaisesRegex(ValueError, 'model changed'):
                    receive(folder, info, None, previous=previous)
                stock = updated

    def test_changed_faces_reuse_only_matching_boundaries(self):
        from UI.model.display_patch import attach_patch, build_patch
        # A blind pocket leaves five original faces plus an added wall
        # and a floor. Two separate solids stay wholly unchanged.
        box = cad.Box(10, 10, 8).solid()
        far = [cad.Pos(x, 0, 0) * cad.Box(8, 8, 8).solid() for x in (-50, 50)]
        old = cad.Compound([box, *far])
        mesh = DisplayMesh(old).mesh
        previous = patch_source(old, mesh)
        self.assertIsNotNone(previous)
        with patch('UI.model.display_patch._ranges', side_effect=AssertionError('rescanned mesh')):
            self.assertIs(previous[3], patch_source(old, mesh)[3])
        changed = (box - cad.Pos(0, 0, 4) * cad.Cylinder(2, 4)).solid()
        result = cad.Compound([changed, *far])
        info, delta = build_patch(old, result, reuse_faces=True)
        self.assertEqual(len(info['ids']), 3)
        updated = attach_patch(result, previous, info, delta)
        direct = DisplayMesh(result).mesh
        np.testing.assert_array_equal(updated.points, direct.points)
        np.testing.assert_array_equal(updated.faces, direct.faces)
        for attr in ('cell_data', 'point_data'):
            for key, array in getattr(direct, attr).items():
                np.testing.assert_array_equal(getattr(updated, attr)[key], array)
        with patch('UI.model.display_patch._matching_seams', return_value=False):
            fallback, _ = build_patch(old, result, reuse_faces=True)
        self.assertEqual(len(fallback['ids']), len(changed.faces()))
        mesh.GetCellData().GetArray('face_id').Modified()
        self.assertIsNot(previous[3], patch_source(old, mesh)[3])
        with self.assertRaisesRegex(ValueError, 'model changed'):
            attach_patch(result, previous, info, delta)

    def test_reopened_new_body_recovers_stock_from_the_saved_assembly(self):
        from UI.main.profile_operation_history import ProfileOperationHistory
        from UI.model.geometry_worker import Stock, _extrude
        part = cad.Compound([cad.Pos(8 * i, 0, 0) * cad.Box(4, 4, 2).solid() for i in range(10)])
        graph = FeatureGraph([Feature('step', 'Imported', 'frozen_body',
                                      dict(brep=encode_body(part), imported_project=True))])
        top = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.normal_at().Z > .999)
        task = dict(kind='extrude', args=[14., 'new_body'], picks=[[top, None]], options={})
        _, edited = _extrude(Stock(graph.latest_solid, graph, None), task, None)
        saved = FeatureGraph.from_data(edited.to_data())
        plot = pv.Plotter(off_screen=True)
        self.addCleanup(plot.close)
        manager = ActionManager(plot)
        manager.install_parametric_graph(saved, prepared=DisplayMesh(saved.latest_solid))
        manager._display_stamp = manager._canonical_body_mesh.GetMeshMTime()
        with patch('UI.model.cad_pick_locator.DENSE_CELLS', 1), patch.object(jobs.process, 'prewarm'), \
                patch('UI.main.extrude_dialog.ExtrudeHandle'), patch.object(jobs.Job, 'start'), \
                patch.object(jobs.process, 'evaluate', side_effect=AssertionError('recomputed assembly')):
            for change in (False, True):
                history = ProfileOperationHistory(manager, saved.features[-1])
                dialog = history.dialog(None)
                self.addCleanup(dialog.deleteLater)
                self.assertTrue(plot.actors['main_part'].GetVisibility())
                self.assertFalse(dialog.buttons.button(W.QDialogButtonBox.Ok).isEnabled())
                if change:
                    dialog.distance.setValue(17.)
                history._stock_job.run()
                self.app.processEvents()
                self.assertIsNone(history._stock_job)
                stock, mesh = history.reusable_display()
                direct = DisplayMesh(stock).mesh
                np.testing.assert_array_equal(mesh.points, direct.points)
                np.testing.assert_array_equal(mesh.faces, direct.faces)
                if change:
                    self.assertIsNotNone(dialog._geometry_job)
                    self.assertIsNone(dialog.result_shape)
                else:
                    self.assertIs(dialog.result_shape, saved.latest_solid)
                    self.assertIs(history.rebuild_with(dialog), saved)
                dialog.reject()
                self.assertTrue(plot.actors['main_part'].GetVisibility())
        from UI.model.geometry_worker import edit_independent_prism
        prefix = saved.before(saved.features[-1].id)
        task.update(edit=(saved.features[-1].id, saved.features[-1].name),
                    args=[17., 'new_body', 0., 0., False, None, 'distance', None, False])
        cold = edit_independent_prism(task, prefix, mesh, Event(), None)
        self.assertAlmostEqual(cold.part.volume - saved.latest_solid.volume, 3 * 16)
        self.assertEqual(cold.graph.body_names, saved.body_names)
        self.assertEqual(cold.graph.features[-1].id, saved.features[-1].id)
        self.assertTrue(cold.display.matches(cold.part, .05))
        task['args'][1] = 'join'
        self.assertIsNone(edit_independent_prism(task, prefix, mesh, Event(), None))

    def test_timeline_new_body_keeps_feature_identity_and_opens_only_saved_faces(self):
        from UI.main.profile_operation_history import ProfileOperationHistory
        from UI.model.geometry_worker import Stock
        from UI.model import assembly_boolean
        part = cad.Compound([cad.Pos(8 * i, 0, 0) * cad.Box(4, 4, 2).solid() for i in range(10)])
        graph = FeatureGraph([Feature('step', 'Imported', 'frozen_body',
                                      dict(brep=encode_body(part), imported_project=True))])
        stock = graph.latest_solid
        source = DisplayMesh(stock).mesh
        top = next(i for i, face in enumerate(stock.faces()) if face.normal_at().Z > .999)
        session = Session()
        session.stock = Stock(stock, graph, source, validated=True, transferred=True)
        with TemporaryDirectory() as name:
            folder = Path(name)
            task = dict(kind='extrude', args=[14., 'new_body'], picks=[[top, None]],
                        options={}, reuse='stock', patch=True, part_delta=True)
            with patch('UI.model.solid_operations.valid_assembly', side_effect=AssertionError('rechecked import')):
                info = session.run(folder, task)
            from UI.model.geometry_exchange import receive_part
            result = receive(folder, info, graph, receive_part(folder, stock), patch_source(stock, source))
            self.assertEqual(len(result.part.solids()), 11)
            step = result.graph.features[-1]
            plot = pv.Plotter(off_screen=True)
            self.addCleanup(plot.close)
            manager = ActionManager(plot)
            manager.install_parametric_graph(result.graph, prepared=result.display)
            manager._display_stamp = manager._canonical_body_mesh.GetMeshMTime()
            manager._extrusion_source = graph, graph.evaluation_token, source, source.GetMeshMTime(), result.display.changed_mesh
            with patch('UI.model.cad_pick_locator.DENSE_CELLS', 1), patch.object(jobs.process, 'prewarm'), \
                    patch('UI.main.extrude_dialog.ExtrudeHandle'), \
                    patch('UI.main.timeline_preview.b123d_to_pro_mesh', side_effect=AssertionError('remeshed stock')), \
                    patch.object(jobs.Job, 'start', side_effect=AssertionError('recalculated saved dimensions')):
                history = ProfileOperationHistory(manager, step)
                self.assertEqual(len(history.profiles), 1)
                dialog = history.dialog(None)
                self.addCleanup(dialog.deleteLater)
                self.assertIs(dialog.result_shape, result.part)
                self.assertIs(history.rebuild_with(dialog), result.graph)
                dialog.reject()
            self.assertTrue(plot.actors['main_part'].GetVisibility())
            self.assertIsNone(assembly_boolean.verified_stock.get())
            task.update(edit=(step.id, step.name), args=[17., 'new_body'])
            info = session.run(folder, task)
            edited = receive(folder, info, graph, receive_part(folder, stock), patch_source(stock, source))
            self.assertEqual(edited.graph.features[-1].id, step.id)
            self.assertEqual(edited.graph.body_names, result.graph.body_names)
            self.assertAlmostEqual(edited.part.volume - result.part.volume, 3 * 16)

    def test_repeated_distances_match_only_complete_requests_on_the_same_stock(self):
        from UI.model import geometry_worker as worker
        part = cad.Compound([cad.Pos(8 * i, 0, 0) * cad.Box(4, 4, 2).solid() for i in range(10)])
        top = next(i for i, face in enumerate(part.faces()) if face.normal_at().Z > .999)
        session = Session()
        session.candidate = worker.Stock(part, None, DisplayMesh(part).mesh, validated=True)
        task = dict(kind='extrude', args=[14., 'join'], picks=[[top, None]], options={},
                    reuse='candidate', patch=True)
        with TemporaryDirectory() as name, patch.object(worker, '_extrude', wraps=worker._extrude) as exact:
            folder = Path(name)
            session.run(folder, task)
            initial = session.candidate.part
            task.update(reuse='stock')
            task['args'][0] = 17.
            session.run(folder, task)
            self.assertAlmostEqual(session.candidate.part.volume - initial.volume, 3 * 16)
            task['args'][0] = 14.
            session.run(folder, task)
            self.assertIs(session.candidate.part, initial)
            self.assertEqual(exact.call_count, 2)
            task['args'][1] = 'new_body'
            session.run(folder, task)
            self.assertEqual(len(session.candidate.part.solids()), 11)
            self.assertEqual(exact.call_count, 3)
            task['picks'][0][0] = next(i for i, face in enumerate(part.faces())
                                        if i != top and face.normal_at().Z > .999)
            session.run(folder, task)
            self.assertAlmostEqual(session.candidate.part.solids()[-1].center().X, 8.)
            self.assertEqual(len(session.stock.previews), 3)
            self.assertEqual(exact.call_count, 4)
            task['picks'][0][0] = top
            task['args'][1] = 'join'
            session.stock = worker.Stock(part, None, DisplayMesh(part).mesh, validated=True)
            session.run(folder, task)
            self.assertEqual(exact.call_count, 5)

    def test_transferred_assembly_and_normals_match_full_mesh(self):
        with TemporaryDirectory() as name:
            folder = Path(name)
            path = folder / 'test.step'
            cad.export_step(assembly(), path)
            task = dict(kind='step', path=str(path), title='Import', has_part=False, mesh=False)
            result = receive(folder, Session().run(folder, task), None)
            previous = result.part
            self.assertEqual(len(previous.solids()), 2)
            self.assertEqual(result.display.mesh.point_data.active_normals_name, 'Normals')
            self.assertEqual(result.display.mesh.cell_data.active_normals_name, 'Normals')
            updated = cad.Compound([previous.solids()[1], cad.Box(5, 6, 5)])
            with patch.object(display_splice, '_assemble', wraps=display_splice._assemble) as assemble:
                combined = assembled_mesh(updated, (previous, result.display.mesh))
            assemble.assert_called_once()
            direct = DisplayMesh(updated).mesh
            np.testing.assert_array_equal(combined.points, direct.points)
            np.testing.assert_array_equal(combined.faces, direct.faces)
            for attr in ('cell_data', 'point_data'):
                for key, array in getattr(direct, attr).items():
                    np.testing.assert_array_equal(getattr(combined, attr)[key], array)

    def test_overlap_cannot_silently_discard_larger_body(self):
        smaller = cad.Box(2, 2, 2).solid()
        larger = cad.Pos(3, 0, 0) * cad.Box(6, 4, 4).solid()
        tool = cad.Pos(-1, 0, 0) * cad.Box(2, 2, 2).solid()
        for lost in (smaller, larger):
            joined = _checked_join(lost, {1: smaller, 2: larger}, tool)
            self.assertAlmostEqual(joined.volume, larger.volume + 8.)

    def test_import_cache_requires_identical_topology_even_at_same_path(self):
        with TemporaryDirectory() as name:
            folder = Path(name)
            path = folder / 'model.step'
            task = dict(kind='step', path=str(path), title='Import', has_part=False, mesh=False)
            session = Session()
            cad.export_step(assembly(), path)
            first = receive(folder, session.run(folder, task), None)
            with patch('UI.model.geometry_worker.assembled_mesh', wraps=assembled_mesh) as build:
                again = receive(folder, session.run(folder, task), None)
                build.assert_not_called()
                self.assertIsNot(again.part, first.part)
                self.assertEqual(again.display.mesh.field_data[CAD_SOURCE][0], id(again.part))
                np.testing.assert_array_equal(again.display.mesh.points, first.display.mesh.points)
                cad.export_step(cad.Box(4, 5, 6), path)
                modified = receive(folder, session.run(folder, task), None)
                build.assert_called_once()
                self.assertAlmostEqual(modified.part.volume, 120)
                self.assertEqual(modified.display.mesh.n_cells, 12)

    def test_direct_and_parametric_sketch_previews_agree(self):
        with TemporaryDirectory() as name:
            folder = Path(name)
            shape = assembly()
            base = Feature('stock', 'Stock', 'frozen_body', dict(brep=encode_body(shape)))
            plane = Feature('xy', 'XY', 'datum_plane', dict(normal=[0., 0., 1.]))
            sketch = Feature('sketch', 'Circle', 'planar_sketch',
                             dict(entities=[dict(type='circle', center=[10., 0.], radius=1.)]), 'xy')
            graph = FeatureGraph([base, plane, sketch])
            task = dict(kind='extrude', args=[3., 'new_body', 0., 0., False, None, 'distance', None, False],
                        options={}, has_part=True, mesh=False)
            request = dict(task, graph=graph.to_data(), sketch_picks=[['sketch', 0, None]])
            preview = receive(folder, Session().run(folder, request), graph)
            self.assertEqual(preview.graph.features[-1].input_id, 'sketch')
            self.assertAlmostEqual(preview.part.volume, shape.volume + 3 * np.pi)
            cold = FeatureGraph.from_data(preview.graph.to_data())
            self.assertAlmostEqual(cold.latest_solid.volume, preview.part.volume)
            write_part(folder / 'input.bin', shape)
            write_part(folder / 'profile-0.bin', graph.results['sketch'].profiles[0])
            direct = dict(task, profile_count=1, normal=[0., 0., 1.])
            result = receive(folder, Session().run(folder, direct), None)
            self.assertIsNone(result.graph)
            self.assertAlmostEqual(result.part.volume, preview.part.volume)

    def test_cancelled_before_launch(self):
        cancel = Event()
        cancel.set()
        with patch.object(jobs.process, 'warm', side_effect=AssertionError('worker started')):
            self.assertIsNone(jobs.process.evaluate({}, cancel=cancel))

    def test_explicit_and_automatic_cut_scopes_survive_background_transfer(self):
        graph = FeatureGraph([Feature('stock', 'Stock', 'frozen_body', dict(brep=encode_body(assembly())))])
        part = graph.latest_solid
        top = next(i for i, face in enumerate(part.faces())
                   if face.normal_at().Z > .999 and abs(face.area - 30.) < 1e-6)
        task = dict(kind='extrude', args=[-1., 'cut', 0., 0., False, None, 'distance', None, False],
                    picks=[[top, None]], graph=graph.to_data(), has_part=True, mesh=False)
        with TemporaryDirectory() as name:
            folder = Path(name)
            for mode in ('explicit', 'auto'):
                with self.subTest(mode=mode):
                    request = dict(task, options={'affected_face_indices': [top]} if mode == 'explicit' else {})
                    if mode == 'auto':
                        request['scope'] = ['cut', mode, list(graph.body_names['stock'])]
                    result = receive(folder, Session().run(folder, request), graph)
                    feature = result.graph.features[-1]
                    self.assertNotIn('affected_face_indices', feature.parameters)
                    if mode == 'explicit':
                        self.assertIn('reference', feature.parameters['affected'][0])
                    else:
                        touched = result.graph.reviewed_touched[feature.id]
                        self.assertEqual(len(touched), 1)
                        self.assertEqual(feature.parameters['extrude_cut_targets']['bodies'], list(touched))
                    cold = FeatureGraph.from_data(result.graph.to_data())
                    self.assertAlmostEqual(result.part.volume, part.volume - 30.)
                    self.assertAlmostEqual(cold.latest_solid.volume, result.part.volume)

    def test_scoped_cut_skips_far_exact_bounds(self):
        from UI.model.extrude_cut_scope import scoped_boolean
        solids = [cad.Pos(10 * i, 0, 0) * cad.Box(4, 4, 4).solid() for i in range(10)]
        stock = cad.Compound(solids)
        tool = cad.Pos(20, 0, 2) * cad.Box(2, 2, 2).solid()
        original = cad.Solid.bounding_box
        checked = []

        def exact(solid, *args, **kwargs):
            checked.append(solid)
            return original(solid, *args, **kwargs)

        with patch.object(cad.Solid, 'bounding_box', exact):
            result = scoped_boolean(stock, tool, list(range(len(solids))), 'cut')
        self.assertEqual(result.touched, (2,))
        self.assertAlmostEqual(result.shape.volume, 636.)
        self.assertFalse(any(s.is_same(solids[-1]) for s in checked))

    def test_graph_edited_in_place_invalidates_worker_cache(self):
        graph = FeatureGraph([Feature('stock', 'Stock', 'frozen_body', dict(brep=encode_body(assembly())))])
        part = graph.latest_solid
        key = jobs._identity(part, graph)
        self.assertTrue(jobs._matches(key, part, graph))
        graph.edit('stock', name='Renamed')
        self.assertFalse(jobs._matches(key, part, graph))

    def test_busy_dialog_ignores_outdated_results_and_rejects_during_calculation(self):
        plot = pv.Plotter(off_screen=True)
        self.addCleanup(plot.close)
        manager = ActionManager(plot)
        stock = assembly()
        manager.commit_result(stock)
        manager._display_stamp = manager._canonical_body_mesh.GetMeshMTime()
        top = next(i for i, face in enumerate(stock.faces()) if face.normal_at().Z > .999)
        manager.set_extrusion_face_profiles([top])
        with patch('UI.main.extrude_dialog.ExtrudeHandle'), patch('UI.model.cad_pick_locator.DENSE_CELLS', 1), \
                patch.object(jobs.Job, 'start'):
            dialog = ExtrudeDialog(manager, manager.extrusion_profile_indices())
            self.addCleanup(dialog.deleteLater)
            dialog.distance.setValue(1.)
            dialog.flush_preview()
            first = dialog._geometry_job
            self.assertFalse(dialog.buttons.button(W.QDialogButtonBox.Ok).isEnabled())
            self.assertIn('extrude_drag_guide', plot.actors)
            guide = plot.actors['extrude_drag_guide']
            dialog.distance.setValue(2.)
            dialog.flush_preview()
            self.assertIs(plot.actors['extrude_drag_guide'], guide)
            second = dialog._geometry_job
            self.assertTrue(first.cancel.is_set())
            first.signals.part_ready.emit()
            first.signals.preview.emit(pv.Cube())
            first.signals.finished.emit(None, 'stale')
            self.app.processEvents()
            self.assertNotIn('extrude_preview', plot.actors)
            self.assertEqual(dialog.message.text(), 'Calculating exact extrusion…')
            second.signals.part_ready.emit()
            self.app.processEvents()
            self.assertEqual(dialog.message.text(), 'Preparing model display…')
            self.assertFalse(dialog.buttons.button(W.QDialogButtonBox.Ok).isEnabled())
            self.assertIsNone(dialog.result_shape)
            new = cad.Box(5, 6, 5)
            display = DisplayMesh(new)
            display.changed_mesh = display.mesh.copy()
            second.signals.preview.emit(display.changed_mesh)
            self.app.processEvents()
            drawn = plot.actors['extrude_preview']
            self.assertIsNone(dialog.result_shape)
            self.assertFalse(dialog.buttons.button(W.QDialogButtonBox.Ok).isEnabled())
            second.signals.finished.emit(GeometryResult(new, None, display, ()), '')
            self.app.processEvents()
            self.assertIs(plot.actors['extrude_preview'], drawn)
            self.assertIs(dialog.result_shape, new)
            self.assertNotIn('extrude_drag_guide', plot.actors)
            dialog.distance.setValue(3.)
            dialog.flush_preview()
            last = dialog._geometry_job
            dialog.reject()
            self.assertTrue(last.cancel.is_set())
            last.signals.finished.emit(GeometryResult(new, None, DisplayMesh(new), ()), '')
            self.app.processEvents()
            self.assertIs(manager.current_part, stock)
            self.assertNotIn('extrude_preview', plot.actors)
            self.assertNotIn('extrude_drag_guide', plot.actors)

    def test_step_cannot_land_in_a_different_tab(self):
        window = W.QMainWindow()
        self.addCleanup(window.deleteLater)
        manager = Mock(current_part=None, parametric_graph=None, active_component_occurrence=None)
        manager.reusable_display.return_value = None
        docs = SimpleNamespace(current=object(), can_edit_for_project_drop=lambda: True)
        owner = SimpleNamespace(action_manager=manager, window=window, documents=docs,
                                shell_language=SimpleNamespace(text=str), report_status=Mock())
        with patch.object(jobs.Job, 'start'):
            jobs.import_step_async(owner, 'part.step', 'Import')
            docs.current = object()
            owner._step_job.signals.finished.emit(object(), '')
            self.app.processEvents()
            manager.commit_result.assert_not_called()
            self.assertIsNone(owner._step_job)
            owner.report_status.assert_called_once()
