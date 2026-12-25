"""Exact spherical closest routes, from rational geometry through the review."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves, validate_surface_projection
from UI.model.sketch_central_spline_sphere import (
    CENTRAL_SPLINE_SPHERE_ARCHIVE, CENTRAL_SPLINE_SPHERE_CLOSEST, closest_central_spline_on_sphere,
)
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_surface_projection_session import available_projection_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_central_conic_sphere import sphere

U = cad.Vector(1., -1., 0.).normalized()
V = cad.Vector(1., 1., -2.).normalized()
N = U.cross(V).normalized()
POINTS = ((2., 0.), (3., 1.), (1., 3.), (0., 2.))
WEIGHTS = (1., .75, 1.25, 1.)


def fixture():
    body = Feature.create('Sphere', 'primitive', {'type': 'sphere', 'dimensions': ['rad']})
    plane = Feature.create('Oblique sketch', 'datum_plane', {'origin': [0., 0., 'shift'],
                           'normal': list(N), 'x_dir': list(U)})
    labels = [f'p{i}' for i in range(len(POINTS))]
    spline = Feature.create('Native weighted cubic', 'planar_sketch',
                            {'points': dict(zip(labels, map(list, POINTS), strict=True)),
                             'entities': [{'type': 'nurbs', 'degree': 3, 'points': labels,
                                           'weights': list(WEIGHTS), 'knots': [0.] * 4 + [1.] * 4}]}, plane.id)
    other = Feature.create('Destination', 'datum_plane', {'origin': [0., 0., 3.]})
    receiver = Feature.create('Projected curve', 'planar_sketch', {'entities': []}, other.id)
    return FeatureGraph([body, plane, spline, other, receiver], {'rad': 5., 'shift': 0.}), body, spline, receiver


def selection(graph, body, spline):
    shape = graph.results[body.id]
    i = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.SPHERE)
    (key, _), = named_surface_projection_curves(graph.results[spline.id])
    return spline.id, graph.results[spline.id], key, body.id, shape, i, graph.body_names[body.id]


def source_curve(points=POINTS, weights=WEIGHTS):
    return cad.Edge.make_bezier(*(x * U + y * V for x, y in points), weights=weights)


def point3(point):
    return cad.Vertex(*tuple(point))


class CentralSplineSphereGeometryTest(TestCase):
    def assert_quarter_arc(self, result, radius):
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(result.is_closed)
        self.assertTrue(result.is_valid)
        self.assertAlmostEqual(result.radius, radius, places=8)
        self.assertAlmostEqual(result.length, radius * math.pi / 2., places=8)
        np.testing.assert_allclose(tuple(result.position_at(0.)), tuple(radius * U), atol=1.e-8)
        np.testing.assert_allclose(tuple(result.position_at(1.)), tuple(radius * V), atol=1.e-8)
        actual_half_bezier_point = radius * (25. * U + 31. * V) / math.sqrt(1586.)
        self.assertLess(result.distance_to(point3(actual_half_bezier_point)), 1.e-8)
        self.assertGreater((actual_half_bezier_point - result.position_at(.5)).length, .1)

    def test_oblique_rational_cubic_has_exact_quarter_circle_and_reversed_direction(self):
        support, src = sphere(), source_curve()
        plane = cad.Plane(origin=(0., 0., 0.), x_dir=U, z_dir=N)
        arc = closest_central_spline_on_sphere(src, plane, support)
        self.assert_quarter_arc(arc, 5.)
        reverse = closest_central_spline_on_sphere(src.reversed(), plane, support)
        for t in (0., .09, .27, .61, .94, 1.):
            self.assertLess((reverse.position_at(t) - arc.position_at(1. - t)).length, 2.e-8)
        for fraction in np.linspace(0., 1., 19):
            ray = src.position_at(float(fraction))
            nearest = 5. * ray.normalized()
            self.assertLess(arc.distance_to(point3(nearest)), 2.e-8)
            self.assertAlmostEqual(support.distance_to(point3(ray)), (nearest - ray).length, places=8)

    def test_pose_and_native_bspline_spans_preserve_the_same_geometry(self):
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        from OCP.GeomConvert import GeomConvert
        from UI.model.curve_spans import make_curve_edge

        source = source_curve()
        spline = GeomConvert.CurveToBSplineCurve_s(BRepAdaptor_Curve(source.wrapped).Bezier())
        spline.InsertKnot(.37, 2, 1.e-10, True)
        spline.InsertKnot(.68, 3, 1.e-10, True)
        pose = cad.Pos(13., -9., 7.) * cad.Rot(23., -34., 81.)

        def world(point):
            return point3(point).moved(pose).center()

        shift = world((0., 0., 0.))
        plane = cad.Plane(origin=shift, x_dir=world(U) - shift, z_dir=world(N) - shift)
        support = sphere().moved(pose)
        result = closest_central_spline_on_sphere(make_curve_edge(spline).moved(pose), plane, support)
        self.assertAlmostEqual(result.length, 5. * math.pi / 2., places=8)
        for t in (0., .1, .47, .78, 1.):
            angle = .5 * math.pi * t
            q = world(5. * (math.cos(angle) * U + math.sin(angle) * V))
            self.assertLess((q - result.position_at(t)).length, 2.e-8)

    def test_offset_center_and_trimmed_sphere_are_rejected(self):
        spline = source_curve()
        plane = cad.Plane(origin=(0., 0., 0.), x_dir=U, z_dir=N)
        for support in (sphere(angle=270.), sphere(lower=-80.), sphere(upper=80.)):
            with self.subTest(support=support), self.assertRaisesRegex(ValueError, 'complete spherical face'):
                closest_central_spline_on_sphere(spline, plane, support)
        with self.assertRaisesRegex(ValueError, 'must contain the sphere center'):
            closest_central_spline_on_sphere(spline, plane, sphere().moved(cad.Pos(*(N * .5))))
        with self.assertRaisesRegex(ValueError, 'must contain the sphere center'):
            closest_central_spline_on_sphere(spline.moved(cad.Pos(*(N * .5))), plane, sphere())

    def test_center_hit_and_angular_reversal_are_not_fitted(self):
        support = sphere()
        plane = cad.Plane(origin=(0., 0., 0.), x_dir=U, z_dir=N)
        through_center = source_curve(((-2., -2.), (-1., 1.), (1., 1.), (2., -2.)),
                                      (1., 2./3., 2./3., 1.))
        with self.assertRaisesRegex(ValueError, 'reaches the sphere center'):
            closest_central_spline_on_sphere(through_center, plane, support)
        reverse = source_curve(((2., 0.), (2., 8.), (2., -5.), (2., 1.)), (1.,) * 4)
        with self.assertRaisesRegex(ValueError, 'reverses'):
            closest_central_spline_on_sphere(reverse, plane, support)


class CentralSplineSphereHistoryTest(TestCase):
    def test_link_radius_edit_archive_relink_and_restore_after_center_loss(self):
        graph, body, src, dest = fixture()
        args = selection(graph, body, src)
        link, geometry = make_surface_projection(*args, closest=True)
        self.assertEqual(link['direction_mode'], CENTRAL_SPLINE_SPHERE_CLOSEST)
        self.assertTrue(geometry.spatial)
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['CIRCLE']}])
        with self.assertRaisesRegex(ValueError, 'one native circular edge'):
            validate_surface_projection({**link, 'section_topology': [{'closed': False, 'types': ['LINE']}]})
        self.assertEqual(GroupSurfaceRepairPlan(link).settings, ('closest', None))
        self.assertTrue(GroupSurfaceRepairPlan(link).allowed(graph, src, target=False))
        self.assertEqual(tuple(available_projection_curves(graph.results[src.id], CENTRAL_SPLINE_SPHERE_CLOSEST)),
                         (args[2],))
        same, _ = make_surface_projection(*args, closest=True, preserve_central_sphere_spline=True, link_id=link['id'])
        self.assertEqual(same, link)
        graph.edit(dest.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'rad': 6., 'shift': 0.})
        current, = graph.results[dest.id].linked_edges
        self.assertEqual(current[0], geometry.edges[0][0])
        self.assertAlmostEqual(current[1].length, 3. * math.pi, places=8)
        with TemporaryDirectory() as folder:
            filename, downgraded = Path(folder, 'Great Circle.fcad'), Path(folder, 'Old.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(filename) as archive, ZipFile(downgraded, 'w') as legacy:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], CENTRAL_SPLINE_SPHERE_ARCHIVE)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 644}) if name == 'manifest.json'
                                    else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(downgraded)
        opened.set_parameters({'rad': 6., 'shift': .5})
        (lost,) = lost_projections(opened, dest.id)
        self.assertEqual(lost.identifier, link['id'])
        self.assertIn(current[0], opened.results[dest.id].unresolved_section_curves)
        self.assertNotIn(f'derived:{current[0]}', dict(named_surface_projection_curves(opened.results[dest.id])))
        (stale,) = opened.results[dest.id].linked_edges
        self.assertEqual(stale[0], current[0])
        self.assertAlmostEqual(stale[1].length, current[1].length)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'must contain the sphere center'):
            make_surface_projection(*selection(opened, body, src), closest=True, preserve_central_sphere_spline=True)
        opened.set_parameters({'rad': 7., 'shift': 0.})
        self.assertFalse(lost_projections(opened, dest.id))
        self.assertAlmostEqual(opened.results[dest.id].linked_edges[0][1].radius, 7.)

    def test_existing_equatorial_and_meridian_recipes_are_still_selected(self):
        from UI.model.sketch_spline_meridian_closest import MERIDIAN_SPLINE_MODES_BY_KIND, PARALLEL_SPLINE_MODES_BY_KIND

        kind = cad.GeomType.SPHERE
        for direction, expected in (((0., 0., 1.), PARALLEL_SPLINE_MODES_BY_KIND[kind]),
                                    ((0., -1., 0.), MERIDIAN_SPLINE_MODES_BY_KIND[kind])):
            graph, body, src, _dest = fixture()
            authored_plane = graph.feature_step(src.id).input_id
            old = graph.feature_step(authored_plane)
            graph.edit(authored_plane, parameters={**old.parameters, 'normal': list(direction), 'x_dir': [1., 0., 0.]})
            if direction[1]:
                # The meridian legacy recipe is bounded away from its rotation axis.
                old = graph.feature_step(src.id)
                points = {key: [x + 1., y] for key, (x, y) in old.parameters['points'].items()}
                graph.edit(src.id, parameters={**old.parameters, 'points': points})
            link, geometry = make_surface_projection(*selection(graph, body, src), closest=True)
            self.assertEqual(link['direction_mode'], expected)
            self.assertEqual(len(geometry.edges), 1)
            self.assertEqual(geometry.edges[0][1].geom_type, cad.GeomType.CIRCLE)

    def test_native_preview_cancel_then_reopen_apply_and_undo(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        import test_independent_sketch_projection as panel_fixture
        import test_sketch_scene_constraints as viewport_fixture

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, body, source, dest = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, dest, graph)
        owner = panel_fixture.IndependentSketchProjectionTest.owner(self, editor)
        owner.choose_sketch_link_source = lambda kind, _title, *, allowed: (source.id if kind == 'sketch_curve' else body.id)
        before = graph.to_data()
        args = selection(graph, body, source)

        def preview():
            self.assertTrue(owner.start_sketch_surface_projection())
            panel = owner.sketch_modifier_panel
            mode = panel.findChild(QtWidgets.QComboBox)
            mode.setCurrentIndex(mode.findData('closest'))
            session = editor.sketch_modifier
            session._picked_source = lambda: args[2]
            session._picked_target = lambda: args[5]
            editor._on_click()
            editor._on_click()
            self.assertTrue(panel.apply_button.isEnabled())
            self.assertEqual(session.preview_link['direction_mode'], CENTRAL_SPLINE_SPHERE_CLOSEST)
            self.assertEqual(editor.history_edit_graph.to_data(), before)
            return panel

        panel = preview()
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertEqual(editor.history_edit_graph.to_data(), before)
        panel = preview()
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        (_, edge), = editor.history_edit_graph.results[dest.id].linked_edges
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(edge.length, 5. * math.pi / 2.)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
