"""Native Solid Sweep: translation envelope, provenance and archived path."""

from dataclasses import replace
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.plane_along_path import sketch_path_references
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_sweep_linear import (
    ALIGN_AXIS, BALL_TOOL, BOOLEAN, CLOSED_RING, LINEAR_SOLID_SWEEP, PERPENDICULAR_ENDS, align_tool_axis, linear_sweep_envelope,
    spherical_sweep_envelope,
)


class LinearSolidSweepTest(unittest.TestCase):
    def test_oblique_exact_envelope_and_unsupported_concavity(self):
        tool = cad.Box(2., 4., 6.).solids()[0]
        swept = linear_sweep_envelope(tool, cad.Vector(3., -4., 2.))
        self.assertTrue(swept.is_valid)
        self.assertAlmostEqual(swept.volume, 48. + 24. * 3. + 12. * 4. + 8. * 2.)
        self.assertTrue(all(face.geom_type == cad.GeomType.PLANE for face in swept.faces()))
        concave = tool.cut(cad.Pos(.7, 1.7, 2.7) * cad.Box(1., 1., 1.)).solids()[0]
        for shape in (concave, cad.Cylinder(2., 5.).solids()[0]):
            with self.assertRaisesRegex(ValueError, 'convex solid'):
                linear_sweep_envelope(shape, cad.Vector(3., -4., 2.))

    def test_aligned_selects_a_body_axis_and_preserves_the_untouched_original(self):
        tool = Feature.create('Tool', 'primitive', {'type': 'box', 'dimensions': [2., 4., 6.]})
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Vertical guide', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': [0., 3.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, plane.id)
        base = FeatureGraph([tool, plane, sketch])
        (key, _), = projectable_sketch_curves(base.results[sketch.id])
        refs = sketch_path_references(base.results[sketch.id], sketch.id, key)
        record = {'body': base.body_names[tool.id][0], 'references': refs, 'fraction': 1., 'reverse': False}
        normal = Feature.create('Unaligned', LINEAR_SOLID_SWEEP, record, tool.id)
        aligned = replace(normal, parameters={**record, ALIGN_AXIS: 'X'})
        original = base.inserting(len(base.features), [normal])
        changed = base.inserting(len(base.features), [aligned])
        self.assertAlmostEqual(original.latest_solid.solids()[-1].volume, 48. + 3. * 12.)
        self.assertAlmostEqual(changed.latest_solid.solids()[-1].volume, 48. + 3. * 24.)
        self.assertTrue(changed.latest_solid.solids()[0].is_same(base.latest_solid.solids()[0]))
        # The antiparallel case must be deterministic, not a division by a zero cross product.
        opposite = align_tool_axis(base.latest_solid.solids()[0], cad.Vector(0., 0., 0.),
                                   cad.Vector(-3., 0., 0.), 'X')
        self.assertAlmostEqual(opposite.volume, 48.)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'aligned-sweep.fcad'
            save_snapshot(path, changed.latest_solid, [], [], feature_graph=changed)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 121)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume, 120.)

    def test_optional_geometry_archive_capabilities_in_undo_and_redo(self):
        from UI.model.snapshot import _native_geometry_archive_version

        def graph(kind, **args):
            return {'features': [{'kind': kind, 'parameters': args}]}

        undo = [graph('datum_plane', method='plane_along_path', path_chain=True, object_offset=2.)]
        redo = [graph(LINEAR_SOLID_SWEEP, **{BALL_TOOL: True, PERPENDICULAR_ENDS: True})]
        manifest = {'graph_history': {'undo': undo, 'redo': redo}}
        self.assertEqual(_native_geometry_archive_version(manifest), 125)
        redo.append(graph('feature_pattern', ordered_pattern={'mode': 'optimized'}))
        self.assertEqual(_native_geometry_archive_version(manifest), 137)
        del manifest['graph_history']['redo']
        self.assertEqual(_native_geometry_archive_version(manifest), 117)

    def test_cut_and_join_change_one_stationary_target_without_consuming_the_tool(self):
        tool = Feature.create('Tool', 'primitive', {'type': 'box', 'dimensions': [2., 2., 2.]})
        stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [4., 3., 2.],
                                                     'position': [4., 1., 0.]}, tool.id)
        spare = Feature.create('Neighbor', 'primitive', {'type': 'box', 'dimensions': [1., 1., 1.],
                                                        'position': [20., 0., 0.]}, stock.id)
        plane = Feature.create('XY', 'datum_plane', {})
        path = Feature.create('Guide', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': [6., 0.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, plane.id)
        base = FeatureGraph([tool, stock, spare, plane, path])
        (key, _), = projectable_sketch_curves(base.results[path.id])
        refs = sketch_path_references(base.results[path.id], path.id, key)
        names = base.body_names[spare.id]
        common = {'body': names[0], 'references': refs, 'fraction': 1., 'reverse': False}
        for kind, wanted in (('cut', 12.), ('join', 44.)):
            step = Feature.create('Sweep boolean', LINEAR_SOLID_SWEEP, {
                **common, BOOLEAN: {'kind': kind, 'target': names[1]},
            }, spare.id)
            changed = base.inserting(len(base.features), [step])
            self.assertEqual(changed.body_names[step.id], names)
            bodies = changed.latest_solid.solids()
            self.assertEqual(len(bodies), 3)
            for index in (0, 2):
                self.assertTrue(bodies[index].is_same(base.latest_solid.solids()[index]))
            self.assertAlmostEqual(bodies[1].volume, wanted)
            with TemporaryDirectory() as directory:
                path_file = Path(directory) / 'boolean-sweep.fcad'
                save_snapshot(path_file, changed.latest_solid, [], [], feature_graph=changed)
                with ZipFile(path_file) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 122)
                reopened = load_snapshot(path_file, include_feature_graph=True)[-1]
            self.assertAlmostEqual(reopened.latest_solid.solids()[1].volume, wanted)
        for destination, error in ((names[2], 'positive volume'), (names[0], 'separate from the tool')):
            invalid = Feature.create('Refused cut', LINEAR_SOLID_SWEEP,
                                     {**common, BOOLEAN: {'kind': 'cut', 'target': destination}}, spare.id)
            with self.assertRaisesRegex(ValueError, error):
                base.inserting(len(base.features), [invalid])

    def test_sphere_sweeps_a_native_toroidal_arc_and_archives_its_path(self):
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Circular arc', 'planar_sketch', {
            'points': {'a': [10., 0.], 'm': [5. * math.sqrt(2), 5. * math.sqrt(2)], 'b': [0., 10.]},
            'entities': [{'type': 'arc', 'points': ['a', 'b', 'm']}],
        }, plane.id)
        base = FeatureGraph([plane, sketch])
        (key, arc), = projectable_sketch_curves(base.results[sketch.id])
        start = arc.position_at(0.)
        sphere = Feature.create('Ball', 'primitive', {'type': 'sphere', 'dimensions': [2.], 'position': list(start)})
        graph = base.inserting(len(base.features), [sphere])
        refs = sketch_path_references(graph.results[sketch.id], sketch.id, key)
        step = Feature.create('Spherical sweep', LINEAR_SOLID_SWEEP, {
            'body': graph.body_names[sphere.id][0], 'references': refs, 'fraction': .5, 'reverse': False,
            BALL_TOOL: True,
        }, sphere.id)
        result = graph.inserting(len(graph.features), [step])
        original, swept = result.latest_solid.solids()
        self.assertAlmostEqual(swept.volume, 4. / 3. * math.pi * 8. + 4. * math.pi * 10. * math.pi / 4.)
        self.assertEqual({face.geom_type for face in swept.faces()}, {cad.GeomType.SPHERE, cad.GeomType.TORUS})
        self.assertTrue(original.is_same(graph.latest_solid.solids()[0]))
        with self.assertRaisesRegex(ValueError, 'start'):
            result.replacing(replace(step, parameters={**step.parameters, 'reverse': True}))
        long_arc = cad.Edge.make_circle(10., start_angle=0., end_angle=270.)
        long_start = long_arc.position_at(0.)
        with self.assertRaisesRegex(ValueError, 'up to 180°'):
            spherical_sweep_envelope(cad.Sphere(2.).solids()[0].translate(long_start), long_arc, long_start, 1.)
        with TemporaryDirectory() as directory:
            project = Path(directory) / 'spherical-sweep.fcad'
            save_snapshot(project, result.latest_solid, [], [], feature_graph=result)
            with ZipFile(project) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 123)
            reopened = load_snapshot(project, include_feature_graph=True)[-1]
        self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume, swept.volume)

        flat_ends = replace(step, parameters={**step.parameters, PERPENDICULAR_ENDS: True})
        flat_graph = result.replacing(flat_ends)
        trimmed = flat_graph.latest_solid.solids()[-1]
        self.assertAlmostEqual(trimmed.volume, 4. * math.pi * 10. * math.pi / 4.)
        faces = [face.geom_type for face in trimmed.faces()]
        self.assertEqual(faces.count(cad.GeomType.PLANE), 2)
        self.assertEqual(faces.count(cad.GeomType.TORUS), 1)
        self.assertAlmostEqual(swept.volume - trimmed.volume, original.volume)
        with TemporaryDirectory() as directory:
            project = Path(directory) / 'sweep-normal-extents.fcad'
            save_snapshot(project, flat_graph.latest_solid, [], [], feature_graph=flat_graph)
            with ZipFile(project) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 125)
            reopened_trimmed = load_snapshot(project, include_feature_graph=True)[-1]
        self.assertAlmostEqual(reopened_trimmed.latest_solid.solids()[-1].volume, trimmed.volume)

    def test_closed_spherical_circle_has_no_caps_and_supports_radius_rebuild(self):
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Full circle', 'planar_sketch', {
            'points': {'center': [0., 0.]},
            'entities': [{'type': 'circle', 'center': 'center', 'radius': 'path_radius'}],
        }, plane.id)
        sphere = Feature.create('Ball', 'primitive', {'type': 'sphere', 'dimensions': [2.],
                                                     'position': ['path_radius', 0., 0.]})
        base = FeatureGraph([plane, sketch, sphere], {'path_radius': 9.})
        (key, _), = projectable_sketch_curves(base.results[sketch.id])
        params = {'body': base.body_names[sphere.id][0], 'fraction': 1., 'reverse': False,
                  BALL_TOOL: True, CLOSED_RING: True,
                  'references': [{'kind': 'sketch_curve', 'feature_id': sketch.id, 'curve': key}]}
        step = Feature.create('Ring sweep', LINEAR_SOLID_SWEEP, params, sphere.id)
        graph = base.inserting(len(base.features), [step])
        output = graph.latest_solid.solids()[-1]
        self.assertEqual([face.geom_type for face in output.faces()], [cad.GeomType.TORUS])
        self.assertAlmostEqual(output.volume, 2. * math.pi ** 2 * 9. * 4.)
        with self.assertRaisesRegex(ValueError, 'uses the full circle'):
            graph.replacing(replace(step, parameters={**params, 'fraction': .5}))
        with TemporaryDirectory() as directory:
            project = Path(directory) / 'closed-ball-sweep.fcad'
            save_snapshot(project, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(project) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 124)
            reopened = load_snapshot(project, include_feature_graph=True)[-1]
        reopened.set_parameters({'path_radius': 11.})
        self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume, 2. * math.pi ** 2 * 11. * 4.)
        with self.assertRaisesRegex(ValueError, 'must exceed'):
            reopened.set_parameters({'path_radius': 1.})

    def test_stable_body_and_exact_path_fraction_across_reopen_and_edit(self):
        tool = Feature.create('Tool', 'primitive', {'type': 'box', 'dimensions': [2., 4., 6.]})
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Straight guide', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': ['travel', 0.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, plane.id)
        graph = FeatureGraph([tool, plane, sketch], {'travel': 6.})
        (key, _), = projectable_sketch_curves(graph.results[sketch.id])
        refs = sketch_path_references(graph.results[sketch.id], sketch.id, key)
        named = graph.body_names[tool.id][0]
        step = Feature.create('Sweep', LINEAR_SOLID_SWEEP, {
            'body': named, 'references': refs, 'fraction': .5, 'reverse': False,
        }, tool.id)
        graph = graph.inserting(len(graph.features), [step])
        original, swept = graph.latest_solid.solids()
        self.assertTrue(original.is_same(graph.results[tool.id].solids()[0]))
        self.assertAlmostEqual(swept.volume, 120.)
        self.assertEqual(graph.body_names[step.id], (named, f'body:{step.id}'))
        self.assertIn(step.id, {feature.id for feature in graph.deletion_order(sketch.id)})
        with self.assertRaisesRegex(ValueError, 'path start must touch'):
            graph.replacing(replace(step, parameters={**step.parameters, 'reverse': True}))
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'solid-sweep.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 120)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        reopened.set_parameters({'travel': 8.})
        self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume, 144.)
        self.assertIn(step.id, reopened.replacing(replace(sketch, suppressed=True)).blocked)


if __name__ == '__main__':
    unittest.main()
