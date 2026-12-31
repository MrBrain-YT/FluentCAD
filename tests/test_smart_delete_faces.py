"""Viewport Delete on actual OCCT chamfers and fillets, including undo branches."""
import math
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets
from PySide6.QtWidgets import QApplication

from UI.main.content import LayoutManager
from UI.main.smart_delete import delete_selected_faces
from UI.model.ActionManager import ActionManager
from UI.model.ModelConverter import CAD_SOURCE
from UI.model.delete_face_heal import delete_face_heal
from UI.model.direct_document_mode import direct_document_root, enter_direct_document
from UI.model.face_edit_feature import resolve_face_targets
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference


def treated_box(kind='chamfer', size=1., *, top=False):
    base = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
    graph = FeatureGraph([base])
    part = graph.latest_solid
    edges = [make_reference(base.id, part, 'edge', i, graph.body_names[base.id], body_frame=True)
             for i, edge in enumerate(part.edges())
             if (edge.center().Z > 2.99 if top else abs(edge.tangent_at(.5).Z) > .99)]
    args = {'edges': edges, 'distance' if kind == 'chamfer' else 'radius': size}
    operation = Feature.create('Four edges', kind, args, base.id)
    return graph.inserting(1, [operation])


def treatments(part):
    """Index the physical corners by coordinates, independent of face ordering."""
    return {i: tuple(round(x, 6) for x in face.center()) for i, face in enumerate(part.faces())
            if face.geom_type == cad.GeomType.CYLINDER or max(map(abs, face.normal_at())) < .99}


class SmartDeleteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.owner = LayoutManager.__new__(LayoutManager)
        self.owner.report_status = Mock()
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        self.manager = self.owner.action_manager = ActionManager(plotter)

    def install(self, graph):
        self.manager.install_parametric_graph(graph, reset_history=True)
        return list(treatments(self.manager.current_part))

    def select(self, *indices):
        for n, index in enumerate(indices):
            self.manager.select_scene_target(('face', index), extend=bool(n))

    def unchanged(self):
        m = self.manager
        graph, part = m.parametric_graph, m.current_part
        data = graph.to_data() if graph is not None else None
        history = m.graph_undo.copy(), m.graph_redo.copy(), m.undo_stack.copy(), m.redo_stack.copy()
        timeline = m.timeline.entries.copy(), m.timeline.cursor
        self.assertFalse(delete_selected_faces(self.owner))
        self.assertIs(m.parametric_graph, graph)
        self.assertIs(m.current_part, part)
        if graph is not None:
            self.assertEqual(graph.to_data(), data)
        self.assertEqual(history, (m.graph_undo, m.graph_redo, m.undo_stack, m.redo_stack))
        self.assertEqual(timeline, (m.timeline.entries, m.timeline.cursor))
        self.owner.report_status.assert_called()

    def test_single_click_removes_one_of_four_chamfers_and_preserves_history(self):
        m = self.manager
        graph = treated_box()
        picks = self.install(graph)
        self.assertEqual(len(picks), 4)
        chosen = picks[1]
        original = m.current_part
        remaining = treatments(original)
        remaining.pop(chosen)
        self.assertAlmostEqual(original.volume, 468.)
        with patch.object(m, '_pick_scene_target', return_value=('face', chosen)):
            m._on_click()
        self.assertEqual(m.selected_face_ids, {chosen})
        with patch.object(self.owner, 'open_face_edit', side_effect=AssertionError('unexpected dialog')):
            self.assertTrue(delete_selected_faces(self.owner))
        after = m.parametric_graph
        self.assertEqual(after.features[:-1], graph.features)
        step = after.features[-1]
        self.assertEqual((step.kind, step.input_id), ('delete_face_heal', graph.latest_solid_id))
        self.assertEqual(set(step.parameters), {'target_faces'})
        self.assertEqual(resolve_face_targets(step.parameters['target_faces'], original, step.input_id,
                                             graph.body_names[step.input_id], pinned=True), [chosen])
        self.assertAlmostEqual(m.current_part.volume, 471.)
        self.assertEqual(set(treatments(m.current_part).values()), set(remaining.values()))
        self.assertEqual(len(m.graph_undo), 1)
        self.assertFalse(m.selected_face_ids)
        self.assertEqual(m.selected_face_id, -1)
        self.assertTrue(m.undo_solid())
        self.assertEqual(m.parametric_graph.to_data(), graph.to_data())
        self.assertAlmostEqual(m.current_part.volume, 468.)
        self.assertTrue(m.redo_solid())
        self.assertEqual(m.parametric_graph.to_data(), after.to_data())
        self.assertAlmostEqual(m.current_part.volume, 471.)
        self.assertEqual(set(treatments(m.current_part).values()), set(remaining.values()))

    def test_native_stall_can_be_cancelled_or_timed_out_without_mutating_the_document(self):
        manager = self.manager
        index = self.install(treated_box())[0]
        self.select(index)
        for cancel in (True, False):
            with self.subTest(cancel=cancel):
                jobs, ticks, dialogs = [], [], []
                self.owner.window = QtWidgets.QMainWindow()
                self.addCleanup(self.owner.window.close)
                def start(process, folder):
                    jobs.append(process)
                    process.start(getattr(sys, '_base_executable', sys.executable),
                                  ['-c', 'import time; time.sleep(10)'])

                def check():
                    if QApplication.activeModalWidget() is not None:
                        dialogs.append(QApplication.activeModalWidget())
                    text = self.owner.window.statusBar().currentMessage()
                    if 'Esc' not in text:
                        return
                    ticks.append(text)
                    if cancel:
                        QtTest.QTest.keyClick(self.owner.window, QtCore.Qt.Key_Escape)

                timer = QtCore.QTimer()
                timer.timeout.connect(check)
                timer.start(20)
                try:
                    with (patch('UI.main.heal_process._start', start),
                          patch('UI.main.heal_process.TIMEOUT_MS', 700)):
                        self.unchanged()
                finally:
                    timer.stop()
                self.assertTrue(ticks)
                self.assertFalse(dialogs)
                self.assertEqual(self.owner.window.statusBar().currentMessage(), '')
                self.assertEqual(len(jobs), 1)
                self.assertEqual(jobs[0].state(), QtCore.QProcess.NotRunning)
                self.assertEqual(manager.selected_face_ids, {index})
                self.assertFalse(manager._deleting_faces)
                message = self.owner.report_status.call_args.args[0]
                self.assertIn('cancelled' if cancel else 'timed out', message)

    def test_multiple_then_single_without_expanding_the_previous_operation(self):
        m = self.manager
        picks = self.install(treated_box())
        remaining = treatments(m.current_part)
        self.select(picks[0], picks[2])
        remaining.pop(picks[0])
        remaining.pop(picks[2])
        self.assertTrue(delete_selected_faces(self.owner))
        self.assertAlmostEqual(m.current_part.volume, 474.)
        self.assertEqual(set(treatments(m.current_part).values()), set(remaining.values()))
        self.assertEqual(len(m.graph_undo), 1)
        next_face = next(iter(treatments(m.current_part)))
        mesh = m.plotter.actors['main_part'].mapper.dataset
        cell = np.flatnonzero(mesh.cell_data['face_id'] == next_face)[0]
        m.on_cell_picked({'orig_extract_id': cell})
        self.assertEqual(m.selected_face_id, next_face)
        self.assertFalse(m.selected_face_ids)
        self.assertTrue(delete_selected_faces(self.owner))
        self.assertNotIn('face_highlight', m.plotter.actors)
        self.assertAlmostEqual(m.current_part.volume, 477.)
        self.assertEqual(len(m.graph_undo), 2)
        self.assertTrue(m.undo_solid())
        self.assertAlmostEqual(m.current_part.volume, 474.)
        self.assertTrue(m.undo_solid())
        self.assertAlmostEqual(m.current_part.volume, 468.)

    def test_touching_chamfers_keep_all_unselected_bevels(self):
        picks = self.install(treated_box(top=True))
        self.select(picks[0])
        self.assertTrue(delete_selected_faces(self.owner))
        self.assertEqual(len(treatments(self.manager.current_part)), 3)
        self.assertAlmostEqual(self.manager.current_part.volume, 466.6666666667)

    def test_move_retains_body_local_chamfer_selection(self):
        graph = treated_box()
        move = Feature.create('Shift', 'move', {'translation': [40, 0, 0]}, graph.latest_solid_id)
        picks = self.install(graph.inserting(len(graph.features), [move]))
        self.select(picks[0])
        self.assertTrue(delete_selected_faces(self.owner))
        after = self.manager.parametric_graph
        self.assertEqual(after.features[-1].input_id, move.id)
        self.assertAlmostEqual(after.latest_solid.volume, 471.)
        self.assertAlmostEqual(after.latest_solid.bounding_box().min.X, 35.)

    def test_two_rounds_in_parametric_and_direct_document_modes(self):
        m = self.manager
        for direct in (False, True):
            with self.subTest(direct=direct):
                graph = treated_box('fillet')
                if direct:
                    graph = enter_direct_document(graph)
                picks = self.install(graph)
                self.select(picks[1], picks[-1])
                self.assertTrue(delete_selected_faces(self.owner))
                healed = 480. - 2 * 6 * (1 - math.pi / 4)
                self.assertAlmostEqual(m.current_part.volume, healed)
                self.assertEqual(len(treatments(m.current_part)), 2)
                self.assertEqual(len(m.graph_undo), 1)
                if direct:
                    self.assertEqual(direct_document_root(m.parametric_graph), direct_document_root(graph))
                    self.assertEqual(len(m.parametric_graph.features), 1)
                self.assertTrue(m.undo_solid())
                self.assertAlmostEqual(m.current_part.volume, graph.latest_solid.volume)
                self.assertTrue(m.redo_solid())
                self.assertAlmostEqual(m.current_part.volume, healed)

    def test_snapshot_keeps_unselected_solid_and_has_one_undo(self):
        m = self.manager
        other = cad.Box(3, 4, 5).solid().translate((24, 0, 0))
        source = cad.Part([treated_box().latest_solid.solid(), other])
        m.display_result(source)
        self.select(next(iter(treatments(source))))
        self.assertTrue(delete_selected_faces(self.owner))
        self.assertTrue(m.current_part.solids()[1].is_same(other))
        self.assertAlmostEqual(m.current_part.volume, 471. + 60.)
        self.assertEqual(len(m.undo_stack), 1)
        self.assertTrue(m.undo_solid())
        self.assertIs(m.current_part, source)
        self.assertTrue(m.redo_solid())
        self.assertAlmostEqual(m.current_part.volume, 471. + 60.)

    def test_snapshot_circular_treatments_keep_the_other_rim(self):
        m = self.manager
        for operation, kind in ((cad.chamfer, cad.GeomType.CONE), (cad.fillet, cad.GeomType.TORUS)):
            with self.subTest(kind=kind):
                stock = cad.Cylinder(5, 10)
                source = operation(stock.edges().filter_by(cad.GeomType.CIRCLE), 1)
                m.display_result(source)
                self.select(next(i for i, face in enumerate(source.faces()) if face.geom_type == kind))
                self.assertTrue(delete_selected_faces(self.owner))
                self.assertAlmostEqual(m.current_part.volume, (stock.volume + source.volume) / 2)
                self.assertEqual(len(m.current_part.faces().filter_by(kind)), 1)

    def test_empty_mixed_whole_body_and_busy_selections_are_inert(self):
        m = self.manager
        picks = self.install(treated_box())
        self.unchanged()
        m.select_scene_target(('body', picks[0]))
        self.unchanged()
        m.project_selection.select({('body', 0)})
        self.unchanged()
        stock = next(i for i in range(len(m.current_part.faces())) if i not in picks)
        self.select(picks[0], stock)
        self.unchanged()
        self.select(picks[0])
        for field, value in (('selected_edge_indices', {0}), ('selected_vertices', {(1, 2, 3): None}),
                             ('selected_profile_indices', [0]), ('selected_scene_actors', {object(): None}),
                             ('active_tool', object()), ('sketch_editing', True), ('interaction_locked', True),
                             ('active_component_occurrence', 'component'), ('pending_sketch', True),
                             ('selected_face_id', picks[2]), ('selected_face_ids', {picks[0], 9999})):
            with self.subTest(field=field), patch.object(m, field, value):
                self.unchanged()
        with patch.object(m.project_selection, 'components', {'part'}):
            self.unchanged()
        with patch.object(self.owner, 'timeline_preview', object(), create=True):
            self.unchanged()

    def test_narrow_stock_between_large_chamfers_is_not_a_target(self):
        m = self.manager
        self.install(treated_box(size=3.7))
        narrow = min(enumerate(m.current_part.faces()), key=lambda pair: pair[1].area)[0]
        self.select(narrow)
        self.unchanged()

    def test_one_wall_or_explicit_group_removes_hole_pocket_or_boss(self):
        m = self.manager
        stock = cad.Box(10, 8, 6)
        tool = cad.Cylinder(1, 4).translate((0, 0, 3))
        for solid in (stock - cad.Cylinder(1, 10), stock - tool, stock + tool):
            with self.subTest(volume=solid.volume):
                m.display_result(solid)
                side = next(iter(treatments(solid)))
                caps = [i for i, face in enumerate(solid.faces()) if face.area < 4]
                if caps:
                    self.select(side)
                    self.assertTrue(delete_selected_faces(self.owner))
                    self.assertAlmostEqual(m.current_part.volume, stock.volume)
                    self.assertTrue(m.undo_solid())
                self.select(side, *caps)
                self.assertTrue(delete_selected_faces(self.owner))
                self.assertAlmostEqual(m.current_part.volume, stock.volume)
                self.assertEqual(len(m.current_part.faces()), 6)
                self.assertTrue(m.undo_solid())
                self.assertAlmostEqual(m.current_part.volume, solid.volume)

    def test_stale_mesh_graph_and_reference_cannot_change_the_selected_face(self):
        m = self.manager
        graph = treated_box()
        picks = self.install(graph)
        self.select(picks[0])
        actor = m.plotter.actors['main_part']
        mesh = actor.mapper.dataset
        mesh.field_data[CAD_SOURCE] = np.array([0], dtype=np.uint64)
        self.unchanged()
        mesh.field_data[CAD_SOURCE] = np.array([id(m.current_part)], dtype=np.uint64)
        with patch.object(m, 'parametric_graph', treated_box()):
            self.unchanged()
        with patch.object(m, 'selected_face_id', picks[1]), patch.object(m, 'selected_face_ids', {picks[1]}):
            self.unchanged()
        wrong = make_reference(graph.latest_solid_id, m.current_part, 'face', picks[2],
                               graph.body_names[graph.latest_solid_id], body_frame=True)
        with patch('UI.model.smart_delete_faces.make_reference', return_value=wrong):
            self.unchanged()

    def test_ctrl_thread_and_independent_bore_keep_threaded_opening_in_one_edit(self):
        from test_face_delete_models import _frozen
        from UI.model.solid_details import thread_face

        blank = cad.Solid.make_box(30, 18, 6).translate((-15, -9, 0))
        stock = blank.cut(cad.Solid.make_cylinder(3, 6).translate((-7, 0, 0)))
        extra = stock.cut(cad.Solid.make_cylinder(2, 6).translate((7, 0, 0)))
        wall = next(f for f in extra.faces() if f.geom_type == cad.GeomType.CYLINDER and f.radius == 3)
        graph = _frozen(thread_face(extra, wall, 1.5, .4, left=True))
        self.install(graph)
        m = self.manager
        thread = next(i for i, f in enumerate(m.current_part.faces()) if f.geom_type == cad.GeomType.BSPLINE)
        bore = next(i for i, f in enumerate(m.current_part.faces())
                    if f.geom_type == cad.GeomType.CYLINDER and f.radius == 2)
        for choices in ((thread,), (thread, bore)):
            self.select(*choices)
            self.assertTrue(delete_selected_faces(self.owner))
            self.assertEqual(len(m.graph_undo), 1)
            self.assertEqual(len(m.parametric_graph.features), 2)
            for state in (m.parametric_graph, FeatureGraph.from_data(m.parametric_graph.to_data())):
                body = state.latest_solid
                self.assertFalse(state.blocked)
                self.assertFalse(body.is_inside((-7, 0, 3)))
                self.assertEqual(body.is_inside((7, 0, 3)), bore in choices)
                self.assertAlmostEqual(body.volume, (stock if bore in choices else extra).volume, places=5)
                self.assertFalse(body.faces().filter_by(cad.GeomType.BSPLINE))
            self.assertTrue(m.undo_solid())
            self.assertEqual(m.parametric_graph.to_data(), graph.to_data())

    def test_failed_or_cancelled_expansion_keeps_original_pick_and_no_undo(self):
        from test_face_delete_models import _frozen
        from UI.model.delete_face_heal import HealStopped

        graph = _frozen(cad.Box(20, 12, 8) - cad.Cylinder(2, 6).translate((0, 0, 3)))
        self.install(graph)
        side = next(i for i, f in enumerate(self.manager.current_part.faces())
                    if f.geom_type == cad.GeomType.CYLINDER)
        self.select(side)
        with patch('UI.main.smart_delete.prepare_face_delete', side_effect=HealStopped('cancel')) as prepare:
            self.unchanged()
            prepare.assert_called_once()
        with patch('UI.main.smart_delete.prepare_face_delete', side_effect=ValueError('failed')) as prepare:
            self.unchanged()
            self.assertEqual(len(prepare.call_args.args[-1]), 2)
        self.assertEqual(self.manager.selected_face_ids, {side})

    def test_split_step_loft_is_one_edit_even_from_the_smaller_strip(self):
        from test_face_delete_models import _frozen
        from test_freeform_transition import _lofted_corner, _partition, _step

        stock, blended = _lofted_corner()
        graph = _frozen(_step(_partition(blended)))
        self.install(graph)
        m = self.manager
        pieces = m.current_part.faces().filter_by(cad.GeomType.BSPLINE)
        self.select(m.current_part.faces().index(min(pieces, key=lambda f: f.area)))
        with patch('UI.main.smart_delete.remove_in_worker', side_effect=AssertionError('unexpected worker')):
            self.assertTrue(delete_selected_faces(self.owner))
        self.assertEqual(len(m.graph_undo), 1)
        self.assertEqual(len(m.parametric_graph.features[-1].parameters['target_faces']), 2)
        for state in (m.parametric_graph, FeatureGraph.from_data(m.parametric_graph.to_data())):
            self.assertFalse(state.blocked)
            self.assertAlmostEqual(state.latest_solid.volume, stock.volume, places=6)
            self.assertFalse(state.latest_solid.faces().filter_by(cad.GeomType.BSPLINE))
        self.assertTrue(m.undo_solid())
        self.assertEqual(m.parametric_graph.to_data(), graph.to_data())

    def test_damaged_thread_recognition_is_scoped_to_one_delete(self):
        from test_damaged_thread import _clip, _threaded
        from test_face_delete_models import _frozen
        from UI.model import remove_modeled_thread as threads

        blank = cad.Solid.make_cylinder(4., 6.)
        graph = _frozen(_clip(_threaded(blank), 3.7))
        m = self.manager
        self.install(graph)
        index = next(i for i, f in enumerate(m.current_part.faces()) if f.geom_type == cad.GeomType.BSPLINE)
        with patch.object(threads, 'restore_interrupted_wall', wraps=threads.restore_interrupted_wall) as repair:
            for _ in range(2):
                repair.reset_mock()
                self.select(index)
                self.assertTrue(delete_selected_faces(self.owner))
                # The builder checks every reconstructed patch. Check the
                # exact shells on insertion instead of remaking the cut.
                self.assertEqual(repair.call_count, 1)
                self.assertAlmostEqual(m.current_part.volume, _clip(blank, 3.7).volume, places=5)
                self.assertTrue(m.undo_solid())
                self.assertEqual(m.parametric_graph.to_data(), graph.to_data())

    def test_two_independent_step_transitions_include_only_their_own_patches(self):
        from test_face_delete_models import _frozen
        from test_freeform_transition import _lofted_corner, _partition, _step, _variable
        from UI.model.heal_worker import encode
        from UI.model.smart_delete_faces import prepare_face_delete
        from UI.model.solid_topology import has_closed_edges

        stock, blended = _lofted_corner()
        drill = cad.Solid.make_cylinder(1, 20, cad.Plane((8, 10, -1)))
        drilled, = blended.cut(drill).solids()
        blank = _partition(drilled)
        edge, = [e for e in blank.edges() if (e.center() - cad.Vector(20, 18, 8)).length < 1.e-7]
        graph = _frozen(_step(_variable(blank, edge)))
        self.install(graph)
        m = self.manager
        original = m.current_part
        before = encode(original.wrapped)
        volume = original.volume
        faces = m.current_part.faces()
        indices = sorted((i for i, f in enumerate(faces) if f.geom_type == cad.GeomType.BSPLINE),
                         key=lambda i: faces[i].center().X)
        self.assertEqual(len(indices), 3)
        self.select(indices[0], indices[-1])

        def checked(*args):
            candidate = prepare_face_delete(*args)
            # Check before viewport tessellation updates OCCT's display flags.
            self.assertEqual(encode(original.wrapped), before)
            return candidate

        with (patch('UI.main.smart_delete.remove_in_worker', side_effect=AssertionError('unexpected worker')),
              patch('UI.main.smart_delete.prepare_face_delete', side_effect=checked)):
            self.assertTrue(delete_selected_faces(self.owner))
        self.assertEqual(len(m.graph_undo), 1)
        for state in (m.parametric_graph, FeatureGraph.from_data(m.parametric_graph.to_data())):
            self.assertFalse(state.blocked)
            self.assertEqual(len(state.features[-1].parameters['target_faces']), 3)
            result = state.latest_solid
            self.assertTrue(result.is_valid and has_closed_edges(result))
            self.assertAlmostEqual(result.volume, stock.cut(drill).volume, places=6)
            self.assertFalse(result.is_inside((8, 10, 4)))
        self.assertTrue(m.undo_solid())
        self.assertIs(m.current_part, original)
        self.assertAlmostEqual(m.current_part.volume, volume, places=7)
        self.assertEqual(m.parametric_graph.to_data(), graph.to_data())

    def test_thread_and_one_patch_of_a_split_loft_in_a_single_click(self):
        from test_damaged_thread import _threaded
        from test_face_delete_models import _frozen
        from test_freeform_transition import _lofted_corner, _partition

        stock, blended = _lofted_corner()
        drill = cad.Solid.make_cylinder(3, 20, cad.Plane((11, 10, -1)))
        drilled, = blended.cut(drill).solids()
        threaded = _threaded(drilled, length=6.)
        near, = [f for f in threaded.faces().filter_by(cad.GeomType.BSPLINE) if f.center().X < 5]
        graph = _frozen(_partition(threaded, face=near))
        self.install(graph)
        m = self.manager
        faces = m.current_part.faces()
        ids = [i for i, f in enumerate(faces) if f.geom_type == cad.GeomType.BSPLINE]
        self.assertEqual(len([i for i in ids if faces[i].center().X < 5]), 2)
        self.select(next(i for i in ids if faces[i].center().X > 5),
                    next(i for i in ids if faces[i].center().X < 5))
        with patch('UI.main.smart_delete.remove_in_worker', side_effect=AssertionError('unexpected worker')):
            self.assertTrue(delete_selected_faces(self.owner))
        self.assertEqual(len(m.graph_undo), 1)
        for state in (m.parametric_graph, FeatureGraph.from_data(m.parametric_graph.to_data())):
            self.assertFalse(state.blocked)
            self.assertAlmostEqual(state.latest_solid.volume, stock.cut(drill).volume, places=5)
            self.assertFalse(state.latest_solid.is_inside((11, 10, 4)))
        self.assertTrue(m.undo_solid())
        self.assertEqual(m.parametric_graph.to_data(), graph.to_data())

    def test_checked_repair_does_not_authorize_another_body_or_another_edit(self):
        from UI.model.repair_review import matches_repair, remember_repair, repair_review

        body = cad.Solid.make_box(4, 5, 6)
        picked = tuple(body.faces()[:2])
        result = cad.Solid.make_box(4, 6, 6)
        with repair_review():
            remember_repair(body, picked, result)
            self.assertFalse(matches_repair(body, picked[:1], result))
            self.assertFalse(matches_repair(result, picked, result))
            with self.assertRaises(ValueError):
                matches_repair(body, picked, result.moved(cad.Pos(1, 0, 0)))
            remember_repair(body, picked, result)
            self.assertTrue(matches_repair(body, reversed(picked), cad.Part([result]).solids()[0]))
            self.assertFalse(matches_repair(body, picked, result))
            remember_repair(body, picked, result)
        self.assertFalse(matches_repair(body, picked, result))

    def test_history_probe_after_undo_keeps_the_displayed_thread_unchanged(self):
        from test_remove_detail_history import _thread, _append, _pilot
        from UI.model.heal_worker import encode
        from UI.model.remove_detail_history import prepare_detail_removal

        shaft = Feature.create('Shaft', 'primitive', {'type': 'cylinder', 'dimensions': [4., 6.]})
        flat = {'type': 'box', 'operation': 'cut', 'dimensions': [5., 12., 12.], 'position': [5., 0., 0.]}
        clipped = _append(_thread(FeatureGraph([shaft])), 'primitive', flat)
        graph = _pilot(_pilot(clipped, .5, -1.), -.7, 1.)
        self.install(graph)
        m = self.manager
        self.select(next(i for i, f in enumerate(m.current_part.faces()) if f.geom_type == cad.GeomType.BSPLINE))
        self.assertTrue(delete_selected_faces(self.owner))
        self.assertTrue(m.undo_solid())
        part = m.current_part
        crest = next(i for i, f in enumerate(part.faces()) if f.geom_type == cad.GeomType.CYLINDER and f.radius > 3.)
        before = encode(part.wrapped)
        candidate = prepare_detail_removal(m.parametric_graph, part, [crest])
        self.assertIsNotNone(candidate)
        self.assertEqual(encode(part.wrapped), before)
        self.assertEqual(m.parametric_graph.to_data(), graph.to_data())

    def test_history_fallback_does_not_move_a_later_hole_or_run_on_cancel(self):
        from test_remove_detail_history import _thread, _append, _ref
        from UI.model.delete_face_heal import HealStopped
        from UI.model.split_face_review import same_patch_locus

        shaft = Feature.create('Shaft', 'primitive', {'type': 'cylinder', 'dimensions': [4., 6.]})
        graph = _thread(FeatureGraph([shaft]))
        cap = next(i for i, f in enumerate(graph.latest_solid.faces())
                   if f.geom_type == cad.GeomType.PLANE and f.normal_at().Z > .99)
        graph = _append(graph, 'hole', {'face': _ref(graph, 'face', cap), 'diameter': 2., 'depth': 2.})
        self.install(graph)
        m = self.manager
        index = next(i for i, f in enumerate(m.current_part.faces()) if f.geom_type == cad.GeomType.BSPLINE)
        pilot = next(f for f in m.current_part.faces() if f.geom_type == cad.GeomType.CYLINDER and f.radius < 2.)
        self.select(index)
        with patch('UI.main.smart_delete.prepare_face_delete', side_effect=HealStopped('cancel')):
            self.unchanged()
        with patch('UI.main.smart_delete.prepare_face_delete', side_effect=ValueError('no local repair')):
            self.assertTrue(delete_selected_faces(self.owner))
        self.assertEqual(len(m.graph_undo), 1)
        for state in (m.parametric_graph, FeatureGraph.from_data(m.parametric_graph.to_data())):
            self.assertTrue(state.features[1].suppressed)
            self.assertFalse(state.latest_solid.faces().filter_by(cad.GeomType.BSPLINE))
            self.assertTrue(any(same_patch_locus(pilot, f) for f in state.latest_solid.faces()))
        self.assertTrue(m.undo_solid())
        self.assertEqual(m.parametric_graph.to_data(), graph.to_data())

    def test_wrong_heal_kernel_failure_and_failed_install_preserve_redo(self):
        m = self.manager
        picks = self.install(treated_box())
        self.select(picks[0])
        self.assertTrue(delete_selected_faces(self.owner))
        self.assertTrue(m.undo_solid())
        self.select(picks[0])
        wrong = delete_face_heal(m.current_part, [picks[1]])
        with patch('UI.model.face_edit_feature.delete_face_heal', return_value=wrong):
            self.unchanged()
        with patch('UI.model.face_edit_feature.delete_face_heal', side_effect=ValueError('kernel error')):
            self.unchanged()
        with patch.object(m, 'timeline_callback', side_effect=RuntimeError('scene error')):
            self.unchanged()
        self.assertEqual(m.selected_face_ids, {picks[0]})
        self.assertTrue(m.redo_solid())
        self.assertAlmostEqual(m.current_part.volume, 471.)


if __name__ == '__main__':
    unittest.main()
