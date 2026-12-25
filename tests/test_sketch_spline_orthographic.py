"""Preserve directed native spline stations when projecting spatial geometry."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as independent_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_exact_orthographic import at_fraction, projected
from UI.model.curve_spans import curve_interval, native_curve
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.inline_spatial_geometry import SPATIAL_COORDINATE_LINKS
from UI.model.nurbs import nurbs_edge
from UI.model.sketch_links import make_sketch_link, rebuild_sketch_link, validate_sketch_links
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_spline_orthographic import (
    EXACT_ORTHOGRAPHIC_SPLINE, EXACT_ORTHOGRAPHIC_SPLINE_ARCHIVE, exact_orthographic_spline,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, collapse=False):
    first = Feature.create('Original sketch frame', 'datum_plane', {'origin': [0., 0., 5.]})
    tilted = Feature.create('Receiving model datum', 'datum_plane', {
        'origin': [1., -2., 0.], 'normal': [0., 0., 1.] if collapse else [.2, .8, 1.],
        'x_dir': [1., 0., 0.] if collapse else [1., -.25, 0.],
    })
    points = ([[2., 1., 0.], ['middle_x', 1., 4.], [2., 1., 7.], [2., 1., 10.]] if collapse
              else [[0., 0., -3.], ['middle_x', 1., 5.], [9., 7., -4.], [13., 3., 7.]])
    source = Feature.create('Spatial spline', 'planar_sketch', {'entities': [], 'inline_spatial_curves': [{
        'id': 'space_curve', 'kind': 'fit_spline', 'points': points, SPATIAL_COORDINATE_LINKS: True,
    }]}, first.id)
    receiver = Feature.create('Projection target', 'planar_sketch', {'entities': []}, tilted.id)
    graph = FeatureGraph([first, source, tilted, receiver], parameters={'middle_x': 2. if collapse else 3.})
    return graph, tilted, source, receiver


class ExactSplineOrthographicTest(TestCase):
    def assert_directed(self, source, image, target):
        self.assertEqual(source.geom_type, image.geom_type)
        self.assertEqual(source.is_forward, image.is_forward)
        for t in (0., .14, .28, .49, .63, .85, 1.):
            self.assertLess((at_fraction(image, t) - projected(at_fraction(source, t), target)).length, 1.e-10)

    def test_native_trimmed_polynomial_and_weighted_curves_keep_kind_direction_and_weights(self):
        target = cad.Plane(origin=(31., -7., 8.), x_dir=(1., -.25, 0.), z_dir=(.2, .8, 1.))
        poles = ((0., 0., -3.), (3., 1., 5.), (9., 7., -4.), (13., 3., 7.), (18., -1., 2.))
        bezier = cad.Edge.make_bezier(*poles[:4])
        weights = [1., .8, 1.25, 1.6, 1.]
        rational = nurbs_edge(poles, 3, [0., 0., 0., 0., .45, 1., 1., 1., 1.], weights)
        for curve in (bezier, curve_interval(bezier, .13, .78), rational, curve_interval(rational, .15, .81)):
            for source in (curve, curve.reversed()):
                with self.subTest(family=source.geom_type, forward=source.is_forward):
                    result = exact_orthographic_spline(source, target)
                    self.assert_directed(source, result, target)
                    old = native_curve(source)[0]
                    new = native_curve(result)[0]
                    self.assertEqual(old.Degree(), new.Degree())
                    self.assertEqual(old.IsRational(), new.IsRational())
        result = native_curve(exact_orthographic_spline(rational, target))[0]
        self.assertEqual([result.Weight(i) for i in range(1, result.NbPoles() + 1)], weights)

    def test_spatial_source_parameter_rebuilds_exact_named_image_and_roundtrips(self):
        graph, tilted, source, receiver = design()
        target, src = graph.results[tilted.id], graph.results[source.id]
        link, image = make_sketch_link('project', 'sketch_curve', source.id, src, 0, (), target)
        self.assertIs(link[EXACT_ORTHOGRAPHIC_SPLINE], True)
        edge, = (original for _, original in src.inline_spatial_edges)
        name, result = image.edges[0]
        self.assert_directed(edge, result, target)
        old_recipe, old_preview = make_sketch_link('project', 'sketch_curve', source.id, src, 0, (), target,
                                                 exact_spline=False)
        self.assertNotIn(EXACT_ORTHOGRAPHIC_SPLINE, old_recipe)
        self.assertEqual(rebuild_sketch_link(old_recipe, src, (), target).edges[0][1].geom_type,
                         old_preview.edges[0][1].geom_type)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Directed projection of a spatial spline.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_ORTHOGRAPHIC_SPLINE_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())
        opened.set_parameters({'middle_x': 4.5})
        updated_source, = (edge for _, edge in opened.results[source.id].inline_spatial_edges)
        updated_name, updated = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(updated_name, name)
        self.assert_directed(updated_source, updated, target)
        self.assertGreater((at_fraction(result, .3) - at_fraction(updated, .3)).length, .25)

    def test_certified_control_net_collapse_to_point_and_no_curve_topology_switch(self):
        graph, tilted, source, receiver = design(collapse=True)
        target, src = graph.results[tilted.id], graph.results[source.id]
        link, output = make_sketch_link('project', 'sketch_curve', source.id, src, 0, (), target)
        self.assertIs(link[EXACT_ORTHOGRAPHIC_SPLINE], True)
        self.assertFalse(output.edges)
        point, = output.points
        self.assertLess((point - cad.Vector(2., 1., 0.)).length, 1.e-9)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'middle_x': 3.})
        unresolved, = lost_projections(graph, receiver.id)
        self.assertEqual(unresolved.identifier, link['id'])
        self.assertFalse(graph.results[receiver.id].linked_edges)
        graph.set_parameters({'middle_x': 2.})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assertFalse(graph.results[receiver.id].linked_edges)

    def test_coincident_projected_endpoints_do_not_erase_a_rational_loop(self):
        target = cad.Plane(origin=(11., -7., 5.), x_dir=(1., 0., 0.), z_dir=(0., .6, .8))
        points = ((0., 0., 1.), (6., 2., 3.), (0., 5., 5.), (0., 0., 7.))
        world = [tuple(target.from_local_coords(point)) for point in points]
        source = cad.Edge.make_bezier(*world, weights=(1., 2., 3., 1.))
        image = exact_orthographic_spline(source, target)
        self.assertIsInstance(image, cad.Edge)
        self.assertTrue(image.is_closed)
        self.assertGreater(image.length, 6.)
        reference = [(324 / 109, 243 / 109), (36 / 17, 57 / 17), (108 / 127, 441 / 127)]
        part = curve_interval(source, .25, .75).reversed()
        directed = exact_orthographic_spline(part, target)
        self.assertFalse(directed.is_closed)
        for t, (x, y) in zip((.25, .5, .75), reference, strict=True):
            point = target.from_local_coords((x, y, 0.))
            self.assertLess((at_fraction(image, t) - point).length, 1.e-10)
            self.assertLess((at_fraction(directed, (0.75 - t) / .5) - point).length, 1.e-10)
        vertical = cad.Edge.make_bezier(*(tuple(target.from_local_coords((0., 0., z))) for _, _, z in points),
                                        weights=(1., 2., 3., 1.))
        self.assertLess((exact_orthographic_spline(vertical, target) - target.origin).length, 1.e-10)

    def test_preview_cancel_and_marker_exclusivity(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, source, receiver = design()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = independent_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.assertTrue(owner.start_sketch_link_command('project', 'sketch_curve'))
        panel = owner.sketch_modifier_panel
        session = manager.sketch_modifier
        session.source_id = source.id
        session.shape = graph.results[source.id]
        session.preselected = (0,)
        initial = manager.history_edit_graph.to_data()
        session.hover()
        link, = session.links
        self.assertIs(link[EXACT_ORTHOGRAPHIC_SPLINE], True)
        self.assertEqual(session.projected_geometry[0].edges[0][1].geom_type, cad.GeomType.BSPLINE)
        with self.assertRaisesRegex(ValueError, 'orthographic'):
            validate_sketch_links([{**link, 'exact_orthographic_conic': True}])
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
