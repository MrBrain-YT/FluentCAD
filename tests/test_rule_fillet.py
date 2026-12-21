"""Model-level Rules re-derive true input B-rep edges from persistent faces."""
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.rule_fillet import rule_fillet_edges
from UI.model.surface_operations import fillet_edge_groups


class RuleFilletTest(unittest.TestCase):
    def setUp(self):
        self.body = cad.Box(10, 8, 6)
        self.top = self.face('Z', 1)
        self.bottom = self.face('Z', -1)
        self.front = self.face('Y', 1)

    def face(self, axis, sign):
        return next(i for i, face in enumerate(self.body.faces()) if sign * getattr(face.normal_at(), axis) > .9)

    def test_all_edges_is_union_and_between_faces_is_intersection(self):
        all_top = set(rule_fillet_edges(self.body, 'all', (self.top,)))
        all_front = set(rule_fillet_edges(self.body, 'all', (self.front,)))
        self.assertEqual(len(all_top), 4)
        self.assertEqual(len(all_front), 4)
        self.assertEqual(set(rule_fillet_edges(self.body, 'all', (self.top, self.front))), all_top | all_front)
        shared = rule_fillet_edges(self.body, 'between', (self.top,), (self.front,))
        self.assertEqual(set(shared), all_top & all_front)
        self.assertEqual(len(shared), 1)
        self.assertLess(fillet_edge_groups(self.body, [(shared, 1., None)]).volume, self.body.volume)

    def test_cylindrical_wall_rule_ignores_periodic_seam(self):
        solid = cad.Cylinder(4., 7.)
        wall = next(i for i, face in enumerate(solid.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        edges = rule_fillet_edges(solid, 'all', (wall,))
        self.assertEqual(len(edges), 2)
        self.assertTrue(all(solid.edges()[edge].geom_type == cad.GeomType.CIRCLE for edge in edges))
        self.assertLess(fillet_edge_groups(solid, [(edges, .65, None)]).volume, solid.volume)

    def test_rule_does_not_guess_at_disconnected_faces(self):
        with self.assertRaisesRegex(ValueError, 'share'):
            rule_fillet_edges(self.body, 'between', (self.top,), (self.bottom,))
        with self.assertRaisesRegex(ValueError, 'different'):
            rule_fillet_edges(self.body, 'between', (self.top,), (self.top,))
        with self.assertRaisesRegex(ValueError, 'valid'):
            rule_fillet_edges(self.body, 'all', (100,))
        with self.assertRaisesRegex(ValueError, 'every set'):
            rule_fillet_edges(self.body, 'between', (self.top,))

    def test_parametric_rule_round_trip_and_failed_edit_are_transactional(self):
        model = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        graph = FeatureGraph([model])
        solid = graph.results[model.id]
        index = next(i for i, face in enumerate(solid.faces()) if face.normal_at().Z > .9)
        ref = make_reference(model.id, solid, 'face', index, graph.body_names[model.id])
        fillet = Feature.create('Top rounds', 'fillet',
                               {'rule_fillet': {'mode': 'all', 'first': [ref], 'second': []},
                                'radius': .8}, model.id)
        graph = FeatureGraph.from_data(FeatureGraph([model, fillet]).to_data())
        before = graph.to_data()
        self.assertLess(graph.results[fillet.id].volume, solid.volume)
        with self.assertRaises(RebuildError):
            graph.edit(fillet.id, parameters={**fillet.parameters, 'radius': 100})
        self.assertEqual(graph.to_data(), before)

    def test_rounds_and_fillets_choose_opposite_edges_of_native_blind_pocket(self):
        block = cad.Solid.make_box(20, 20, 10)
        tool = cad.Solid.make_cylinder(4, 6, plane=cad.Plane(origin=(10, 10, 5)))
        stock = block.cut(tool)
        wall = next(i for i, face in enumerate(stock.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        both = rule_fillet_edges(stock, 'all', (wall,))
        convex = rule_fillet_edges(stock, 'all', (wall,), edge_type='convex')
        concave = rule_fillet_edges(stock, 'all', (wall,), edge_type='concave')
        self.assertEqual(len(convex), 1)
        self.assertEqual(len(concave), 1)
        self.assertEqual(set(both), {*convex, *concave})
        self.assertAlmostEqual(stock.edges()[convex[0]].center().Z, 10)
        self.assertAlmostEqual(stock.edges()[concave[0]].center().Z, 5)
        self.assertLess(fillet_edge_groups(stock, [(convex, .5, None)], strict_scope=True).volume, stock.volume)
        self.assertGreater(fillet_edge_groups(stock, [(concave, .5, None)], strict_scope=True).volume, stock.volume)

    def test_convex_rule_fails_instead_of_silently_using_concave_edges(self):
        self.assertEqual(len(rule_fillet_edges(self.body, 'all', (self.top,), edge_type='convex')), 4)
        with self.assertRaisesRegex(ValueError, 'matching'):
            rule_fillet_edges(self.body, 'all', (self.top,), edge_type='concave')

    def test_strict_scope_does_not_modify_edges_outside_reviewed_selection(self):
        slot = cad.extrude(cad.SlotOverall(10, 4), amount=5)
        rim = [i for i, edge in enumerate(slot.edges()) if abs(edge.center().Z - 5) < 1e-8]
        with self.assertRaisesRegex(ValueError, 'outside'):
            fillet_edge_groups(slot, [(rim[:1], .45, None)], strict_scope=True)
        self.assertLess(fillet_edge_groups(slot, [(rim, .45, None)], strict_scope=True).volume, slot.volume)


class MixedRuleFilletTest(unittest.TestCase):
    def test_between_operation_faces_and_picked_support_rounds_one_rim(self):
        from tempfile import TemporaryDirectory
        from UI.model.feature_graph import feature_dependencies
        from UI.model.fillet_feature_selection import surviving_operation_faces
        from UI.model.rule_fillet import MIXED_RULE_FACES, resolve_rule_feature_sets
        from UI.model.snapshot import save_snapshot, load_snapshot
        from test_sheet_base_flange import archive_version

        stock = Feature.create('Stock','primitive',{'type':'box','dimensions':[16,16,9]})
        base = FeatureGraph([stock])
        body = base.results[stock.id]
        top = next(i for i, f in enumerate(body.faces()) if f.geom_type == cad.GeomType.PLANE and f.normal_at().Z > .9)
        hole = Feature.create('Blind hole','hole',{'diameter':5.,'depth':4.,'face':make_reference(
            stock.id,body,'face',top,base.body_names[stock.id])},stock.id)
        base = FeatureGraph([stock,hole])
        part = base.results[hole.id]
        top = max((i for i, f in enumerate(part.faces()) if f.geom_type == cad.GeomType.PLANE
                   and f.normal_at().Z > .9), key=lambda i: part.faces()[i].center().Z)
        produced = surviving_operation_faces(base,hole.id,part)
        live = resolve_rule_feature_sets(base,part,((hole.id,),()),direct=((),(top,)))
        self.assertEqual(live,(tuple(sorted(produced)),(top,)))
        edge, = rule_fillet_edges(part,'between',*live)
        self.assertEqual(part.edges()[edge].geom_type,cad.GeomType.CIRCLE)
        refs = lambda group: [make_reference(hole.id,part,'face',i,base.body_names[hole.id]) for i in group]
        rule = {'mode':'between','first':refs(live[0]),'second':refs(live[1]),
                MIXED_RULE_FACES:[[],refs((top,))],'operation_sets':[[hole.id],[]]}
        fillet = Feature.create('Mixed Rule','fillet',{'radius':.6,'rule_fillet':rule},hole.id)
        graph = FeatureGraph([stock,hole,fillet],previous=base)
        self.assertIn(hole.id,feature_dependencies(fillet))
        self.assertLess(graph.latest_solid.volume,part.volume)
        with TemporaryDirectory() as root:
            path = Path(root)/'mixed-rule.fcad'
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),279)
            self.assertAlmostEqual(load_snapshot(path,include_feature_graph=True)[-1].latest_solid.volume,
                                   graph.latest_solid.volume)
        before = graph.to_data()
        with self.assertRaises(RebuildError):
            graph.edit(fillet.id,parameters={'radius':.6,'rule_fillet':dict(rule,first=refs(live[0][:-1]))})
        self.assertEqual(graph.to_data(),before)
        with self.assertRaisesRegex(ValueError,'already belongs'):
            resolve_rule_feature_sets(base,part,((hole.id,),()),direct=((produced[0],),()))
