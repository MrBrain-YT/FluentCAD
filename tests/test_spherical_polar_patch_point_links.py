"""One-pole spherical projection uses its own live recipe, archive and UI label."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM, point_projection_supports
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_spherical_polar_patch_point_projection,
    rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.sketch_round_point_recipe import SPHERICAL_POLAR_PATCH_POINT_RECIPE
from UI.model.sketch_spherical_patch_point import SPHERICAL_PATCH_DATUM_POINT_CLOSEST
from UI.model.sketch_spherical_polar_patch_point import (
    SPHERICAL_POLAR_PATCH_DATUM_POINT_CLOSEST, SPHERICAL_POLAR_PATCH_NAMED_POINT_CLOSEST,
    SPHERICAL_POLAR_PATCH_POINT_ARCHIVE,
)
from UI.model.sketch_spherical_sector_point import SPHERICAL_SECTOR_NAMED_POINT_CLOSEST
from UI.model.snapshot import load_snapshot, save_snapshot
import test_sketch_directed_point_panel as panel_fixture
from test_sketch_planar_datum_projection import point_params
from test_spherical_patch_point_links import design as patch_design, patch_projection, point
from test_spherical_sector_point_links import project, support
from test_zz_sweep_native_guides import frozen


def design():
    graph, patch, sector, complete, old_cap, named, datum, spare, receiver, tilted = patch_design()
    polar = frozen('One exact pole and two meridians', cad.Solid.make_sphere(13., cad.Plane.XY, -35., 90., 80.))
    graph = graph.inserting(len(graph.features) - 1, [polar])
    graph.edit(datum.id, parameters=point_params(*point(18., 220., 25.)))
    return graph, polar, patch, sector, complete, old_cap, named, datum, spare, receiver, tilted


def polar_projection(graph, source, target, **settings):
    return project(graph, source, target, make_spherical_polar_patch_point_projection, **settings)


class SphericalPolarPatchPointLinksTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual) - cad.Vector(expect)).length, 2.e-8)

    def test_named_and_datum_links_replay_corner_and_unique_pole_without_reclassifying_ties(self):
        graph, polar, patch, sector, complete, _, named, datum, _, receiver, _ = design()
        first, a = polar_projection(graph, named, polar, point_name='mark')
        second, b = polar_projection(graph, datum, polar)
        self.assertEqual((first['kind'], first['direction_mode']), ('sketch_point', SPHERICAL_POLAR_PATCH_NAMED_POINT_CLOSEST))
        self.assertEqual((second['kind'], second['direction_mode']), ('datum_point', SPHERICAL_POLAR_PATCH_DATUM_POINT_CLOSEST))
        self.assertEqual((first['target_face']['version'], second['target_face']['version']), (3, 3))
        self.assertFalse(a.edges or b.edges)
        north = cad.Vector(0., 0., 13.)
        self.assert_point(a.points[0], cad.Vector(7., 4., 7.).normalized()*13.)
        self.assert_point(b.points[0], north)
        with self.assertRaisesRegex(ValueError, 'stable polar spherical patch'):
            validate_surface_projection({**first, 'direction_mode': SPHERICAL_POLAR_PATCH_DATUM_POINT_CLOSEST})
        for wrong in (patch, sector, complete):
            with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'one pole'):
                polar_projection(graph, datum, wrong)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [first, second]})
        graph.edit(datum.id, parameters=point_params(*point(18., 220., 0.)))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[1], north)
        graph.edit(datum.id, parameters=point_params(*point(18., 102., -60.)))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[1], point(13., 80., -35.))

    def test_lost_polar_point_cannot_relink_to_four_sided_domain_but_repairs_and_redefines(self):
        graph, polar, patch, _, _, _, _, datum, spare, receiver, tilted = design()
        link, _ = polar_projection(graph, datum, polar)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(*point(18., 220., -70.)))
        issue, = lost_projections(graph, receiver.id)
        self.assertIn('along a latitude', issue.issue)
        self.assertTrue(issue.can_relink)
        self.assert_point(graph.results[receiver.id].linked_points[0], (0., 0., 13.))
        with self.assertRaisesRegex(ValueError, 'Restore the live spherical-face point projection'):
            redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        wrong, geom = patch_projection(graph, spare, patch, link_id=link['id'])
        with self.assertRaisesRegex(ValueError, 'original surface projection direction and mode'):
            relink_lost_projection(graph, receiver.id, link['id'], wrong, geom)
        tampered = {**link, 'target_face': wrong['target_face']}
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'one pole'):
            rebuild_surface_projection(tampered, graph.results[datum.id], graph.results[patch.id], graph.body_names[patch.id])
        replacement, geom = polar_projection(graph, spare, polar, link_id=link['id'])
        fixed = relink_lost_projection(graph, receiver.id, link['id'], replacement, geom)
        self.assertFalse(lost_projections(fixed, receiver.id))
        plan = redefine_sketch_plane(fixed, receiver.id, tilted.id, allow_reorient=True)
        self.assertEqual(plan.fixed_spherical_projection_points, (link['id'],))
        self.assert_point(plan.graph.results[receiver.id].linked_points[0], point(13., 25., -35.))
        self.assertTrue(lost_projections(graph, receiver.id))

    def test_three_trim_families_archive_in_original_order_and_recover_exact_polar_cache(self):
        graph, polar, patch, sector, _, _, named, datum, spare, receiver, _ = design()
        wedge, a = project(graph, named, sector, point_name='mark')
        polar_link, _ = polar_projection(graph, datum, polar)
        rectangle, c = patch_projection(graph, spare, patch)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [wedge, polar_link, rectangle]})
        graph.edit(datum.id, parameters=point_params(*point(18., 220., -70.)))
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Polar mixed.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assertEqual([link['direction_mode'] for link in opened.feature_step(receiver.id).parameters['links']],
                             [SPHERICAL_SECTOR_NAMED_POINT_CLOSEST, SPHERICAL_POLAR_PATCH_DATUM_POINT_CLOSEST,
                              SPHERICAL_PATCH_DATUM_POINT_CLOSEST])
            for result, oracle in zip(opened.results[receiver.id].linked_points,
                                      (a.points[0], cad.Vector(0., 0., 13.), c.points[0]), strict=True):
                self.assert_point(result, oracle)
            self.assertIn('along a latitude', lost_projections(opened, receiver.id)[0].issue)
            opened.edit(datum.id, parameters=point_params(*point(18., 102., -60.)))
            self.assertFalse(lost_projections(opened, receiver.id))
            self.assert_point(opened.results[receiver.id].linked_points[1], point(13., 80., -35.))
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], SPHERICAL_POLAR_PATCH_POINT_ARCHIVE)
                        manifest['version'] = SPHERICAL_POLAR_PATCH_POINT_ARCHIVE - 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old)

    def test_russian_panel_previews_only_one_pole_and_recipe_catalog_excludes_other_families(self):
        graph, polar, _, _, _, old_cap, _, datum, _, receiver, _ = design()
        baseline = graph.to_data()
        choices = point_projection_supports(graph, receiver.id, kinds=('SPHERE',),
                                            round_recipe=SPHERICAL_POLAR_PATCH_POINT_RECIPE)
        self.assertEqual(set(choices), {polar.id, old_cap.id})
        panel, manager = panel_fixture.DirectedPointPanelTest.open(self, graph, receiver)
        panel_fixture.DirectedPointPanelTest.choose(self, panel, datum, DATUM_PICK_ITEM, polar, support(graph, polar)[2])
        self.assertIn('Сферическая грань с одним полюсом', panel.face.currentText())
        self.assertIn('Ближайшая точка на сферической грани с полюсом', panel.message.text())
        self.assert_point(panel.session.review[3], (0., 0., 13.))
        self.assertTrue(panel.session.markers)
        self.assertTrue(all(not actor.GetPickable() for actor in panel.session.markers))
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(panel.session.markers)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph
        link, = applied.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], SPHERICAL_POLAR_PATCH_DATUM_POINT_CLOSEST)
        self.assert_point(applied.results[receiver.id].linked_points[0], (0., 0., 13.))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager._restore_constraint_change())
