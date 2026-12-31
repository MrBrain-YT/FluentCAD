"""Integration checks from a face pick through a pinned, replayable edit."""
import math
import unittest

import build123d as cad
from build123d import GeomType as G

from test_face_delete_models import _faces, _frozen, _step, _worker_roundtrip
from UI.model.delete_face_heal import heal_executor
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.removal_selection import feature_face_group
from UI.model.smart_delete_faces import prepare_face_delete


class RemovalSelectionTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(heal_executor(_worker_roundtrip))
        self.box = cad.Box(42, 30, 8)

    def check_edit(self, graph, picks, volume):
        source = graph.latest_solid
        before = graph.to_data()
        edit = prepare_face_delete(graph, source, picks)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(edit.to_data()['features'][:-1], before['features'])
        self.assertEqual(len(edit.features[-1].parameters['target_faces']), len(picks))
        for state in (edit, FeatureGraph.from_data(edit.to_data())):
            self.assertFalse(state.blocked)
            self.assertTrue(state.latest_solid.is_valid)
            self.assertAlmostEqual(state.latest_solid.volume, volume, delta=1.e-5)
        return edit.latest_solid

    def test_blind_counterbore_inside_array_chooses_only_the_pointed_copy(self):
        bit = cad.Cylinder(2, 6).translate((0, 0, 2)) + cad.Cylinder(3, 3).translate((0, 0, 4))
        sibling = self.box - bit.translate((-8, 0, 0))
        graph = _frozen(sibling - bit.translate((8, 0, 0)))
        part = graph.latest_solid
        chosen = _faces(part, lambda f: f.bounding_box().min.X > 4 and f.bounding_box().max.X < 12)
        self.assertEqual(len(chosen), 4)
        for seed in chosen:
            self.assertEqual(feature_face_group(graph, part, (seed,)), chosen)
        result = self.check_edit(graph, chosen, sibling.volume)
        self.assertTrue(result.is_inside((8, 0, 2)))
        self.assertFalse(result.is_inside((-8, 0, 2)))

    def test_open_slot_halfway_through_stock_and_rotated_step_pocket(self):
        for width, n in ((40, 3), (10, 5)):
            graph = _frozen(_step((self.box - cad.Box(6, width, 6).translate((0, 0, 4))).rotate(cad.Axis.Y, 21)))
            part = graph.latest_solid
            i = min(range(len(part.faces())), key=lambda j: part.faces()[j].center().length)
            group = feature_face_group(graph, part, (i,))
            self.assertEqual(len(group), n)
            self.check_edit(graph, group, self.box.volume)

    def test_imported_rib_and_gusset_exclude_both_supports_and_next_rib(self):
        bracket = self.box + cad.Box(42, 4, 16).translate((0, -13, 12))
        stock = bracket + cad.Box(4, 20, 7).translate((12, -1, 7.5))
        triangle = cad.Plane.YZ * cad.Polygon((-11, 4), (-11, 19), (9, 4), align=None)
        for web in (cad.extrude(triangle, 4), cad.Box(4, 20, 7).translate((0, -1, 7.5))):
            graph = _frozen(_step(stock + web))
            part = graph.latest_solid
            targets = _faces(part, lambda f: f.bounding_box().min.X > -5 and f.bounding_box().max.X < 5)
            self.assertIn(len(targets), (3, 4))
            for seed in targets:
                self.assertEqual(feature_face_group(graph, part, (seed,)), targets)
            result = self.check_edit(graph, targets, stock.volume)
            self.assertTrue(result.is_inside((12, 0, 7)))

    def test_dovetail_slot_between_two_overhangs(self):
        section = cad.Plane.XZ * cad.Polygon((-6, 0), (6, 0), (3, 7), (-3, 7), align=None)
        graph = _frozen(_step(self.box - cad.extrude(section, 40).translate((0, 20, 0))))
        part = graph.latest_solid
        targets = _faces(part, lambda f: f.bounding_box().min.Z > -.01 and f.center().Z < 3.99)
        self.assertEqual(len(targets), 3)
        for seed in targets:
            self.assertEqual(feature_face_group(graph, part, (seed,)), targets)
        self.check_edit(graph, targets, self.box.volume)

    def test_import_sewn_iges_without_history_and_reject_open_sheets(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from OCP.IGESControl import IGESControl_Writer
        from UI.model.solid_operations import import_iges_body

        with TemporaryDirectory() as folder:
            path = Path(folder) / 'stock.iges'
            stock = self.box - cad.Cylinder(2.5, 14)
            for shape in (stock, self.box.faces()[0]):
                writer = IGESControl_Writer('MM', 0)
                self.assertTrue(writer.AddShape(shape.wrapped))
                self.assertTrue(writer.Write(str(path)))
                if shape is not stock:
                    with self.assertRaises(ValueError):
                        import_iges_body(path)
                    continue
                graph = _frozen(import_iges_body(path))
                picks = _faces(graph.latest_solid, lambda f: f.geom_type != G.PLANE)
                self.assertEqual(len(picks), 1)
                self.check_edit(graph, picks, self.box.volume)

    def test_native_pole_differs_from_an_open_rim_or_four_way_edge(self):
        from UI.model.solid_topology import has_closed_edges

        sphere = cad.Solid.make_sphere(9, angle1=-90, angle2=90)
        self.assertTrue(has_closed_edges(sphere))
        self.assertFalse(has_closed_edges(self.box.faces()[0]))
        self.assertFalse(has_closed_edges(cad.Compound([self.box, self.box])))

    def test_raised_or_recessed_ring_preserves_drills_through_cap_and_island(self):
        drill = cad.Cylinder(.75, 20)
        expected = self.box - drill - drill.translate((6, 0, 0))
        for sign in (-1, 1):
            ring = (cad.Cylinder(8, 3) - cad.Cylinder(4, 6)).translate((0, 0, 4 + sign * 1.5))
            raised = self.box + ring if sign > 0 else self.box - ring
            graph = _frozen(raised - drill - drill.translate((6, 0, 0)))
            part = graph.latest_solid
            outer, = _faces(part, lambda f: f.geom_type == G.CYLINDER and math.isclose(f.radius, 8))
            group = feature_face_group(graph, part, (outer,))
            self.assertEqual(len(group), 3)
            result = self.check_edit(graph, group, expected.volume)
            self.assertFalse(result.is_inside((0, 0, 3)))
            self.assertFalse(result.is_inside((6, 0, 3)))

    def test_turned_support_drill_crossing_seam_and_separate_blind_drill(self):
        stock = cad.Solid.make_cylinder(10, 15)
        kept = stock.cut(cad.Solid.make_cylinder(1, 6, cad.Plane(origin=(0, 12, 12), z_dir=(0, -1, 0))))
        graph = _frozen(kept.cut(cad.Solid.make_cylinder(1.5, 24, cad.Plane(origin=(-12, 0, 4), z_dir=(1, 0, 0)))))
        picked = _faces(graph.latest_solid, lambda f: f.geom_type == G.CYLINDER and math.isclose(f.radius, 1.5))
        result = self.check_edit(graph, picked, kept.volume)
        self.assertFalse(result.is_inside((0, 9, 12)))

    def test_grooves_from_either_shoulder_on_drilled_tube(self):
        tube = cad.Cylinder(10, 14) - cad.Cylinder(3, 18)
        outside = cad.Cylinder(12, 2) - cad.Cylinder(8, 4)
        end = (cad.Cylinder(7, 6) - cad.Cylinder(5, 8)).translate((0, 0, 7))
        for tool, start, stop in ((outside, -1, 1), (cad.Cylinder(5, 2), -1, 1),
                                  (end, 4, 7), (cad.Torus(10, 1.5), -2, 2)):
            graph = _frozen(tube - tool)
            part = graph.latest_solid
            targets = _faces(part, lambda f: f.bounding_box().min.Z >= start - 1.e-6
                             and f.bounding_box().max.Z <= stop + 1.e-6 and f.center().Z < 6.99)
            self.assertIn(len(targets), (1, 3))
            for seed in targets:
                self.assertEqual(feature_face_group(graph, part, (seed,)), targets)
            result = self.check_edit(graph, targets, tube.volume)
            self.assertFalse(result.is_inside((0, 0, 0)))

    def test_modeled_thread_is_a_single_group_replayed_as_a_smooth_shaft(self):
        shaft = Feature.create('Stock', 'primitive', {'type': 'cylinder', 'dimensions': [4., 6.]})
        graph = FeatureGraph([shaft])
        part = graph.latest_solid
        side, = _faces(part, lambda f: f.geom_type == G.CYLINDER)
        ref = make_reference(shaft.id, part, 'face', side, graph.body_names[shaft.id], body_frame=True)
        thread = Feature.create('Thread', 'thread', {
            'faces': [{'kind': 'face', 'reference': ref}], 'pitch': 1.5, 'depth': .4, 'modeled': True,
        }, shaft.id)
        graph = graph.inserting(1, [thread])
        part = graph.latest_solid
        seed = _faces(part, lambda f: f.geom_type == G.BSPLINE)[0]
        group = feature_face_group(graph, part, (seed,))
        self.assertGreater(len(group), 3)
        result = self.check_edit(graph, group, 96 * math.pi)
        self.assertEqual(len(result.faces()), 3)

    def test_disjoint_bodies_and_wrong_seeds(self):
        part = cad.Part([(self.box + cad.Box(6, 4, 5).translate((0, 0, 4))).solid(),
                         self.box.translate((70, 0, 0)).solid()])
        seed, = _faces(part, lambda f: f.bounding_box().min.Z > 6)
        self.assertEqual(len(feature_face_group(None, part, (seed,))), 5)
        for invalid in [(), (True,), (-1,), (len(part.faces()),)]:
            with self.assertRaises(ValueError):
                feature_face_group(None, part, invalid)

    def test_removing_a_subdivision_preserves_stock_and_the_other_seam(self):
        from test_round_face_modifications import _native_band, _round_partitions
        from test_zz_advanced_seam_heal import split_torus

        for kind in (G.CYLINDER, G.CONE, G.SPHERE, G.TORUS):
            with self.subTest(kind=kind):
                stock = (split_torus() if kind == G.TORUS else
                         _round_partitions(_native_band(kind), kind, (-2., 1.5))[0])
                graph = _frozen(stock)
                part = graph.latest_solid
                pick = min(_faces(part, lambda f: f.geom_type == kind),
                           key=lambda i: part.faces()[i].center().Z)
                edit = prepare_face_delete(graph, part, (pick,))
                self.assertTrue(edit.features[-1].parameters['heal_partitions'])
                for state in (edit, FeatureGraph.from_data(edit.to_data())):
                    self.assertFalse(state.blocked)
                    self.assertEqual(len(state.latest_solid.faces()), len(part.faces()) - 1)
                    self.assertAlmostEqual(state.latest_solid.volume, part.volume, places=5)

    def test_right_hand_bore_with_crest_at_the_seam_is_editable(self):
        from UI.model.solid_details import thread_face

        stock = cad.Solid.make_box(30., 18., 6.).translate((-15., -9., 0.))
        for x in (-7., 7.):
            stock, = stock.cut(cad.Solid.make_cylinder(3., 6.).translate((x, 0., 0.))).solids()
        wall = next(f for f in stock.faces() if f.geom_type == G.CYLINDER and f.center().X < 0.)
        threaded = thread_face(stock, wall, 1.5, .4)
        self.assertTrue(threaded.is_manifold)
        graph = _frozen(threaded)
        part = graph.latest_solid
        seed = _faces(part, lambda f: f.geom_type == G.BSPLINE)[0]
        group = feature_face_group(graph, part, (seed,))
        self.assertGreater(len(group), 3)
        result = self.check_edit(graph, group, stock.volume)
        for x in (-7., 7.):
            self.assertFalse(result.is_inside((x, 0., 3.)))
