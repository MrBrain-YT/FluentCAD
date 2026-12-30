"""Closest points on mixed conic trim persist and relink without choosing a tie."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

import test_cylindrical_point_projection_panel as controls
from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.sketch_links import validate_sketch_links
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_planar_native_closest import PLANAR_NATIVE_CLOSEST_ARCHIVE, PLANAR_NATIVE_CLOSEST_REGION
from UI.model.sketch_planar_native_ray import PLANAR_NATIVE_RAY_REGION
from UI.model.snapshot import load_snapshot, save_snapshot
from test_native_planar_ray_support_repair import lost_design
from test_planar_native_ray_links import design, project, support_args
from test_sketch_planar_datum_projection import point_params


class NativePlanarClosestLinksTest(TestCase):
    def assert_hit(self, point, expected):
        self.assertLess((cad.Vector(point)-cad.Vector(expected)).length, 3.e-8)

    def test_unique_curve_foot_and_named_point_update_independently_but_tie_caches_last(self):
        graph, source, receiver, datum, _, target, _ = design()
        graph.edit(datum.id, parameters=point_params(1.2, 0.))
        first, _ = project(graph, datum, target, None)
        second, _ = project(graph, source, target, None)
        self.assertEqual(first[PLANAR_NATIVE_CLOSEST_REGION], second[PLANAR_NATIVE_CLOSEST_REGION])
        self.assertNotIn(PLANAR_NATIVE_RAY_REGION, first)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [first, second]})
        self.assert_hit(graph.results[receiver.id].linked_points[0], (1.75, 0., 0.))
        self.assert_hit(graph.results[receiver.id].linked_points[1], (-4., 0., 0.))
        graph.edit(target.id, parameters={'translation': [0., 0., .6]})
        self.assert_hit(graph.results[receiver.id].linked_points[0], (1.75, 0., .6))
        graph.edit(datum.id, parameters=point_params(1., 0.))
        row, = lost_projections(graph, receiver.id)
        self.assertEqual(row.identifier, first['id'])
        self.assertIn('more than one nearest point', row.issue)
        self.assertTrue(row.can_relink)
        self.assertIsNone(row.missing_direction)
        self.assert_hit(graph.results[receiver.id].linked_points[0], (1.75, 0., .6))
        self.assert_hit(graph.results[receiver.id].linked_points[1], (-4., 0., .6))
        graph.edit(datum.id, parameters=point_params(.7, 0.))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_hit(graph.results[receiver.id].linked_points[0], (.25, 0., .6))

    def test_new_manifest_does_not_let_closest_and_directed_trim_records_coexist(self):
        graph, _, receiver, datum, _, target, _ = design()
        link, _ = project(graph, datum, target, None)
        directed, _ = project(graph, datum, target, (0., 0., -1.))
        manifests = (
            {**link, PLANAR_NATIVE_RAY_REGION: directed[PLANAR_NATIVE_RAY_REGION]},
            {**directed, PLANAR_NATIVE_CLOSEST_REGION: link[PLANAR_NATIVE_CLOSEST_REGION]},
            {**link, PLANAR_NATIVE_CLOSEST_REGION: {'outer': [['BSPLINE', True], ['LINE', False]], 'openings': []}},
        )
        for proposal in manifests:
            with self.subTest(mode=proposal['direction_mode']), self.assertRaises(ValueError):
                validate_sketch_links([proposal])
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link, directed]})
        with TemporaryDirectory() as folder:
            path, old = (Path(folder) / name for name in ('Ближайшая точка.fcad', 'Без v814.fcad'))
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(graph.to_data(), opened.to_data())
            with ZipFile(path) as original, ZipFile(old, 'w') as downgrade:
                for name in original.namelist():
                    data = original.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], PLANAR_NATIVE_CLOSEST_ARCHIVE)
                        manifest['version'] = 813
                        data = json.dumps(manifest)
                    downgrade.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old)

    def test_replacement_of_ambiguous_datum_rejects_wrong_trim_and_keeps_original_tie_until_apply(self):
        graph, receiver, datum, _, _, good, wrong, _, _ = lost_design()
        alternate = next(item for item in graph.features if item.kind == 'datum_point' and item.id != datum.id)
        graph.edit(receiver.id, parameters={'entities': [], 'links': []})
        graph.edit(datum.id, parameters=point_params(2., 0.))
        link, _ = project(graph, datum, good, None)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(-.5, 0.))
        graph.edit(alternate.id, parameters=point_params(3., 1.))
        before = graph.to_data()
        proposed, preview = project(graph, alternate, good, None)
        wrong_recipe, wrong_preview = project(graph, alternate, wrong, None)
        with self.assertRaisesRegex(ValueError, 'original planar point boundary type'):
            relink_lost_projection(graph, receiver.id, link['id'], {**wrong_recipe, 'id': link['id']}, wrong_preview)
        repaired = relink_lost_projection(graph, receiver.id, link['id'], {**proposed, 'id': link['id']}, preview)
        self.assertFalse(lost_projections(repaired, receiver.id))
        self.assert_hit(repaired.results[receiver.id].linked_points[0], (3., 1., 1.))
        self.assertEqual(graph.to_data(), before)
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel = owner.sketch_modifier_panel
        self.assertEqual(panel.target.findData(wrong.id), -1)
        self.assertTrue(panel.source.isEnabled())
        controls.CylindricalPointPanelTest.choose(self, panel, alternate.id, DATUM_PICK_ITEM, good.id,
                                                  support_args(graph, good)[2])
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        panel.apply_button.click()
        self.assertFalse(lost_projections(manager.history_edit_graph, receiver.id))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
