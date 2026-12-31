"""One native detail pick may edit one generator, never discard its suffix."""
from dataclasses import replace
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from build123d import GeomType as G

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.heal_worker import encode
from UI.model.legacy_conversion import encode_body
from UI.model.remove_detail_history import prepare_detail_removal
from UI.model.replace_spline_cap import SPLINE_CAP_REPLACEMENT
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_face_review import same_patch_locus


def _stock():
    box = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [14., 16., 18.]})
    return FeatureGraph([box], {'r': .55})


def _append(graph, kind, args):
    step = Feature.create(kind.title(), kind, args, graph.latest_solid_id)
    return graph.inserting(len(graph.features), [step])


def _ref(graph, kind, index):
    key = graph.latest_solid_id
    return make_reference(key, graph.latest_solid, kind, index, graph.body_names[key], body_frame=True)


def _indices(part, kind):
    return [i for i, face in enumerate(part.faces()) if face.geom_type == kind]


def _thread(graph, *, modeled=True, partial=False):
    rows = [{'kind': 'face', 'reference': _ref(graph, 'face', i)}
            for i in _indices(graph.latest_solid, G.CYLINDER)]
    args = {'faces': rows, 'pitch': 1.5, 'depth': .3, 'modeled': modeled}
    if len(rows) > 1:
        args['thread_face_set'] = True
    if partial:
        args.update(offset=.5, length=3., left=True)
    return _append(graph, 'thread', args)


def _split(graph, normal=(0., 0., 1.), offset=0.):
    return _append(graph, 'split_body', {
        'target': graph.body_names[graph.latest_solid_id][0],
        'plane': {'kind': 'plane', 'origin': [0., 0., 0.], 'normal': list(normal)}, 'offset': offset})


def _pilot(graph, u, v):
    faces = graph.latest_solid.faces()
    cap = max((i for i, f in enumerate(faces) if f.geom_type == G.PLANE and f.normal_at().Z > .99),
              key=lambda i: faces[i].center().Z)
    return _append(graph, 'hole', {'face': _ref(graph, 'face', cap), 'diameter': 1., 'depth': 1.,
                                   'offset_u': u, 'offset_v': v})


def _loft_cut():
    graph = _stock()
    additions, sections = [], []
    for z, radius in ((-10., 2.), (0., 3.), (11., 1.5)):
        plane = Feature.create('Plane', 'datum_plane', {'origin': [0., 0., z]})
        sketch = Feature.create('Ring', 'planar_sketch', {
            'points': {'o': [0., 0.]}, 'entities': [{'type': 'circle', 'center': 'o', 'radius': radius}]}, plane.id)
        additions.extend((plane, sketch))
        sections.append({'sketch_id': sketch.id, 'profile_index': 0})
    tool = Feature.create('Pocket', 'loft', {'sections': sections, 'operation': 'cut',
                                              'base_id': graph.latest_solid_id})
    return graph.inserting(1, [*additions, tool])


