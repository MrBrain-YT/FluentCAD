"""Finite directed and closest-point split edges on native solid faces."""
from pathlib import Path
import math
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import json
import zipfile

import build123d as cad
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.sketch_surface_intersections import project_curve_to_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_face import split_face
from UI.model.split_face_analytic_rays import clipped_author_intervals
from UI.model.split_face_groups import SPLIT_FACE_GROUPS, SPLIT_FACE_GROUPS_VERSION, review_split_face_groups
from UI.model.split_face_native_edge import native_edge_tool
from UI.model.split_face_projected_edges import (
    CLIP_AXIAL_SPLIT, CLIP_AXIAL_SPLIT_VERSION, CLIP_PLANAR_SPLIT, CLIP_PLANAR_SPLIT_VERSION,
    EXACT_SPLIT_PROJECTION, EXTENDED_ROUND_SPLIT, EXTENDED_ROUND_SPLIT_VERSION,
    NATIVE_EDGE_SPLIT_VERSION, NATIVE_SPLIT_EDGE,
)


def index_of(body, kind):
    return next(i for i, face in enumerate(body.faces()) if face.geom_type == kind)


def start_line(parent, points):
    named = {str(i): list(p) for i, p in enumerate(points)}
    return Feature.create('Splitting line', 'planar_sketch',
                          {'points': named, 'entities': [{'type': 'line', 'points': list(named)}]}, parent.id)


def centered_circle(plane, center=None, radius=2.):
    return Feature.create('Cutting circle', 'planar_sketch', {
        'entities': [{'type': 'circle', 'center': 'center', 'radius': radius}],
        'points': {'center': [0, 0] if center is None else center}}, plane.id)


def target_ref(graph, target, i):
    return {'kind': 'face', 'reference': make_reference(target.id, graph.results[target.id], 'face', i,
                                                        graph.body_names[target.id], body_frame=True)}


def planar_case():
    block = Feature.create('Plate', 'primitive', {'type': 'box', 'dimensions': [16., 14., 6.]})
    tilted = Feature.create('Inclined source', 'datum_plane',
                             {'origin': [0, 0, 8], 'normal': [0, .5, 1], 'x_dir': [1, 0, 0]})
    circle = centered_circle(tilted, radius='radius')
    graph = FeatureGraph([block, tilted, circle], {'radius': 3.})
    idx = max(range(len(graph.latest_solid.faces())), key=lambda i: graph.latest_solid.faces()[i].center().Z)
    return graph, block, circle, idx


def run(graph, block, tools, idx, *, vector=None, reverse=False, exact=True):
    return split_face(graph.results[block.id], [target_ref(graph, block, idx)],
                      [{'kind': 'sketch', 'feature_id': tool.id} for tool in tools],
                      source_id=block.id, names=graph.body_names[block.id], results=graph.results,
                      projection='vector' if vector else 'closest', exact_projected=exact,
                      axis_selection={'kind': 'world', 'axis': vector} if vector else None,
                      reverse_vector=reverse)


def grouped_case():
    block = _frozen(cad.Solid.make_box(18., 16., 8., cad.Plane(origin=(-9., -8., -4.))))
    planes = [Feature.create(name, 'datum_plane', {'origin': [0., 0., z], 'normal': [0, 0, 1], 'x_dir': [1, 0, 0]})
              for name, z in (('Below', -7.), ('Above', 7.))]
    tools = [centered_circle(plane, radius=i+2.) for i, plane in enumerate(planes)]
    graph = FeatureGraph([block, *planes, *tools])
    stock = graph.latest_solid
    zs = {i: face.center().Z for i, face in enumerate(stock.faces())}
    face_ids = [min(zs, key=zs.get), max(zs, key=zs.get)]
    rows = [{'faces': [target_ref(graph, block, face)], 'tools': [{'kind': 'sketch', 'feature_id': tool.id}],
             'split_projection': 'vector', 'split_axis': {'kind': 'world', 'axis': 'Z'}, EXACT_SPLIT_PROJECTION: True}
            for face, tool in zip(face_ids, tools, strict=True)]
    rows[1]['split_reverse_vector'] = True
    return graph, block, face_ids, tools, rows


