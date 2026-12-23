"""Exact associative termination respects the entire finite planar target trim."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND, SPLINE_SURFACE_EXTRUDE
from UI.model.surface_extrude_extent import SURFACE_EXTRUDE_EXTENT, SURFACE_EXTRUDE_EXTENT_ARCHIVE
from UI.model.surface_extrude_chain import SURFACE_EXTRUDE_CHAIN, prepare_surface_extrusion_chain
from UI.model.surface_extrude_target import (
    EXTRUDE_TO_ANGLED_OBJECT_ARCHIVE, EXTRUDE_TO_OBJECT_ARCHIVE, EXTRUDE_TO_RULED_TARGET_ARCHIVE, extrude_target_reference,
)
from test_planar_patch_surface import _model
from test_sheet_base_flange import archive_version
from test_surface_extrude_chain import design
from test_surface_extrude_extent import end_stations


def target_setting(kind, identity):
    return {SURFACE_EXTRUDE_EXTENT: {'mode': 'to_object', 'target': extrude_target_reference(kind, identity)}}


class SurfaceExtrudeTargetTest(unittest.TestCase):
    def test_pattern_of_native_spans_terminates_on_a_parallel_plane_and_follows_its_signed_move(self):
        root, sketch, cad_step = design()
        base = root.features[0]
        frame = root.results[base.id]
        def position(length):
            return list(frame.origin + frame.z_dir * length)

        plane = Feature.create('Ceiling', 'datum_plane', {'origin': position(-7.), 'normal': list(-frame.z_dir)})
        limited = replace(cad_step, parameters={**{k:v for k,v in cad_step.parameters.items() if k != 'distance'},
                                                **target_setting('plane', plane.id)})
        self.assertEqual(feature_dependencies(limited), {sketch.id, plane.id})
        authored = root.inserting(len(root.features), [plane, limited])
        result = authored.results[limited.id]
        self.assertEqual(end_stations(result.shell, authored.results[sketch.id]), [-7., 0.])
        self.assertEqual(len(result.shell.faces()), 3)
        self.assertIn(limited.id, authored.with_suppression([plane.id], True).blocked)
        moved = authored.replacing(replace(plane, parameters={**plane.parameters, 'origin': position(9.)}))
        self.assertEqual(end_stations(moved.results[limited.id].shell, moved.results[sketch.id]), [0., 9.])
        self.assertEqual(result.region_face_ids, moved.results[limited.id].region_face_ids)
        with self.assertRaisesRegex(ValueError, 'parallel to the sketch'):
            authored.replacing(replace(plane, parameters={**plane.parameters, 'normal': [0., 1., 0.]}))
        with self.assertRaisesRegex(ValueError, 'non-zero separation'):
            authored.replacing(replace(plane, parameters={**plane.parameters, 'origin': position(0.)}))
        with self.assertRaisesRegex(ValueError, 'earlier plane|later step'):
            root.inserting(len(root.features), [limited, plane])
        with TemporaryDirectory() as directory:
            path = Path(directory, 'terminating.fcad')
            old = Path(directory, 'unsupported.fcad')
            save_snapshot(path, None, [], [], feature_graph=moved)
            self.assertEqual(archive_version(path), EXTRUDE_TO_OBJECT_ARCHIVE)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.feature_step(limited.id), limited)
            self.assertEqual(end_stations(reopened.results[limited.id].shell, reopened.results[sketch.id]), [0., 9.])
            with ZipFile(path) as current, ZipFile(old, 'w') as legacy:
                manifest = json.loads(current.read('manifest.json'))
                manifest['version'] = SURFACE_EXTRUDE_EXTENT_ARCHIVE
                for name in current.namelist():
                    legacy.writestr(name, json.dumps(manifest) if name == 'manifest.json' else current.read(name))
            with self.assertRaisesRegex(ValueError, 'Surface Extrude target archive'):
                load_snapshot(old)

    def test_finite_planar_surface_accepts_full_native_curve_and_rejects_hidden_hole_crossing(self):
        root, _, target_sketch, index = _model()
        target = Feature.create('Trimmed annular target', PATCH_KIND,
                                {'profile_key': root.results[target_sketch.id].profile_keys[index]}, target_sketch.id)
        support = Feature.create('Source plane', 'datum_plane', {'origin': [1., 2., 0.]})
        sketch = Feature.create('Native source', 'planar_sketch', {
            'points': {'a': [-3., 'elevation'], 'b': [0., 'elevation + .1'], 'c': [3., 'elevation']},
            'entities': [{'type': 'nurbs', 'points': ['a', 'b', 'c'], 'degree': 2, 'weights': [1., .7, 1.],
                          'knots': [0., 0., 0., 1., 1., 1.]}],
        }, support.id)
        setup = FeatureGraph([*root.features, target, support, sketch], {**root.parameters, 'elevation': 2.})
        source_result = setup.results[sketch.id]
        token, edge = source_result.projectable_curves[0]
        feature = Feature.create('Exact finite end', 'extrude_surface', {
            'segment_key': token, SPLINE_SURFACE_EXTRUDE: True, **target_setting('face', target.id),
        }, sketch.id)
        built = setup.inserting(len(setup.features), [feature])
        output = built.results[feature.id].face
        self.assertEqual(output.geom_type, cad.GeomType.EXTRUSION)
        self.assertEqual(end_stations(output, source_result), [0., 3.])
        self.assertEqual(len(output.edges()), 4)
        for t in (.10, .32, .61, .9):
            target_point = edge.position_at(t) + cad.Vector(0., 0., 3.)
            self.assertLess(built.results[target.id].face.distance_to(cad.Vertex(*target_point)), 1.e-6)
        with self.assertRaisesRegex(ValueError, 'trimmed target face'):
            setup.set_parameters({**setup.parameters, 'elevation': 0.})
            setup.inserting(len(setup.features), [feature])
        setup.set_parameters({**setup.parameters, 'elevation': 2.})
        with self.assertRaisesRegex(ValueError, 'trimmed target face'):
            setup.set_parameters({**setup.parameters, 'outer': 3.})
            setup.inserting(len(setup.features), [feature])
        with self.assertRaisesRegex(ValueError, 'earlier plane|later step'):
            wrong_target = replace(feature, parameters={**feature.parameters, **target_setting('plane', target.id)})
            built.replacing(wrong_target)
        self.assertIn(feature.id, built.with_suppression([target.id], True).blocked)


class AngledSurfaceExtrudeTargetTest(unittest.TestCase):
    def test_closed_chain_builds_trapezoids_with_original_rim_and_distinct_longitudinal_seams(self):
        xy = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Rectangle', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': [4., 0.], 'c': [4., 3.], 'd': [0., 3.]},
            'entities': [{'type': 'line', 'points': list('abcda')}],
        }, xy.id)
        target = Feature.create('Angled construction plane', 'datum_plane',
                                {'origin': [0., 0., 9.], 'normal': [.5, -.25, 1.]})
        root = FeatureGraph([xy, sketch, target])
        source = root.results[sketch.id]
        review = prepare_surface_extrusion_chain(source, [key for key, _ in source.projectable_curves])
        step = Feature.create('Sloped surface set', 'extrude_surface',
                              {SURFACE_EXTRUDE_CHAIN: review, **target_setting('angled_plane', target.id)}, sketch.id)
        graph = root.inserting(len(root.features), [step])
        result = graph.results[step.id]
        self.assertEqual(end_stations(result.shell, source), [0., 7., 7.75, 9., 9.75])
        self.assertEqual(len(result.free_edges), 8)
        self.assertEqual(len(result.shell.edges()), 12)
        self.assertEqual(len(result.region_face_ids), 4)
        self.assertTrue(all(face.geom_type == cad.GeomType.PLANE for face in result.shell.faces()))
        self.assertAlmostEqual(result.shell.area, 117.25, places=7)
        lateral = [edge for edge in result.shell.edges() if edge not in result.free_edges]
        self.assertEqual(sorted(round(edge.length, 7) for edge in lateral), [7., 7.75, 9., 9.75])
        self.assertTrue(all(math.isclose(abs(edge.tangent_at(.5).Z), 1.) for edge in lateral))
        before = graph.results[target.id]
        moved = graph.replacing(replace(target, parameters={**target.parameters, 'origin': [0., 0., -8.]}))
        self.assertEqual(end_stations(moved.results[step.id].shell, source), [-10., -9.25, -8., -7.25, 0.])
        self.assertEqual(moved.results[step.id].region_face_ids, result.region_face_ids)
        for edge in result.free_edges:
            a, b = edge.start_point(), edge.end_point()
            self.assertTrue((abs(a.Z) < 1.e-7 and abs(b.Z) < 1.e-7)
                            or all(abs((p-before.origin).dot(before.z_dir)) < 1.e-7 for p in (a, b)))
        with TemporaryDirectory() as directory:
            snapshot = Path(directory, 'angled-chain.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=graph)
            self.assertEqual(archive_version(snapshot), EXTRUDE_TO_ANGLED_OBJECT_ARCHIVE)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reopened.feature_step(step.id), step)
            self.assertEqual(reopened.results[step.id].region_face_ids, result.region_face_ids)
        for parameters, message in (
            ({**target.parameters, 'origin': [0., 0., 1.]}, 'one side'),
            ({**target.parameters, 'origin': [0., 0., 0.]}, 'non-zero travel'),
            ({**target.parameters, 'normal': [1., 0., 0.]}, 'usable angle'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                graph.replacing(replace(target, parameters=parameters))

    def test_angled_finite_face_checks_entire_terminating_line_and_refuses_a_spline(self):
        root, base, target_sketch, index = _model()
        root = root.replacing(replace(base, parameters={**base.parameters, 'normal': [.3, 0., 1.]}))
        target = Feature.create('Tilted annulus', PATCH_KIND,
                                {'profile_key': root.results[target_sketch.id].profile_keys[index]}, target_sketch.id)
        support = Feature.create('Source plane', 'datum_plane', {'origin': [1., 2., -2.]})
        sketch = Feature.create('Lower line', 'planar_sketch', {
            'points': {'a': [-3., 'elevation'], 'b': [3., 'elevation']},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, support.id)
        setup = FeatureGraph([*root.features, target, support, sketch], {**root.parameters, 'elevation': 2.})
        source = setup.results[sketch.id]
        key, _ = source.projectable_curves[0]
        step = Feature.create('Slanted native plane', 'extrude_surface',
                              {'segment_key': key, **target_setting('angled_face', target.id)}, sketch.id)
        graph = setup.inserting(len(setup.features), [step])
        face = graph.results[step.id].face
        self.assertEqual(end_stations(face, source), [0., 4.1, 5.9])
        self.assertAlmostEqual(face.area, 30., places=6)
        setup.set_parameters({**setup.parameters, 'elevation': 0.})
        with self.assertRaisesRegex(ValueError, 'trimmed target face'):
            setup.inserting(len(setup.features), [step])
        curved_params = {'points': {'a': [-3., 2.], 'b': [0., 2.6], 'c': [3., 2.]},
                         'entities': [{'type': 'nurbs', 'points': ['a', 'b', 'c'], 'degree': 2,
                                       'weights': [1., .7, 1.], 'knots': [0., 0., 0., 1., 1., 1.]}]}
        curved = setup.replacing(replace(sketch, parameters=curved_params))
        token = curved.results[sketch.id].projectable_curves[0][0]
        changed = replace(step, parameters={**step.parameters, 'segment_key': token, SPLINE_SURFACE_EXTRUDE: True})
        with self.assertRaisesRegex(ValueError, 'straight sketch segments'):
            curved.inserting(len(curved.features), [changed])


class RuledSurfaceExtrudeTargetTest(unittest.TestCase):
    def test_mixed_arc_and_spline_arrive_exactly_on_the_plane_without_replacing_source_curves(self):
        root, sketch, prior = design()
        source = root.results[sketch.id]
        frame = source.plane
        normal = (frame.z_dir + frame.x_dir * .2 - frame.y_dir * .17).normalized()
        point = frame.origin + frame.z_dir * 12.
        target = Feature.create('Tilted finish', 'datum_plane', {'origin': list(point), 'normal': list(normal)})
        step = replace(prior, parameters={
            SURFACE_EXTRUDE_CHAIN: prior.parameters[SURFACE_EXTRUDE_CHAIN], **target_setting('ruled_plane', target.id),
        })
        graph = root.inserting(len(root.features), [target, step])
        body = graph.results[step.id]
        self.assertEqual(len(body.shell.faces()), 3)
        self.assertEqual(len(body.free_edges), 8)
        self.assertEqual([face.geom_type for face in body.shell.faces()].count(cad.GeomType.BSPLINE), 2)
        denom = normal.dot(frame.z_dir)
        for key, edge in source.projectable_curves:
            for fraction in (.04, .15, .2, .32, .49, .66, .83, .93):
                base = edge.position_at(fraction)
                end = base + frame.z_dir * ((point - base).dot(normal) / denom)
                for v in (0., .21, .57, 1.):
                    expected = base + (end - base) * v
                    self.assertLess(body.shell.distance_to(cad.Vertex(*expected)), 5.e-7,
                                    (key, fraction, v))
        with TemporaryDirectory() as directory:
            saved = Path(directory, 'ruled-extrude.fcad')
            save_snapshot(saved, None, [], [], feature_graph=graph)
            self.assertEqual(archive_version(saved), EXTRUDE_TO_RULED_TARGET_ARCHIVE)
            loaded = load_snapshot(saved, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id), step)
            self.assertEqual(loaded.results[step.id].region_face_ids, body.region_face_ids)
        crossing = replace(target, parameters={**target.parameters, 'origin': list(frame.origin + frame.z_dir * 1.)})
        with self.assertRaisesRegex(ValueError, 'one side|non-zero travel'):
            graph.replacing(crossing)

    def test_tilted_finite_face_keeps_rational_finish_and_rejects_through_hole(self):
        root, base, target_sketch, index = _model()
        adjusted = root.replacing(replace(base, parameters={**base.parameters, 'normal': [.35, .1, 1.]}))
        target = Feature.create('Tilted annulus', PATCH_KIND, {
            'profile_key': adjusted.results[target_sketch.id].profile_keys[index],
        }, target_sketch.id)
        floor = Feature.create('Floor', 'datum_plane', {'origin': [1., 2., -3.]})
        sketch = Feature.create('Open rational segment', 'planar_sketch', {
            'points': {'a': [-3., 'elevation'], 'b': [0., 'elevation+.1'], 'c': [3., 'elevation']},
            'entities': [{'type': 'nurbs', 'points': ['a', 'b', 'c'], 'degree': 2,
                          'weights': [1., .8, 1.], 'knots': [0., 0., 0., 1., 1., 1.]}],
        }, floor.id)
        setup = FeatureGraph([*adjusted.features, target, floor, sketch], {**adjusted.parameters, 'elevation': 2.})
        key, original = setup.results[sketch.id].projectable_curves[0]
        step = Feature.create('Ruled to finite face', 'extrude_surface', {
            'segment_key': key, SPLINE_SURFACE_EXTRUDE: True, **target_setting('ruled_face', target.id),
        }, sketch.id)
        built = setup.inserting(len(setup.features), [step])
        swept = built.results[step.id].face
        self.assertEqual(swept.geom_type, cad.GeomType.BSPLINE)
        self.assertEqual(len(swept.edges()), 4)
        plane = built.results[target.id].face
        center, normal = plane.center(), plane.normal_at()
        for test_t in (.15, .34, .53, .67, .86):
            start = original.position_at(test_t)
            expected = start + cad.Vector(0., 0., (center - start).dot(normal) / normal.Z)
            vertex = cad.Vertex(*expected)
            self.assertLess(swept.distance_to(vertex), 5.e-7)
            self.assertLess(plane.distance_to(vertex), 5.e-7)
        setup.set_parameters({**setup.parameters, 'elevation': 0.})
        with self.assertRaisesRegex(ValueError, 'trimmed target face'):
            setup.inserting(len(setup.features), [step])


class SolidFaceSurfaceExtrudeTargetTest(unittest.TestCase):
    def test_body_local_end_face_is_associative_and_never_changes_the_target_solid(self):
        from UI.model.surface_extrude_target import EXTRUDE_TO_SOLID_TARGET_ARCHIVE, make_extrude_solid_target

        box = Feature.create('Stop block', 'primitive', {'type': 'box', 'dimensions': [10., 8., 'rise']})
        first = FeatureGraph([box], {'rise': 6.})
        stock = first.latest_solid
        bounds = stock.bounding_box()
        cx, cy, z = bounds.center().X, bounds.center().Y, bounds.min.Z - 2.
        ceiling = max(range(len(stock.faces())),
                      key=lambda i: stock.faces()[i].center().Z)
        plane = Feature.create('Source', 'datum_plane', {'origin': [cx, cy, z]})
        sketch = Feature.create('Directrix', 'planar_sketch', {
            'points': {'a': [-2., 0.], 'b': ['end_x', 0.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, plane.id)
        root = FeatureGraph([box, plane, sketch], {'rise': 6., 'end_x': 2.})
        ref = make_extrude_solid_target('solid_face', root, ceiling)
        self.assertTrue(ref['face']['body_frame'])
        self.assertFalse(ref['face']['track_survivors'])
        self.assertEqual(ref['face']['body_id'], root.body_names[box.id][0])
        key = root.results[sketch.id].projectable_curves[0][0]
        step = Feature.create('To solid face', 'extrude_surface', {
            'segment_key': key, SURFACE_EXTRUDE_EXTENT: {'mode': 'to_object', 'target': ref},
        }, sketch.id)
        self.assertEqual(feature_dependencies(step), {box.id, sketch.id})
        built = root.inserting(len(root.features), [step])
        self.assertIs(built.latest_solid, root.latest_solid)
        self.assertAlmostEqual(built.latest_solid.volume, 480.)
        output = built.results[step.id].face
        self.assertEqual(end_stations(output, built.results[sketch.id]), [0., 8.])
        self.assertAlmostEqual(output.area, 32., places=6)
        built.set_parameters({'rise': 9., 'end_x': 2.})
        expected = built.latest_solid.faces()[ceiling].center().Z - z
        self.assertEqual(end_stations(built.results[step.id].face, built.results[sketch.id]), [0., round(expected, 7)])
        self.assertEqual(built.feature_step(step.id), step)
        self.assertIn(step.id, built.with_suppression([box.id], True).blocked)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'body-face.fcad')
            save_snapshot(filename, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(filename), EXTRUDE_TO_SOLID_TARGET_ARCHIVE)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(reopened.feature_step(step.id), step)
            self.assertAlmostEqual(reopened.results[step.id].face.area, 4. * expected)
        root.set_parameters({'rise': 6., 'end_x': 6.})
        with self.assertRaisesRegex(ValueError, 'trimmed target face'):
            root.inserting(len(root.features), [step])
        bad = {**ref, 'face': {**ref['face'], 'track_survivors': True}}
        unsafe = replace(step, parameters={**step.parameters,
                         SURFACE_EXTRUDE_EXTENT: {'mode': 'to_object', 'target': bad}})
        with self.assertRaisesRegex(ValueError, 'body-local planar face'):
            built.replacing(unsafe)
