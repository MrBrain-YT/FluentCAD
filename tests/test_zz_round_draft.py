"""Sectional measurements of exact round draft, replays and viewport authoring."""

from dataclasses import replace
import json
from math import pi, radians, tan
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.draft_dialog import DraftDialog
from UI.model.ActionManager import ActionManager
from UI.model.draft_operation import draft_datums, draft_operation
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.round_draft import ROUND_DRAFT_FACES, ROUND_DRAFT_FLAG
from UI.model.snapshot import load_snapshot, save_snapshot


def volume(a, b, length):
    return pi * length * (a*a + a*b + b*b) / 3.


def round_indices(body):
    return [i for i, face in enumerate(body.faces()) if face.geom_type in ROUND_DRAFT_FACES]


def fixture():
    blank = Feature.create('Blank', 'primitive', {'type': 'cylinder', 'dimensions': [5., 10.]})
    sibling = Feature.create('Other', 'primitive', {'type': 'box', 'dimensions': [3., 4., 5.],
                                                   'position': [40., 0., 0.]}, blank.id)
    source = FeatureGraph([blank, sibling])
    shape = source.latest_solid
    side, = round_indices(shape)
    face = make_reference(sibling.id, shape, 'face', side, source.body_names[sibling.id], body_frame=True)
    axis = Feature.create('Axis', 'datum_axis', {'method': 'axis_from_geometry', 'references': [{'kind': 'face', 'feature_id': sibling.id, 'reference': face}]})
    plane = Feature.create('Neutral', 'datum_plane', {'origin': [0., 0., 0.]})
    ready = source.inserting(len(source.features), [axis, plane])
    draft = Feature.create('Draft', 'draft', {
        'draft_type': 'fixed', ROUND_DRAFT_FLAG: True,
        'faces': [{'kind': 'face', 'reference': face}],
        'pull': {'kind': 'plane', 'feature_id': plane.id},
        'pull_axis': {'kind': 'datum_axis', 'feature_id': axis.id},
        'sides': 'symmetric', 'angle_mode': 'relative', 'angle': 10.,
    }, sibling.id)
    return ready, draft, axis, plane


