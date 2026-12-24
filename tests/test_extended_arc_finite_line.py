"""One exact continued conic end can meet a verified finite straight edge."""

import json
from math import cos, radians, sin, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.model.extended_arc_line_point import (
    EXTENDED_ARC_LINE_ARCHIVE, POINT_EXTENDED_ARC_LINE, review_extended_arc_line,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot


def line(a, b):
    return cad.Edge.make_line(cad.Vector(a), cad.Vector(b))


def bracket_at(angle):
    theta = radians(angle)
    return line((4.8 * cos(theta), 4.8 * sin(theta), 0.), (5.2 * cos(theta), 5.2 * sin(theta), 0.))


def arc():
    return cad.Edge.make_circle(5., start_angle=25., end_angle=80.)


class ExtendedArcGeometryTest(unittest.TestCase):
    def test_exact_native_circle_continuation_retains_authored_endpoint_and_length(self):
        original = arc()
        straight = bracket_at(0.)
        review = review_extended_arc_line(original, straight)
        point = review.authorize([True, False])
        self.assertLess((point - cad.Vector(5., 0., 0.)).length, 1.e-9)
        self.assertEqual(review.arc_endpoint, 'start')
        extension = review.edges[0]
        self.assertAlmostEqual(extension.travel, -5. * radians(25.), places=8)
        self.assertAlmostEqual(extension.degrees, 25., places=8)
        self.assertEqual(extension.path.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(extension.path.radius, 5.)
        self.assertLess((extension.path.position_at(1.) - original.position_at(0.)).length, 1.e-8)
        reverse = review_extended_arc_line(straight.reversed(), original.reversed())
        self.assertEqual(reverse.arc_endpoint, 'end')
        self.assertAlmostEqual(reverse.edges[1].travel, 5. * radians(25.))
        with self.assertRaisesRegex(ValueError, 'straight edge must remain'):
            reverse.authorize([True, True])

    def test_true_ellipse_tail_rebuilds_after_rigid_pose_without_becoming_a_chord(self):
        curved = cad.Edge.make_ellipse(5., 3., start_angle=25., end_angle=80.)
        straight = bracket_at(0.)
        pose = cad.Pos(7., -18., 23.) * cad.Rot(23., 38., -17.)
        review = review_extended_arc_line(curved.moved(pose), straight.moved(pose))
        (continuation, _finite) = review.edges
        self.assertEqual(continuation.path.geom_type, cad.GeomType.ELLIPSE)
        chord = (continuation.path.position_at(1.) - continuation.path.position_at(0.)).length
        self.assertGreater(abs(continuation.travel), chord)
        self.assertAlmostEqual(continuation.degrees, 25.)
        target = cad.Vertex(5., 0., 0.).moved(pose).center()
        self.assertLess((target - review.authorize([True, False])).length, 1.e-8)

    def test_outside_bounds_wrong_saved_endpoint_ambiguity_and_tangency_are_rejected(self):
        curved = arc()
        with self.assertRaisesRegex(ValueError, 'finite lengths'):
            review_extended_arc_line(curved, line((6., 0., 0.), (7., 0., 0.)))
        with self.assertRaisesRegex(ValueError, 'already meet'):
            review_extended_arc_line(curved, bracket_at(40.))
        with self.assertRaisesRegex(ValueError, 'other end'):
            review_extended_arc_line(curved, bracket_at(100.), expected_endpoint='start')
        with self.assertRaisesRegex(ValueError, 'unambiguous bounded'):
            review_extended_arc_line(curved, bracket_at(230.))
        with self.assertRaisesRegex(ValueError, 'unambiguous bounded'):
            review_extended_arc_line(cad.Edge.make_circle(5., start_angle=120., end_angle=240.), bracket_at(0.))
        with self.assertRaisesRegex(ValueError, 'two points'):
            review_extended_arc_line(curved, line((-7., 0., 0.), (7., 0., 0.)))
        with self.assertRaisesRegex(ValueError, 'unambiguous bounded'):
            review_extended_arc_line(curved, line((5., -1., 0.), (5., 1., 0.)))


def two_solids():
    curved = arc()
    origin = cad.Vector(0., 0., 0.)
    wire = cad.Wire([curved, cad.Edge.make_line(curved.position_at(1.), origin),
                     cad.Edge.make_line(origin, curved.position_at(0.))])
    source = Feature.create('Finite conic rim', 'frozen_body', {
        'brep': encode_body(cad.Part([cad.Solid.extrude(cad.Face(wire), (0., 0., -2.))])),
    })
    guide = Feature.create('Finite straight guide', 'primitive', {
        'type': 'box', 'dimensions': [2., .7, 1.], 'position': [5., 'rail + 0.35', -.5],
    }, source.id)
    graph = FeatureGraph([source, guide], {'rail': 0.})
    edges = list(graph.latest_solid.edges())
    line_index = next(i for i, edge in enumerate(edges)
                      if (edge.center() - cad.Vector(5., 0., 0.)).length < 1.e-8)
    arc_index = next(i for i, edge in enumerate(edges)
                     if edge.geom_type == cad.GeomType.CIRCLE and abs(edge.arc_center.Z) < 1.e-8)
    return graph, guide.id, (arc_index, line_index)


class ExtendedArcLineHistoryTest(unittest.TestCase):
    def test_source_motion_replays_pinned_end_and_archive_rejects_an_older_header(self):
        graph, source, indices = two_solids()
        refs = [make_reference(source, graph.latest_solid, 'edge', index,
                               graph.body_names[source], body_frame=True) for index in indices]
        refs = [{**ref, 'track_survivors': False} for ref in refs]
        self.assertNotEqual(refs[0]['body_id'], refs[1]['body_id'])
        point = Feature.create('Curved extension', 'datum_point', {
            'method': POINT_EXTENDED_ARC_LINE, 'references': refs, 'extend_edges': [True, False],
            'arc_endpoint': 'start',
        })
        applied = graph.inserting(len(graph.features), [point])
        self.assertSetEqual(feature_dependencies(point), {source})
        self.assertLess((applied.results[point.id] - cad.Vector(5., 0., 0.)).length, 1.e-8)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Arc to finite edge.fcad')
            save_snapshot(snapshot, applied.latest_solid, [], [], feature_graph=applied)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), applied.to_data())
            reopened.set_parameters({'rail': 1.})
            self.assertLess((reopened.results[point.id] - cad.Vector(sqrt(24.), 1., 0.)).length, 1.e-8)
            old_graph = reopened.to_data()
            with self.assertRaisesRegex(ValueError, 'already meet'):
                reopened.set_parameters({'rail': 2.2})
            self.assertEqual(reopened.to_data(), old_graph)
            with ZipFile(snapshot) as old:
                saved = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(saved['manifest.json'])
            self.assertEqual(manifest['version'], EXTENDED_ARC_LINE_ARCHIVE)
            manifest['version'] -= 1
            saved['manifest.json'] = json.dumps(manifest)
            with ZipFile(snapshot, 'w') as archive:
                for name, value in saved.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'extended arc and finite straight-edge point archive'):
                load_snapshot(snapshot)

    def test_native_preview_continues_the_arc_not_the_chord_and_commits_one_undo(self):
        import pyvista as pv
        from UI.main.extended_line_point_dialog import ExtendedArcPointDialog
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, indices = two_solids()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        manager.selected_edge_indices = set(indices)
        before = manager.parametric_graph.to_data()
        dialog = ExtendedArcPointDialog(manager)
        self.addCleanup(dialog.reject)
        self.assertEqual(dialog.method, POINT_EXTENDED_ARC_LINE)
        dialog.update_preview()
        self.assertFalse(dialog.ok.isEnabled())
        (finite_slot,) = dialog.review.finite_only
        arc_slot = 1 - finite_slot
        self.assertFalse(dialog.enabled_edges[finite_slot].isEnabled())
        self.assertFalse(dialog.enabled_edges[finite_slot].isChecked())
        self.assertIn('25°', dialog.rows[arc_slot].text())
        dialog.enabled_edges[arc_slot].click()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(len(dialog.actors), 4)
        continuation = dialog.actors[arc_slot + 1].GetMapper().GetInput()
        self.assertGreater(continuation.GetNumberOfPoints(), 10)
        midpoint = np.array(continuation.GetPoint(continuation.GetNumberOfPoints() // 2))
        self.assertAlmostEqual(np.linalg.norm(midpoint), 5., places=6)
        self.assertEqual(manager.selected_edge_indices, set(indices))
        self.assertEqual(manager.parametric_graph.to_data(), before)
        dialog.accept()
        self.assertFalse(dialog.actors)
        record = dialog.candidate.features[-1]
        self.assertEqual(record.parameters['arc_endpoint'], 'start')
        self.assertFalse(record.parameters['extend_edges'][finite_slot])
        manager.install_parametric_graph(dialog.candidate)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)


if __name__ == '__main__':
    unittest.main()
