"""A complete periodic spline keeps its seam and parameter basis under projection."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np

from test_sketch_exact_orthographic import at_fraction, projected
from UI.model.curve_spans import curve_interval, native_curve
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.nurbs import periodic_nurbs_edge
from UI.model.sketch_links import make_sketch_link, rebuild_sketch_link, validate_sketch_links
from UI.model.sketch_spline_orthographic import (
    EXACT_ORTHOGRAPHIC_PERIODIC, EXACT_ORTHOGRAPHIC_PERIODIC_ARCHIVE, EXACT_ORTHOGRAPHIC_SPLINE,
    exact_orthographic_periodic, qualifies_exact_periodic,
)
from UI.model.snapshot import load_snapshot, save_snapshot


POINTS = ((0., 0., 3.), (5., -4., 1.), (11., 1., -2.), (7., 8., 8.), (-1., 6., 4.), (-4., 2., -3.))
WEIGHTS = (1., .8, 1.25, 1.6, .9, 1.1)
SPANS = (1., 1.4, .7, 1.1, 1.8, .9)


def design():
    pose = Feature.create('Original spline work plane', 'datum_plane', {'origin': [0., 0., 5.]})
    tilted = Feature.create('Receiving work plane', 'datum_plane', {
        'origin': [1., -2., 0.], 'normal': [.2, .8, 1.], 'x_dir': [1., -.25, 0.],
    })
    points = {str(i): list(p[:2]) for i, p in enumerate(POINTS)}
    source = Feature.create('Periodic control geometry', 'planar_sketch', {'points': points, 'entities': [{
        'type': 'periodic_nurbs', 'points': list(points), 'degree': 3,
        'weights': list(WEIGHTS), 'spans': list(SPANS),
    }]}, pose.id)
    receiver = Feature.create('Spline shadow sketch', 'planar_sketch', {'entities': []}, tilted.id)
    return FeatureGraph([pose, source, tilted, receiver]), pose, source, tilted, receiver


class ExactPeriodicOrthographicTest(TestCase):
    def assert_directed(self, source, result, target):
        old, begin, end = native_curve(source)
        new, lo, hi = native_curve(result)
        self.assertTrue(result.is_closed)
        self.assertTrue(result.is_valid)
        self.assertTrue(new.IsPeriodic())
        self.assertEqual(source.is_forward, result.is_forward)
        self.assertEqual(old.Degree(), new.Degree())
        self.assertEqual(old.IsRational(), new.IsRational())
        np.testing.assert_allclose((begin, end), (lo, hi), atol=1.e-10)
        self.assertEqual(old.NbKnots(), new.NbKnots())
        self.assertEqual([old.Multiplicity(i) for i in range(1, old.NbKnots()+1)],
                         [new.Multiplicity(i) for i in range(1, new.NbKnots()+1)])
        self.assertEqual([old.Weight(i) for i in range(1, old.NbPoles()+1)],
                         [new.Weight(i) for i in range(1, new.NbPoles()+1)])
        for station in np.linspace(0., 1., 47):
            image = at_fraction(result, station)
            self.assertLess((image-projected(at_fraction(source, station), target)).length, 2.e-9)
            self.assertAlmostEqual(target.to_local_coords(image).Z, 0., places=9)

    def test_exact_weighted_and_unweighted_periods_keep_seam_and_direction(self):
        target = cad.Plane(origin=(11., -7., 5.), x_dir=(1., -.25, 0.), z_dir=(.2, .8, 1.))
        for edge in (cad.Edge.make_spline(POINTS, periodic=True),
                     periodic_nurbs_edge(POINTS, 3, WEIGHTS, SPANS)):
            for source in (edge, edge.reversed(), edge.translate((8., 2., -4.))):
                with self.subTest(rational=native_curve(source)[0].IsRational(), forward=source.is_forward):
                    self.assertTrue(qualifies_exact_periodic(source, target))
                    self.assert_directed(source, exact_orthographic_periodic(source, target), target)
            bounded = curve_interval(edge, .1, .9)
            self.assertFalse(qualifies_exact_periodic(bounded, target))
            with self.assertRaisesRegex(ValueError, 'complete native periodic'):
                exact_orthographic_periodic(bounded, target)

    def test_edge_on_loop_refuses_a_false_closed_result_and_parallel_curve_is_legacy(self):
        original = periodic_nurbs_edge([(x, y, 0.) for x, y, _ in POINTS], 3, WEIGHTS, SPANS)
        self.assertFalse(qualifies_exact_periodic(original, cad.Plane.XY))
        self.assertTrue(qualifies_exact_periodic(original, cad.Plane.XZ))
        with self.assertRaisesRegex(ValueError, 'projects to a line'):
            exact_orthographic_periodic(original, cad.Plane.XZ)

    def test_archive_roundtrip_rebuild_and_marker_validation(self):
        graph, pose, source, tilted, receiver = design()
        target, original = graph.results[tilted.id], graph.results[source.id]
        link, geometry = make_sketch_link('project', 'sketch_curve', source.id, original, 0, (), target)
        self.assertIs(link[EXACT_ORTHOGRAPHIC_PERIODIC], True)
        self.assertNotIn(EXACT_ORTHOGRAPHIC_SPLINE, link)
        with self.assertRaisesRegex(ValueError, 'exact orthographic'):
            validate_sketch_links([{**link, EXACT_ORTHOGRAPHIC_SPLINE: True}])
        with self.assertRaisesRegex(ValueError, 'exact orthographic'):
            validate_sketch_links([{**link, EXACT_ORTHOGRAPHIC_PERIODIC: 1}])
        old_link, _ = make_sketch_link('project', 'sketch_curve', source.id, original, 0, (), target,
                                       exact_periodic=False)
        self.assertNotIn(EXACT_ORTHOGRAPHIC_PERIODIC, old_link)
        name, initial = geometry.edges[0]
        self.assertTrue(native_curve(initial)[0].IsPeriodic())
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact periodic projection.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_ORTHOGRAPHIC_PERIODIC_ARCHIVE)
                bad = Path(work, 'Downgraded projection.fcad')
                with ZipFile(bad, 'w') as tampered:
                    for member in archive.namelist():
                        if member == 'manifest.json':
                            tampered.writestr(member, json.dumps({**manifest, 'version': 656}))
                        else:
                            tampered.writestr(member, archive.read(member))
            with self.assertRaisesRegex(ValueError, 'archive data'):
                load_snapshot(bad, include_feature_graph=True)
        self.assertEqual(opened.to_data(), graph.to_data())
        opened.edit(pose.id, parameters={'origin': [3., 1., 7.]})
        updated_id, updated = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(updated_id, name)
        self.assertGreater((at_fraction(initial, .4)-at_fraction(updated, .4)).length, 1.)
        current = opened.results[source.id]
        verified = rebuild_sketch_link(link, current, (), target)
        self.assertTrue(native_curve(verified.edges[0][1])[0].IsPeriodic())
        for station in (.0, .35, .9, 1.):
            self.assertLess((at_fraction(verified.edges[0][1], station)-at_fraction(updated, station)).length, 1.e-9)

    def test_lost_link_repair_preserves_periodic_recipe_and_name(self):
        from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection

        graph, pose, source, tilted, receiver = design()
        params = graph.feature_step(source.id).parameters
        shifted = {key: [p[0] + 9., p[1] - 2.] for key, p in params['points'].items()}
        replacement = Feature.create('Alternative periodic sketch', 'planar_sketch',
                                     {**params, 'points': shifted}, pose.id)
        graph = graph.inserting(len(graph.features)-1, [replacement])
        target = graph.results[tilted.id]
        link, geometry = make_sketch_link('project', 'sketch_curve', source.id, graph.results[source.id],
                                          0, (), target)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(source.id, parameters={'entities': []})
        row, = lost_projections(graph, receiver.id)
        self.assertEqual(row.identifier, link['id'])
        baseline = graph.to_data()
        args = ('project', 'sketch_curve', replacement.id, graph.results[replacement.id],
                0, (), target, row.identifier)
        wrong, preview = make_sketch_link(*args, exact_periodic=False)
        with self.assertRaisesRegex(ValueError, 'original orthographic projection mode'):
            relink_lost_projection(graph, receiver.id, row.identifier, wrong, preview)
        self.assertEqual(graph.to_data(), baseline)
        exact, preview = make_sketch_link(*args, exact_periodic=True)
        repaired = relink_lost_projection(graph, receiver.id, row.identifier, exact, preview)
        self.assertFalse(lost_projections(repaired, receiver.id))
        verified, = repaired.feature_step(receiver.id).parameters['links']
        self.assertEqual(verified['id'], row.identifier)
        self.assertEqual(verified['source_id'], replacement.id)
        self.assertIs(verified[EXACT_ORTHOGRAPHIC_PERIODIC], True)
        name, result = repaired.results[receiver.id].linked_edges[0]
        self.assertEqual(name, geometry.edges[0][0])
        self.assertTrue(native_curve(result)[0].IsPeriodic())
        self.assertGreater((at_fraction(result, .3)-at_fraction(geometry.edges[0][1], .3)).length, 4.)
        self.assertEqual(graph.to_data(), baseline)

    def test_project_preview_keeps_exact_loop_and_cancel_leaves_graph_untouched(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        import test_independent_sketch_projection as independent_fixture
        import test_sketch_scene_constraints as viewport_fixture

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, source, _, receiver = design()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = independent_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.assertTrue(owner.start_sketch_link_command('project', 'sketch_curve'))
        panel = owner.sketch_modifier_panel
        session = manager.sketch_modifier
        session.source_id = source.id
        session.shape = graph.results[source.id]
        session.preselected = (0,)
        baseline = manager.history_edit_graph.to_data()
        session.hover()
        link, = session.links
        self.assertIs(link[EXACT_ORTHOGRAPHIC_PERIODIC], True)
        _, preview = session.projected_geometry[0].edges[0]
        self.assertTrue(preview.is_closed)
        self.assertTrue(native_curve(preview)[0].IsPeriodic())
        self.assertTrue(session.preview_actors)
        self.assertTrue(all(not actor.GetPickable() for actor in session.preview_actors))
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
