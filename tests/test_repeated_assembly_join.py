"""Re-evaluate the extrusion while keeping only immutable stock facts."""
from contextlib import contextmanager
import unittest
from unittest.mock import Mock, patch

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Fuse

from UI.model import assembly_boolean as boolean, geometry_references as refs
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.solid_operations import build_extrusion


@contextmanager
def worker_stock(stock, *, verified=True):
    batch = refs.GeometryReferenceBatch(stock)
    token = boolean.verified_stock.set(stock if verified else None)
    lookup = refs.preview_references.set(batch)
    try:
        yield batch
    finally:
        refs.preview_references.reset(lookup)
        boolean.verified_stock.reset(token)


def assembly(shift=3.75, height=0.):
    first = cad.Box(4, 4, 2).solid()
    second = cad.Pos(shift, 0, height) * cad.Box(4, 4, 2).solid()
    remote = [cad.Pos(20 + 10*i, 0, 0) * cad.Box(2, 2, 2).solid() for i in range(8)]
    return cad.Compound([first, second, *remote])


def clearance_sleeve():
    return (cad.Pos(0, 0, 20) * (cad.Cylinder(6, 8) - cad.Cylinder(4, 10))).solid()


def join(stock, distance):
    face = stock.solids()[0].faces().sort_by(cad.Axis.Z)[-1]
    return build_extrusion(face, tuple(face.normal_at()), distance, 'join', stock)