class GroupedSplitFaceTest(unittest.TestCase):
    def test_independent_directions_sew_both_target_faces_in_one_solid(self):
        graph, block, _, _, rows = grouped_case()
        stock = graph.latest_solid
        before = _brep(stock)
        result, seams = review_split_face_groups(stock, block.id, graph.body_names[block.id], rows, graph.results)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()), 1)
        self.assertEqual(len(result.faces()), len(stock.faces()) + 2)
        self.assertAlmostEqual(result.volume, stock.volume, places=7)
        self.assertEqual(len(seams), 2)
        self.assertEqual([round(s.radius, 5) for s in seams], [2., 3.])
        self.assertEqual([round(s.position_at(0.).Z, 5) for s in seams], [-4., 4.])
        self.assertEqual(_brep(stock), before)

    def test_duplicate_group_and_invalid_direction_never_change_input(self):
        graph, stock, _, _, rows = grouped_case()
        before = _brep(graph.latest_solid)
        with self.assertRaisesRegex(ValueError, 'only one split group'):
            review_split_face_groups(graph.latest_solid, stock.id, graph.body_names[stock.id], [rows[0], rows[0]], graph.results)
        bad = [rows[0], {k: v for k,v in rows[1].items() if k != 'split_reverse_vector'}]
        with self.assertRaisesRegex(ValueError, 'Split group 2:.*behind'):
            review_split_face_groups(graph.latest_solid, stock.id, graph.body_names[stock.id], bad, graph.results)
        self.assertEqual(_brep(graph.latest_solid), before)

    def test_groups_roundtrip_and_group_tool_suppression_is_atomic(self):
        graph, stock, _, tools, rows = grouped_case()
        split = Feature.create('Combined face cuts', 'split_face', {SPLIT_FACE_GROUPS: rows}, stock.id)
        built = graph.inserting(len(graph.features), [split])
        self.assertIn(split.id, built.results)
        suspended = built.with_suppression([tools[1].id], True)
        self.assertIn(split.id, suspended.blocked)
        self.assertEqual(len(suspended.latest_solid.faces()), len(graph.latest_solid.faces()))
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Grouped cuts.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], SPLIT_FACE_GROUPS_VERSION)
            self.assertIn(split.id, load_snapshot(path, include_feature_graph=True)[-1].results)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'grouped Split Face'):
                load_snapshot(path, include_feature_graph=True)


