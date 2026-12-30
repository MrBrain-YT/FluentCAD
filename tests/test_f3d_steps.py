"""History and world-space solid correspondence for local F3D export."""

from pathlib import Path
from types import SimpleNamespace
import unittest

import build123d as cad

from UI.model.f3d_steps import design_steps
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.remove_objects import prepare_removal
from UI.model.snapshot import load_snapshot


def stock():
    return Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [12, 4, 4]})


def editor_graph(support, shape='rectangle', depth=4., *, face=False):
    """Use the same capture and extrusion selection as the modeling workspace."""
    import numpy as np
    from UI.model.ActionManager import ActionManager
    from UI.model.geometry_references import make_reference
    from UI.model.sketch_capture import capture_sketch

    features = []
    if face:
        base = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [24, 18, 4]})
        features.append(base)
        source = FeatureGraph(features).latest_solid
        index = max(range(len(source.faces())), key=lambda i: source.faces()[i].center().Z)
        support = dict(support, face=make_reference(base.id, source, 'face', index))
    plane = Feature.create('Sketch plane', 'datum_plane', support, base.id if face else None)
    features.append(plane)
    frame = FeatureGraph(features).results[plane.id]
    vectors = [np.array(tuple(v)) for v in (frame.origin, frame.x_dir, frame.y_dir)]
    origin, u, v = vectors

    def pt(x, y):
        return origin + x * u + y * v

    if shape == 'circle':
        tools = [SimpleNamespace(type='circle', points=[], center=pt(2, 1), radius=2.)]
    elif shape == 'arc':
        tools = [SimpleNamespace(type='curve', points=[pt(0, 0), pt(6, 0), pt(3, 3)]),
                 SimpleNamespace(type='line', points=[pt(6, 0), pt(0, 0)])]
    else:
        points = [pt(1, 2), pt(9, 2), pt(9, 7), pt(1, 7), pt(1, 2)]
        tools = [SimpleNamespace(type='line', kind='rectangle', points=points)]
    spec = capture_sketch({'sketch_func': tools, 'constraints': []}, *vectors)
    sketch = Feature.create('Sketch', 'planar_sketch', spec, plane.id)
    features.append(sketch)
    manager = ActionManager.__new__(ActionManager)
    manager.parametric_graph = FeatureGraph(features)
    manager.profiles = [{'sketch_id': sketch.id, 'profile_index': 0}]
    features.append(manager.extrusion_feature(0, depth, 'cut' if face else 'new_body',
                                              expressions={'distance': 'depth'}))
    return FeatureGraph(features, {'depth': depth})


def evaluated_steps(*shapes):
    """Supply exact OCCT occurrences, including duplicates a builder may collapse."""
    features = tuple(Feature(str(i), 'Body', 'base_feature') for i in range(len(shapes)))
    results = {step.id: shape for step, shape in zip(features, shapes, strict=True)}
    return design_steps(SimpleNamespace(features=features, results=results, blocked={}))


