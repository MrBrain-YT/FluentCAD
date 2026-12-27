"""Bounded four-sided spherical point links retain exact graph and UI semantics."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM, point_projection_supports
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_spherical_patch_point_projection, make_spherical_point_projection,
    rebuild_surface_projection, same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.sketch_round_point_recipe import (
    SPHERICAL_PATCH_POINT_RECIPE, SPHERICAL_POINT_RECIPE, SPHERICAL_SECTOR_POINT_RECIPE,
)
from UI.model.sketch_spherical_patch_point import (
    SPHERICAL_PATCH_DATUM_POINT_CLOSEST, SPHERICAL_PATCH_NAMED_POINT_CLOSEST, SPHERICAL_PATCH_POINT_ARCHIVE,
)
from UI.model.sketch_spherical_point_projection import SPHERICAL_DATUM_POINT_CLOSEST
from UI.model.sketch_spherical_sector_point import SPHERICAL_SECTOR_NAMED_POINT_CLOSEST
from UI.model.snapshot import load_snapshot, save_snapshot
import test_sketch_directed_point_panel as panel_fixture
from test_sketch_planar_datum_projection import point_params
from test_sketch_spherical_point_projection import geographic
from test_spherical_sector_point_links import design as sector_design, project, support
from test_zz_sweep_native_guides import frozen


def point(radius, longitude, latitude):
    return geographic(cad.Plane.XY, radius, longitude, latitude)


def design():
    graph, sector, complete, cap, named, datum, spare, receiver = sector_design()
    patch = frozen('Two meridians and two latitudes', cad.Solid.make_sphere(13., cad.Plane.XY, -20., 38., 120.))
    tilted = Feature.create('Alternative sketch plane', 'datum_plane', {
        'origin': [7., -4., 3.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    graph = graph.inserting(len(graph.features) - 1, [patch, tilted])
    graph.edit(datum.id, parameters=point_params(*point(18., 140., 65.)))
    graph.edit(spare.id, parameters=point_params(*point(18., 25., -65.)))
    return graph, patch, sector, complete, cap, named, datum, spare, receiver, tilted


def patch_projection(graph, source, target, **settings):
    return project(graph, source, target, make_spherical_patch_point_projection, **settings)


class SphericalPatchPointLinksTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual) - cad.Vector(expect)).length, 2.e-8)

    def test_named_and_datum_links_rebuild_from_real_corners_without_mode_substitution(self):
        graph, patch, sector, complete, _, named, datum, _, receiver, _ = design()
        first, a = patch_projection(graph, named, patch, point_name='mark')
        second, b = patch_projection(graph, datum, patch)
        self.assertEqual((first['kind'], first['direction_mode']), ('sketch_point', SPHERICAL_PATCH_NAMED_POINT_CLOSEST))
        self.assertEqual((second['kind'], second['direction_mode']), ('datum_point', SPHERICAL_PATCH_DATUM_POINT_CLOSEST))
        self.assertEqual(first['target_face']['version'], 3)
        self.assertEqual(second['target_face']['version'], 3)
        self.assertFalse(a.edges or b.edges)
        self.assert_point(a.points[0], point(13., math.degrees(math.atan2(4., 7.)), 38.))
        self.assert_point(b.points[0], point(13., 120., 38.))
        with self.assertRaisesRegex(ValueError, 'stable spherical patch'):
            validate_surface_projection({**first, 'direction_mode': SPHERICAL_PATCH_DATUM_POINT_CLOSEST})
        for target in (sector, complete):
            with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'four open meridian'):
                patch_projection(graph, datum, target)
        self.assertFalse(same_surface_projection(second, {**second, 'direction_mode': SPHERICAL_DATUM_POINT_CLOSEST}))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [first, second]})
        graph.edit(datum.id, parameters=point_params(*point(18., 25., -65.)))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[1], point(13., 25., -20.))

    def test_saved_corner_is_retained_through_tie_then_explicitly_repaired_only_with_same_recipe(self):
        graph, patch, sector, _, _, _, datum, spare, receiver, tilted = design()
        link, _ = patch_projection(graph, datum, patch)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(*point(18., 240., 55.)))
        issue, = lost_projections(graph, receiver.id)
        self.assertTrue(issue.can_relink)
        self.assertIn('between the two meridians', issue.issue)
        self.assert_point(graph.results[receiver.id].linked_points[0], point(13., 120., 38.))
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spherical-face point projection'):
            redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        wrong, geom = project(graph, spare, sector, link_id=link['id'])
        tampered = {**link, 'target_face': wrong['target_face']}
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'four open meridian'):
            rebuild_surface_projection(tampered, graph.results[datum.id], graph.results[sector.id],
                                       graph.body_names[sector.id])
        with self.assertRaisesRegex(ValueError, 'original surface projection direction and mode'):
            relink_lost_projection(graph, receiver.id, link['id'], wrong, geom)
        replacement, preview = patch_projection(graph, spare, patch, link_id=link['id'])
        repaired = relink_lost_projection(graph, receiver.id, link['id'], replacement, preview)
        self.assertFalse(lost_projections(repaired, receiver.id))
        self.assert_point(repaired.results[receiver.id].linked_points[0], point(13., 25., -20.))
        self.assertEqual(graph.to_data(), baseline)
        redefined = redefine_sketch_plane(repaired, receiver.id, tilted.id, allow_reorient=True)
        self.assertEqual(redefined.fixed_spherical_projection_points, (link['id'],))
        self.assert_point(redefined.graph.results[receiver.id].linked_points[0], point(13., 25., -20.))

    def test_mixed_three_family_archive_has_exact_mode_and_retains_lost_patch_cache_on_reopen(self):
        graph, patch, sector, complete, _, named, datum, spare, receiver, _ = design()
        full, g0 = project(graph, spare, complete, make_spherical_point_projection)
        wedge, g1 = project(graph, named, sector, point_name='mark')
        partial, _ = patch_projection(graph, datum, patch)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [full, wedge, partial]})
        graph.edit(datum.id, parameters=point_params(*point(18., 240., 55.)))
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Spherical references.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assertEqual([link['direction_mode'] for link in opened.feature_step(receiver.id).parameters['links']],
                             [SPHERICAL_DATUM_POINT_CLOSEST, SPHERICAL_SECTOR_NAMED_POINT_CLOSEST,
                              SPHERICAL_PATCH_DATUM_POINT_CLOSEST])
            for actual, expected in zip(opened.results[receiver.id].linked_points,
                                        (g0.points[0], g1.points[0], point(13., 120., 38.)), strict=True):
                self.assert_point(actual, expected)
            self.assertIn('two meridians', lost_projections(opened, receiver.id)[0].issue)
            opened.edit(datum.id, parameters=point_params(*point(18., 25., -65.)))
            self.assertFalse(lost_projections(opened, receiver.id))
            self.assert_point(opened.results[receiver.id].linked_points[2], point(13., 25., -20.))
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], SPHERICAL_PATCH_POINT_ARCHIVE)
                        manifest['version'] = SPHERICAL_PATCH_POINT_ARCHIVE - 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(old)

    def test_russian_panel_distinguishes_all_three_native_spherical_domains(self):
        graph, patch, sector, complete, cap, _, datum, _, receiver, _ = design()
        for recipe, target in ((SPHERICAL_PATCH_POINT_RECIPE, patch),
                               (SPHERICAL_SECTOR_POINT_RECIPE, sector), (SPHERICAL_POINT_RECIPE, complete)):
            rows = point_projection_supports(graph, receiver.id, kinds=('SPHERE',), round_recipe=recipe)
            self.assertEqual(set(rows), {target.id})
            self.assertEqual(rows[target.id][1], (support(graph, target)[2],))
            self.assertNotIn(cap.id, rows)
        baseline = graph.to_data()
        panel, manager = panel_fixture.DirectedPointPanelTest.open(self, graph, receiver)
        panel_fixture.DirectedPointPanelTest.choose(self, panel, datum, DATUM_PICK_ITEM, patch, support(graph, patch)[2])
        self.assertIn('Сферическая грань с четырьмя границами', panel.face.currentText())
        self.assertIn('Ближайшая точка на ограниченной сферической грани', panel.message.text())
        self.assert_point(panel.session.review[3], point(13., 120., 38.))
        self.assertTrue(all(not actor.GetPickable() for actor in panel.session.markers))
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        graph = manager.history_edit_graph
        link, = graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], SPHERICAL_PATCH_DATUM_POINT_CLOSEST)
        self.assert_point(graph.results[receiver.id].linked_points[0], point(13., 120., 38.))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager._restore_constraint_change())
