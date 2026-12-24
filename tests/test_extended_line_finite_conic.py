"""Continue only a straight edge to a uniquely selected finite conic arc."""

import json
from math import sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.model.construction_geometry import point_through_line_and_conic
from UI.model.extended_line_conic_point import (
    EXTENDED_LINE_CONIC_ARCHIVE, POINT_EXTENDED_LINE_CONIC, review_extended_line_conic,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot


def line(start, end):
    return cad.Edge.make_line(cad.Vector(start), cad.Vector(end))


def arc():
    return cad.Edge.make_circle(5., start_angle=325., end_angle=395.)


class ExtendedStraightConicGeometryTest(unittest.TestCase):
    def test_quarter_ellipse_remains_trimmed_and_reversed_roles_keep_their_own_permission(self):
        straight = line((7., 0., 0.), (9., 0., 0.))
        ellipse = cad.Edge.make_ellipse(5., 3., start_angle=320., end_angle=395.)
        with self.assertRaisesRegex(ValueError, 'finite lengths'):
            point_through_line_and_conic(straight, ellipse)
        review = review_extended_line_conic(straight, ellipse)
        self.assertAlmostEqual(review.edges[0].travel, -2.)
        self.assertEqual(review.finite_only, (1,))
        self.assertLess((review.authorize([True, False]) - cad.Vector(5., 0., 0.)).length, 1.e-8)
        for mode, message in (([True, True], 'conic must remain'), ([False, False], 'Allow the extension')):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, message):
                review.authorize(mode)
        pose = cad.Pos(13., -27., 9.) * cad.Rot(24., 37., -65.)
        placed = review_extended_line_conic(ellipse.reversed().moved(pose), straight.reversed().moved(pose))
        target = cad.Vertex(5., 0., 0.).moved(pose).center()
        self.assertLess((placed.authorize([False, True]) - target).length, 1.e-8)
        self.assertAlmostEqual(placed.edges[1].travel, 2.)

    def test_only_the_fixed_arc_can_disambiguate_two_analytic_support_intersections(self):
        straight = line((6., 0., 0.), (7., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'more than one point'):
            review_extended_line_conic(straight, cad.Edge.make_circle(5.))
        # The other mathematical solution never enters this finite arc.
        point = review_extended_line_conic(straight, arc()).authorize([True, False])
        self.assertLess((point - cad.Vector(5., 0., 0.)).length, 1.e-8)
        tiny = cad.Edge.make_circle(5., start_angle=22., end_angle=31.)
        with self.assertRaisesRegex(ValueError, 'does not meet the finite conic'):
            review_extended_line_conic(straight, tiny)
        finite = line((4., 0., 0.), (6., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'already meet'):
            review_extended_line_conic(finite, arc()).authorize([True, False])

    def test_spatial_crossing_is_checked_in_the_actual_conic_plane(self):
        straight = line((5., 0., 1.), (5., 0., 2.))
        point = review_extended_line_conic(straight, arc()).authorize([True, False])
        self.assertLess((point - cad.Vector(5., 0., 0.)).length, 1.e-8)
        spatial_miss = line((5., .2, 1.), (5., .2, 2.))
        with self.assertRaisesRegex(ValueError, 'does not meet the finite conic'):
            review_extended_line_conic(spatial_miss, arc())
        tangent = line((5., 1., 0.), (5., 2., 0.))
        with self.assertRaisesRegex(ValueError, 'tangent intersection'):
            review_extended_line_conic(tangent, arc())
        far = line((3.e6, 0., 0.), (3.e6 + 1., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'supported range'):
            review_extended_line_conic(far, arc())


def two_solids():
    curved = arc()
    center = cad.Vector(0., 0., 0.)
    sector = cad.Face(cad.Wire([curved, cad.Edge.make_line(curved.position_at(1.), center),
                                cad.Edge.make_line(center, curved.position_at(0.))]))
    solid = cad.Solid.extrude(sector, (0., 0., -2.))
    source = Feature.create('Finite conic rim', 'frozen_body', {'brep': encode_body(cad.Part([solid]))})
    guide = Feature.create('Separate straight guide', 'primitive', {
        'type': 'box', 'dimensions': [1., 1., 1.], 'position': [6.5, 'rail + 0.5', -.5],
    }, source.id)
    graph = FeatureGraph([source, guide], {'rail': 0.})
    indices = list(graph.latest_solid.edges())
    line_index = next(i for i, edge in enumerate(indices)
                      if (edge.center() - cad.Vector(6.5, 0., 0.)).length < 1.e-8)
    arc_index = next(i for i, edge in enumerate(indices)
                     if edge.geom_type == cad.GeomType.CIRCLE and abs(edge.arc_center.Z) < 1.e-8)
    return graph, guide.id, (line_index, arc_index)


class ExtendedLineConicHistoryTest(unittest.TestCase):
    def test_finite_conic_cannot_silently_acquire_extension_in_the_archive(self):
        graph, source, indices = two_solids()
        refs = [make_reference(source, graph.latest_solid, 'edge', index,
                               graph.body_names[source], body_frame=True) for index in indices]
        refs = [{**ref, 'track_survivors': False} for ref in refs]
        self.assertNotEqual(refs[0]['body_id'], refs[1]['body_id'])
        forged = Feature.create('Both continued', 'datum_point', {
            'method': POINT_EXTENDED_LINE_CONIC, 'references': refs, 'extend_edges': [True, True],
        })
        with self.assertRaisesRegex(ValueError, 'conic must remain'):
            graph.inserting(len(graph.features), [forged])
        point = Feature.create('Straight extension and native rim', 'datum_point', {
            'method': POINT_EXTENDED_LINE_CONIC, 'references': refs, 'extend_edges': [True, False],
        })
        graph = graph.inserting(len(graph.features), [point])
        self.assertSetEqual(feature_dependencies(point), {source})
        self.assertLess((graph.results[point.id] - cad.Vector(5., 0., 0.)).length, 1.e-8)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Finite arc at extension.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), graph.to_data())
            reopened.set_parameters({'rail': 1.})
            self.assertLess((reopened.results[point.id] - cad.Vector(sqrt(24.), 1., 0.)).length, 1.e-8)
            checkpoint = reopened.to_data()
            with self.assertRaisesRegex(ValueError, 'finite conic'):
                reopened.set_parameters({'rail': 4.})
            self.assertEqual(reopened.to_data(), checkpoint)
            with ZipFile(snapshot) as old:
                saved = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(saved['manifest.json'])
            self.assertEqual(manifest['version'], EXTENDED_LINE_CONIC_ARCHIVE)
            manifest['version'] -= 1
            saved['manifest.json'] = json.dumps(manifest)
            with ZipFile(snapshot, 'w') as archive:
                for name, value in saved.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'extended straight and finite conic point archive'):
                load_snapshot(snapshot)

    def test_native_panel_draws_real_arc_preview_and_only_authorizes_the_straight_edge(self):
        import pyvista as pv
        from UI.main.extended_line_point_dialog import ExtendedLinePointDialog
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, indices = two_solids()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        manager.selected_edge_indices = set(indices)
        original = manager.parametric_graph.to_data()
        dialog = ExtendedLinePointDialog(manager)
        self.addCleanup(dialog.reject)
        self.assertEqual(dialog.method, POINT_EXTENDED_LINE_CONIC)
        self.assertEqual(manager.selected_edge_indices, set(indices))
        dialog.update_preview()
        self.assertFalse(dialog.ok.isEnabled())
        self.assertEqual(len(dialog.actors), 2)
        (finite_slot,) = dialog.review.finite_only
        straight_slot = 1 - finite_slot
        self.assertGreater(dialog.guides[finite_slot].n_points, 10)
        self.assertFalse(dialog.enabled_edges[finite_slot].isEnabled())
        self.assertFalse(dialog.enabled_edges[finite_slot].isChecked())
        dialog.enabled_edges[straight_slot].click()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(len(dialog.actors), 4)
        self.assertEqual(manager.parametric_graph.to_data(), original)
        dialog.accept()
        self.assertFalse(dialog.actors)
        record = dialog.candidate.features[-1]
        flags = record.parameters['extend_edges']
        self.assertIs(flags[straight_slot], True)
        self.assertIs(flags[finite_slot], False)
        manager.install_parametric_graph(dialog.candidate)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)


if __name__ == '__main__':
    unittest.main()
