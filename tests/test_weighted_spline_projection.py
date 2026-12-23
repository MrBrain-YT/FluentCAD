"""Directed rational chart restriction without sampled curve fitting."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile
import json

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.Geom import Geom_BezierSurface
from OCP.GeomConvert import GeomConvert
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal
from OCP.gp import gp_Pnt

from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.spline_iso_vector import WEIGHTED_CHART_VECTOR_ARCHIVE, WEIGHTED_CHART_VECTOR_MODE, project_line_to_spline_iso
from UI.model.spline_iso_vector import RATIONAL_SPLINE_SPLIT, SPLINE_ISO_SPLIT, WEIGHTED_SPLINE_SPLIT, WEIGHTED_SPLINE_SPLIT_ARCHIVE
from UI.model.split_face_groups import review_split_face_groups
from UI.model.split_face_projected_edges import EXACT_SPLIT_PROJECTION
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.sketch_lost_projections import lost_projections
from test_round_face_modifications import _frozen, _brep
from test_spline_polynomial_projection import source
from test_spline_iso_vector import target_ref


def weighted_patch(*, knots=False, warped=False):
    net = TColgp_Array2OfPnt(1, 3, 1, 3)
    weights = TColStd_Array2OfReal(1, 3, 1, 3)
    # Independent authored tensor chart. W = (1 + .6u) (1 - .3v);
    # Nx = 6uW and Ny = 6vW, all exactly of degree <=2 on
    # each variable. Nz is not proportional to W.
    wu, wv = (1., 1.3, 1.6), (1., .85, .7)
    for i, x in enumerate((0., 3., 9.6), 1):
        for j, y in enumerate((0., 3., 4.2), 1):
            xx = x / wu[i - 1]
            yy = y / wv[j - 1]
            if warped and i == j == 2:
                xx += .2
            net.SetValue(i, j, gp_Pnt(xx, yy, .2*(i-1)**2 + .4*(j-1)**2 + .17*i*j))
            weights.SetValue(i, j, wu[i - 1] * wv[j - 1])
    surface = Geom_BezierSurface(net, weights)
    if knots:
        surface = GeomConvert.SurfaceToBSplineSurface_s(surface)
        surface.InsertUKnot(.5, 1, 1.e-10, True)
        surface.InsertVKnot(.54, 1, 1.e-10, True)
        pole = surface.Pole(3, 3)
        surface.SetPole(3, 3, gp_Pnt(pole.X(), pole.Y(), pole.Z() + .2))
    return cad.Face(BRepBuilderAPI_MakeFace(surface, .3, .7, .3, .7, 1.e-7).Face())


def weighted_graph(*, knots=False, warped=False):
    target = weighted_patch(knots=knots, warped=warped)
    root = _frozen(cad.Solid.extrude(target, (0., 0., -3.)))
    plane = Feature.create('Sketch plane', 'datum_plane', {'origin': [0., 0., 5.]})
    authored = Feature.create('Weighted source sketch', 'planar_sketch', {
        'entities': [{'type': 'nurbs', 'degree': 2, 'knots': [0.]*3 + [1.]*3,
                      'points': ['a', 'b', 'c'], 'weights': [1., 1.6, .9]}],
        'points': {'a': [1.8, 2.1], 'b': [3., 3.8], 'c': [4.2, 2.7]}}, plane.id)
    graph = FeatureGraph([root, plane, authored])
    faces = graph.latest_solid.faces()
    index = max((i for i, f in enumerate(faces) if f.geom_type == target.geom_type),
                key=lambda i: faces[i].center().Z)
    return graph, root, plane, authored, index


def weighted_split_fixture(*, knots=False, warped=False):
    graph, root, _, authored, index = weighted_graph(knots=knots, warped=warped)
    recipe = {'faces': [target_ref(graph, root, index)], 'tools': [{'kind': 'sketch', 'feature_id': authored.id}],
              'split_projection': 'vector', 'split_axis': {'kind': 'world', 'axis': 'Z'},
              'split_reverse_vector': True, EXACT_SPLIT_PROJECTION: True, WEIGHTED_SPLINE_SPLIT: True}
    return graph, root, authored, index, Feature.create('Split weighted face', 'split_face', recipe, root.id)


class WeightedChartProjectionTest(unittest.TestCase):
    def assert_restriction(self, original, result, target, *, exact_parameters=False):
        curve, a, b = native_curve(original)
        output, c, d = native_curve(result)
        support = BRepAdaptor_Surface(target.wrapped, True)
        self.assertTrue(output.IsRational())
        for i in range(23):
            t = i / 22.
            source = curve.Value(a + (b-a)*(t if original.is_forward else 1.-t))
            expected = support.Value(source.X()/6., source.Y()/6.)
            if exact_parameters:
                self.assertLess(output.Value(c+(d-c)*t).Distance(expected), 2.e-8)
            else:
                self.assertLess(result.distance_to(cad.Vertex(*expected.Coord())), 2.e-7)
            self.assertLess(expected.Z(), source.Z())
        for station in (0., 1.):
            p = original.position_at(station)
            self.assertLess(result.position_at(station).to_pnt().Distance(support.Value(p.X/6., p.Y/6.)), 2.e-7)

    def test_exact_native_line_and_rational_source_on_weighted_bezier_chart(self):
        target = weighted_patch()
        old = _brep(target)
        curves = (cad.Edge.make_line((1.8, 2.1, 5.), (4.2, 4.0, 5.)), source([1., 1.6, .9]).reversed())
        for original in curves:
            projected = project_line_to_spline_iso(original, target, (0., 0., -1.), weighted_chart=True)
            self.assert_restriction(original, projected, target, exact_parameters=True)
        self.assertEqual(_brep(target), old)
        with self.assertRaisesRegex(ValueError, 'constant spline weights'):
            project_line_to_spline_iso(curves[0], target, (0., 0., -1.))

    def test_true_weighted_multi_patch_trace_preserves_piecewise_native_support(self):
        target = weighted_patch(knots=True)
        original = cad.Edge.make_bezier((1.8, 1.8, 5.), (2.8, 3.9, 5.), (4.2, 4.2, 5.),
                                        weights=[.8, 1.6, 1.0]).reversed()
        self.assertEqual(target.geom_type, cad.GeomType.BSPLINE)
        result = project_line_to_spline_iso(original, target, (0., 0., -1.), weighted_chart=True)
        self.assertEqual(result.geom_type, cad.GeomType.BSPLINE)
        self.assertGreater(native_curve(result)[0].NbKnots(), 2)
        self.assert_restriction(original, result, target)

    def test_weighted_certificate_fails_on_interior_non_affine_warp_and_backwards_motion(self):
        line = cad.Edge.make_line((1.8, 2.1, 5.), (4.2, 3.9, 5.))
        with self.assertRaisesRegex(ValueError, 'weighted chart is not affine'):
            project_line_to_spline_iso(line, weighted_patch(warped=True), (0., 0., -1.), weighted_chart=True)
        with self.assertRaisesRegex(ValueError, 'first-forward'):
            project_line_to_spline_iso(line, weighted_patch(), (0., 0., 1.), weighted_chart=True)
        with self.assertRaisesRegex(ValueError, 'control hull exceeds'):
            project_line_to_spline_iso(cad.Edge.make_line((1.3, 2., 5.), (4.2, 3.9, 5.)),
                                       weighted_patch(), (0., 0., -1.), weighted_chart=True)

    def test_link_has_distinct_weighted_archive_and_recovers_after_outside_edit(self):
        graph, root, plane, authored, index = weighted_graph()
        sketch = graph.results[authored.id]
        (key, original), = named_surface_projection_curves(sketch)
        link, geometry = make_surface_projection(authored.id, sketch, key, root.id, graph.latest_solid, index,
                                                 graph.body_names[root.id], (0., 0., -1.))
        self.assertEqual(link['direction_mode'], WEIGHTED_CHART_VECTOR_MODE)
        name, result = geometry.edges[0]
        self.assert_restriction(original, result, graph.latest_solid.faces()[index], exact_parameters=True)
        dest = Feature.create('Native weighted projection', 'planar_sketch', {'entities': [], 'links': [link]}, plane.id)
        built = graph.inserting(len(graph.features), [dest])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'weighted-chart.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            m = json.loads(files['manifest.json'])
            self.assertEqual(m['version'], WEIGHTED_CHART_VECTOR_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.results[dest.id].linked_edges[0][0], name)
            m['version'] = 387
            files['manifest.json'] = json.dumps(m)
            with zipfile.ZipFile(file, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                load_snapshot(file)
        loaded.edit(authored.id, parameters={**authored.parameters,
                    'points': {**authored.parameters['points'], 'b': [3., 4.8]}})
        self.assertEqual([row.identifier for row in lost_projections(loaded, dest.id)], [link['id']])
        replay = loaded.results[dest.id].linked_edges[0][1]
        self.assertLess((replay.position_at(.4) - result.position_at(.4)).length, 2.e-7)
        loaded.edit(authored.id, parameters=authored.parameters)
        self.assertFalse(lost_projections(loaded, dest.id))
        self.assertEqual(loaded.results[dest.id].linked_edges[0][0], name)

    def test_exact_weighted_split_adds_native_shared_seam_without_volume_change(self):
        for knots in (False, True):
            with self.subTest(knots=knots):
                graph, root, authored, index, step = weighted_split_fixture(knots=knots)
                before = graph.latest_solid
                body, (seam,) = review_split_face_groups(before, root.id, graph.body_names[root.id],
                                                        [step.parameters], graph.results, draft=True)
                self.assertEqual(len(body.solids()), 1)
                self.assertTrue(body.is_valid)
                self.assertEqual(len(body.faces()), len(before.faces()) + 1)
                # Use adaptive, knot-aware integration instead of the default
                # fixed-order routine on now-differently-trimmed rational faces.
                properties = GProp_GProps()
                self.assertGreaterEqual(
                    BRepGProp.VolumePropertiesGK_s(body.wrapped, properties, 1.e-10, True, True), 0.)
                self.assertAlmostEqual(properties.Mass(), (4.2 - 1.8)**2 * 3., places=6)
                (_, original), = named_surface_projection_curves(graph.results[authored.id])
                # A shared topological seam is returned in a face's winding,
                # not necessarily in the authored sketch's traversal.
                if abs(seam.position_at(0.).X - original.position_at(0.).X) > 1.e-7:
                    seam = seam.reversed()
                self.assert_restriction(original, seam, before.faces()[index])
                shared = [face for face in body.faces() if any(
                    all(edge.distance_to(cad.Vertex(*seam.position_at(t))) < 2.e-7 for t in (0., .4, .8, 1.))
                    for edge in face.edges())]
                self.assertEqual(len(shared), 2)
                self.assertTrue(all(face.geom_type == before.faces()[index].geom_type for face in shared))

    def test_weighted_split_recipe_cannot_change_backend_on_replay_or_archive_load(self):
        graph, root, _, _, step = weighted_split_fixture()
        before = graph.latest_solid
        for rejected, error in (
                ({k: v for k, v in step.parameters.items() if k != 'split_reverse_vector'}, 'first-forward'),
                ({**step.parameters, RATIONAL_SPLINE_SPLIT: True}, 'without other projection options'),
                ({**step.parameters, SPLINE_ISO_SPLIT: True}, 'without other projection options'),
                ({**step.parameters, WEIGHTED_SPLINE_SPLIT: 1}, 'Invalid reviewed Split Face group')):
            with self.assertRaisesRegex(ValueError, error):
                review_split_face_groups(before, root.id, graph.body_names[root.id], [rejected], graph.results, draft=True)
        self.assertIs(graph.latest_solid, before)
        built = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as loc:
            file, downgraded = Path(loc, 'weighted-cut.fcad'), Path(loc, 'wrong-header.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as original, zipfile.ZipFile(downgraded, 'w') as archive:
                manifest = json.loads(original.read('manifest.json'))
                self.assertEqual(manifest['version'], WEIGHTED_SPLINE_SPLIT_ARCHIVE)
                manifest['version'] -= 1
                for member in original.namelist():
                    archive.writestr(member, json.dumps(manifest) if member == 'manifest.json' else original.read(member))
            with self.assertRaisesRegex(ValueError, 'weighted spline Split Face archive'):
                load_snapshot(downgraded)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id), step)
            self.assertAlmostEqual(loaded.latest_solid.volume, before.volume, places=6)
        warped, root, _, _, bad_step = weighted_split_fixture(warped=True)
        with self.assertRaisesRegex(ValueError, 'weighted chart is not affine'):
            review_split_face_groups(warped.latest_solid, root.id, warped.body_names[root.id],
                                     [bad_step.parameters], warped.results, draft=True)