class DetailHistoryTest(unittest.TestCase):
    def remove(self, graph, ids):
        state = graph.to_data()
        part = graph.latest_solid
        native = encode(part.wrapped)
        candidate = prepare_detail_removal(graph, part, ids)
        self.assertEqual(graph.to_data(), state)
        self.assertIs(graph.latest_solid, part)
        self.assertEqual(encode(part.wrapped), native)
        self.assertIsInstance(candidate, FeatureGraph)
        reopened = FeatureGraph.from_data(candidate.to_data())
        for result in (candidate, reopened):
            self.assertEqual([f.id for f in result.features], [f.id for f in graph.features])
            self.assertFalse(result.replay_errors)
            self.assertEqual(set(result.blocked), {f.id for f in result.features if f.suppressed})
            self.assertTrue(result.latest_solid.is_valid)
            self.assertEqual(len(result.latest_solid.solids()), len(part.solids()))
            self.assertAlmostEqual(result.latest_solid.volume, candidate.latest_solid.volume, places=6)
        return candidate, reopened

    def test_variable_fillet_keeps_later_independent_body_and_parameters(self):
        graph = _stock()
        graph = _append(graph, 'fillet', {'edges': [_ref(graph, 'edge', 0)], 'radius': 'r', 'end_radius': 1.})
        graph = _append(graph, 'primitive', {'type': 'box', 'dimensions': [3., 4., 5.], 'position': [40., 0., 0.]})
        base, blend, extra = graph.features
        ids = _indices(graph.latest_solid, G.BSPLINE)
        for result in self.remove(graph, ids):
            self.assertEqual(result.features[1], replace(blend, suppressed=True))
            self.assertEqual(result.features[2], replace(extra, input_id=base.id))
            self.assertEqual(result.parameters, graph.parameters)
            self.assertEqual(result.body_names[extra.id], graph.body_names[extra.id])
            self.assertAlmostEqual(result.latest_solid.volume, 14. * 16. * 18. + 60.)

    def test_disconnected_edges_in_one_or_two_sets_preserve_unpicked_law(self):
        for separate in (True, False):
            with self.subTest(separate=separate):
                graph = _stock()
                left, right = [_ref(graph, 'edge', i) for i in (0, 6)]
                law = {'radius': 'r', 'end_radius': 1.2}
                if separate:
                    groups = [dict(law, edges=[left]), dict(law, edges=[right],
                              radius_points=[{'position_percent': 40., 'radius': .9}])]
                else:
                    groups = [dict(law, edges=[left, right])]
                graph = _append(graph, 'fillet', {'edge_groups': groups})
                part = graph.latest_solid
                first, second = sorted(_indices(part, G.BSPLINE), key=lambda i: part.faces()[i].center().X)
                self.assertIsNone(prepare_detail_removal(graph, part, [first, second]))
                for result in self.remove(graph, [first]):
                    saved, = result.features[-1].parameters['edge_groups']
                    self.assertEqual(saved, dict(groups[-1], edges=[right]))
                    retained, = result.latest_solid.faces().filter_by(G.BSPLINE)
                    self.assertTrue(same_patch_locus(part.faces()[second], retained))

    def test_setback_corner_preserves_opposite_corner_in_shared_groups(self):
        graph = _stock()
        stock = graph.latest_solid
        corners = sorted(stock.vertices(), key=lambda v: tuple(v.center()))
        runs = [[_ref(graph, 'edge', i) for i, e in enumerate(stock.edges()) if corner in e.vertices()]
                for corner in (corners[0], corners[-1])]
        groups = [{'edges': [a, b], 'radius': 1.5} for a, b in zip(*runs, strict=True)]
        graph = _append(graph, 'fillet', {'corner_type': 'setback_fillet', 'edge_groups': groups})
        part = graph.latest_solid
        picked, other = sorted(_indices(part, G.BSPLINE), key=lambda i: part.faces()[i].center().X)
        for result in self.remove(graph, [picked]):
            self.assertEqual([group['edges'] for group in result.features[-1].parameters['edge_groups']],
                             [[ref] for ref in runs[1]])
            patch, = result.latest_solid.faces().filter_by(G.BSPLINE)
            self.assertTrue(same_patch_locus(patch, part.faces()[other]))

    def test_replaying_a_pilot_on_the_threaded_end_keeps_its_world_position(self):
        shaft = Feature.create('Rod', 'primitive', {'type': 'cylinder', 'dimensions': [4., 6.]})
        graph = _thread(FeatureGraph([shaft]))
        cap = next(i for i, f in enumerate(graph.latest_solid.faces()) if f.geom_type == G.PLANE and f.normal_at().Z > .99)
        graph = _append(graph, 'hole', {'face': _ref(graph, 'face', cap), 'diameter': 2., 'depth': 2.})
        part = graph.latest_solid
        pilot = next(f for f in part.faces() if f.geom_type == G.CYLINDER and f.radius < 2.)
        for result in self.remove(graph, [_indices(part, G.BSPLINE)[0]]):
            self.assertTrue(result.features[1].suppressed)
            self.assertEqual(result.features[2].input_id, shaft.id)
            self.assertFalse(_indices(result.latest_solid, G.BSPLINE))
            self.assertTrue(any(same_patch_locus(pilot, f) for f in result.latest_solid.faces()))

    def test_interrupted_thread_flat_and_two_later_drills_keep_their_positions(self):
        rod = Feature.create('Rod', 'primitive', {'type': 'cylinder', 'dimensions': [4., 6.]})
        threaded = _thread(FeatureGraph([rod]))
        flat = {'type': 'box', 'operation': 'cut', 'dimensions': [5., 12., 12.], 'position': [5., 0., 0.]}
        graph = _pilot(_pilot(_append(threaded, 'primitive', flat), .5, -1.), -.7, 1.)
        part = graph.latest_solid
        splines = _indices(part, G.BSPLINE)
        self.assertGreater(len(splines), 10)
        self.assertTrue(set(threaded.latest_solid.faces()).isdisjoint(part.faces().filter_by(G.BSPLINE)))
        pilots = [f for f in part.faces().filter_by(G.CYLINDER) if f.radius < 1.]
        self.assertEqual(len(pilots), 2)
        crest = next(i for i in _indices(part, G.CYLINDER) if part.faces()[i].radius > 3.)
        expected = _append(FeatureGraph([rod]), 'primitive', flat).latest_solid.volume - pi / 2.
        for pick in (min(splines, key=lambda i: part.faces()[i].area), crest):
            with self.subTest(pick=pick):
                for result in self.remove(graph, [pick]):
                    _, thread, cut, first, second = result.features
                    self.assertTrue(thread.suppressed)
                    self.assertEqual(cut, replace(graph.features[2], input_id=rod.id))
                    self.assertEqual(first.input_id, cut.id)
                    self.assertEqual(second.input_id, first.id)
                    self.assertFalse(_indices(result.latest_solid, G.BSPLINE))
                    self.assertAlmostEqual(result.latest_solid.volume, expected, places=6)
                    for wall in pilots:
                        self.assertTrue(any(same_patch_locus(wall, f) for f in result.latest_solid.faces()))

    def test_split_thread_uses_the_same_generator_on_both_halves(self):
        rod = Feature.create('Rod', 'primitive', {'type': 'cylinder', 'dimensions': [4., 6.]})
        graph = _split(_thread(FeatureGraph([rod])), offset=.25)
        part = graph.latest_solid
        ids = [part.faces().index(body.faces().filter_by(G.BSPLINE)[0]) for body in part.solids()]
        for result in self.remove(graph, ids):
            self.assertTrue(result.features[1].suppressed)
            self.assertEqual(result.features[2], replace(graph.features[2], input_id=rod.id))
            self.assertEqual(result.body_names[graph.latest_solid_id], graph.body_names[graph.latest_solid_id])
            self.assertFalse(_indices(result.latest_solid, G.BSPLINE))
            top, bottom = result.latest_solid.solids()
            self.assertAlmostEqual(top.volume, 16. * pi * 2.75, places=6)
            self.assertAlmostEqual(bottom.volume, 16. * pi * 3.25, places=6)

    def test_trimmed_variable_blend_keeps_split_deletion_and_parameter_driven_drill(self):
        graph = _stock()
        graph = _append(graph, 'fillet', {'edges': [_ref(graph, 'edge', 0)], 'radius': .6, 'end_radius': 1.})
        graph = _split(graph)
        graph = _append(graph, 'delete_body', {'body_id': graph.body_names[graph.latest_solid_id][1]})
        graph = _pilot(graph, 'r', -1.)
        part = graph.latest_solid
        pilot, = part.faces().filter_by(G.CYLINDER)
        for result in self.remove(graph, _indices(part, G.BSPLINE)):
            self.assertTrue(result.features[1].suppressed)
            self.assertEqual(result.features[3], graph.features[3])
            self.assertIn('r', result.features[4].parameters['offset_u'])
            self.assertTrue(same_patch_locus(pilot, result.latest_solid.faces().filter_by(G.CYLINDER)[0]))
            self.assertAlmostEqual(result.latest_solid.volume, 14. * 16. * 9. - pi / 4., places=6)

    def test_clipped_loft_returns_to_solid_base_and_preserves_every_section(self):
        graph = _loft_cut()
        stock, *sections, pocket = graph.features
        plane = Feature.create('Trim level', 'datum_plane', {'origin': [0., 0., 7.5]})
        sketch = Feature.create('Cutter', 'rectangle_sketch', {'width': 20., 'height': 20.}, plane.id)
        cutter = Feature.create('Trim', 'extrude', {
            'distance': 5., 'operation': 'cut', 'base_id': pocket.id}, sketch.id)
        graph = _pilot(graph.inserting(len(graph.features), [plane, sketch, cutter]), 4., 0.)
        part = graph.latest_solid
        patch, = _indices(part, G.BSPLINE)
        self.assertNotIn(part.faces()[patch], graph.results[pocket.id].faces())
        pilot, = part.faces().filter_by(G.CYLINDER)
        for result in self.remove(graph, [patch]):
            self.assertEqual(list(result.features[1:-5]), sections)
            self.assertEqual(result.features[-5], replace(pocket, suppressed=True))
            self.assertEqual(result.features[-4:-2], (plane, sketch))
            self.assertEqual(result.features[-2], replace(cutter, parameters=dict(cutter.parameters, base_id=stock.id)))
            self.assertFalse(_indices(result.latest_solid, G.BSPLINE))
            self.assertTrue(same_patch_locus(pilot, result.latest_solid.faces().filter_by(G.CYLINDER)[0]))
            self.assertAlmostEqual(result.latest_solid.volume, 14. * 16. * 16.5 - pi / 4., places=6)

    def test_equal_split_blends_keep_pinned_axis_and_reject_mixed_or_dependent_picks(self):
        graph = _stock()
        left, right = [_ref(graph, 'edge', i) for i in (0, 6)]
        group = {'edges': [left, right], 'radius': 'r', 'end_radius': 1.2}
        graph = _append(graph, 'fillet', {'edge_groups': [group]})
        graph = _pilot(_split(graph), 'r', 0.)
        part = graph.latest_solid
        wall, = _indices(part, G.CYLINDER)
        ref = dict(_ref(graph, 'face', wall), track_survivors=False)
        axis = Feature.create('Pilot axis', 'datum_axis', {'method': 'axis_from_geometry',
                              'references': [{'kind': 'face', 'reference': ref}]})
        graph = graph.inserting(len(graph.features), [axis])
        ids = _indices(part, G.BSPLINE)
        self.assertEqual(len(ids), 4)
        self.assertIsNone(prepare_detail_removal(graph, part, ids))
        pick = min(ids, key=lambda i: part.faces()[i].center().X)
        vertex = next(i for i, v in enumerate(part.vertices()) if v in part.faces()[pick].vertices())
        point = Feature.create('Dependent point', 'datum_point',
                               {'method': 'point', 'references': [_ref(graph, 'vertex', vertex)]})
        dependent = graph.inserting(len(graph.features), [point])
        self.assertIsNone(prepare_detail_removal(dependent, part, [pick]))
        for result in self.remove(graph, [pick]):
            self.assertEqual(result.features[1].parameters['edge_groups'], [dict(group, edges=[right])])
            self.assertEqual(len(_indices(result.latest_solid, G.BSPLINE)), 2)
            self.assertTrue(all(f.center().X > 0. for f in result.latest_solid.faces().filter_by(G.BSPLINE)))
            updated = result.features[-1].parameters['references'][0]['reference']
            self.assertFalse(updated['track_survivors'])
            self.assertNotEqual(updated['local']['topology'], ref['local']['topology'])
            self.assertLess((result.results[axis.id].position - graph.results[axis.id].position).length, 1.e-7)
            self.assertLess((result.results[axis.id].direction - graph.results[axis.id].direction).length, 1.e-7)

    def test_split_bezier_replacement_keeps_the_tool_and_cut_plane(self):
        base = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [4., 4., 5.]})
        surface = Feature.create('Patch', 'bezier_surface', {
            'origin': [-3., -3., 2.5], 'span': [6., 6.],
            'heights': [0., 1., .5, 0., 0., .5, 1.3, 1., 1., 1.5, .5, 0., 0., 0., .7, 1.]})
        graph = FeatureGraph([base, surface])
        top = next(i for i, f in enumerate(graph.latest_solid.faces()) if f.normal_at().Z > .99)
        graph = _append(graph, 'replace_face', {
            'target_faces': [dict(_ref(graph, 'face', top), track_survivors=False)],
            'replacement': {'kind': 'surface', 'feature_id': surface.id},
            'extend_replacement': False, SPLINE_CAP_REPLACEMENT: True})
        graph = _split(graph, (1., 0., 0.))
        for result in self.remove(graph, [_indices(graph.latest_solid, G.BEZIER)[0]]):
            self.assertEqual(result.features[1], surface)
            self.assertTrue(result.features[2].suppressed)
            self.assertEqual(result.features[3], replace(graph.features[3], input_id=base.id))
            self.assertFalse(_indices(result.latest_solid, G.BEZIER))
            for body in result.latest_solid.solids():
                self.assertAlmostEqual(body.volume, 40., places=6)

    def test_move_before_trim_keeps_the_pose_and_refuses_a_second_instance(self):
        graph = _stock()
        graph = _append(graph, 'fillet', {'edges': [_ref(graph, 'edge', 0)], 'radius': .6, 'end_radius': 1.})
        pose = {'translation': [15., -3., 1.], 'rotation': [0., 0., 34.]}
        duplicate = _append(graph, 'move', dict(pose, copy=True))
        copied = duplicate.latest_solid
        self.assertIsNone(prepare_detail_removal(duplicate, copied, [_indices(copied, G.BSPLINE)[-1]]))
        moved = _append(graph, 'move', pose)
        trim = {'type': 'box', 'operation': 'cut', 'position': [15., -3., 10.], 'dimensions': [30., 30., 5.]}
        graph = _pilot(_append(moved, 'primitive', trim), 0., 0.)
        part = graph.latest_solid
        pilot, = part.faces().filter_by(G.CYLINDER)
        for result in self.remove(graph, _indices(part, G.BSPLINE)):
            self.assertEqual(result.features[2], replace(graph.features[2], input_id=graph.features[0].id))
            self.assertEqual(result.features[3], graph.features[3])
            self.assertEqual(result.results[moved.latest_solid_id].location, moved.latest_solid.location)
            self.assertTrue(same_patch_locus(pilot, result.latest_solid.faces().filter_by(G.CYLINDER)[0]))
            self.assertAlmostEqual(result.latest_solid.volume, 14. * 16. * 15.5 - pi / 4., places=6)

    def test_coincident_import_cannot_borrow_the_original_fillet_history(self):
        graph = _stock()
        graph = _append(graph, 'fillet', {'edges': [_ref(graph, 'edge', 0)], 'radius': .6, 'end_radius': 1.})
        graph = _append(graph, 'frozen_body', {'brep': encode_body(graph.latest_solid), 'imported_project': True})
        part = graph.latest_solid
        original, imported = [part.faces().index(body.faces().filter_by(G.BSPLINE)[0]) for body in part.solids()]
        self.assertTrue(same_patch_locus(part.faces()[original], part.faces()[imported]))
        self.assertIsNone(prepare_detail_removal(graph, part, [imported]))
        self.assertIsNone(prepare_detail_removal(graph, part, [original, imported]))
        for result in self.remove(graph, [original]):
            first, second = result.latest_solid.solids()
            self.assertFalse(first.faces().filter_by(G.BSPLINE))
            self.assertTrue(same_patch_locus(part.faces()[imported], second.faces().filter_by(G.BSPLINE)[0]))

    def test_removed_vertex_must_not_retarget_a_later_datum_point(self):
        prefix = _stock()
        graph = _append(prefix, 'fillet', {'edges': [_ref(prefix, 'edge', 0)], 'radius': .6, 'end_radius': .69})
        part = graph.latest_solid
        index, = _indices(part, G.BSPLINE)
        patch = part.faces()[index]
        for dependent in (True, False):
            with self.subTest(dependent=dependent):
                vertex = next(i for i, v in enumerate(part.vertices()) if (v in patch.vertices()) == dependent)
                point = Feature.create('Datum', 'datum_point',
                                       {'method': 'point', 'references': [_ref(graph, 'vertex', vertex)]})
                current = graph.inserting(2, [point])
                state = current.to_data()
                if dependent:
                    self.assertIsNone(prepare_detail_removal(current, part, [index]))
                else:
                    for result in self.remove(current, [index]):
                        self.assertEqual(tuple(current.results[point.id]), tuple(result.results[point.id]))
                self.assertEqual(current.to_data(), state)

    def test_crest_pick_on_reopened_thread_set_keeps_second_rod_and_archive(self):
        graph = FeatureGraph([Feature.create('Rod', 'primitive', {'type': 'cylinder', 'dimensions': [4., 6.]})])
        graph = _append(graph, 'primitive', {'type': 'cylinder', 'dimensions': [4., 6.], 'position': [16., 0., 0.]})
        graph = _thread(graph)
        folder = Path(__file__).resolve().parents[1] / 'build' / 'replay94'
        folder.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=folder) as temp:
            path = Path(temp) / 'threads.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            graph = load_snapshot(path, include_feature_graph=True)[-1]
            part = graph.latest_solid
            wall = next(i for i in _indices(part, G.CYLINDER) if part.faces()[i].center().X > 10.)
            cap = _indices(part, G.PLANE)[-1]
            self.assertIsNone(prepare_detail_removal(graph, part, [cap]))
            edited = prepare_detail_removal(graph, part, [wall])
            self.assertIsNotNone(edited)
            saved = Path(temp) / 'one.fcad'
            save_snapshot(saved, edited.latest_solid, [], [], feature_graph=edited)
            reopened = load_snapshot(saved, include_feature_graph=True)[-1]
            self.assertEqual(edited.to_data(), reopened.to_data())
            first, second = reopened.latest_solid.solids()
            self.assertTrue(first.faces().filter_by(G.BSPLINE))
            self.assertFalse(second.faces().filter_by(G.BSPLINE))
            self.assertEqual(reopened.body_names, graph.body_names)

    def test_two_partial_threads_on_one_body_and_a_neighbor(self):
        blank = cad.Box(20., 14., 7.)
        for x in (-5., 5.):
            blank = blank.cut(cad.Cylinder(2., 10.).translate((x, 0., 0.)))
        sibling = cad.Solid.make_box(2., 2., 2.).translate((30., 0., 0.))
        stock = cad.Part([sibling, *blank.solids()])
        base = Feature.create('Bores', 'frozen_body', {'brep': encode_body(stock)})
        graph = _thread(FeatureGraph([base]), partial=True)
        part = graph.latest_solid
        left, *_, right = sorted(_indices(part, G.BSPLINE), key=lambda i: part.faces()[i].center().X)
        self.assertIsNone(prepare_detail_removal(graph, part, [left, right]))
        for result in self.remove(graph, [right]):
            self.assertFalse(result.features[1].suppressed)
            self.assertEqual(len(result.features[1].parameters['faces']), 1)
            self.assertTrue(any(same_patch_locus(part.faces()[left], f) for f in result.latest_solid.faces()))
            self.assertTrue(all(f.center().X < 0 for f in result.latest_solid.faces().filter_by(G.BSPLINE)))
            self.assertAlmostEqual(result.latest_solid.solids()[0].volume, sibling.volume)

    def test_bad_picks_stale_part_ambiguous_owner_and_cosmetic_thread(self):
        graph = _stock()
        graph = _append(graph, 'fillet', {'edges': [_ref(graph, 'edge', 0)], 'radius': .6, 'end_radius': 1.})
        part = graph.latest_solid
        index, = _indices(part, G.BSPLINE)
        support = _indices(part, G.PLANE)[0]
        for ids in ((), (-1,), (True,), (len(part.faces()),), (index, index), (support,), (index, support)):
            self.assertIsNone(prepare_detail_removal(graph, part, ids))
        self.assertIsNone(prepare_detail_removal(graph, FeatureGraph.from_data(graph.to_data()).latest_solid, [index]))
        graph.fillet_patch_groups[graph.latest_solid_id] += ((1, part.faces()[index]),)
        self.assertIsNone(prepare_detail_removal(graph, part, [index]))
        shaft = Feature.create('Rod', 'primitive', {'type': 'cylinder', 'dimensions': [4., 6.]})
        graph = _thread(FeatureGraph([shaft]), modeled=False)
        self.assertIsNone(prepare_detail_removal(graph, graph.latest_solid, _indices(graph.latest_solid, G.CYLINDER)))


if __name__ == '__main__':
    unittest.main()