class F3DStepsTest(unittest.TestCase):
    def test_only_live_features_in_order_and_parameters_are_detached(self):
        self.assertEqual(design_steps(FeatureGraph()), ())
        first = stock()
        muted = Feature.create('Hidden', 'move', {'translation': [4, 0, 0]}, first.id)
        blocked = Feature.create('Blocked', 'move', {'translation': [0, 4, 0]}, muted.id)
        moved = Feature.create('Placed', 'move', {'translation': [0, 0, 7]}, first.id)
        graph = FeatureGraph([first, muted, blocked, moved]).with_suppression([muted.id], True)
        self.assertIn(blocked.id, graph.blocked)
        before, after = design_steps(graph)
        for step, feature in ((before, first), (after, moved)):
            self.assertEqual((step.id, step.kind, step.name, step.parameters, step.input_id),
                             (feature.id, feature.kind, feature.name, feature.parameters, feature.input_id))
        after.parameters['translation'][2] = 9
        self.assertEqual(graph.feature_step(moved.id).parameters['translation'][2], 7)
        self.assertIs(after.previous_solids, before.solids)
        self.assertTrue(before.solids[0].wrapped.IsPartner(after.solids[0].wrapped))
        self.assertEqual(after.removed, before.solids)
        self.assertEqual(after.added, after.solids)
        self.assertAlmostEqual(after.solids[0].center().Z, 7)

    def test_split_replaces_one_body_with_two(self):
        first = stock()
        split = Feature.create('Split', 'primitive', {
            'type': 'box', 'dimensions': [2, 6, 6], 'operation': 'cut',
        }, first.id)
        before, after = design_steps(FeatureGraph([first, split]))
        self.assertEqual(after.removed, before.solids)
        self.assertEqual(after.added, after.solids)
        self.assertEqual(len(after.added), 2)

    def test_grouped_removals_use_live_stock_and_can_clear_it(self):
        first = stock()
        copy = Feature.create('Copy', 'move', {'translation': [15, 0, 0], 'copy': True}, first.id)
        graph = prepare_removal(FeatureGraph([first, copy]), indices=(0, 1))
        graph = graph.inserting(len(graph.features), [stock()])
        _, pair, one, empty, new = design_steps(graph)
        self.assertEqual(one.input_id, empty.input_id)
        self.assertIs(one.previous_solids, pair.solids)
        self.assertEqual(one.removed, pair.solids[:1])
        self.assertEqual(empty.removed, one.solids)
        self.assertEqual(empty.solids, ())
        self.assertEqual(new.previous_solids, ())
        self.assertEqual(new.added, new.solids)

    def test_exact_occurrences_take_priority_even_after_reordering(self):
        original = cad.Solid.make_box(2, 2, 2)
        duplicate = cad.Solid.make_box(2, 2, 2)
        touching = original.moved(cad.Pos(2, 0, 0))
        before, added, removed = evaluated_steps(
            cad.Compound([original, touching]),
            cad.Compound([duplicate, touching, original, original]),
            cad.Compound([original, duplicate]))
        self.assertEqual(added.source_indices, (None, 1, 0, None))
        self.assertEqual(added.added, (duplicate, original))
        self.assertEqual(added.removed, ())
        self.assertEqual(removed.source_indices, (2, 0))
        self.assertEqual(removed.removed, (touching, original))
        self.assertEqual(removed.added, ())
        self.assertEqual(before.solids, (original, touching))

    def test_rebuilt_body_matches_only_one_copy_in_document_coordinates(self):
        original = cad.Solid.make_box(2, 4, 6)
        assembly = cad.Compound([cad.Compound([original, original]).moved(cad.Pos(5, 0, 0))])
        placed = assembly.moved(cad.Pos(10, -3, 0) * cad.Rot(Z=90))
        rebuilt = cad.Solid.make_box(4, 2, 6, cad.Plane(origin=(6, 2, 0)))
        before, after = evaluated_steps(placed, rebuilt)
        self.assertEqual(len(before.solids), 2)
        self.assertLess((before.solids[0].center() - cad.Vector(8, 3, 3)).length, 1.e-8)
        self.assertEqual(after.source_indices, (0,))
        self.assertEqual(after.added, ())
        self.assertEqual(len(after.removed), 1)
        self.assertIs(after.removed[0], before.solids[1])
        self.assertTrue(after.solids[0].is_equal(rebuilt))

    def test_equal_bounds_mass_area_and_centroid_do_not_prove_same_shape(self):
        def plate(dx, dy):
            holes = [cad.Solid.make_cylinder(1, 4).moved(cad.Pos(5 + sign * dx, 5 + sign * dy, -1))
                     for sign in (-1, 1)]
            return cad.Solid.make_box(10, 10, 2).cut(*holes)

        horizontal, vertical = plate(2, 0), plate(0, 2)
        self.assertAlmostEqual(horizontal.volume, vertical.volume)
        self.assertAlmostEqual(horizontal.area, vertical.area)
        self.assertLess((horizontal.center() - vertical.center()).length, 1.e-8)
        before, after = evaluated_steps(horizontal, vertical)
        self.assertEqual(after.removed, before.solids)
        self.assertEqual(after.added, after.solids)

    def test_comparison_preserves_existing_triangulation(self):
        from OCP.BRep import BRep_Tool
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.TopLoc import TopLoc_Location

        original = cad.Solid.make_box(4, 5, 6)
        self.assertTrue(BRepMesh_IncrementalMesh(original.wrapped, 0.1).IsDone())
        _, after = evaluated_steps(original, cad.Solid.make_box(4, 5, 6))
        self.assertEqual(after.source_indices, (0,))
        for face in original.faces():
            self.assertIsNotNone(BRep_Tool.Triangulation_s(face.wrapped, TopLoc_Location()))

    def test_history_job_refuses_changed_document_and_unsupported_steps(self):
        from tempfile import TemporaryDirectory
        from UI.model.fusion_history import prepare_history

        graph = FeatureGraph([stock()])

        def changed():
            raise ValueError('stale preview')

        with TemporaryDirectory() as root:
            target = Path(root) / 'part.f3d'
            with self.assertRaisesRegex(ValueError, 'stale preview'):
                prepare_history(graph, target, root, verify_source=changed)
            sphere = Feature.create('Sphere', 'primitive', {'type': 'sphere', 'dimensions': [2.]})
            with self.assertRaisesRegex(ValueError, 'Sphere'):
                prepare_history(FeatureGraph([sphere]), target, root)
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_polyline_expansion_keeps_shared_endpoints_and_distance(self):
        from UI.model.fusion_history import history_plan

        plane = Feature.create('XY', 'datum_plane', {})
        loop = [[0, 0], [8, 0], [8, 5], [0, 5], [0, 0]]
        sketch = Feature.create('Outline', 'planar_sketch',
                                {'entities': [{'type': 'line', 'points': loop}]}, plane.id)
        extrude = Feature.create('Depth', 'extrude', {'distance': 'depth'}, sketch.id)
        graph = FeatureGraph([plane, sketch, extrude], {'depth': 3})
        plan = history_plan(graph)
        support, outline, body = plan['steps']
        self.assertEqual(support['height'], [0, ''])
        self.assertEqual(len(outline['curves']), 4)
        self.assertEqual(len(outline['points']), 4)
        self.assertEqual(outline['curves'][0]['points'][0], outline['curves'][-1]['points'][1])
        self.assertEqual(body['distance'], [3, 'depth'])
        self.assertAlmostEqual(body['expected'][0][0], 120)

    def test_editor_planes_signed_distance_and_support(self):
        from UI.model.fusion_history import history_plan

        cases = [
            ({'normal': [0, 0, 1], 'x_dir': [-1, 0, 0]}, 'rectangle', 2, 4, [-9, -7, 0, -1, -2, 4]),
            ({'origin': [2, 5, -4], 'normal': [0, 1, 0], 'x_dir': [1, 0, 0]},
             'rectangle', 1, -3, [3, 2, -11, 11, 5, -6]),
            ({'normal': [1, 0, 0], 'x_dir': [0, 1, 0]}, 'circle', 0, 2, [0, 0, -1, 2, 4, 3]),
            ({'normal': [0, 0, -1], 'x_dir': [0, 1, 0]}, 'arc', 2, 4, [0, 0, -4, 3, 6, 0]),
        ]
        for spec, shape, axis, depth, bounds in cases:
            with self.subTest(spec=spec):
                plane, sketch, pad = history_plan(editor_graph(spec, shape, depth))['steps']
                self.assertEqual(plane['frame']['axis'], axis)
                self.assertEqual(plane['frame']['u'], spec['x_dir'])
                self.assertEqual(pad['distance'], [depth, 'depth'])
                for actual, expected in zip(pad['expected'][0][1:], bounds, strict=True):
                    self.assertAlmostEqual(actual, expected, places=5)
        tilted = editor_graph({'normal': [0, 3, 4], 'x_dir': [1, 0, 0]}, 'circle')
        self.assertNotIn('axis', history_plan(tilted)['steps'][0]['frame'])
        cut = editor_graph({'x_dir': [1, 0, 0]}, 'circle', -2, face=True)
        _, plane, _, extrude = history_plan(cut)['steps']
        self.assertEqual(extrude['op'], 'cut')
        self.assertAlmostEqual(plane['frame']['face']['area'], 24 * 18)

    def test_control_spline_arc_cutouts_and_round_fillet(self):
        from UI.model.fusion_history import history_plan
        from UI.model.geometry_references import make_reference

        plane = Feature.create('Origin', 'datum_plane', {'x_dir': [-1, 0, 0], 'normal': [0, 0, 1]})
        sketch = Feature.create('Sketch', 'planar_sketch', {'constraints': [], 'entities': [
            {'type': 'line', 'points': [[0, 0], [24, 0], [24, 14], [0, 14], [0, 0]]},
            {'type': 'spline', 'points': [[2, 6], [3, 9], [6, 8], [8, 6]]},
            {'type': 'arc', 'points': [[2, 6], [8, 6], [5, 4]]},
            {'type': 'circle', 'center': [18, 7], 'radius': 2},
        ]}, plane.id)
        graph = FeatureGraph([plane, sketch])
        regions = graph.results[sketch.id].profiles
        index = next(i for i, face in enumerate(regions) if len(face.wires()) == 3)
        pad = Feature.create('Pad', 'extrude', {'distance': 5, 'along_sketch_normal': True,
                             'profile_index': index, 'profile_count': 3}, sketch.id)
        graph = FeatureGraph([plane, sketch, pad])
        body = graph.latest_solid
        rim = next(i for i, e in enumerate(body.edges()) if e.geom_type == cad.GeomType.CIRCLE
                   and len(e.vertices()) == 1 and e.arc_center.Z > 4)
        ref = make_reference(pad.id, body, 'edge', rim, graph.body_names[pad.id])
        fillet = Feature.create('Fillet', 'fillet', {'edges': [ref], 'reviewed_edges': True, 'radius': .3}, pad.id)
        graph = FeatureGraph([plane, sketch, pad, fillet])
        _, outline, extrusion, rounding = history_plan(graph)['steps']
        self.assertEqual(outline['curves'][4]['type'], 'spline')
        self.assertEqual(extrusion['regions'][0]['loops'], 3)
        self.assertEqual(rounding['edges'][0]['circle'], [-18, -7, 5])
        self.assertAlmostEqual(rounding['edges'][0]['radius'], 2)

    def test_crossing_ellipse_selects_rebuilt_regions_in_pick_order(self):
        from UI.model.ActionManager import ActionManager
        from UI.model.fusion_history import history_plan

        plane = Feature.create('Plane', 'datum_plane', {'normal': [0, 1, 0], 'x_dir': [0, 0, -1]})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'A': [0, 0], 'B': [6, 0], 'C': [6, 5], 'D': [0, 5], 'O': [3, 0]},
            'entities': [{'type': 'line', 'points': list('ABCDA')},
                         {'type': 'ellipse', 'center': 'O', 'radius_x': 2, 'radius_y': 1, 'rotation': 60}],
        }, plane.id)
        solved = FeatureGraph([plane, sketch]).results[sketch.id]
        selection = [ActionManager.profile_selection_parameters(solved, i) for i in (2, 0, 1)]
        pad = Feature.create('Extrude', 'extrude', {'distance': 2, 'profiles': selection}, sketch.id)
        _, sk, op = history_plan(FeatureGraph([plane, sketch, pad]))['steps']
        major, minor = sk['curves'][-1]['axes']
        self.assertAlmostEqual(sk['points'][major][0][0], 4)
        self.assertAlmostEqual(sk['points'][minor][1][0], .5)
        self.assertEqual([r['area'] for r in op['regions']], [solved.profiles[i].area for i in (2, 0, 1)])

    def test_socket_history_keeps_the_back_when_a_cut_only_touches_it(self):
        path = Path(__file__).resolve().parents[1] / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad'
        graph = load_snapshot(path, include_feature_graph=True)[-1]
        steps = design_steps(graph)
        self.assertEqual(tuple(step.id for step in steps), tuple(f.id for f in graph.features))
        self.assertEqual(len(steps), 30)
        from UI.model.fusion_history import history_plan
        plan = history_plan(graph)
        replay = plan['steps']
        self.assertEqual([s['id'] for s in replay], [s.id for s in steps])
        self.assertEqual(len(plan['parameters']), 8)
        self.assertIn('plate_width', replay[1]['points']['A'][0][1])
        self.assertEqual(len(replay[3]['edges']), 16)
        self.assertTrue(replay[9]['annulus'])
        self.assertIn('hole_spacing', replay[19]['points']['C0'][0][1])
        self.assertEqual(sum(s.get('op') == 'cut' for s in replay), 4)
        self.assertEqual(len(replay[-1]['expected']), 15)
        bodies = [step for step in steps if step.solids]
        self.assertEqual(len(bodies), 20)
        self.assertTrue(all(len(step.added) == 1 for step in bodies))
        self.assertEqual([i for i, step in enumerate(steps, 1) if step.removed], [4, 8, 15, 17, 27])
        origins = ()
        for index, step in enumerate(steps, 1):
            if step.kind in ('datum_plane', 'planar_sketch'):
                self.assertEqual((step.solids, step.previous_solids, step.added, step.removed), ((), (), (), ()))
                continue
            self.assertEqual(len(step.previous_solids), len(origins))
            origins = tuple(index if i is None else origins[i] for i in step.source_indices)
            for body, actual in zip(step.solids, graph.results[step.id].solids(), strict=True):
                self.assertIsInstance(body, cad.Solid)
                self.assertTrue(body.is_equal(actual))
        self.assertCountEqual(origins, [4, 8, 10, 13, 16, 17, 18, 21, 23, 24, 25, 27, 28, 29, 30])
        fillet, plane, sketch, frame, cut = steps[3:8]
        self.assertEqual(frame.input_id, sketch.id)
        self.assertEqual(sketch.input_id, plane.id)
        self.assertIs(frame.previous_solids, fillet.solids)
        self.assertEqual(cut.removed, frame.added)
        self.assertEqual(len(cut.added), 1)
        self.assertLess(cut.added[0].volume, cut.removed[0].volume)
        self.assertEqual(len(steps[-1].solids), 15)
        self.assertEqual(steps[-1].solids, tuple(graph.latest_solid.solids()))


if __name__ == '__main__':
    unittest.main()