class RepeatedAssemblyJoinTest(unittest.TestCase):
    def test_cells_join_all_contacts_without_absorbing_an_overlapping_neighbour(self):
        # The pad passes through the first and second prongs. The third
        # touches a prong but clears the pad through its central bore.
        first = cad.Pos(1, 0, 3) * cad.Box(8, 2, 1).solid()
        second = cad.Pos(0, 1, 3) * cad.Box(2, 8, 1).solid()
        ring = (cad.Pos(0, 0, 3) * (cad.Cylinder(6, 2) - cad.Cylinder(4, 3))).solid()
        stock = cad.Compound([assembly().solids()[0], first, second, ring, *assembly().solids()[2:]])
        with worker_stock(stock), patch('UI.model.solid_operations.combine_solid',
                                        side_effect=AssertionError('full fallback')):
            result = join(stock, 14.)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()), 10)
        self.assertTrue(result.solids()[1].wrapped.IsEqual(ring.wrapped))
        # The volume of each prong outside the 4x4 pad is 4x2x1.
        self.assertAlmostEqual(result.solids()[0].volume, 32 + 16 * 14 + 2 * 8)
        for item in (first, second, stock.solids()[0]):
            self.assertAlmostEqual(item.intersect(result.solids()[0]).volume, item.volume)

    def test_failed_cell_join_cannot_fall_back_to_a_destructive_compound_fuse(self):
        stock = cad.Compound([*assembly().solids(), clearance_sleeve()])
        with worker_stock(stock), patch.object(boolean, 'BOPAlgo_CellsBuilder') as builder, \
                patch('UI.model.solid_operations.combine_solid', side_effect=AssertionError('full fallback')):
            builder.return_value.HasErrors.return_value = True
            with self.assertRaises(boolean.JoinFailure):
                join(stock, 16.)

    def test_only_intact_candidates_can_be_excluded_from_the_join(self):
        body, neighbor = assembly().solids()[:2]
        selected = {0: body, 1: neighbor}
        merged = cad.Box(4, 4, 3).solid()
        builder = Mock()
        builder.IsDeleted.side_effect = body.wrapped.IsEqual
        self.assertEqual(boolean._joined_group(builder, selected, [neighbor, merged]), ({0: body}, [merged]))
        for unsafe in ([merged], [merged, neighbor, neighbor],
                       [merged, neighbor.moved(cad.Pos(0, 0, 1))],
                       [merged, cad.Solid(neighbor.wrapped.Reversed())]):
            self.assertIsNone(boolean._joined_group(builder, selected, unsafe))

    def test_long_join_through_clearance_keeps_unrelated_bodies_and_added_volume(self):
        # A sleeve enters the box query as the pad grows, but its bore
        # clears the pad. The two base solids overlap by 2 cubic units.
        sleeve = clearance_sleeve()
        stock = cad.Compound([*assembly().solids(), sleeve])
        with worker_stock(stock), patch.object(boolean, '_local_result', wraps=boolean._local_result) as local, \
                patch('UI.model.solid_operations.combine_solid', side_effect=AssertionError('full fallback')):
            for distance in (1., 40., 41., 2.):
                result = join(stock, distance)
                self.assertEqual(len(result.solids()), 10)
                self.assertTrue(result.solids()[-1].wrapped.IsEqual(sleeve.wrapped))
                self.assertTrue(result.is_valid)
                self.assertAlmostEqual(result.volume, 126 + 16 * distance + sleeve.volume)
        self.assertEqual([tuple(call.args[1]) for call in local.call_args_list],
                         [(0, 1), (0, 1, 10), (0, 1, 10), (0, 1)])

    def test_multiple_placed_clearances_survive_an_ordinary_join(self):
        sleeve = clearance_sleeve()
        stock = cad.Compound([*assembly(7.).solids(), sleeve, sleeve.moved(cad.Pos(0, 0, 12))])
        with worker_stock(stock), patch('UI.model.solid_operations.combine_solid',
                                        side_effect=AssertionError('full fallback')):
            result = join(stock, 40.)
        self.assertAlmostEqual(result.volume, stock.volume + 640.)
        self.assertTrue(result.is_valid)
        for old, new in zip(stock.solids()[1:], result.solids()[1:], strict=True):
            self.assertLess((old.center() - new.center()).length, 1e-8)
            self.assertAlmostEqual(old.volume, new.volume)

    def test_graph_replays_the_same_face_and_pairwise_merge(self):
        source = Feature('stock', 'Stock', 'frozen_body', {'brep': encode_body(assembly()), 'imported_project': True})
        graph = FeatureGraph([source])
        stock = graph.latest_solid
        top = stock.solids()[0].faces().sort_by(cad.Axis.Z)[-1]
        index = next(i for i, face in enumerate(stock.faces()) if face.is_same(top))
        with worker_stock(stock) as lookup:
            for distance in (1., 2.):
                record = refs.make_reference('stock', stock, 'face', index, graph.body_names['stock'], _lookup=lookup)
                step = Feature('pad', 'Pad', 'extrude', dict(profile_faces=[record], base_id='stock',
                                                              distance=distance, operation='join'), 'stock')
                preview = graph.inserting(1, [step])
                self.assertAlmostEqual(preview.latest_solid.volume, 126 + 16*distance)
                self.assertIs(preview.results['stock'], stock)
        replay = FeatureGraph.from_data(preview.to_data())
        self.assertEqual(preview.body_names, replay.body_names)
        tool = build_extrusion(top, tuple(top.normal_at()), distance)
        expected = tool.fuse(stock.solids()[0]).fuse(stock.solids()[1])
        for result in (preview.latest_solid, replay.latest_solid):
            self.assertTrue(result.is_valid)
            for old, new in zip(expected.edges(), result.solids()[0].edges(), strict=True):
                self.assertEqual(old.wrapped.Orientation(), new.wrapped.Orientation())
                self.assertLess((old.center() - new.center()).length, 1e-8)

    def test_only_stock_work_is_shared_across_distances(self):
        stock = assembly()
        with worker_stock(stock), patch.object(boolean, '_build', wraps=boolean._build) as build, \
                patch.object(boolean, '_bounds', wraps=boolean._bounds) as bounds, \
                patch.object(boolean, '_topology_count', wraps=boolean._topology_count) as maps, \
                patch.object(boolean, 'BRepCheck_Analyzer', wraps=boolean.BRepCheck_Analyzer) as analyze:
            for distance in (1., 2., .5):
                result = join(stock, distance)
                self.assertTrue(result.is_valid)
                self.assertAlmostEqual(result.volume, 62 + 16*distance + 64)
                self.assertEqual(len(result.solids()), 9)
                for source, output in zip(stock.solids()[2:], result.solids()[1:], strict=True):
                    self.assertTrue(source.wrapped.IsEqual(output.wrapped))
        # Ten stock boxes, a fresh tool box and both exact pairwise fuses
        # for each distance, one exact Common of the fixed stock pair.
        self.assertEqual(bounds.call_count, 13)
        self.assertEqual(maps.call_count, 11)
        self.assertEqual([type(call.args[0]) for call in build.call_args_list],
                         [BRepAlgoAPI_Common] + [BRepAlgoAPI_Fuse] * 6)
        self.assertEqual(analyze.call_count, 3)

    def test_longer_tool_reaches_another_solid_then_shortens(self):
        stock = assembly(0., 4.)
        with worker_stock(stock), patch.object(boolean, '_local_result', wraps=boolean._local_result) as local:
            for distance, count, volume in [(1., 10, 144.), (3., 9, 160.), (.5, 10, 136.)]:
                result = join(stock, distance)
                self.assertEqual(len(result.solids()), count)
                self.assertAlmostEqual(result.volume, volume)
                self.assertTrue(result.is_valid)
        self.assertEqual([tuple(call.args[1]) for call in local.call_args_list], [(0,), (0, 1), (0,)])

    def test_placement_change_and_new_stock_cannot_inherit_the_pair(self):
        stock = assembly()
        replacement = assembly(0., 4.)
        with worker_stock(stock), patch.object(boolean, '_topology_count', wraps=boolean._topology_count) as maps:
            self.assertEqual(len(join(stock, 1).solids()), 9)
            stock.wrapped = replacement.wrapped
            self.assertEqual(len(join(stock, 1).solids()), 10)
            self.assertEqual(len(join(replacement, 1).solids()), 10)
        self.assertEqual(maps.call_count, 33)

    def test_unverified_caller_rechecks_the_whole_input(self):
        stock = assembly()
        with patch.object(boolean, '_topology_count', wraps=boolean._topology_count) as maps, \
                patch.object(boolean, 'valid_assembly', wraps=boolean.valid_assembly) as validate:
            for distance in (1., 2.):
                self.assertTrue(join(stock, distance).is_valid)
        self.assertEqual(maps.call_count, 22)
        self.assertEqual([call.args[1] for call in validate.call_args_list], [9, 9])

    def test_small_pad_on_substantially_overlapping_stock_counts_overlap_once(self):
        stock = assembly(1.)
        with worker_stock(stock, verified=False), \
                patch.object(boolean, 'valid_assembly', wraps=boolean.valid_assembly) as validate, \
                patch.object(boolean, '_unify', wraps=boolean._unify) as clean:
            # The true volume of the merge is below the sum of both inputs.
            result = join(stock, 1.)
            self.assertEqual(clean.call_count, 2)
            self.assertEqual(validate.call_args.args[1], 9)
            self.assertAlmostEqual(result.volume, 40 + 16 + 64)
            self.assertTrue(result.is_valid)

    def test_rejected_unification_cannot_discard_material(self):
        stock = assembly()
        solids = stock.solids()
        face = solids[0].faces().sort_by(cad.Axis.Z)[-1]
        tool = build_extrusion(face, tuple(face.normal_at()), 1.)
        checks = boolean._StockChecks(stock, solids)
        lost = cad.Compound([cad.Box(1, 1, 1).solid()])
        with worker_stock(stock), patch.object(boolean, '_unify', return_value=lost) as clean:
            self.assertIsNone(boolean._overlapping_merge({0: solids[0], 1: solids[1]}, tool, checks))
        clean.assert_called_once()

    def test_cached_identity_does_not_override_name_or_geometry_checks(self):
        stock = assembly(0., 4.)
        names = [str(i) for i in range(10)]
        with worker_stock(stock) as lookup, patch.object(lookup, 'owns', wraps=lookup.owns) as owns:
            for _ in range(2):
                record = refs.make_reference('stock', stock, 'face', 5, names, _lookup=lookup)
                self.assertEqual(refs.resolve_reference(record, stock, 'stock', body_names=names, _lookup=lookup), 5)
            self.assertEqual(owns.call_count, 10)
            names[0], names[1] = names[1], names[0]
            self.assertEqual(refs.resolve_reference(record, stock, 'stock', body_names=names, _lookup=lookup), 11)
            record['local']['center'] = [0., 0., 20.]
            record['track_survivors'] = False
            with self.assertRaises(refs.GeometryWitnessNotMatched):
                refs.resolve_reference(record, stock, 'stock', body_names=names, _lookup=lookup)
