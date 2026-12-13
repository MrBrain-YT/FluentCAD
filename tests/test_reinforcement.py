from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.reinforcement import scoped_reinforcement


class ReinforcementTest(unittest.TestCase):
    def test_rib_asymmetric_thickness_shifts_real_stock_along_sketch_normal(self):
        frame = cad.Plane.XY
        path = cad.Edge.make_line((0, 0), (0, 6))
        for wall, bounds in (('center', (-.5, .5)), ('side_1', (0., 1.)), ('side_2', (-1., 0.))):
            with self.subTest(wall=wall):
                result = scoped_reinforcement(None, [path], frame, 1., 3., method='rib',
                                              wall=wall, operation='new_body')
                box = result.shape.bounding_box()
                self.assertAlmostEqual(result.shape.volume, 18.)
                self.assertAlmostEqual(box.min.Z, bounds[0])
                self.assertAlmostEqual(box.max.Z, bounds[1])

    def test_web_one_sided_wall_does_not_change_distance_and_keeps_unreviewed_body(self):
        body = cad.Solid.make_box(10, 8, 4)
        other = body.translate((30, 0, 0))
        scene = cad.Part([other, body])
        frame = cad.Plane(origin=(0, 0, 4))
        path = cad.Edge.make_line((2, 4, 4), (6, 4, 4))
        result = scoped_reinforcement(scene, [path], frame, 1., 3., method='web', wall='side_1',
                                      target_index=1, root_radius=.25)
        self.assertEqual(result.origins, (0, 1))
        self.assertTrue(result.shape.solids()[0].is_same(scene.solids()[0]))
        self.assertGreater(result.shape.solids()[1].volume, 332.)
        self.assertAlmostEqual(result.shape.solids()[1].bounding_box().max.Z, 7.)
        self.assertEqual(result.target_index, 1)

    def test_web_to_next_respects_only_reviewed_target_and_reverse(self):
        high = cad.Solid.make_box(10, 8, 3, plane=cad.Plane(origin=(0, 0, 8)))
        low = cad.Solid.make_box(10, 8, 3)
        scene = cad.Part([high, low])
        frame = cad.Plane(origin=(0, 0, 5))
        path = cad.Edge.make_line((2, 4, 5), (7, 4, 5))
        result = scoped_reinforcement(scene, [path], frame, 1., 0., method='web', to_next=True,
                                      operation='new_body', reverse=True, target_index=1)
        added = result.shape.solids()[-1]
        self.assertAlmostEqual(added.bounding_box().min.Z, 3.)
        self.assertAlmostEqual(added.bounding_box().max.Z, 5.)
        self.assertAlmostEqual(added.volume, 10.)
        with self.assertRaisesRegex(ValueError, 'target body|extrusion direction'):
            scoped_reinforcement(scene, [path], frame, 1., 0., method='web', to_next=True,
                                 operation='new_body', reverse=True, target_index=0)


    def test_curved_rib_to_next_keeps_analytic_arc_and_stops_at_exact_planar_stock(self):
        target = cad.Solid.make_box(2, 8, 6, plane=cad.Plane(origin=(4, -1, -3)))
        path = cad.Edge.make_three_point_arc((0, 0), (-1, 3), (0, 6))
        result = scoped_reinforcement(cad.Part([target]), [path], cad.Plane.XY, 1., 0.,
                                      method='rib', operation='new_body', target_index=0, to_next=True)
        added = result.shape.solids()[-1]
        self.assertAlmostEqual(added.bounding_box().max.X, 4.)
        self.assertAlmostEqual(added.bounding_box().min.X, -1.)
        self.assertTrue(any(f.geom_type == cad.GeomType.CYLINDER for f in added.faces()))
        self.assertTrue(result.shape.solids()[0].is_same(target))

    def test_curved_rib_to_next_never_accepts_partial_coverage(self):
        target = cad.Solid.make_box(2, 3, 6, plane=cad.Plane(origin=(4, -1, -3)))
        path = cad.Edge.make_three_point_arc((0, 0), (-1, 3), (0, 6))
        with self.assertRaisesRegex(ValueError, 'full advancing profile'):
            scoped_reinforcement(cad.Part([target]), [path], cad.Plane.XY, 1., 0., method='rib',
                                 operation='new_body', target_index=0, to_next=True)

    def test_graph_history_reopens_scoped_expression_and_checks_v49(self):
        import json
        import tempfile
        import zipfile
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.legacy_conversion import encode_body
        from UI.model.sketch_projection_curves import sketch_curve_name
        from UI.model.snapshot import load_snapshot, save_snapshot

        body = cad.Solid.make_box(10, 8, 4)
        other = body.translate((30, 0, 0))
        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([other, body]))})
        frame = Feature.create('Profile plane', 'datum_plane', {'origin': [0, 0, 4]})
        line = {'type': 'line', 'points': ['A', 'B']}
        sketch = Feature.create('Web sketch', 'planar_sketch',
                                {'points': {'A': [2, 4], 'B': [6, 4]}, 'entities': [line]}, frame.id)
        prefix = FeatureGraph([stock, frame, sketch], {'wall_width': '1.2'})
        names = prefix.body_names[stock.id]
        web = Feature.create('Scoped Web', 'web', {
            'curves': [[sketch.id, sketch_curve_name(line, 0)]],
            'thickness': 'wall_width', 'depth': 3., 'operation': 'join', 'to_next': False,
            'reinforcement': {'wall': 'side_2', 'target': names[1], 'root_radius': .2},
        }, stock.id)
        graph = prefix.inserting(3, [web])
        self.assertEqual(graph.body_names[web.id], names)
        self.assertTrue(graph.latest_solid.solids()[0].is_same(prefix.latest_solid.solids()[0]))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'wall.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 49)
            *_, data = load_snapshot(path, include_feature_graph=True)
            reopened = data if isinstance(data, FeatureGraph) else FeatureGraph.from_data(data)
            self.assertAlmostEqual(reopened.latest_solid.volume, graph.latest_solid.volume)
            self.assertEqual(reopened.features[-1].parameters['thickness'], 'wall_width')
