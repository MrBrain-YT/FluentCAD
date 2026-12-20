"""Exact referenced Move/Copy geometry, archive and viewport behavior."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf
from PySide6 import QtCore, QtTest, QtWidgets
from shiboken6 import isValid
import pyvista as pv

import test_component_position_set as component_fixture
import test_fusion_fillet_flow as flow_fixture
from test_component_rigid_capture import captured
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.main.extrude_dialog import TransformDialog
from UI.main.component_rigid_dialog import RigidPositionSetDialog
from UI.main.model_browser import ModelBrowser
from UI.main.referenced_move_edit import ReferencedMoveEditDialog
from UI.main.parametric_operations import commit_parametric_operation
from UI.model.ActionManager import ActionManager
from UI.model.body_visibility import solid_body_reference
from UI.model.component_motion_coordinates import coordinates_in_frame, motion_in_root
from UI.model.component_rigid_motion import RootRigidMotion, same_world_placement
from UI.model.component_spatial_pattern import resolve_spatial_axis, spatial_axis_reference
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.referenced_move import REFERENCED_MOVE, move_frame_options, referenced_move_values
from UI.model.referenced_move_points import serialize_move_point
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.user_coordinate_system import FRAME_AXIS, USER_FRAME, coordinate_frame


def setup_graph():
    box = Feature.create('Bracket', 'primitive', {
        'type': 'box', 'dimensions': [2., 4., 7.], 'position': [8., 4., 2.],
    })
    support = Feature.create('Bearing', 'primitive', {
        'type': 'cylinder', 'dimensions': [3., 12.], 'position': [20., 12., 3.],
    }, box.id)
    frame = Feature.create('Fixture UCS', 'datum_plane', {
        'method': USER_FRAME, 'references': [{'kind': 'coordinates', 'point': [0., 0., 0.]}],
        'angles': [0., 0., 'heading'], 'offsets': [3., 4., 5.],
    })
    axis = Feature.create('Fixture X axis', 'datum_axis', {
        'method': FRAME_AXIS, 'axis': 'X', 'references': [{'kind': 'plane', 'feature_id': frame.id}],
    })
    graph = FeatureGraph([box, support, frame, axis], {'heading': '90 deg', 'swing': '45 deg', 'travel': '4 mm'})
    return graph, support, frame, axis


def feature_for(graph, recipe, *, indices=(0,), copying=False):
    source = graph.latest_solid_id
    bodies = list(graph.latest_solid.solids())
    names = graph.body_names[source]
    return Feature.create('Move/Copy', 'move', {REFERENCED_MOVE: recipe, 'copy': copying,
        'body_targets': [solid_body_reference(bodies, names, index) for index in indices],
    }, source)


def add(graph, feature):
    return graph.inserting(len(graph.features), [feature])


def xyz(value):
    return tuple(value)


def support_index(shape, kind, body_index=1):
    entity = {'line': 'edges', 'circle': 'edges', 'cylinder': 'faces'}[kind]
    geometry = {'line': cad.GeomType.LINE, 'circle': cad.GeomType.CIRCLE, 'cylinder': cad.GeomType.CYLINDER}[kind]
    local = getattr(shape.solids()[body_index], entity)()
    return next(i for i, item in enumerate(getattr(shape, entity)())
                if item.geom_type == geometry and any(item.is_same(part_item) for part_item in local))


class ReferencedMoveModelTest(unittest.TestCase):
    def assertVector(self, actual, expected):
        np.testing.assert_allclose(xyz(actual), xyz(expected), atol=1e-8, rtol=0.)

    def test_move_along_named_axes_tracks_orientation_and_preserves_sibling(self):
        graph, source, frame, _ = setup_graph()
        first, second = graph.latest_solid.solids()
        recipe = {'mode': 'translate', 'frame': frame.id, 'values': ['travel', 2., 0.]}
        feature = feature_for(graph, recipe)
        moved = add(graph, feature)
        self.assertEqual(feature_dependencies(feature), {source.id, frame.id})
        after, untouched = moved.latest_solid.solids()
        self.assertTrue(second.is_same(untouched))
        self.assertEqual(moved.body_names[feature.id], graph.body_names[source.id])
        self.assertVector(after.center() - first.center(), (-2., 4., 0.))
        moved.set_parameters({'heading': '0 deg', 'travel': '3 mm', 'swing': '45 deg'})
        self.assertVector(moved.latest_solid.solids()[0].center() - first.center(), (3., 2., 0.))

    def test_point_to_position_applies_frame_origin_and_copies_without_moving_source(self):
        graph, source, frame, _ = setup_graph()
        shape = graph.latest_solid
        index = next(i for i, v in enumerate(shape.vertices()) if any(v.is_same(w) for w in shape.solids()[0].vertices()))
        start = shape.vertices()[index].center()
        reference = make_reference(source.id, shape, 'vertex', index, graph.body_names[source.id], body_frame=True)
        guide = graph.results[frame.id]
        local_target = (3., 7., -2.)
        target = guide.from_local_coords(local_target)
        recipe = {'mode': 'position', 'frame': frame.id, 'values': list(local_target), 'origin': reference}
        operation = feature_for(graph, recipe, copying=True)
        moved = add(graph, operation)
        self.assertEqual(len(moved.latest_solid.solids()), 3)
        for original, stationary in zip(shape.solids(), moved.latest_solid.solids()[:2], strict=True):
            self.assertTrue(original.is_same(stationary))
        duplicate = moved.latest_solid.solids()[2]
        self.assertVector(duplicate.center() - shape.solids()[0].center(), target - start)
        self.assertTrue(any((v.center() - target).length < 1e-8 for v in duplicate.vertices()))
        self.assertEqual(moved.body_names[operation.id][:2], graph.body_names[source.id])

    def test_world_and_oblique_datum_axis_match_exact_opencascade_transform(self):
        graph, source, frame, axis = setup_graph()
        oblique = replace(frame, parameters={**frame.parameters, 'angles': [33., 29., 11.]})
        graph = graph.replacing(oblique)
        frames = ({'kind': 'world', 'axis': 'Y'}, {'kind': 'datum', 'source': axis.id},
                  {'kind': 'frame', 'source': frame.id, 'axis': 'Y'})
        shape, names = graph.latest_solid, graph.body_names[source.id]
        for choice in frames:
            for reverse in (False, True):
                with self.subTest(choice=choice, reverse=reverse):
                    recipe = {'mode': 'axis', 'axis': choice, 'angle': 'swing', 'reverse': reverse}
                    moved = add(graph, feature_for(graph, recipe))
                    native = resolve_spatial_axis(choice, graph.results, graph.body_names)
                    transform = gp_Trsf()
                    transform.SetRotation(gp_Ax1(gp_Pnt(*native.position), gp_Dir(*native.direction)),
                                          (.25 if not reverse else -.25) * np.pi)
                    expected = shape.solids()[0].moved(cad.Location(transform))
                    obtained = moved.latest_solid.solids()[0]
                    self.assertVector(obtained.center(), expected.center())
                    for vertex in expected.vertices():
                        self.assertTrue(any((result.center() - vertex.center()).length < 1e-8
                                            for result in obtained.vertices()))
        zero_recipe = {'mode': 'axis', 'axis': frames[0], 'angle': 360., 'reverse': False}
        translation, rotation, _ = referenced_move_values(zero_recipe, shape, source.id, names,
            (0,), graph.results, graph.features, lambda value, _: float(value))
        self.assertEqual(translation + rotation, (0.,) * 6)

    def test_native_axes_and_start_end_sign_are_preserved(self):
        graph, source, _, _ = setup_graph()
        shape = graph.latest_solid
        names = graph.body_names[source.id]
        for kind, body_index in (('line', 0), ('circle', 1), ('cylinder', 1)):
            with self.subTest(kind=kind):
                index = support_index(shape, kind, body_index)
                choice = spatial_axis_reference(shape, source.id, names, kind, index)
                recipe = {'mode': 'axis', 'axis': choice, 'angle': 90., 'reverse': False}
                operation = feature_for(graph, recipe)
                candidate = add(graph, operation)
                native = resolve_spatial_axis(choice, graph.results, graph.body_names)
                transform = gp_Trsf()
                transform.SetRotation(gp_Ax1(gp_Pnt(*native.position), gp_Dir(*native.direction)), np.pi / 2)
                self.assertVector(candidate.latest_solid.solids()[0].center(),
                                  shape.solids()[0].moved(cad.Location(transform)).center())
                self.assertTrue(candidate.latest_solid.solids()[1].is_same(shape.solids()[1]))

    def test_suppressed_datum_and_wrong_semantic_frame_are_rejected(self):
        graph, source, frame, _ = setup_graph()
        recipe = {'mode': 'position', 'frame': frame.id, 'values': [1., 2., 3.], 'origin': {'kind': 'edge'}}
        broken = feature_for(graph, recipe)
        with self.assertRaisesRegex(ValueError, 'named body vertex'):
            add(graph, broken)
        move = feature_for(graph, {'mode': 'translate', 'frame': frame.id, 'values': [1., 2., 3.]})
        captured = add(graph, move)
        self.assertIn(move.id, captured.with_suppression([frame.id], True).blocked)
        plain = Feature.create('Not a named frame', 'datum_plane', {'origin': [7., 8., 9.]})
        graph = add(graph, plain)
        wrong = feature_for(graph, {'mode': 'translate', 'frame': plain.id, 'values': [1., 2., 3.]})
        with self.assertRaisesRegex(ValueError, 'named coordinate system'):
            add(graph, wrong)
        with self.assertRaisesRegex(ValueError, 'later step'):
            feature = feature_for(graph, {'mode': 'translate', 'frame': 'missing', 'values': [1., 2., 3.]})
            add(graph, feature)

    def test_schema_refuses_mixed_legacy_transforms_and_duplicate_body_targets(self):
        graph, _, _, axis = setup_graph()
        recipe = {'mode': 'axis', 'axis': {'kind': 'datum', 'source': axis.id}, 'angle': 3., 'reverse': False}
        operation = feature_for(graph, recipe)
        for changes, error in (({'pivot': [1., 2., 3.]}, 'cannot combine'),
                               ({'copy': 1}, 'cannot combine'),
                               ({'body_targets': operation.parameters['body_targets'] * 2}, 'same body'),
                               ({REFERENCED_MOVE: {**recipe, 'angle': 361.}}, 'finite rotation angle'),
                               ({REFERENCED_MOVE: {**recipe, 'reverse': 'false'}}, 'Invalid referenced Move')):
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValueError, error):
                    add(graph, replace(operation, parameters={**operation.parameters, **changes}))

    def test_circle_center_and_edge_midpoint_have_exact_associative_targets(self):
        graph, source, _, _ = setup_graph()
        first, second = graph.latest_solid.solids()
        names = graph.body_names[source.id]
        point = serialize_move_point(graph.latest_solid, source.id, names, 'midpoint',
                                     support_index(graph.latest_solid, 'line', 0))
        target = serialize_move_point(graph.latest_solid, source.id, names, 'rim_center',
                                      support_index(graph.latest_solid, 'circle'))
        edge_i = support_index(graph.latest_solid, 'line', 0)
        edge = graph.latest_solid.edges()[edge_i]
        midpoint = (edge.position_at(0.) + edge.position_at(1.)) * .5
        rim_z = graph.latest_solid.edges()[support_index(graph.latest_solid, 'circle')].center().Z
        operation = feature_for(graph, {'mode': 'points', 'origin': point, 'destination': target})
        moved = add(graph, operation)
        self.assertTrue(second.is_same(moved.latest_solid.solids()[1]))
        self.assertVector(moved.latest_solid.solids()[0].center() - first.center(),
                          cad.Vector(20., 12., rim_z) - midpoint)

    def test_point_pairs_refuse_moving_targets_without_copy_and_wrong_geometry(self):
        graph, source, _, _ = setup_graph()
        shape = graph.latest_solid
        names = graph.body_names[source.id]
        circle, = [i for i, e in enumerate(shape.edges()) if e.geom_type == cad.GeomType.CIRCLE and e.center().Z < 4.]
        with self.assertRaisesRegex(ValueError, 'straight edge'):
            serialize_move_point(shape, source.id, names, 'midpoint', circle)
        first = serialize_move_point(shape, source.id, names, 'midpoint', support_index(shape, 'line', 0))
        vertices = shape.vertices()
        index = next(i for i, vertex in enumerate(vertices) if any(vertex.is_same(v) for v in shape.solids()[0].vertices()))
        other = serialize_move_point(shape, source.id, names, 'vertex', index)
        recipe = {'mode': 'points', 'origin': first, 'destination': other}
        with self.assertRaisesRegex(ValueError, 'stationary body'):
            add(graph, feature_for(graph, recipe))
        copy = add(graph, feature_for(graph, recipe, copying=True))
        self.assertEqual(len(copy.latest_solid.solids()), 3)
        self.assertTrue(copy.latest_solid.solids()[0].is_same(shape.solids()[0]))

    def test_construction_target_moves_and_suppresses_without_substituting_a_fixed_point(self):
        graph, source, frame, _ = setup_graph()
        point = Feature.create('Registered inspection point', 'datum_point',
            {'method': 'point', 'references': [{'kind': 'coordinates', 'point': [13., 7., 8.]}]})
        graph = add(graph, point)
        cyl = graph.latest_solid.solids()[1]
        rim = support_index(graph.latest_solid, 'circle')
        z = graph.latest_solid.edges()[rim].center().Z
        anchor = serialize_move_point(graph.latest_solid, source.id, graph.body_names[source.id], 'rim_center', rim)
        for target, position in (({'kind': 'datum_point', 'source': point.id}, cad.Vector(13., 7., 8.)),
                                 ({'kind': 'frame_origin', 'source': frame.id}, graph.results[frame.id].origin),
                                 ({'kind': 'origin'}, cad.Vector(0, 0, 0))):
            with self.subTest(target=target):
                recipe = {'mode': 'points', 'origin': anchor, 'destination': target}
                step = feature_for(graph, recipe, indices=(1,))
                candidate = add(graph, step)
                self.assertVector(candidate.latest_solid.solids()[1].center() - cyl.center(),
                                  position - cad.Vector(20., 12., z))
                if identity := target.get('source'):
                    self.assertIn(identity, feature_dependencies(step))
                    self.assertIn(step.id, candidate.with_suppression([identity], True).blocked)

    def test_rotated_component_frame_is_available_as_a_body_reference(self):
        graph, components, _ = component_fixture.set_fixture()
        ids = component_fixture.selected_ids(graph, components)
        fixture = RootRigidMotion(translation=(2., 3., 4.), rotation=(0., 0., 90.), pivot=(5., 8., 1.))
        graph, _ = captured(graph, (ids[0],), (fixture,))
        self.assertIn({'component': components[0].id}, [ref for _, ref in move_frame_options(graph)])
        motion = feature_for(graph, {'mode': 'translate', 'frame': {'component': components[0].id},
                                     'values': [6., 0., 0.]}, indices=(3,))
        self.assertIn(components[0].id, feature_dependencies(motion))
        moved = add(graph, motion)
        self.assertVector(moved.latest_solid.solids()[3].center() - graph.latest_solid.solids()[3].center(), (0., 6., 0.))
        self.assertTrue(moved.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        for source in ({'kind': 'component_axis', 'source': components[0].id, 'axis': 'X'},):
            step = feature_for(graph, {'mode': 'axis', 'axis': source, 'angle': 35., 'reverse': True}, indices=(3,))
            axis_origin = fixture.location().position
            direction = cad.Vertex(1., 0., 0.).moved(fixture.location()).center() - axis_origin
            trsf = gp_Trsf()
            trsf.SetRotation(gp_Ax1(gp_Pnt(*axis_origin), gp_Dir(*direction)), np.radians(-35.))
            result = add(graph, step)
            self.assertVector(result.latest_solid.solids()[3].center(),
                              graph.latest_solid.solids()[3].moved(cad.Location(trsf)).center())

    def test_pose_coordinates_roundtrip_at_gimbal_lock_and_near_half_turn(self):
        local = coordinate_frame((50., -200., 63.), angles=(47., 26., -19.))
        for angles in ((0., 90., 0.), (179.9, -35., 54.2), (-46.2, 0., 1.), (0., 0., 360.)):
            motion = RootRigidMotion((1.234567890123, -3.4, 17.), angles, (21., 8., -51.))
            after = motion_in_root(coordinates_in_frame(motion, local), local)
            self.assertTrue(same_world_placement(motion.location(), after.location()))
            self.assertVector(after.pivot, motion.pivot)

    def test_position_in_project_coordinates_accepts_exact_rim_center(self):
        graph, source, _, _ = setup_graph()
        shape = graph.latest_solid
        rim = support_index(shape, 'circle')
        z = shape.edges()[rim].center().Z
        role = serialize_move_point(shape, source.id, graph.body_names[source.id], 'rim_center', rim)
        step = feature_for(graph, {'mode': 'position', 'frame': None, 'origin': role,
                                   'values': [7., '2 cm', 3.]}, indices=(1,))
        result = add(graph, step)
        self.assertVector(result.latest_solid.solids()[1].center() - shape.solids()[1].center(), (-13., 8., 3. - z))

    def test_archive_roundtrip_and_legacy_marker_guard(self):
        graph, _, frame, _ = setup_graph()
        move = feature_for(graph, {'mode': 'translate', 'frame': frame.id, 'values': ['travel', 0., 0.]})
        completed = add(graph, move)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'referenced-move.fcad'
            save_snapshot(filename, completed.latest_solid, [], [], feature_graph=completed)
            with ZipFile(filename) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 255)
            self.assertEqual(load_snapshot(filename, include_feature_graph=True)[-1].to_data(), completed.to_data())
            manifest['version'] = 254
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(filename, 'w') as archive:
                for name, data in files.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'referenced Move archive version'):
                load_snapshot(filename, include_feature_graph=True)


class ReferencedMovePanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def scene(self):
        graph, source, frame, axis = setup_graph()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        dialog = TransformDialog(manager, 'move')
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.addCleanup(dialog.reject)
        dialog.scope.setCurrentIndex(dialog.scope.findData('all'))
        return dialog, manager, graph, source, frame, axis

    def test_named_frame_controls_hide_old_fields_and_save_expression(self):
        dialog, manager, graph, _source, frame, _axis = self.scene()
        controls = dialog.referenced_move
        dialog.move_mode.setCurrentIndex(dialog.move_mode.findData('translate'))
        controls.frame.setCurrentIndex(controls.frame.findData(frame.id))
        self.assertTrue(controls.xyz[0].apply_input('travel + 2 mm'))
        controls.xyz[1].setValue(2.)
        self.assertTrue(dialog.flush_preview())
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertFalse(dialog.form.isRowVisible(dialog.controls['dX']))
        self.assertTrue(dialog.form.isRowVisible(controls.xyz[0]))
        self.assertIsNone(dialog.handle)
        commit_parametric_operation(manager, dialog)
        saved = manager.parametric_graph.features[-1]
        self.assertEqual(saved.parameters[REFERENCED_MOVE]['values'], ['travel + 2 mm', 2., 0.])
        for before, after in zip(graph.latest_solid.solids(), manager.current_part.solids(), strict=True):
            np.testing.assert_allclose(xyz(after.center() - before.center()), (-2., 6., 0.), atol=1e-8)

    def test_picking_native_axis_requires_correct_geometry_and_cancel_is_nonmutating(self):
        dialog, manager, graph, _source, _frame, _axis = self.scene()
        controls = dialog.referenced_move
        dialog.move_mode.setCurrentIndex(dialog.move_mode.findData('rotate'))
        controls.axis.setCurrentIndex(controls.axis.findData('cylinder'))
        controls.angle.setValue(30.)
        dialog.select_move_anchor('axis')
        with patch.object(manager, '_get_face_under_mouse', return_value=(0, None)):
            dialog.scene_click()
        self.assertEqual(dialog.move_anchor_pick, 'axis')
        idx = support_index(graph.latest_solid, 'cylinder')
        with patch.object(manager, '_get_face_under_mouse', return_value=(idx, None)):
            dialog.scene_click()
        self.assertIsNone(dialog.move_anchor_pick)
        self.assertEqual(controls.edge_or_face, idx)
        self.assertIsNotNone(controls.highlight)
        self.assertFalse(controls.highlight.GetPickable())
        self.assertTrue(dialog.flush_preview())
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        dialog.reject()
        self.assertIsNone(controls.highlight)
        self.assertIs(manager.parametric_graph, graph)
        self.assertIs(manager.current_part, graph.latest_solid)

    def test_stale_graph_prevents_a_referenced_move_from_committing(self):
        dialog, manager, graph, _source, _frame, axis = self.scene()
        controls = dialog.referenced_move
        dialog.move_mode.setCurrentIndex(dialog.move_mode.findData('rotate'))
        controls.axis.setCurrentIndex(controls.axis.findData({'kind': 'datum', 'source': axis.id}))
        controls.angle.setValue(15.)
        self.assertTrue(dialog.flush_preview())
        replacement = graph.with_suppression([axis.id], True)
        manager.install_parametric_graph(replacement)
        self.assertTrue(dialog.flush_preview())
        self.assertIsNone(dialog.result_shape)
        with self.assertRaisesRegex(ValueError, 'model changed'):
            commit_parametric_operation(manager, dialog)
        self.assertIs(manager.parametric_graph, replacement)


class ReferencedMoveWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self, dialog):
        if dialog is None:
            return
        if isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        dispose_viewport_test_widget(dialog)

    def load(self, graph):
        manager = self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        return manager

    def open_move(self):
        self.owner.plotter.setFocus()
        self.app.processEvents()
        QtTest.QTest.keyClick(self.owner.plotter, QtCore.Qt.Key_M)
        dialog = self.owner.active_operation_dialog
        self.addCleanup(self.close_owned, dialog)
        return dialog

    def test_midpoint_to_datum_with_m_then_timeline_relink_and_undo(self):
        graph, source, frame, _ = setup_graph()
        manager = self.load(graph)
        dialog = self.open_move()
        self.assertIsInstance(dialog, TransformDialog)
        # Keep the Bearing untouched while moving the Bracket.
        dialog._move_selected = {0}
        dialog.picking_geometry = False
        dialog.move_mode.setCurrentIndex(dialog.move_mode.findData('points'))
        control = dialog.referenced_move
        control.precise.setChecked(True)
        control.points.combos['source'].setCurrentIndex(control.points.combos['source'].findData('midpoint'))
        choice = {'kind': 'frame_origin', 'source': frame.id}
        control.points.combos['destination'].setCurrentIndex(control.points.combos['destination'].findData(choice))
        self.assertIsNotNone(control.points.markers.get('destination'))
        shape = graph.latest_solid
        edge_id = support_index(shape, 'line', 0)
        edge = shape.edges()[edge_id]
        face = next(i for i, face in enumerate(shape.faces()) if any(edge.is_same(e) for e in face.edges()))
        control.points.buttons['source'].click()
        with (patch.object(manager, '_get_face_under_mouse', return_value=(face, None)),
              patch.object(manager, '_nearest_edge', return_value=edge_id)):
            manager._on_click()
        self.assertIn('source', control.points.markers)
        self.assertFalse(control.points.markers['source'][1].GetPickable())
        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        first_graph = manager.parametric_graph
        first = first_graph.features[-1]
        self.assertEqual(first.id, first_graph.latest_solid_id)
        self.assertEqual(first.parameters[REFERENCED_MOVE]['destination'], choice)
        self.assertEqual(first.input_id, source.id)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertFalse(control.points.markers)
        editor = self.owner.edit_feature_settings(first)
        self.addCleanup(self.close_owned, editor)
        self.assertIsInstance(editor, ReferencedMoveEditDialog)
        self.assertTrue(editor.property('anchorUnderCube'))
        self.assertEqual(manager.operation_scene_click.__self__, editor)
        self.assertFalse(editor.ok.isEnabled())
        destination = editor.points.combos['destination']
        destination.setCurrentIndex(destination.findData({'kind': 'origin'}))
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        editor.ok.click()
        self.assertEqual(manager.parametric_graph.feature_step(first.id).parameters[REFERENCED_MOVE]['destination'],
                         {'kind': 'origin'})
        self.assertEqual(len(manager.graph_undo), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), first_graph.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_timeline_axis_review_retains_later_feature_then_cancel_keeps_live_graph(self):
        graph, _, _, axis = setup_graph()
        step = feature_for(graph, {'mode': 'axis', 'axis': {'kind': 'datum', 'source': axis.id},
                                   'angle': 'swing', 'reverse': False})
        graph = add(graph, step)
        last = Feature.create('Later solid', 'primitive', {
            'type': 'box', 'dimensions': [3., 3., 5.], 'position': [40., 5., 5.],
        }, step.id)
        full = add(graph, last)
        manager = self.load(full)
        editor = self.owner.edit_feature_settings(step)
        self.addCleanup(self.close_owned, editor)
        before = editor.axis_cue.key
        self.assertIsNotNone(before)
        self.assertFalse(editor.axis_cue.actor.GetPickable())
        editor.reverse.setChecked(True)
        editor.review()
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        self.assertEqual(editor.candidate.latest_solid_id, last.id)
        np.testing.assert_allclose(editor.axis_cue.key[1], -np.asarray(before[1]))
        editor.reject()
        self.assertIsNone(editor.axis_cue.actor)
        self.assertIs(manager.parametric_graph, full)
        self.assertFalse(manager.graph_undo)

    def test_ribbon_component_selection_uses_root_poses_and_named_frame_handles(self):
        graph, components, _ = component_fixture.set_fixture()
        frame = Feature.create('Tilted fixture', 'datum_plane', {'method': USER_FRAME,
            'references': [{'kind': 'coordinates', 'point': [0., 0., 0.]}], 'angles': [22., 63., 90.]})
        graph = add(graph, frame)
        manager = self.load(graph)
        browser = self.owner.model_browser = ModelBrowser(self.owner.window)
        self.addCleanup(dispose_viewport_test_widget, browser)
        browser.refresh(manager)
        identity = component_fixture.selected_ids(graph, components)[0]
        row = next(item for item in browser.component_rows() if item.data(0, browser.COMPONENT_ROLE)[0] == identity)
        row.setSelected(True)
        dialog = self.open_move()
        self.assertIsInstance(dialog, RigidPositionSetDialog)
        recorded = dialog.staged[0]
        dialog.coordinates.setCurrentIndex(dialog.coordinates.findData(frame.id))
        self.assertEqual(dialog.staged[0], recorded)
        dialog.fields[0].setValue(12.)
        dialog.angle_fields[2].setValue(23.)
        dialog.finish_move_drag()
        current = dialog.staged[0]
        basis = graph.results[frame.id]
        np.testing.assert_allclose(current.translation, np.asarray(tuple(basis.x_dir)) * 12., atol=1e-8)
        np.testing.assert_allclose(dialog.handles.native.basis[1], tuple(basis.y_dir), atol=1e-8)
        dialog.manipulator.setCurrentIndex(dialog.manipulator.findData(True))
        np.testing.assert_allclose(dialog.handles.native.rotation_basis()[2], tuple(basis.z_dir), atol=1e-8)
        dialog.coordinates.setCurrentIndex(0)
        self.assertEqual(dialog.staged[0], current)
        dialog.capture.click()
        self.assertEqual(len(manager.graph_undo), 1)
        event = manager.parametric_graph.features[-1]
        self.assertEqual(event.parameters['placements'][0]['motion'], current.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
