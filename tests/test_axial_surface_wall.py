"""Exact mitered shell-wall solids with independent section and volume checks."""
from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from UI.model.axial_surface_wall import AXIAL_WALL_ARCHIVE, AXIAL_WALL_KIND, axial_wall_section, thicken_axial_shell
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body_pattern import SURFACE_PATTERN_KIND
from UI.model.surface_extrude_chain import SURFACE_EXTRUDE_CHAIN, prepare_surface_extrusion_chain
from test_sheet_base_flange import archive_version
from test_surface_extrude_chain import design


class AxialSurfaceWallTest(unittest.TestCase):
    def test_rectangular_shell_wall_preserves_hole_and_exact_miters_in_three_directions(self):
        graph, _, source = design(closed=True)
        shell_graph = graph.inserting(len(graph.features), [source])
        shell = shell_graph.results[source.id]
        frame, travel, rim, _ = axial_wall_section(shell)
        self.assertEqual(len(rim), 4)
        self.assertAlmostEqual(travel.length, 5.)
        center = frame.from_local_coords(cad.Vector(*[sum(p[axis] for p in rim)/4. for axis in (0,1)], 2.5))
        for side, volume in (('outward', 55.), ('inward', 45.), ('symmetric', 50.)):
            with self.subTest(side=side):
                result = thicken_axial_shell(shell, .5, side)
                self.assertAlmostEqual(result.volume, volume, places=7)
                self.assertEqual(len(result.faces()), 10)
                self.assertFalse(result.is_inside(center))
                caps = [face for face in result.faces() if face.inner_wires()]
                self.assertEqual(len(caps), 2)
                self.assertAlmostEqual(caps[0].area, volume / 5., places=7)
        for value in (2., 3.):
            with self.assertRaisesRegex(ValueError, 'strictly convex|consumes'):
                thicken_axial_shell(shell, value, 'inward')
        with self.assertRaisesRegex(ValueError, 'positive finite'):
            thicken_axial_shell(shell, -1., 'outward')

    def test_patterned_triangle_and_base_solid_remain_exact_and_reopen(self):
        plane = Feature.create('Source support', 'datum_plane', {'origin': [2., 6., 5.], 'normal': [.3, -.2, 1.]})
        sketch = Feature.create('Right Triangle', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': [4., 0.], 'c': [0., 4.]},
            'entities': [{'type': 'line', 'points': list('abca')}],
        }, plane.id)
        fixed = Feature.create('Unrelated body', 'primitive', {'type': 'box', 'dimensions': [2., 3., 4.]})
        root = FeatureGraph([fixed, plane, sketch], {'travel': 6.})
        native = root.results[sketch.id]
        chain = prepare_surface_extrusion_chain(native, [key for key, _ in native.projectable_curves])
        shell = Feature.create('Triangular shell', 'extrude_surface', {'distance': 'travel',
                                SURFACE_EXTRUDE_CHAIN: chain}, sketch.id)
        translated = Feature.create('Moved triangle', SURFACE_PATTERN_KIND, {
            'offset': [30., 10., 20.], 'shell_copy': True,
        }, shell.id)
        wall = Feature.create('Mitered triangular wall', AXIAL_WALL_KIND, {'side': 'outward',
                              'thickness': .35, 'base_id': fixed.id}, translated.id)
        graph = root.inserting(len(root.features), [shell, translated, wall])
        self.assertEqual(feature_dependencies(wall), {fixed.id, translated.id})
        stock, result = graph.latest_solid.solids()
        self.assertTrue(stock.is_same(root.latest_solid.solids()[0]))
        self.assertEqual(graph.body_names[wall.id], (*graph.body_names[fixed.id], f'body:{wall.id}'))
        expected_section = (8. + 4.*math.sqrt(2.)) * .35 + (1. + 2. / math.tan(math.pi/8.)) * .35**2
        self.assertAlmostEqual(result.volume, expected_section * 6., places=6)
        self.assertGreater(result.bounding_box().min.X, 25.)
        graph.set_parameters({'travel': -8.})
        self.assertAlmostEqual(graph.latest_solid.solids()[-1].volume, expected_section * 8., places=6)
        self.assertIn(wall.id, graph.with_suppression([shell.id], True).blocked)
        with TemporaryDirectory() as folder:
            saved = Path(folder, 'exact-wall.fcad')
            save_snapshot(saved, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(archive_version(saved), AXIAL_WALL_ARCHIVE)
            reopened = load_snapshot(saved, include_feature_graph=True)[-1]
            self.assertEqual(reopened.feature_step(wall.id), wall)
            self.assertAlmostEqual(reopened.latest_solid.solids()[-1].volume, expected_section * 8., places=6)

    def test_open_mixed_or_nonconvex_shells_do_not_get_a_fabricated_wall(self):
        root, _, feature = design()
        built = root.inserting(len(root.features), [feature])
        with self.assertRaisesRegex(ValueError, 'straight closed polygon'):
            axial_wall_section(built.results[feature.id])

        root, sketch, feature = design(closed=True)
        points = {'a': [0., 0.], 'b': [4., 0.], 'c': [4., 3.], 'd': [2., 1.], 'e': [0., 3.]}
        new_sketch = replace(sketch, parameters={'points': points,
                                                'entities': [{'type': 'line', 'points': list('abcdea')}]})
        root = root.replacing(new_sketch)
        native = root.results[sketch.id]
        chain = prepare_surface_extrusion_chain(native, [key for key, _ in native.projectable_curves])
        new_shell = replace(feature, parameters={**feature.parameters, SURFACE_EXTRUDE_CHAIN: chain})
        built = root.inserting(len(root.features), [new_shell])
        self.assertEqual(len(built.results[new_shell.id].shell.faces()), 5)
        with self.assertRaisesRegex(ValueError, 'strictly convex'):
            axial_wall_section(built.results[new_shell.id])


def open_axial_graph(coords=None):
    plane = Feature.create('Stable source plane', 'datum_plane', {'origin': [3., 4., 7.], 'normal': [.3, .1, 1.]})
    coords = coords or [(0., 0.), (6., 0.), (6., 4.)]
    points = {f'p{i}': list(pair) for i, pair in enumerate(coords)}
    sketch = Feature.create('Folded chain', 'planar_sketch', {
        'points': points, 'entities': [{'type': 'line', 'points': list(points)}],
    }, plane.id)
    graph = FeatureGraph([plane, sketch], {'travel': 5.})
    native = graph.results[sketch.id]
    chain = prepare_surface_extrusion_chain(native, [key for key, _ in native.projectable_curves])
    shell = Feature.create('Folded extrusion', 'extrude_surface', {
        'distance': 'travel', SURFACE_EXTRUDE_CHAIN: chain,
    }, sketch.id)
    return graph.inserting(len(graph.features), [shell]), shell


class AxialOpenWallTest(unittest.TestCase):
    def test_folded_extrusion_uses_distinct_mitered_strips_and_keeps_side_after_travel_reversal(self):
        from UI.model.axial_open_wall import OPEN_AXIAL_WALL_ARCHIVE, OPEN_AXIAL_WALL_MODE, open_wall_section

        graph, shell = open_axial_graph()
        wall = Feature.create('Wall from open chain', AXIAL_WALL_KIND, {
            'side': 'outward', 'section': OPEN_AXIAL_WALL_MODE, 'base_id': None, 'thickness': .5,
        }, shell.id)
        built = graph.inserting(len(graph.features), [wall])
        native = built.results[shell.id]
        self.assertEqual(len(native.shell.faces()), 2)
        frame, _, points, _ = open_wall_section(native)
        solid = built.latest_solid
        self.assertEqual(len(points), 3)
        self.assertEqual(len(solid.faces()), 8)
        self.assertAlmostEqual(solid.volume, 5.25 * 5., places=6)
        self.assertTrue(solid.is_inside(frame.from_local_coords(cad.Vector(3., -.25, 2.))))
        self.assertFalse(solid.is_inside(frame.from_local_coords(cad.Vector(3., .25, 2.))))
        inward = built.replacing(replace(wall, parameters={**wall.parameters, 'side': 'inward'}))
        self.assertAlmostEqual(inward.latest_solid.volume, 4.75 * 5., places=6)
        self.assertTrue(inward.latest_solid.is_inside(frame.from_local_coords(cad.Vector(3., .25, 2.))))
        symmetric = built.replacing(replace(wall, parameters={**wall.parameters, 'side': 'symmetric'}))
        self.assertAlmostEqual(symmetric.latest_solid.volume, 5. * 5., places=6)
        built.set_parameters({'travel': -7.})
        frame, travel, _, _ = open_wall_section(built.results[shell.id])
        self.assertAlmostEqual(travel.dot(frame.z_dir), -7.)
        self.assertAlmostEqual(built.latest_solid.volume, 5.25 * 7., places=6)
        self.assertTrue(built.latest_solid.is_inside(frame.from_local_coords(cad.Vector(3., -.25, -2.))))
        self.assertFalse(built.latest_solid.is_inside(frame.from_local_coords(cad.Vector(3., .25, -2.))))
        with TemporaryDirectory() as folder:
            path = Path(folder, 'open-fold-wall.fcad')
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(path), OPEN_AXIAL_WALL_ARCHIVE)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.feature_step(wall.id), wall)
            self.assertAlmostEqual(reopened.latest_solid.volume, 5.25 * 7., places=6)

    def test_near_gap_consumed_miter_and_collinear_pairs_fail_without_wrong_solid(self):
        from UI.model.axial_open_wall import open_wall_section, thicken_open_axial_shell

        # Narrow return. The inner offset cannot disappear through the opposite rim.
        graph, feature = open_axial_graph([(0., 0.), (7., 0.), (7., 1.), (0., 1.)])
        shell = graph.results[feature.id]
        thickened = thicken_open_axial_shell(shell, .3, 'inward')
        self.assertTrue(thickened.is_valid)
        with self.assertRaisesRegex(ValueError, 'consumes an edge|crosses itself'):
            thicken_open_axial_shell(shell, .55, 'inward')

        graph, feature = open_axial_graph([(0., 0.), (6., 0.), (10., 0.), (10., 4.)])
        with self.assertRaisesRegex(ValueError, 'nonparallel adjacent directions'):
            open_wall_section(graph.results[feature.id])


