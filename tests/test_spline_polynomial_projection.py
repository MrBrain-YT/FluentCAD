"""Directed polynomial restrictions on certified native spline patches."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace
from OCP.GeomConvert import GeomConvert, GeomConvert_BSplineCurveToBezierCurve
from OCP.gp import gp_Pnt

from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_surface_projection,named_surface_projection_curves
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.sketch_lost_projections import lost_projections
from UI.model.spline_iso_vector import (
    project_line_to_spline_iso, RATIONAL_SPLINE_SPLIT, RATIONAL_SPLINE_SPLIT_ARCHIVE,
    RATIONAL_SPLINE_VECTOR_ARCHIVE, RATIONAL_SPLINE_VECTOR_MODE, SPLINE_ISO_SPLIT,
    SPLINE_ISO_VECTOR_ARCHIVE, SPLINE_ISO_SPLIT_ARCHIVE,
)
from UI.model.split_face_groups import review_split_face_groups
from test_spline_iso_vector import fixture,patch
from test_sheet_base_flange import archive_version

POINTS=((1.8,2.1,5.),(3.,3.8,5.),(4.2,2.7,5.))


def source(weights=None):
    return cad.Edge.make_bezier(*POINTS,weights=weights)


def polynomial_graph(bspline=False):
    graph,base,plane,original,index,step=fixture(bspline)
    args={'points':dict(zip('abc',[list(p[:2]) for p in POINTS],strict=True)),
          'entities':[{'type':'nurbs','points':list('abc'),'degree':2,
                       'knots':[0.,0.,0.,1.,1.,1.],'weights':[1.,1.,1.]}]}
    graph.edit(original.id,parameters=args)
    return graph,base,plane,original,index,step


def native_knot_patch():
    surface = BRep_Tool.Surface_s(patch(True).wrapped).Copy()
    surface.InsertUKnot(.5, 2, 1.e-10, True)
    surface.InsertVKnot(.54, 2, 1.e-10, True)
    # A true piecewise height field, not just knot refinement of the same
    # Bézier formula, while retaining the transverse affine control net.
    for u in range(1, surface.NbUPoles() + 1):
        for v in range(1, surface.NbVPoles() + 1):
            p = surface.Pole(u, v)
            height = .24 * (u == 4) + .36 * (v == 3) - .18 * (u == 5 and v == 4)
            surface.SetPole(u, v, gp_Pnt(p.X(), p.Y(), p.Z() + height))
    return cad.Face(BRepBuilderAPI_MakeFace(surface, .3, .7, .3, .7, 1.e-7).Face())


def rational_split_graph(bspline=False):
    graph, base, plane, original, index, step = polynomial_graph(bspline)
    params = graph.feature_step(original.id).parameters
    graph.edit(original.id, parameters={**params,
               'entities': [{**params['entities'][0], 'weights': [1., 1.65, .82]}]})
    recipe = {key: value for key, value in step.parameters.items() if key != SPLINE_ISO_SPLIT}
    recipe[RATIONAL_SPLINE_SPLIT] = True
    return graph, base, plane, original, index, replace(step, parameters=recipe)


class PolynomialSplineProjectionTest(unittest.TestCase):
    def assert_native_values(self,curve,original,face):
        adapted=BRepAdaptor_Surface(face.wrapped,True)
        geometry,low,high=native_curve(original)
        for t in (0.,.03,.22,.42,.67,.91,1.):
            p=geometry.Value(low+(high-low)*t)
            expected=adapted.Value(p.X()/6.,p.Y()/6.)
            self.assertLess(curve.distance_to(cad.Vertex(*expected.Coord())),2.e-7)

    def test_quadratic_restriction_is_exact_on_nonplanar_bezier_and_bspline(self):
        for target in (patch(),patch(True)):
            original=source()
            result=project_line_to_spline_iso(original,target,(0.,0.,-1.))
            self.assertEqual(result.geom_type,cad.GeomType.BEZIER)
            self.assert_native_values(result,original,target)
            self.assertAlmostEqual(result.position_at(0.).X,1.8)
            self.assertAlmostEqual(result.position_at(1.).X,4.2)
            self.assertNotAlmostEqual(result.position_at(.5).Z,result.position_at(0.).Z)

    def test_joined_polynomial_spans_and_reverse_keep_native_curve(self):
        curve,_,_=native_curve(source())
        bspline=GeomConvert.CurveToBSplineCurve_s(curve)
        bspline.InsertKnot(.38,1,1.e-10)
        edge=cad.Edge(BRepBuilderAPI_MakeEdge(bspline).Edge())
        target=patch()
        result=project_line_to_spline_iso(edge.reversed(),target,(0.,0.,-1.))
        self.assertEqual(result.geom_type,cad.GeomType.BSPLINE)
        self.assert_native_values(result,edge,target)
        self.assertAlmostEqual(result.position_at(0.).X,4.2)
        self.assertAlmostEqual(result.position_at(1.).X,1.8)

    def test_positive_rational_restriction_matches_native_parameters_on_both_chart_types(self):
        for target in (patch(), patch(True)):
            for reverse in (False, True):
                with self.subTest(target=target.geom_type, reverse=reverse):
                    original = source([1., 1.65, .82])
                    if reverse:
                        original = original.reversed()
                    result = project_line_to_spline_iso(original, target, (0., 0., -1.), allow_rational=True)
                    fitted, q0, q1 = native_curve(result)
                    self.assertTrue(fitted.IsRational())
                    curve, p0, p1 = native_curve(original)
                    surface = BRepAdaptor_Surface(target.wrapped, True)
                    self.assertEqual(fitted.Degree(), curve.Degree() * (surface.UDegree() + surface.VDegree()))
                    for t in (0., .03, .15, .41, .73, .93, 1.):
                        src = curve.Value(p0 + (p1 - p0) * (1. - t if reverse else t))
                        out = fitted.Value(q0 + (q1 - q0) * t)
                        self.assertLess(out.Distance(surface.Value(src.X() / 6., src.Y() / 6.)), 2.e-8)
                        self.assertLess(out.Z(), src.Z())

    def test_multiple_rational_spans_join_in_order_on_transformed_patch(self):
        geometrical, _, _ = native_curve(source([.8, 1.5, 1.]))
        bspline = GeomConvert.CurveToBSplineCurve_s(geometrical)
        bspline.InsertKnot(.37, 1, 1.e-10)
        edge = cad.Edge(BRepBuilderAPI_MakeEdge(bspline).Edge()).reversed()
        target = patch()
        pose = cad.Location((230., -93., 56.), (28., -31., 50.))
        matrix = pose.wrapped.Transformation().VectorialPart()
        down = tuple(-matrix.Value(i, 3) for i in (1, 2, 3))
        moved = project_line_to_spline_iso(edge.moved(pose), target.moved(pose), down, allow_rational=True)
        self.assertEqual(moved.geom_type, cad.GeomType.BSPLINE)
        self.assertTrue(native_curve(moved)[0].IsRational())
        result = moved.moved(pose.inverse())
        self.assert_native_values(result, edge, target)
        self.assertAlmostEqual(result.position_at(0.).X, 4.2)
        self.assertAlmostEqual(result.position_at(1.).X, 1.8)

    def test_rational_span_crosses_the_true_native_knot_grid_in_both_directions(self):
        target = native_knot_patch()
        # Monotone crossing of two different stations, and one rational
        # span returning across the same boundary with both end rays on
        # its left. No authored source knot is at any event.
        cases = (
            (cad.Edge.make_bezier((1.8, 1.8, 5.), (2.8, 3.9, 5.), (4.2, 4.2, 5.), weights=[.8, 1.6, 1.0]), 3),
            (cad.Edge.make_bezier((2.9, 2.1, 5.), (4.2, 2.6, 5.), (2.9, 2.95, 5.), weights=[1., 1.4, .82]), 3),
        )
        surface = BRepAdaptor_Surface(target.wrapped, True)
        for curve, minimum_pieces in cases:
            for reverse in (False, True):
                with self.subTest(curve=curve, reverse=reverse):
                    authored = curve.reversed() if reverse else curve
                    projected = project_line_to_spline_iso(authored, target, (0., 0., -1.), allow_rational=True)
                    fitted, _, _ = native_curve(projected)
                    self.assertTrue(fitted.IsRational())
                    self.assertGreaterEqual(GeomConvert_BSplineCurveToBezierCurve(fitted).NbArcs(), minimum_pieces)
                    p_curve, low, high = native_curve(authored)
                    for i in range(31):
                        p = p_curve.Value(low + (high - low) * i / 30.)
                        on_target = surface.Value(p.X() / 6., p.Y() / 6.)
                        self.assertLess(projected.distance_to(cad.Vertex(*on_target.Coord())), 2.e-7)
                    for at in (0., 1.):
                        src, result = authored.position_at(at), projected.position_at(at)
                        self.assertLess(result.to_pnt().Distance(surface.Value(src.X / 6., src.Y / 6.)), 2.e-7)

    def test_single_internal_tangency_and_station_coincidence_remain_continuous(self):
        target = native_knot_patch()
        touches = cad.Edge.make_bezier((2.4, 2.0, 5.), (3.3, 2.6, 5.), (2.4, 3.1, 5.),
                                       weights=[1., 2., 1.])
        on_station = cad.Edge.make_bezier((3., 1.8, 5.), (3., 3., 5.), (3., 4.2, 5.),
                                          weights=[.9, 1.4, 1.])
        for curve in (touches, on_station):
            with self.subTest(curve=curve):
                result = project_line_to_spline_iso(curve, target, (0., 0., -1.), allow_rational=True)
                self.assert_native_values(result, curve, target)
                self.assertTrue(result.is_valid)

    def test_rational_forward_certificate_validates_more_than_the_two_end_rays(self):
        target = patch()
        behind_midcurve = cad.Edge.make_bezier(POINTS[0], (3., 3.8, -20.), POINTS[-1], weights=[1., 1.6, 1.])
        for curve, direction, message in (
            (behind_midcurve, (0., 0., -1.), 'certified first-forward'),
            (source([1., 1.3, .8]), (0., 0., 1.), 'certified first-forward'),
            (source([.02, 1., .02]), (0., 0., -1.), 'conditioning budget'),
            (cad.Edge.make_bezier(POINTS[0], (3., 4.8, 5.), POINTS[-1], weights=[1., 1.6, 1.]),
             (0., 0., -1.), 'control hull exceeds'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                project_line_to_spline_iso(curve, target, direction, allow_rational=True)

    def test_rational_link_has_own_archive_and_retains_identity_across_weight_edits(self):
        graph, base, plane, source_step, index, _ = polynomial_graph()
        step = graph.feature_step(source_step.id)
        params = {**step.parameters,
                  'entities': [{**step.parameters['entities'][0], 'weights': [1., 1.5, .8]}]}
        graph.edit(source_step.id, parameters=params)
        sketch = graph.results[source_step.id]
        (key, original), = named_surface_projection_curves(sketch)
        link, geometry = make_surface_projection(source_step.id, sketch, key, base.id, graph.latest_solid, index,
                                                 graph.body_names[base.id], (0., 0., -1.))
        self.assertEqual(link['direction_mode'], RATIONAL_SPLINE_VECTOR_MODE)
        name, prior = geometry.edges[0]
        self.assert_native_values(prior, original, graph.latest_solid.faces()[index])
        dest = Feature.create('Rational projected curve', 'planar_sketch', {'entities': [], 'links': [link]}, plane.id)
        built = graph.inserting(len(graph.features), [dest])
        with TemporaryDirectory() as loc:
            file, legacy = Path(loc, 'rational.fcad'), Path(loc, 'legacy.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(file), RATIONAL_SPLINE_VECTOR_ARCHIVE)
            with zipfile.ZipFile(file) as archive, zipfile.ZipFile(legacy, 'w') as downgrade:
                manifest = json.loads(archive.read('manifest.json'))
                manifest['version'] = SPLINE_ISO_VECTOR_ARCHIVE
                for member in archive.namelist():
                    downgrade.writestr(member, json.dumps(manifest) if member == 'manifest.json' else archive.read(member))
            with self.assertRaisesRegex(ValueError, 'projection|version'):
                load_snapshot(legacy)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertEqual(restored.results[dest.id].linked_edges[0][0], name)
        equal_weights = {**params, 'entities': [{**params['entities'][0], 'weights': [1., 1., 1.]}]}
        restored.edit(source_step.id, parameters=equal_weights)
        self.assertEqual({k: v for k, v in restored.feature_step(dest.id).parameters['links'][0].items()
                          if k != 'fallback'}, link)
        replay_name, replayed = restored.results[dest.id].linked_edges[0]
        self.assertEqual(replay_name, name)
        self.assertFalse(native_curve(replayed)[0].IsRational())
        self.assertGreater((prior.position_at(.5) - replayed.position_at(.5)).length, .005)
        changed_sketch = restored.results[source_step.id]
        pinned, _ = make_surface_projection(
            source_step.id, changed_sketch, key, base.id, restored.latest_solid, index,
            restored.body_names[base.id], (0., 0., -1.), link_id=link['id'], preserve_affine_spline=RATIONAL_SPLINE_VECTOR_MODE)
        self.assertEqual(pinned, link)
        bad = {**params, 'points': {**params['points'], 'b': [3., 4.8]}}
        restored.edit(source_step.id, parameters=bad)
        self.assertEqual([row.identifier for row in lost_projections(restored, dest.id)], [link['id']])
        last = restored.results[dest.id].linked_edges[0][1]
        self.assertLess((last.position_at(.44) - replayed.position_at(.44)).length, 1.e-7)
        restored.edit(source_step.id, parameters=params)
        self.assertFalse(lost_projections(restored, dest.id))
        self.assertEqual(restored.results[dest.id].linked_edges[0][0], name)

    def test_nonpolynomial_oversize_degree_and_backwards_fail_closed(self):
        target=patch()
        with self.assertRaisesRegex(ValueError,'Only polynomial'):
            project_line_to_spline_iso(source([1.,1.4,1.]),target,(0.,0.,-1.))
        cubic=cad.Edge.make_bezier(POINTS[0],(2.4,2.7,5.),(3.6,3.8,5.),POINTS[-1])
        with self.assertRaisesRegex(ValueError,'degree budget'):
            project_line_to_spline_iso(cubic,target,(0.,0.,-1.))
        with self.assertRaisesRegex(ValueError,'first-forward'):
            project_line_to_spline_iso(source(),target,(0.,0.,1.))
        outside=cad.Edge.make_bezier(POINTS[0],(3.,4.8,5.),POINTS[-1])
        with self.assertRaisesRegex(ValueError,'control hull exceeds'):
            project_line_to_spline_iso(outside,target,(0.,0.,-1.))

    def test_actual_split_face_with_authored_polynomial_source_and_archive(self):
        graph,base,_,_,_,step=polynomial_graph()
        result,seams=review_split_face_groups(graph.latest_solid,base.id,graph.body_names[base.id],[step.parameters],graph.results,draft=True)
        self.assertEqual(len(result.faces()),len(graph.latest_solid.faces())+1)
        self.assertAlmostEqual(result.volume,graph.latest_solid.volume)
        self.assertEqual(len(seams),1)
        built=graph.inserting(len(graph.features),[step])
        with TemporaryDirectory() as loc:
            file=Path(loc,'split.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),SPLINE_ISO_SPLIT_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)

    def test_rational_directed_split_preserves_native_support_and_exact_archive(self):
        for spline in (False, True):
            with self.subTest(bspline=spline), TemporaryDirectory() as loc:
                graph, base, _, original, index, step = rational_split_graph(spline)
                before = graph.latest_solid
                result, (seam,) = review_split_face_groups(
                    before, base.id, graph.body_names[base.id], [step.parameters], graph.results, draft=True)
                self.assertEqual(len(result.solids()), 1)
                self.assertTrue(result.is_valid)
                self.assertEqual(len(result.faces()), len(before.faces()) + 1)
                self.assertAlmostEqual(result.volume, before.volume, places=6)
                original_curve, = dict(named_surface_projection_curves(graph.results[original.id])).values()
                self.assertTrue(native_curve(seam)[0].IsRational())
                self.assert_native_values(seam, original_curve, before.faces()[index])

                wrong_direction = {k: v for k, v in step.parameters.items() if k != 'split_reverse_vector'}
                for recipe, message in (
                    (wrong_direction, 'certified first-forward'),
                    ({**step.parameters, SPLINE_ISO_SPLIT: True}, 'without other projection options'),
                ):
                    with self.assertRaisesRegex(ValueError, message):
                        review_split_face_groups(before, base.id, graph.body_names[base.id],
                                                 [recipe], graph.results, draft=True)
                self.assertIs(graph.latest_solid, before)

                built = graph.inserting(len(graph.features), [step])
                saved, legacy = Path(loc, 'rational-cut.fcad'), Path(loc, 'older-header.fcad')
                save_snapshot(saved, built.latest_solid, [], [], feature_graph=built)
                self.assertEqual(archive_version(saved), RATIONAL_SPLINE_SPLIT_ARCHIVE)
                with zipfile.ZipFile(saved) as archive, zipfile.ZipFile(legacy, 'w') as downgrade:
                    manifest = json.loads(archive.read('manifest.json'))
                    manifest['version'] -= 1
                    for member in archive.namelist():
                        downgrade.writestr(member, json.dumps(manifest) if member == 'manifest.json' else archive.read(member))
                with self.assertRaisesRegex(ValueError, 'rational spline Split Face archive'):
                    load_snapshot(legacy)
                restored = load_snapshot(saved, include_feature_graph=True)[-1]
                self.assertEqual(restored.feature_step(step.id), step)
                self.assertAlmostEqual(restored.latest_solid.volume, before.volume, places=6)

    def test_sketch_can_link_and_replay_authored_polynomial_source(self):
        graph,base,plane,source_step,index,_=polynomial_graph()
        sketch=graph.results[source_step.id]
        (key,edge),=named_surface_projection_curves(sketch)
        link,geometry=make_surface_projection(source_step.id,sketch,key,base.id,graph.latest_solid,index,
                                              graph.body_names[base.id],(0.,0.,-1.))
        target=graph.latest_solid.faces()[index]
        self.assert_native_values(geometry.edges[0][1],edge,target)
        dest=Feature.create('Polynomial projected curve','planar_sketch',{'entities':[],'links':[link]},plane.id)
        built=graph.inserting(len(graph.features),[dest])
        with TemporaryDirectory() as loc:
            file=Path(loc,'project.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),SPLINE_ISO_VECTOR_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.results[dest.id].linked_edges[0][0],geometry.edges[0][0])
