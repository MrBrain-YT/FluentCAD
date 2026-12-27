"""Preserve sphere-pair world curves and a Pipe frame across receiving datum changes."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.exact_sphere_pair_section import SPHERE_PAIR_ANCHOR, exact_sphere_pair_section, sphere_pair_role
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_sphere_pair_links import design, exact, face


def fixture(*, with_pipe=True):
    graph, first, second, _, whole_a, whole_b, receiver = design()
    translated = Feature.create('Параллельная опора', 'datum_plane', {'origin': [7., -4., 11.]})
    tilted = Feature.create('Наклонная опора', 'datum_plane', {
        'origin': [2., -2., 4.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    arc_plane = Feature.create('Плоскость дуг', 'datum_plane', {'origin': [-4., 3., 3.]})
    circle_plane = Feature.create('Плоскость окружности', 'datum_plane', {'origin': [3., 2., 4.]})
    graph = graph.inserting(len(graph.features)-1, [translated, tilted, arc_plane, circle_plane])
    trimmed, path = exact(graph, first, second)
    circle, _ = exact(graph, whole_a, whole_b)
    graph.edit(receiver.id, parameters={
        'points': {'center': [2., 2.]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': .55}],
        'links': [trimmed, circle],
    })
    branch = path.edges[0][0]
    features = []
    tube = None
    if with_pipe:
        tube = Feature.create('Трубка по исходной дуге', 'pipe', {'path': [[receiver.id, 'derived:'+branch]],
                                                                'size': .12}, receiver.id)
        features.append(tube)
    key = graph.results[receiver.id].profile_keys[0]
    pad = Feature.create('Выдавливание по локальному профилю', 'extrude', {
        'profile_index': 0, 'profile_key': key, 'distance': 2.4, 'operation': 'new_body',
    }, receiver.id)
    graph = graph.inserting(len(graph.features), [*features, pad])
    return graph, receiver, first, second, (translated, tilted, arc_plane, circle_plane), tube, pad, branch


class RedefineSpherePairTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual)-cad.Vector(expect)).length, 2.e-8)

    def assert_curves(self, original, result):
        self.assertEqual(len(result.linked_edges), len(original.linked_edges))
        for (old_name, before), (new_name, after) in zip(original.linked_edges, result.linked_edges, strict=True):
            self.assertEqual(new_name, old_name)
            self.assertEqual(after.geom_type, cad.GeomType.CIRCLE)
            self.assertEqual(after.is_closed, before.is_closed)
            for station in (0., .17, .46, .83, 1.):
                self.assert_point(after.position_at(station), before.position_at(station))
                self.assertGreater(after.tangent_at(station).dot(before.tangent_at(station)), 1.-1.e-10)

    def test_exact_circle_and_directed_arcs_are_stationary_even_coplanar_with_new_sketch(self):
        graph, receiver, _, _, planes, tube, pad, branch = fixture()
        baseline = graph.to_data()
        original = graph.results[receiver.id]
        choices = {option.identifier for option in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        self.assertTrue({plane.id for plane in planes} <= choices)
        for plane in planes:
            with self.subTest(plane=plane.name):
                plan = redefine_sketch_plane(graph, receiver.id, plane.id, allow_reorient=True)
                result = plan.graph.results[receiver.id]
                self.assert_curves(original, result)
                self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in original.linked_edges))
                self.assertEqual(plan.fixed_pipes, (tube.name,))
                self.assertFalse(plan.reprojected_links)
                self.assertEqual(result.reference_section_curves, original.reference_section_curves)
                self.assertEqual(result.profile_keys, original.profile_keys)
                self.assertEqual(len(result.profiles), 1)
                self.assertEqual(plan.extrusions, (pad.name,))
                world = graph.results[plane.id]
                center = world.from_local_coords((2., 2.))
                self.assert_point(result.profiles[0].center(), center)
                self.assert_point(plan.graph.results[pad.id].solids()[-1].center(), center+world.z_dir*1.2)
                self.assertAlmostEqual(plan.graph.results[pad.id].solids()[-1].volume, math.pi*.55**2*2.4, places=7)
                old_tube, kept_tube = graph.results[tube.id], plan.graph.results[tube.id]
                self.assert_point(old_tube.center(), kept_tube.center())
                self.assertAlmostEqual(old_tube.volume, kept_tube.volume, places=9)
                self.assertEqual(plan.graph.body_names[tube.id], graph.body_names[tube.id])
                parameters = plan.graph.feature_step(tube.id).parameters
                self.assertEqual(parameters['path'], [[receiver.id, 'derived:'+branch]])
                if plane == planes[1]:
                    self.assertEqual(parameters[FIXED_SECTION_PIPE_AXIS], list(original.plane.z_dir))
                self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                 graph.feature_step(receiver.id).parameters['links'])
        self.assertEqual(graph.to_data(), baseline)

    def test_archive_replays_pipe_frame_and_source_edits_still_follow_original_arc(self):
        graph, receiver, first, second, planes, tube, _, branch = fixture()
        result = redefine_sketch_plane(graph, receiver.id, planes[1].id, allow_reorient=True).graph
        with TemporaryDirectory() as work:
            snapshot = Path(work)/'Exact section with fixed tube.fcad'
            save_snapshot(snapshot, result.latest_solid, [], [], feature_graph=result)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), result.to_data())
        self.assert_curves(graph.results[receiver.id], reopened.results[receiver.id])
        saved = reopened.feature_step(receiver.id).parameters['links'][0]
        role = saved['section_roles'][0]
        reopened.set_parameters({'roll': '-17 deg', 'offset': '0 mm'})
        self.assertFalse(lost_projections(reopened, receiver.id))
        self.assertEqual(reopened.body_names[tube.id], graph.body_names[tube.id])
        _, parts = exact_sphere_pair_section(face(reopened, first), face(reopened, second),
                                             direction_axis=saved[SPHERE_PAIR_ANCHOR])
        expected = {sphere_pair_role(part): part.edge for part in parts}[role]
        edge = dict(reopened.results[receiver.id].linked_edges)[branch]
        self.assert_point(edge.position_at(.43), expected.position_at(.43))
        self.assertAlmostEqual(reopened.results[tube.id].volume, math.pi*.06**2*expected.length, places=7)

    def test_fallback_curves_do_not_authorize_redefine_and_russian_review_can_cancel(self):
        graph, receiver, _, _, planes, _, _, _ = fixture(with_pipe=False)
        graph.set_parameters({'roll': '40 deg', 'offset': '0 mm'})
        self.assertTrue(lost_projections(graph, receiver.id))
        baseline = graph.to_data()
        stale_edges = graph.results[receiver.id].linked_edges
        self.assertEqual(len(stale_edges), 5)
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(graph, receiver.id, planes[1].id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), baseline)
        graph.set_parameters({'roll': '0 deg', 'offset': '0 mm'})
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        language = ShellLanguage(owner)
        language.locale = 'Russian'
        seen = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, owner.window, translate=language.text, preview=seen.append)
        self.addCleanup(dialog.deleteLater)
        clean = graph.to_data()
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(planes[1].id))
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertEqual(len(dialog.plan.fixed_live_curves), 5)
        self.assertIs(seen[-1], dialog.plan)
        self.assertIn('Связанные пространственные кривые останутся на прежнем месте в модели.', dialog.review_label.text())
        self.assert_curves(graph.results[receiver.id], dialog.plan.graph.results[receiver.id])
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
        self.assertIsNone(seen[-1])
        self.assertEqual(graph.to_data(), clean)
