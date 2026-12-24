"""Move Faces can shift exact axial ends without changing the surviving walls."""
from dataclasses import replace
from math import pi
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.move_axial_caps import (
    AxialCapMotion, CAP_NORMAL_DISTANCE, MOVE_AXIAL_CAPS, MOVE_AXIAL_CAPS_ARCHIVE, review_axial_cap_motions,
)
from UI.model.move_face_groups import FaceMotion, MOVE_FACE_GROUPS
from UI.model.snapshot import load_snapshot, save_snapshot
import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_move_face_groups import record


def cap_index(shape, normal, *, center=None):
    indices = [i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.PLANE
               and face.normal_at().dot(normal) >= 1.-1.e-9
               and (center is None or (face.center() - center).length < 1.e-6)]
    index, = indices
    return index


def native_wall(shape, kind):
    side, = [face for face in shape.faces() if face.geom_type == kind]
    return BRepAdaptor_Surface(side.wrapped, True)


class NativeAxialCapTest(unittest.TestCase):
    def test_conical_wall_extends_on_its_original_tilted_axis_and_other_solid_stays(self):
        foot = cad.Vector(10., -4., 7.)
        axis = cad.Vector(0., 1., 2.).normalized()
        cone = cad.Solid.make_cone(6., 4., 10., cad.Plane(foot, z_dir=axis))
        neighbor = cad.Solid.make_box(2., 3., 4., cad.Plane((40., 10., -4.)))
        aggregate = cad.Part([cone, neighbor])
        top = cap_index(aggregate, axis, center=foot + axis * 10.)
        moved, owners = review_axial_cap_motions(aggregate, [AxialCapMotion(top, tuple(axis * 2.))])
        self.assertEqual(owners, (0,))
        self.assertTrue(moved.solids()[1].is_same(neighbor))
        result = moved.solids()[0]
        self.assertAlmostEqual(result.volume, pi * 12. * (6.**2 + 6.*3.6 + 3.6**2) / 3., places=6)
        before, after = [native_wall(solid, cad.GeomType.CONE).Cone() for solid in (cone, result)]
        self.assertAlmostEqual(before.SemiAngle(), after.SemiAngle(), places=10)
        np.testing.assert_allclose(before.Apex().Coord(), after.Apex().Coord(), atol=1e-8)
        cap_index(result, -axis, center=foot)
        cap_index(result, axis, center=foot + axis * 12.)
        self.assertAlmostEqual(cone.volume, pi * 10. * (6.**2 + 6.*4. + 4.**2) / 3., places=6)

    def test_opposed_tube_caps_move_independently_in_either_order(self):
        z = cad.Vector(0., 0., 1.)
        tube = cad.Solid.make_cylinder(6., 10.).cut(cad.Solid.make_cylinder(2., 10.))
        motions = (
            AxialCapMotion(cap_index(tube, z), (0., 0., 4.)),
            AxialCapMotion(cap_index(tube, -z), (0., 0., 2.5)),
        )
        for rows in (motions, motions[::-1]):
            moved, owners = review_axial_cap_motions(tube, rows)
            self.assertEqual(owners, (0,))
            self.assertAlmostEqual(moved.volume, pi * (36.-4.) * 11.5, places=6)
            caps = [face for face in moved.faces() if face.geom_type == cad.GeomType.PLANE]
            self.assertEqual(sorted(round(face.center().Z, 6) for face in caps), [2.5, 14.])
            self.assertEqual([len(face.inner_wires()) for face in caps], [1, 1])
            radii = [BRepAdaptor_Surface(face.wrapped, True).Cylinder().Radius()
                     for face in moved.faces() if face.geom_type == cad.GeomType.CYLINDER]
            np.testing.assert_allclose(sorted(radii), (2., 6.), atol=1e-8)

    def test_prismatic_cap_keeps_off_center_through_opening_and_untouched_bottom(self):
        box = cad.Solid.make_box(14., 11., 8.)
        tool = cad.Solid.make_cylinder(1.5, 8., cad.Plane((4., 6., 0.)))
        body = box.cut(tool)
        z = cad.Vector(0., 0., 1.)
        top = cap_index(body, z)
        moved, _ = review_axial_cap_motions(body, [AxialCapMotion(top, (0., 0., -2.5))])
        self.assertAlmostEqual(moved.volume, (14.*11.-pi*1.5**2)*5.5, places=6)
        new_top = moved.faces()[cap_index(moved, z)]
        self.assertAlmostEqual(new_top.center().Z, 5.5)
        hole, = new_top.inner_wires()
        circle, = hole.edges()
        np.testing.assert_allclose(tuple(circle.arc_center), (4., 6., 5.5), atol=1e-8)
        self.assertAlmostEqual(circle.radius, 1.5)
        self.assertAlmostEqual(moved.faces()[cap_index(moved, -z)].center().Z, 0.)

    def test_invalid_moves_are_refused_instead_of_changing_shape(self):
        z = cad.Vector(0., 0., 1.)
        body = cad.Solid.make_cone(5., 3., 10.)
        top = cap_index(body, z)
        wall = next(i for i, face in enumerate(body.faces()) if face.geom_type == cad.GeomType.CONE)
        before = body.volume
        plausible = AxialCapMotion(top, (0., 0., 1.))
        for motions, message in (
                ((plausible, plausible), 'distinct'),
                ((AxialCapMotion(wall, (0., 0., 1.)),), 'planar'),
                ((AxialCapMotion(top, (1., 0., 2.)),), 'cap normal'),
                ((AxialCapMotion(top, (0., 0., 2.), (0., 1., 0.)),), 'translation only'),
                ((AxialCapMotion(top, (0., 0., -20.)),), 'cross or collapse'),
                ((AxialCapMotion(top, (0., 0., 20.)),), 'cross the apex'),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    review_axial_cap_motions(body, motions)
                self.assertEqual(body.volume, before)

    def test_group_feature_replays_signed_expression_and_requires_its_archive_version(self):
        body = cad.Solid.make_cone(6., 4., 10.)
        source = _frozen(body)
        graph = FeatureGraph([source], {'travel': '2 mm'})
        shape = graph.latest_solid
        names = graph.body_names[source.id]
        z = cad.Vector(0., 0., 1.)
        rows = [record(shape, source.id, names,
                       FaceMotion((cap_index(shape, normal),), (0., 0., distance), (0., 0., 0.), (0., 0., 0.)))
                for normal, distance in ((z, 'travel'), (-z, 1.))]
        moved = Feature.create('Shift original caps', 'move_planar_faces',
                               {MOVE_FACE_GROUPS: rows, MOVE_AXIAL_CAPS: True}, source.id)
        result = graph.inserting(1, [moved])
        self.assertEqual(result.reviewed_touched[moved.id], names)
        self.assertEqual(result.body_names[moved.id], names)
        self.assertAlmostEqual(result.latest_solid.faces()[cap_index(result.latest_solid, z)].center().Z, 12.)
        result.set_parameters({'travel': '3 mm'})
        self.assertAlmostEqual(result.latest_solid.faces()[cap_index(result.latest_solid, z)].center().Z, 13.)
        self.assertAlmostEqual(result.latest_solid.faces()[cap_index(result.latest_solid, -z)].center().Z, 1.)
        invalid = [{**row, 'target_faces': [dict(ref) for ref in row['target_faces']]} for row in rows]
        invalid[0]['target_faces'][0]['track_survivors'] = True
        with self.assertRaisesRegex(RebuildError, 'pinned body-local'):
            graph.inserting(1, [Feature.create('Unpinned Move', 'move_planar_faces',
                                             {MOVE_FACE_GROUPS: invalid, MOVE_AXIAL_CAPS: True}, source.id)])
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Axial move.fcad')
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), result.to_data())
            with ZipFile(path) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], MOVE_AXIAL_CAPS_ARCHIVE)
            entries['manifest.json'] = json.dumps({**manifest, 'version': 582})
            with ZipFile(path, 'w') as archive:
                for name, value in entries.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'native axial cap move archive'):
                load_snapshot(path, include_feature_graph=True)

    def test_signed_normal_distance_replays_after_source_reorientation(self):
        body = cad.Solid.make_cone(6., 4., 10.)
        source = _frozen(body)
        placement = Feature.create('Original placement', 'move', {'translation': [0., 0., 1.]}, source.id)
        graph = FeatureGraph([source, placement], {'reach': '2 mm'})
        shape = graph.latest_solid
        top = cap_index(shape, cad.Vector(0., 0., 1.))
        top_ref = record(shape, placement.id, graph.body_names[placement.id],
                         FaceMotion((top,), (0., 0., 0.), (0., 0., 0.), (0., 0., 0.)))['target_faces']
        moved = Feature.create('Shift normal', 'move_planar_faces',
                               {'target_faces': top_ref, MOVE_AXIAL_CAPS: True, CAP_NORMAL_DISTANCE: 'reach'}, placement.id)
        result = graph.inserting(2, [moved])
        self.assertAlmostEqual(result.latest_solid.bounding_box().max.Z, 13.)
        result = result.replacing(replace(placement, parameters={'translation': [3., 4., 5.], 'rotation': [0., 90., 0.]}))
        cap_index(result.latest_solid, cad.Vector(1., 0., 0.), center=cad.Vector(15., 4., 5.))
        result.set_parameters({'reach': '-1 mm'})
        cap_index(result.latest_solid, cad.Vector(1., 0., 0.), center=cad.Vector(12., 4., 5.))
        self.assertEqual(result.feature_step(moved.id).parameters[CAP_NORMAL_DISTANCE], 'reach')
        self.assertNotIn('translation', result.feature_step(moved.id).parameters)
        bad = {**moved.parameters, 'translation': [0., 0., 2.]}
        with self.assertRaisesRegex(RebuildError, 'Invalid native axial cap move settings'):
            graph.inserting(2, [Feature.create('Ambiguous direction', 'move_planar_faces', bad, placement.id)])


class NativeAxialCapViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def test_opt_in_move_mode_previews_reopens_and_undoes_exact_round_cap(self):
        body = cad.Solid.make_cone(6., 4., 10.)
        root = _frozen(body)
        owner, manager = self.owner, self.owner.action_manager
        graph = FeatureGraph([root])
        manager.install_parametric_graph(graph, reset_history=True)
        dialog = owner.open_face_edit('move_planar_faces')
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertFalse(dialog.axial_caps.isChecked())
        dialog.axial_caps.setChecked(True)
        top = cap_index(manager.current_part, cad.Vector(0., 0., 1.))
        with patch.object(manager, '_get_face_under_mouse', return_value=(top, None)):
            dialog.scene_click()
        self.assertTrue(dialog.motion['translation'][2].apply_input('2 mm'))
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIn(MOVE_AXIAL_CAPS, dialog.parameters())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        dialog.ok.click()
        result = manager.parametric_graph
        applied = result.features[-1]
        self.assertIs(applied.parameters[MOVE_AXIAL_CAPS], True)
        self.assertAlmostEqual(result.latest_solid.bounding_box().max.Z, 12.)
        change = owner.open_face_edit('move_planar_faces', editing=applied)
        self.addCleanup(dispose_viewport_test_widget, change)
        self.assertTrue(change.axial_caps.isChecked())
        self.assertTrue(change.ok.isEnabled(), change.message.text())
        change.reject()
        self.assertEqual(manager.parametric_graph.to_data(), result.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_normal_input_and_world_vectors_are_separate_per_reviewed_group(self):
        root = _frozen(cad.Solid.make_cone(6., 4., 10.))
        owner, manager = self.owner, self.owner.action_manager
        graph = FeatureGraph([root], {'reach': '2 mm'})
        manager.install_parametric_graph(graph, reset_history=True)
        dialog = owner.open_face_edit('move_planar_faces')
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.axial_caps.setChecked(True)
        dialog.cap_local.setChecked(True)
        z = cad.Vector(0., 0., 1.)
        top, bottom = (cap_index(manager.current_part, normal) for normal in (z, -z))
        with patch.object(manager, '_get_face_under_mouse', return_value=(top, None)):
            dialog.scene_click()
        self.assertTrue(dialog.form.isRowVisible(dialog.cap_distance))
        self.assertFalse(dialog.form.isRowVisible(dialog.motion_rows['translation']))
        self.assertTrue(dialog.cap_distance.apply_input('reach'))
        dialog.set_list.add_button.click()
        self.assertFalse(dialog.cap_local.isChecked())
        with patch.object(manager, '_get_face_under_mouse', return_value=(bottom, None)):
            dialog.scene_click()
        dialog.motion['translation'][2].setValue(1.)
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.select_set(0)
        self.assertTrue(dialog.cap_local.isChecked())
        self.assertEqual(dialog.cap_distance.stored_expression(), 'reach')
        rows = dialog.parameters()[MOVE_FACE_GROUPS]
        self.assertEqual(rows[0][CAP_NORMAL_DISTANCE], 'reach')
        self.assertEqual(rows[1]['translation'], [0., 0., 1.])
        self.assertNotIn(CAP_NORMAL_DISTANCE, rows[1])
        self.assertAlmostEqual(dialog.result_shape.bounding_box().min.Z, 1.)
        self.assertAlmostEqual(dialog.result_shape.bounding_box().max.Z, 12.)
        dialog.cap_distance.lineEdit().setText('not_a_parameter')
        dialog.accept()
        self.assertIn('valid signed cap distance', dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        self.assertTrue(dialog.cap_distance.apply_input('reach'))
        dialog.ok.click()
        committed = manager.parametric_graph
        change = owner.open_face_edit('move_planar_faces', editing=committed.features[-1])
        self.addCleanup(dispose_viewport_test_widget, change)
        self.assertTrue(change.axial_caps.isChecked())
        self.assertEqual(change.cap_distance.stored_expression(), 'reach')
        self.assertTrue(change.ok.isEnabled(), change.message.text())
        change.reject()
        self.assertIs(manager.parametric_graph, committed)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