class RoundDraftGeometryTest(TestCase):
    def assert_section(self, body, frame, z, radius):
        position = lambda r: frame.from_local_coords(cad.Vector(r, 0., z))
        self.assertTrue(body.is_inside(position(radius - .002), tolerance=1.e-7))
        self.assertFalse(body.is_inside(position(radius + .002), tolerance=1.e-7))

    def test_exact_cone_from_tilted_cylinder_with_unchanged_neutral_circle(self):
        frame = cad.Plane(cad.Pos(4., -12., 9.) * cad.Rot(23., 11., -31.))
        cylinder = cad.Solid.make_cylinder(5., 10., plane=frame)
        slope = tan(radians(7.))
        result = draft_operation(cylinder, round_indices(cylinder), frame, 7., round_supports=True).solids()[0]
        self.assertAlmostEqual(result.volume, volume(5., 5. - slope * 10., 10.), places=6)
        for z in (.1, 3., 9.9):
            self.assert_section(result, frame, z, 5. - slope*z)
        self.assertEqual(len([f for f in result.faces() if f.geom_type == cad.GeomType.CONE]), 1)
        ring = min((edge for edge in result.edges() if edge.geom_type == cad.GeomType.CIRCLE),
                   key=lambda edge: (edge.arc_center - frame.origin).length)
        self.assertAlmostEqual(ring.radius, 5.)
        self.assertLess((ring.arc_center - frame.origin).length, 1.e-7)

    def test_parting_halves_keep_neutral_ring_and_flip_keeps_other_half(self):
        plane = cad.Plane((0., 0., 5.))
        old = cad.Solid.make_cylinder(8., 10.)
        ids = round_indices(old)
        b, a = tan(radians(7.)), tan(radians(11.))
        two = draft_operation(old, ids, plane, 7., other=11., sides='two', mode='parting',
                              round_supports=True).solids()[0]
        self.assertAlmostEqual(two.volume, volume(8.-a*5, 8., 5.) + volume(8., 8.-b*5, 5.), places=6)
        self.assert_section(two, cad.Plane.XY, 2., 8.-a*3)
        self.assert_section(two, cad.Plane.XY, 5., 8.)
        self.assert_section(two, cad.Plane.XY, 8., 8.-b*3)
        one = draft_operation(old, ids, plane, 7., mode='parting', flip=True, round_supports=True).solids()[0]
        self.assert_section(one, cad.Plane.XY, 2., 8.-b*3)
        self.assert_section(one, cad.Plane.XY, 8., 8.)

    def test_absolute_zero_removes_an_existing_conical_draft(self):
        base = cad.Solid.make_cone(6., 4., 10.)
        result = draft_operation(base, round_indices(base), cad.Plane.XY, 0., angle_mode='absolute',
                                 round_supports=True).solids()[0]
        self.assertAlmostEqual(result.volume, 360.*pi, places=6)
        wall = next(face for face in result.faces() if face.geom_type == cad.GeomType.CYLINDER)
        self.assertAlmostEqual(wall.radius, 6.)

    def test_bore_tapers_without_changing_casing_or_remote_hole(self):
        stock = cad.Solid.make_box(30., 20., 10.)
        bore = cad.Solid.make_cylinder(4., 10., plane=cad.Plane((8., 10., 0.)))
        remote = cad.Solid.make_cylinder(2., 10., plane=cad.Plane((23., 10., 0.)))
        body = stock.cut(bore, remote)
        index = max(round_indices(body), key=lambda i: body.faces()[i].area)
        result = draft_operation(body, [index], cad.Plane.XY, 6., round_supports=True).solids()[0]
        self.assertAlmostEqual(result.volume, 6000. - volume(4., 4. + 10*tan(radians(6.)), 10.) - 40.*pi,
                               places=6)
        remote_after = next(face for face in result.faces() if face.geom_type == cad.GeomType.CYLINDER)
        self.assertAlmostEqual(remote_after.radius, 2.)
        self.assertTrue(result.is_inside((0.5, 0.5, 5.)))
        self.assertFalse(result.is_inside((23., 10., 5.)))
        self.assertAlmostEqual(result.bounding_box().size.X, 30.)

    def test_unavailable_support_and_unsafe_draft_fail_closed(self):
        short = cad.Solid.make_cylinder(4., 10., angle=180.)
        full = cad.Solid.make_cylinder(4., 10.)
        with self.assertRaisesRegex(ValueError, 'complete cylindrical'):
            draft_operation(short, round_indices(short), cad.Plane.XY, 5., round_supports=True)
        with self.assertRaisesRegex(ValueError, 'parallel'):
            draft_operation(full, round_indices(full), cad.Plane.XZ, 5., round_supports=True)
        with self.assertRaisesRegex(ValueError, 'must intersect'):
            draft_operation(full, round_indices(full), cad.Plane((0., 0., 14.)), 5., round_supports=True)
        with self.assertRaisesRegex(ValueError, 'would collapse'):
            draft_operation(full, round_indices(full), cad.Plane.XY, 52., round_supports=True)
        plate = cad.Solid.make_box(10., 10., 10.).cut(cad.Solid.make_cylinder(3., 10., plane=cad.Plane((5.,5.,0.))))
        with self.assertRaisesRegex(ValueError, 'beyond the selected wall'):
            draft_operation(plate, round_indices(plate), cad.Plane.XY, 22., round_supports=True)

    def test_history_dependencies_and_version_reject_dropped_axis(self):
        graph, draft, axis, plane = fixture()
        draft_graph = graph.inserting(len(graph.features), [draft])
        self.assertIn(draft.id, draft_graph.results)
        self.assertEqual(draft_graph.body_names[draft.id], graph.body_names[graph.latest_solid_id])
        self.assertTrue(draft_graph.latest_solid.solids()[1].is_same(graph.latest_solid.solids()[1]))
        self.assertIn(draft.id, [step.id for step in draft_graph.deletion_order(axis.id)])
        self.assertIn(draft.id, [step.id for step in draft_graph.deletion_order(plane.id)])
        self.assertNotIn(draft.id, draft_graph.with_suppression([axis.id], True).results)
        reviewed = draft_graph.replacing(replace(draft, parameters={**draft.parameters, 'angle': 13.}))
        self.assertLess(reviewed.latest_solid.volume, draft_graph.latest_solid.volume)
        with TemporaryDirectory() as loc:
            path, old = (Path(loc, name) for name in ('draft.fcad', 'old.fcad'))
            save_snapshot(path, draft_graph.latest_solid, [], [], feature_graph=draft_graph)
            with ZipFile(path) as archive, ZipFile(old, 'w') as legacy:
                data = json.loads(archive.read('manifest.json'))
                self.assertEqual(data['version'], 243)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**data, 'version': 242})
                                    if name == 'manifest.json' else archive.read(name))
            *_, restored = load_snapshot(path, include_feature_graph=True)
            self.assertEqual(restored.feature_step(draft.id).parameters, draft.parameters)
            with self.assertRaisesRegex(ValueError, 'round draft or pull axis'):
                load_snapshot(old, include_feature_graph=True)
        plane_spec = {'kind': 'plane', 'origin': [0., 0., 0.], 'normal': [0., 0., 1.]}
        with self.assertRaisesRegex(ValueError, 'perpendicular'):
            draft_datums(graph.latest_solid, plane_spec, None,
                        pull_axis={'kind': 'coordinates', 'origin': [0, 0, 0], 'direction': [1, 0, 0]})


class RoundDraftPreviewTest(TestCase):
    def test_scene_cylinder_axis_round_preselection_and_cancel_keep_part(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, plane = fixture()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = ActionManager(scene)
        manager.install_parametric_graph(graph, reset_history=True)
        side, = round_indices(graph.latest_solid)
        manager.selected_face_ids.add(side)
        dialog = DraftDialog(manager, None)
        self.addCleanup(self.close_dialog, dialog)
        self.assertEqual(dialog.selected, [side])
        self.assertTrue(dialog.property('anchorUnderCube'))
        dialog.select_datum('pull', {'kind': 'plane', 'feature_id': plane.id})
        dialog.pick('pull_axis')
        with (patch.object(manager, '_get_face_under_mouse', return_value=(side, None)),
              patch.object(manager, '_nearest_edge', return_value=None)):
            dialog.scene_click()
        self.assertTrue(dialog.parameters()[ROUND_DRAFT_FLAG])
        self.assertEqual(dialog.parameters()['pull_axis']['kind'], 'face')
        self.assertIsNotNone(dialog.result_shape)
        self.assertFalse(scene.actors['extrude_preview'].GetPickable())
        self.assertIs(manager.parametric_graph, graph)
        dialog.reject()
        self.assertNotIn('extrude_preview', scene.actors)
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        self.assertFalse(manager.graph_undo)
        self.assertIsNotNone(app)

    @staticmethod
    def close_dialog(dialog):
        dialog.close()
        dialog.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)