def concave_axial_graph(coords=None):
    coords = coords or [(0., 0.), (8., 0.), (8., 3.), (3., 3.), (3., 8.), (0., 8.)]
    plane = Feature.create('Planar source', 'datum_plane', {'origin': [4., -1., 3.], 'normal': [.15, .2, 1.]})
    points = {f'p{i}': list(pair) for i, pair in enumerate(coords)}
    sketch = Feature.create('Non-convex closed profile', 'planar_sketch', {
        'points': points, 'entities': [{'type': 'line', 'points': [*points, 'p0']}],
    }, plane.id)
    root = FeatureGraph([plane, sketch], {'travel': 5., 'wall': .5})
    reviewed = root.results[sketch.id]
    chain = prepare_surface_extrusion_chain(reviewed, [name for name, _ in reviewed.projectable_curves])
    shell = Feature.create('Notched shell', 'extrude_surface', {
        'distance': 'travel', SURFACE_EXTRUDE_CHAIN: chain,
    }, sketch.id)
    return root.inserting(len(root.features), [shell]), sketch, shell


class AxialConcaveWallTest(unittest.TestCase):
    def test_preserves_non_convex_recess_and_cavity_for_all_three_sides(self):
        from UI.model.axial_concave_wall import CONCAVE_AXIAL_WALL_ARCHIVE, CONCAVE_AXIAL_WALL_MODE
        from UI.model.axial_surface_wall import axial_wall_family

        graph, sketch, shell = concave_axial_graph()
        self.assertEqual(axial_wall_family(graph.results[shell.id]), CONCAVE_AXIAL_WALL_MODE)
        plane = graph.results[sketch.id].plane
        original = graph.results[shell.id].shell
        for side, volume, test_y in (('outward', 85., -.35), ('inward', 75., .35), ('symmetric', 80., .15)):
            with self.subTest(side=side):
                step = Feature.create('Notched wall', AXIAL_WALL_KIND, {
                    'section': CONCAVE_AXIAL_WALL_MODE, 'side': side, 'base_id': None, 'thickness': 'wall',
                }, shell.id)
                built = graph.inserting(len(graph.features), [step])
                cutout = built.latest_solid
                self.assertIs(built.results[shell.id].shell, original)
                self.assertEqual(len(cutout.faces()), 14)
                self.assertEqual(sum(bool(face.inner_wires()) for face in cutout.faces()), 2)
                self.assertAlmostEqual(cutout.volume, volume, places=7)
                for x, y, contained in ((6., 6., False), (1.5, 1.5, False), (4., test_y, True)):
                    point = plane.from_local_coords(cad.Vector(x, y, 2.5))
                    self.assertEqual(cutout.is_inside(point), contained)
                if side == 'symmetric':
                    built.set_parameters({'travel': -8., 'wall': .75})
                    self.assertAlmostEqual(built.latest_solid.volume, 32. * .75 * 8., places=6)
                    with TemporaryDirectory() as folder:
                        saved = Path(folder, 'notched-wall.fcad')
                        save_snapshot(saved, built.latest_solid, [], [], feature_graph=built)
                        self.assertEqual(archive_version(saved), CONCAVE_AXIAL_WALL_ARCHIVE)
                        reopened = load_snapshot(saved, include_feature_graph=True)[-1]
                        self.assertEqual(reopened.feature_step(step.id), step)
                        self.assertAlmostEqual(reopened.latest_solid.volume, 192., places=6)

    def test_refuses_topology_change_when_acute_return_or_slot_would_disappear(self):
        from UI.model.axial_concave_wall import thicken_simple_closed_shell

        root, _, shell = concave_axial_graph([(0., 0.), (10., 0.), (10., 10.), (7., 10.),
                                              (7., 2.), (3., 2.), (3., 10.), (0., 10.)])
        native = root.results[shell.id]
        acceptable = thicken_simple_closed_shell(native, .6, 'outward')
        self.assertTrue(acceptable.is_valid)
        with self.assertRaisesRegex(ValueError, 'consumes an edge|overlaps another wall|crosses the outer'):
            thicken_simple_closed_shell(native, 2.2, 'outward')
        with self.assertRaisesRegex(ValueError, 'consumes an edge|overlaps another wall|crosses the outer'):
            thicken_simple_closed_shell(native, 1.6, 'inward')