class ProjectedSplitFaceTest(unittest.TestCase):
    def test_selected_native_tilted_ellipse_projects_as_exact_closed_curve(self):
        tool_plane = cad.Plane(origin=(0., 0., 12.), x_dir=(1., 0., 0.), z_dir=(0., .5, 1.))
        boundary = cad.Edge.make_ellipse(4., 2., tool_plane)
        cutter = cad.Solid.extrude(cad.Face(cad.Wire(boundary)), (0., 0., 2.))
        scene = _frozen(cad.Solid.make_box(20., 18., 6., cad.Plane(origin=(-10., -9., 0.))), cutter)
        graph = FeatureGraph([scene])
        stock = graph.latest_solid
        face = max((i for i,f in enumerate(stock.faces()) if f.center().Z < 8.), key=lambda i: stock.faces()[i].center().Z)
        ellipse = min((i for i,e in enumerate(stock.edges()) if e.geom_type == cad.GeomType.ELLIPSE),
                      key=lambda i: stock.edges()[i].center().Z)
        names = graph.body_names[scene.id]
        target = target_ref(graph, scene, face)
        tool = {'kind': NATIVE_SPLIT_EDGE, 'reference': make_reference(scene.id, stock, 'edge', ellipse, names, body_frame=True)}
        result, (seam,) = split_face(stock, target, tool, source_id=scene.id, names=names,
                                    projection='closest', exact_projected=True)
        self.assertAlmostEqual(result.volume, stock.volume, places=7)
        self.assertEqual(len(result.faces()), len(stock.faces()) + 1)
        self.assertTrue(seam.is_closed)
        self.assertEqual(seam.geom_type, cad.GeomType.ELLIPSE)
        box = seam.bounding_box()
        self.assertAlmostEqual(box.size.X, 8., places=5)
        self.assertAlmostEqual(box.size.Y, 4./math.sqrt(1.25), places=5)
        self.assertAlmostEqual(box.size.Z, 0., places=5)

    def test_native_ellipse_arc_preserves_endpoints_and_traversal_after_projection(self):
        plane = cad.Plane(origin=(1., -2., 7.), x_dir=(1., 1., 0.), z_dir=(-.3, .3, 1.))
        arc = cad.Edge.make_ellipse(5., 2., plane=plane, start_angle=34., end_angle=241.)
        target = cad.Face.make_rect(40., 40.)
        direction = cad.Vector(.15, .12, -1.).normalized()

        def image(point):
            return point - direction * (point.Z / direction.Z)

        for authored in (arc, arc.reversed()):
            result = project_curve_to_plane(authored, tuple(plane.z_dir), target, direction,
                                            forward=True, preserve_ellipse=True)
            self.assertEqual(result.geom_type, cad.GeomType.ELLIPSE)
            self.assertFalse(result.is_closed)
            self.assertLess((result.start_point()-image(authored.start_point())).length, 1.e-7)
            self.assertLess((result.end_point()-image(authored.end_point())).length, 1.e-7)
            a = authored.start_point()
            tangent = (image(a + authored.tangent_at(0.)) - image(a)).normalized()
            self.assertGreater(result.tangent_at(0.).dot(tangent), 1.-1.e-8)

    def test_native_spline_plane_is_certified_from_control_points(self):
        planar = cad.Edge.make_spline([(-5., -4., 7.), (-2., 2., 7.), (2., -2., 7.), (5., 4., 7.)])
        frame, curve = native_edge_tool(planar)
        self.assertEqual(curve.geom_type, cad.GeomType.BSPLINE)
        self.assertAlmostEqual(abs(frame.z_dir.Z), 1.)
        self.assertAlmostEqual(curve.length, planar.length, places=7)
        spatial = cad.Edge.make_spline([(-5., -4., 7.), (-2., 2., 7.), (2., -2., 7.), (5., 4., 9.)])
        with self.assertRaisesRegex(ValueError, 'does not certify one source plane'):
            native_edge_tool(spatial)

    def test_native_spline_can_be_clipped_to_both_ends_of_the_plate(self):
        points = [(-14., -4., 11.), (-5., 1., 11.), (5., 1.5, 11.), (14., -4., 11.)]
        spline = cad.Edge.make_spline(points)
        wire = cad.Wire([spline, cad.Edge.make_line(points[-1], points[0])])
        cutter = cad.Solid.extrude(cad.Face(wire), (0., 0., 2.))
        scene = _frozen(cad.Solid.make_box(20., 16., 5., cad.Plane(origin=(-10., -8., 0.))), cutter)
        graph = FeatureGraph([scene])
        stock = graph.latest_solid
        top = max((i for i,f in enumerate(stock.faces()) if f.center().Z < 8.), key=lambda i: stock.faces()[i].center().Z)
        index = min((i for i,e in enumerate(stock.edges()) if e.geom_type == cad.GeomType.BSPLINE),
                    key=lambda i: stock.edges()[i].center().Z)
        names = graph.body_names[scene.id]
        tool = {'kind': NATIVE_SPLIT_EDGE, 'reference': make_reference(scene.id, stock, 'edge', index, names, body_frame=True)}
        result, (seam,) = split_face(stock, target_ref(graph, scene, top), tool, source_id=scene.id, names=names,
                                    projection='closest', exact_projected=True, clip_planar=True)
        self.assertEqual(len(result.faces()), len(stock.faces()) + 1)
        self.assertAlmostEqual(result.volume, stock.volume, places=6)
        self.assertEqual(seam.geom_type, cad.GeomType.BSPLINE)
        self.assertAlmostEqual(seam.bounding_box().size.X, 20., places=5)

    def test_axial_clipping_preserves_sense_when_trim_crosses_circle_seam(self):
        for sense in (1., -1.):
            with self.subTest(sense=sense):
                (start, delta), = clipped_author_intervals(0., sense*math.tau, -math.pi/4., math.pi/4.)
                self.assertAlmostEqual(delta, sense * math.pi/2.)
                self.assertAlmostEqual(math.sin(start), -sense / 2.**.5)
                self.assertAlmostEqual(math.sin(start + delta), sense / 2.**.5)
        self.assertEqual(clipped_author_intervals(0., math.pi/3., math.pi, 4.), ())
        self.assertEqual(len(clipped_author_intervals(.1, math.pi*1.9, -.6, .6)), 2)

    def test_clipped_axial_torus_keeps_exact_partial_circle_and_replays(self):
        ring = _frozen(cad.Solid.make_torus(10., 3., major_angle=180.))
        plane = Feature.create('Upper source', 'datum_plane', {
            'origin': [0., 0., 8.], 'normal': [0, 0, 1], 'x_dir': [1, 0, 0]})
        circle = centered_circle(plane, radius=12.)
        graph = FeatureGraph([ring, plane, circle])
        stock = graph.latest_solid
        index = index_of(stock, cad.GeomType.TORUS)
        sources = [{'kind': 'sketch', 'feature_id': circle.id}]
        target = target_ref(graph, ring, index)
        axis = {'kind': 'world', 'axis': 'Z'}
        with self.assertRaisesRegex(ValueError, 'radial boundary'):
            run(graph, ring, [circle], index, vector='Z', reverse=True)
        shape, (seam,) = split_face(stock, target, sources, source_id=ring.id, names=graph.body_names[ring.id],
            results=graph.results, projection='vector', axis_selection=axis, exact_projected=True,
            reverse_vector=True, clip_axial=True)
        self.assertEqual(len(shape.faces()), len(stock.faces()) + 1)
        self.assertAlmostEqual(shape.volume, stock.volume, places=7)
        self.assertAlmostEqual(seam.length, 12. * math.pi, places=7)
        self.assertAlmostEqual(seam.position_at(.5).Z, math.sqrt(5.), places=7)
        feature = Feature.create('Clipped torus ring', 'split_face', {'faces': [target], 'tools': sources,
            'split_projection': 'vector', 'split_axis': axis, 'split_reverse_vector': True,
            EXACT_SPLIT_PROJECTION: True, EXTENDED_ROUND_SPLIT: True, CLIP_AXIAL_SPLIT: True}, ring.id)
        built = graph.inserting(len(graph.features), [feature])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Clipped torus.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], CLIP_AXIAL_SPLIT_VERSION)
            self.assertIn(feature.id, load_snapshot(path, include_feature_graph=True)[-1].results)

    def test_explicit_planar_clip_retains_both_sides_of_a_hole(self):
        tube = _frozen(cad.Solid.make_cylinder(10., 5.).cut(cad.Solid.make_cylinder(3., 5.)))
        plane = Feature.create('Source plane', 'datum_plane', {
            'origin': [0., 0., 8.], 'normal': [0, 0, 1], 'x_dir': [1, 0, 0]})
        tool = start_line(plane, [(-15., 0.), (15., 0.)])
        graph = FeatureGraph([tube, plane, tool])
        stock = graph.latest_solid
        top = max(range(len(stock.faces())), key=lambda index: stock.faces()[index].center().Z)
        target = target_ref(graph, tube, top)
        tools = [{'kind': 'sketch', 'feature_id': tool.id}]
        with self.assertRaisesRegex(ValueError, 'outside holes'):
            run(graph, tube, [tool], top)
        result, seams = split_face(stock, target, tools, source_id=tube.id, names=graph.body_names[tube.id],
                                   results=graph.results, projection='closest', exact_projected=True, clip_planar=True)
        self.assertAlmostEqual(result.volume, stock.volume, places=7)
        self.assertEqual(len(result.faces()), len(stock.faces()) + 1)
        self.assertEqual(len(seams), 2)
        self.assertTrue(all(e.geom_type == cad.GeomType.LINE and abs(e.length - 7.) < 1.e-7 for e in seams))
        step = Feature.create('Clip through ring', 'split_face', {'faces': [target], 'tools': tools,
            'split_projection': 'closest', EXACT_SPLIT_PROJECTION: True, CLIP_PLANAR_SPLIT: True}, tube.id)
        built = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Clipped ring.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], CLIP_PLANAR_SPLIT_VERSION)
            self.assertIn(step.id, load_snapshot(path, include_feature_graph=True)[-1].results)

    def test_native_tool_rim_splits_only_the_reviewed_target_and_reopens(self):
        scene = _frozen(cad.Solid.make_box(16., 14., 6., cad.Plane(origin=(-8., -7., 0.))),
                        cad.Solid.make_cylinder(3., 2., cad.Plane(origin=(0., 0., 12.))))
        graph = FeatureGraph([scene])
        source_id = graph.latest_solid_id
        source = graph.latest_solid
        self.assertEqual(len(source.solids()), 2)
        # Select the plate's highest planar face below the tool body.
        face = max((i for i,f in enumerate(source.faces()) if f.center().Z < 10.),
                   key=lambda i: source.faces()[i].center().Z)
        edge = max((i for i,e in enumerate(source.edges()) if e.geom_type == cad.GeomType.CIRCLE),
                   key=lambda i: source.edges()[i].center().Z)
        names = graph.body_names[source_id]
        tool = {'kind': NATIVE_SPLIT_EDGE, 'reference': make_reference(source_id, source, 'edge', edge, names, body_frame=True)}
        target = {'kind': 'face', 'reference': make_reference(source_id, source, 'face', face, names, body_frame=True)}
        with self.assertRaisesRegex(ValueError, 'need exact'):
            split_face(source, target, tool, source_id=source_id, names=names)
        untouched = min(source.solids(), key=lambda s: s.volume)
        step = Feature.create('Project tool rim', 'split_face', {
            'faces': [target], 'tools': [tool], 'split_projection': 'closest', EXACT_SPLIT_PROJECTION: True}, source_id)
        result = graph.inserting(len(graph.features), [step])
        self.assertIn(step.id, result.results, result.blocked)
        self.assertEqual(len(result.latest_solid.faces()), len(source.faces()) + 1)
        self.assertTrue(any(body.is_same(untouched) for body in result.latest_solid.solids()))
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Native edge.fcad'
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], NATIVE_EDGE_SPLIT_VERSION)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertIn(step.id, reopened.results, reopened.blocked)
            self.assertAlmostEqual(reopened.latest_solid.volume, source.volume, places=7)

    def test_axial_circle_split_on_controlled_cone_sphere_and_torus(self):
        cases = (
            (cad.Solid.make_cone(10., 4., 12.), cad.GeomType.CONE, 7., 6., 6.),
            (cad.Solid.make_sphere(10.), cad.GeomType.SPHERE, 8., -6., 6.),
            (cad.Solid.make_torus(10., 3.), cad.GeomType.TORUS, 12., -(5.**.5), 5.**.5),
        )
        for shape, kind, radius, low, high in cases:
            with self.subTest(kind=kind):
                stock = _frozen(shape)
                for reverse, height, station in ((False, -15., low), (True, 16., high)):
                    with self.subTest(reverse=reverse):
                        plane = Feature.create('Source plane', 'datum_plane', {
                            'origin': [0., 0., height], 'normal': [0, 0, 1], 'x_dir': [1, 0, 0]})
                        circle = centered_circle(plane, radius=radius)
                        graph = FeatureGraph([stock, plane, circle])
                        source = graph.latest_solid
                        target = index_of(source, kind)
                        result, (seam,) = run(graph, stock, [circle], target, vector='Z', reverse=reverse)
                        self.assertTrue(result.is_valid)
                        self.assertEqual(len(result.solids()), 1)
                        self.assertEqual(len(result.faces()), len(source.faces()) + 1)
                        self.assertAlmostEqual(result.volume, source.volume, places=7)
                        self.assertAlmostEqual(seam.position_at(0.).Z, station, places=7)
                        self.assertAlmostEqual(seam.radius, radius, places=7)
                        with self.assertRaisesRegex(ValueError, 'No forward'):
                            run(graph, stock, [circle], target, vector='Z', reverse=not reverse)
                        with self.assertRaisesRegex(ValueError, 'must follow the axis'):
                            run(graph, stock, [circle], target, vector='X')

    def test_torus_projects_both_parallels_without_highlighting_old_periodic_seam(self):
        ring = _frozen(cad.Solid.make_torus(10., 3.))
        planes = [Feature.create('Source plane', 'datum_plane',
                  {'origin': [0, 0, z], 'normal': [0, 0, 1], 'x_dir': [1, 0, 0]}) for z in (-2., 2.)]
        circles = [centered_circle(plane, radius=14.) for plane in planes]
        graph = FeatureGraph([ring, *planes, *circles])
        stock = graph.latest_solid
        before = _brep(stock)
        result, seams = run(graph, ring, circles, index_of(stock, cad.GeomType.TORUS))
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()), 1)
        self.assertEqual(len(result.faces()), 3)
        self.assertAlmostEqual(result.volume, stock.volume, places=7)
        self.assertAlmostEqual(sum(face.area for face in result.faces()), stock.faces()[0].area, places=6)
        self.assertEqual(len(seams), 2)
        self.assertTrue(all(edge.geom_type == cad.GeomType.CIRCLE and edge.is_closed for edge in seams))
        self.assertAlmostEqual(min(edge.position_at(0.).Z for edge in seams), -3. / 5.**.5)
        self.assertAlmostEqual(max(edge.position_at(0.).Z for edge in seams), 3. / 5.**.5)
        self.assertEqual(_brep(stock), before)

    def test_torus_rejects_projection_across_unselected_trim(self):
        ring = _frozen(cad.Solid.make_torus(10., 3., major_angle=180.))
        plane = Feature.create('Source plane', 'datum_plane',
                               {'origin': [0, 0, 2], 'normal': [0, 0, 1], 'x_dir': [1, 0, 0]})
        circle = centered_circle(plane, radius=14.)
        graph = FeatureGraph([ring, plane, circle])
        with self.assertRaisesRegex(ValueError, 'crosses the selected face boundary'):
            run(graph, ring, [circle], index_of(graph.latest_solid, cad.GeomType.TORUS))

        arc = Feature.create('Rim-to-rim arc', 'planar_sketch', {
            'points': {'A': [14., 0.], 'C': [-14., 0.], 'B': [0., 14.]},
            'entities': [{'type': 'arc', 'points': ['A', 'C', 'B']}]}, plane.id)
        graph = FeatureGraph([ring, plane, arc])
        stock = graph.latest_solid
        result, (seam,) = run(graph, ring, [arc], index_of(stock, cad.GeomType.TORUS))
        self.assertAlmostEqual(result.volume, stock.volume, places=7)
        self.assertEqual(len(result.faces()), len(stock.faces()) + 1)
        self.assertEqual(seam.geom_type, cad.GeomType.CIRCLE)
        self.assertFalse(seam.is_closed)
        self.assertAlmostEqual(seam.position_at(.5).Y, 10. + 6. / 5.**.5)

    def test_inclined_sketch_circle_keeps_exact_rational_cut_inside_planar_face(self):
        graph, block, circle, idx = planar_case()
        source = graph.latest_solid
        before = _brep(source)
        result, seams = run(graph, block, [circle], idx)
        self.assertAlmostEqual(result.volume, source.volume)
        self.assertEqual(len(result.faces()), len(source.faces()) + 1)
        self.assertEqual(len(seams), 1)
        self.assertEqual(seams[0].geom_type, cad.GeomType.BSPLINE)
        self.assertTrue(seams[0].is_closed)
        self.assertEqual(_brep(source), before)
        new, reverse_seams = run(graph, block, [circle], idx, vector='Z', reverse=True)
        self.assertEqual(len(new.faces()), len(result.faces()))
        self.assertAlmostEqual(reverse_seams[0].length, seams[0].length)
        with self.assertRaisesRegex(ValueError, 'behind'):
            run(graph, block, [circle], idx, vector='Z')

    def test_old_bidirectional_vector_replays_and_new_forward_has_no_implicit_reverse(self):
        graph, block, circle, idx = planar_case()
        legacy, _ = run(graph, block, [circle], idx, vector='Z', exact=False)
        self.assertEqual(len(legacy.faces()), len(graph.latest_solid.faces()) + 1)
        with self.assertRaisesRegex(ValueError, 'behind'):
            run(graph, block, [circle], idx, vector='Z')
        with self.assertRaisesRegex(ValueError, 'vector direction'):
            run(graph, block, [circle], idx, reverse=True)

    def test_exact_sector_generator_selects_the_only_forward_wall(self):
        stock = _frozen(cad.Solid.make_cylinder(10, 12, cad.Plane((0, 0, -6), x_dir=(0, -1, 0)), angle=180))
        plane = Feature.create('Left', 'datum_plane', {'origin': [-13, 0, 0], 'normal': [1, 0, 0], 'x_dir': [0, 1, 0]})
        datum = start_line(plane, [(0, -6), (0, 6)])
        graph = FeatureGraph([stock, plane, datum])
        idx = index_of(graph.latest_solid, cad.GeomType.CYLINDER)
        result, seams = run(graph, stock, [datum], idx, vector='X')
        self.assertAlmostEqual(result.volume, graph.latest_solid.volume, places=7)
        self.assertEqual(len([f for f in result.faces() if f.geom_type == cad.GeomType.CYLINDER]), 2)
        seam, = seams
        self.assertEqual(seam.geom_type, cad.GeomType.LINE)
        self.assertAlmostEqual(seam.center().X, 10.)
        self.assertAlmostEqual(seam.length, 12.)
        with self.assertRaisesRegex(ValueError, 'No forward'):
            run(graph, stock, [datum], idx, vector='X', reverse=True)

    def test_oblique_cylinder_closest_edge_uses_native_rational_seam(self):
        stock = _frozen(cad.Solid.make_cylinder(10, 12, cad.Plane((0, 0, -6), x_dir=(0, -1, 0)), angle=180))
        plane = Feature.create('Right', 'datum_plane',
                               {'origin': [15, 0, 0], 'normal': [1, 0, 0], 'x_dir': [0, 1, 0]})
        datum = start_line(plane, [(-4, -6), (5, 6)])
        graph = FeatureGraph([stock, plane, datum])
        idx = index_of(graph.latest_solid, cad.GeomType.CYLINDER)
        result, seams = run(graph, stock, [datum], idx)
        self.assertAlmostEqual(result.volume, graph.latest_solid.volume, places=5)
        seam, = seams
        self.assertIn(seam.geom_type, (cad.GeomType.BEZIER, cad.GeomType.BSPLINE))
        self.assertGreater(seam.length, 12.)
        for t in (0., .2, .4, .6, .8, 1.):
            x, y, z = seam.position_at(t)
            self.assertAlmostEqual(x*x + y*y, 100., places=6)
            self.assertAlmostEqual(z, -6 + 12 * (15 * y / x + 4) / 9, places=6)

    def test_closed_four_edge_ray_projection_splits_only_one_hemisphere_region(self):
        ball = Feature.create('Sphere', 'primitive', {'type': 'sphere', 'dimensions': [10.]})
        plane = Feature.create('Left', 'datum_plane', {'origin': [-13, 0, 0], 'normal': [1, 0, 0], 'x_dir': [0, 1, 0]})
        points = {'a': [-3, -3], 'b': [3, -3], 'c': [3, 3], 'd': [-3, 3]}
        frame = Feature.create('Square outline', 'planar_sketch', {'points': points, 'entities': [
            {'type': 'line', 'points': [a, b]} for a, b in zip('abcd', 'bcda', strict=True)]}, plane.id)
        graph = FeatureGraph([ball, plane, frame])
        idx = index_of(graph.latest_solid, cad.GeomType.SPHERE)
        result, seams = run(graph, ball, [frame], idx, vector='X')
        self.assertEqual(len(result.faces()), 2)
        self.assertAlmostEqual(result.volume, graph.latest_solid.volume, places=6)
        self.assertEqual(len(seams), 4)
        self.assertTrue(all(e.geom_type == cad.GeomType.CIRCLE and e.center().X < -8. for e in seams))

    def test_directed_closed_outline_stays_on_trimmed_spherical_cap(self):
        ball = _frozen(cad.Solid.make_sphere(10., angle1=25., angle2=90.))
        plane = Feature.create('Above cap', 'datum_plane', {
            'origin': [0, 0, 13], 'normal': [0, 0, 1], 'x_dir': [1, 0, 0]})
        points = {'a': [-3, -3], 'b': [3, -3], 'c': [3, 3], 'd': [-3, 3]}
        frame = Feature.create('Square outline', 'planar_sketch', {'points': points, 'entities': [
            {'type': 'line', 'points': [a, b]} for a, b in zip('abcd', 'bcda', strict=True)]}, plane.id)
        graph = FeatureGraph([ball, plane, frame])
        stock = graph.latest_solid
        idx = index_of(stock, cad.GeomType.SPHERE)
        result, seams = run(graph, ball, [frame], idx, vector='Z', reverse=True)
        self.assertAlmostEqual(result.volume, stock.volume, places=6)
        self.assertEqual(len(result.faces()), len(stock.faces()) + 1)
        # A projected outline edge crossing the old UV seam can be split
        # into two topological edges; neither fragment is the old seam.
        self.assertIn(len(seams), (4, 5))
        self.assertTrue(all(e.geom_type == cad.GeomType.CIRCLE and e.position_at(.5).Z > 8. for e in seams))

        cut = start_line(plane, [(2., 2.), (14., 2.)])
        graph = graph.inserting(len(graph.features), [cut])
        with self.assertRaises(ValueError):
            run(graph, ball, [cut], idx, vector='Z', reverse=True)

    def test_whole_curve_must_stay_inside_trim_and_each_cut_must_create_a_seam(self):
        graph, block, circle, idx = planar_case()
        moved = centered_circle(graph.features[1], center=[8, 0], radius=3)
        graph = graph.inserting(len(graph.features), [moved])
        with self.assertRaisesRegex(ValueError, 'outside holes'):
            run(graph, block, [moved], idx)
        with self.assertRaisesRegex(ValueError, 'duplicated'):
            run(graph, block, [circle, circle], idx)
        line = start_line(graph.features[1], [(-2, -.5), (2, -.5)])
        graph = graph.inserting(len(graph.features), [line])
        with self.assertRaisesRegex(ValueError, 'separate regions'):
            run(graph, block, [line], idx)

    def test_projection_archive_version_254_rebuilds_after_radius_change(self):
        graph, block, circle, idx = planar_case()
        params = {'faces': [target_ref(graph, block, idx)],
                  'tools': [{'kind': 'sketch', 'feature_id': circle.id}],
                  'split_projection': 'vector', 'split_axis': {'kind': 'world', 'axis': 'Z'},
                  EXACT_SPLIT_PROJECTION: True, 'split_reverse_vector': True}
        step = Feature.create('Exact Split', 'split_face', params, block.id)
        built = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Patch.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(path) as z:
                files = {name: z.read(name) for name in z.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 254)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            loaded.set_parameters({'radius': 4.})
            self.assertEqual(len(loaded.latest_solid.faces()), len(built.latest_solid.faces()))
            self.assertAlmostEqual(loaded.latest_solid.volume, built.latest_solid.volume)
            manifest['version'] = 253
            bad = Path(folder) / 'Old header.fcad'
            with zipfile.ZipFile(bad, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, json.dumps(manifest) if name == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'projected Split Face'):
                load_snapshot(bad, include_feature_graph=True)

    def test_round_split_snapshot_and_missing_or_incompatible_marker(self):
        ring = _frozen(cad.Solid.make_torus(10., 3.))
        plane = Feature.create('Lower source', 'datum_plane', {
            'origin': [0., 0., -8.], 'normal': [0, 0, 1], 'x_dir': [1, 0, 0]})
        tool = centered_circle(plane, radius='rho')
        graph = FeatureGraph([ring, plane, tool], {'rho': 12.})
        target = index_of(graph.latest_solid, cad.GeomType.TORUS)
        common = {'faces': [target_ref(graph, ring, target)],
                  'tools': [{'kind': 'sketch', 'feature_id': tool.id}],
                  'split_projection': 'vector', 'split_axis': {'kind': 'world', 'axis': 'Z'},
                  EXACT_SPLIT_PROJECTION: True}
        step = Feature.create('Axial torus split', 'split_face', dict(common, **{EXTENDED_ROUND_SPLIT: True}), ring.id)
        built = graph.inserting(len(graph.features), [step])
        self.assertIn(step.id, built.results, built.blocked)
        legacy = Feature.create('Old torus split', 'split_face', common, ring.id)
        with self.assertRaisesRegex(RebuildError, 'Old torus split'):
            graph.inserting(len(graph.features), [legacy])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Torus split.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], EXTENDED_ROUND_SPLIT_VERSION)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertIn(step.id, loaded.results, loaded.blocked)
            loaded.set_parameters({'rho': 11.})
            self.assertIn(step.id, loaded.results, loaded.blocked)
            self.assertAlmostEqual(loaded.latest_solid.volume, graph.latest_solid.volume, places=7)
            with self.assertRaisesRegex(RebuildError, 'No forward'):
                loaded.set_parameters({'rho': 14.})
            self.assertEqual(loaded.parameters['rho'], 11.)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'extended round Split Face'):
                load_snapshot(path, include_feature_graph=True)


class ProjectedSplitFaceViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self, dialog):
        if isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        dispose_viewport_test_widget(dialog)

    def test_grouped_dock_pins_two_directions_and_edits_without_partial_apply(self):
        graph, _, faces, tools, _ = grouped_case()
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        manager.selected_face_ids = {faces[0]}
        manager.selected_face_id = faces[0]
        dialog = owner.open_split_face_command()
        self.addCleanup(self.close_owned, dialog)
        self.assertTrue(dialog.property('anchorUnderCube'))
        okay = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        for i, (face, tool) in enumerate(zip(faces, tools, strict=True)):
            dialog.face_indices = {face}
            dialog.selected_tools[:] = [{'kind': 'sketch', 'feature_id': tool.id}]
            dialog.projection.setCurrentIndex(dialog.projection.findData('vector'))
            dialog.vector.setCurrentIndex(dialog.vector.findData({'kind': 'world', 'axis': 'Z'}))
            dialog.exact_projected.setChecked(True)
            dialog.reverse_vector.setChecked(bool(i))
            self.assertTrue(dialog.pin_group.isEnabled(), dialog.message.text())
            if i:
                self.assertFalse(okay.isEnabled())
            dialog.pin_group.click()
            self.assertEqual(len(dialog.groups), i+1)
            self.assertIs(manager.parametric_graph, graph)
        self.assertTrue(okay.isEnabled())
        dialog.group_list.setCurrentRow(0)
        dialog.edit_group.click()
        self.assertEqual(dialog.face_indices, {faces[0]})
        self.assertFalse(okay.isEnabled())
        dialog.reverse_vector.setChecked(True)
        self.assertFalse(dialog.pin_group.isEnabled())
        dialog.cancel_group.click()
        self.assertTrue(okay.isEnabled())
        okay.click()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(len(feature.parameters[SPLIT_FACE_GROUPS]), 2)
        self.assertEqual(len(manager.graph_undo), 1)
        owner.edit_split_face(feature.id)
        editor = owner.active_operation_dialog
        self.addCleanup(self.close_owned, editor)
        self.assertEqual(editor.group_list.count(), 2)
        self.assertIsNotNone(editor.result_shape, editor.message.text())
        editor.accept()
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_toroidal_circle_dock_reverses_preview_commits_and_edits(self):
        owner, manager = self.owner, self.owner.action_manager
        ring = _frozen(cad.Solid.make_torus(10., 3., major_angle=180.))
        plane = Feature.create('Upper source', 'datum_plane', {
            'origin': [0., 0., 8.], 'normal': [0, 0, 1], 'x_dir': [1, 0, 0]})
        circle = centered_circle(plane, radius=12.)
        graph = FeatureGraph([ring, plane, circle])
        manager.install_parametric_graph(graph, reset_history=True)
        face = index_of(graph.latest_solid, cad.GeomType.TORUS)
        manager.selected_face_ids = {face}
        manager.selected_face_id = face
        dialog = owner.open_split_face_command()
        self.addCleanup(self.close_owned, dialog)
        self.assertTrue(dialog.property('anchorUnderCube'))
        dialog.selected_tools[:] = [{'kind': 'sketch', 'feature_id': circle.id}]
        dialog.projection.setCurrentIndex(dialog.projection.findData('vector'))
        dialog.vector.setCurrentIndex(dialog.vector.findData({'kind': 'world', 'axis': 'Z'}))
        dialog.exact_projected.setChecked(True)
        self.assertIsNone(dialog.result_shape)
        dialog.reverse_vector.setChecked(True)
        self.assertIsNone(dialog.result_shape)
        dialog.clip_planar.setChecked(True)
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        dialog.accept()
        result = manager.parametric_graph.features[-1]
        self.assertTrue(result.parameters[EXTENDED_ROUND_SPLIT])
        self.assertTrue(result.parameters[CLIP_AXIAL_SPLIT])
        self.assertTrue(result.parameters['split_reverse_vector'])
        owner.edit_split_face(result.id)
        edit = owner.active_operation_dialog
        self.addCleanup(self.close_owned, edit)
        self.assertTrue(edit.reverse_vector.isChecked())
        self.assertTrue(edit.clip_planar.isChecked())
        self.assertIsNotNone(edit.result_shape, edit.message.text())
        edit.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_native_rim_picker_uses_faces_from_the_reviewed_scene(self):
        owner, manager = self.owner, self.owner.action_manager
        scene = _frozen(cad.Solid.make_box(16., 14., 6., cad.Plane(origin=(-8., -7., 0.))),
                        cad.Solid.make_cylinder(3., 2., cad.Plane(origin=(0., 0., 12.))))
        graph = FeatureGraph([scene])
        manager.install_parametric_graph(graph, reset_history=True)
        stock = graph.latest_solid
        target = max((i for i,f in enumerate(stock.faces()) if f.center().Z < 10.),
                     key=lambda i: stock.faces()[i].center().Z)
        upper = max(range(len(stock.faces())), key=lambda i: stock.faces()[i].center().Z)
        rim, = stock.faces()[upper].edges()
        manager.selected_face_ids = {target}
        manager.selected_face_id = target
        dialog = owner.open_split_face_command()
        self.addCleanup(self.close_owned, dialog)
        dialog.tool_kind.setCurrentIndex(dialog.tool_kind.findData(NATIVE_SPLIT_EDGE))
        self.assertTrue(dialog.exact_projected.isChecked())
        self.assertEqual(dialog.projection.currentData(), 'closest')
        renderer = manager.plotter.renderer
        renderer.SetWorldPoint(*rim.position_at(.25), 1.)
        renderer.WorldToDisplay()
        cursor = renderer.GetDisplayPoint()[:2]
        with patch.object(manager, '_get_face_under_mouse', return_value=(upper, None)) as pick, \
                patch.object(manager.plotter.iren, 'get_event_position', return_value=cursor):
            dialog.scene_click()
            pick.assert_called_once_with(dialog.main_actor)
        self.assertEqual([tool['kind'] for tool in dialog.selected_tools], [NATIVE_SPLIT_EDGE])
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        dialog.reject()
        self.assertIs(manager.parametric_graph, graph)

    def test_under_cube_exact_direction_toggle_preview_and_single_undo(self):
        owner, manager = self.owner, self.owner.action_manager
        graph, _, circle, face = planar_case()
        manager.install_parametric_graph(graph, reset_history=True)
        manager.selected_face_ids = {face}
        manager.selected_face_id = face
        dialog = owner.open_split_face_command()
        self.addCleanup(self.close_owned, dialog)
        self.assertTrue(dialog.property('anchorUnderCube'))
        dialog.selected_tools[:] = [{'kind': 'sketch', 'feature_id': circle.id}]
        dialog.projection.setCurrentIndex(dialog.projection.findData('vector'))
        dialog.vector.setCurrentIndex(dialog.vector.findData({'kind': 'world', 'axis': 'Z'}))
        dialog.exact_projected.setChecked(True)
        self.assertIsNone(dialog.result_shape)
        dialog.reverse_vector.setChecked(True)
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        dialog.accept()
        result = manager.parametric_graph.features[-1]
        self.assertTrue(result.parameters[EXACT_SPLIT_PROJECTION])
        self.assertTrue(result.parameters['split_reverse_vector'])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
