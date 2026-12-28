"""Linked torus points keep their exact recipe and native trim family."""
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
    SurfaceProjectionReferenceLost, make_toroidal_point_projection, rebuild_surface_projection,
    same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_rational_ray_recipes import TOROIDAL_RAY_RECIPE
from UI.model.sketch_round_point_recipe import TOROIDAL_POINT_RECIPE
from UI.model.sketch_toroidal_point_projection import (
    TOROIDAL_DATUM_POINT_CLOSEST, TOROIDAL_NAMED_POINT_CLOSEST, TOROIDAL_POINT_ARCHIVE,
    TOROIDAL_POINT_REGION,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylindrical_point_projection_links import design as point_design
import test_sketch_directed_point_panel as panel_fixture
from test_sketch_planar_datum_projection import point_params
from test_sketch_toroidal_point_projection import R, r, torus_point
from test_zz_sweep_native_guides import frozen
from test_zz_toroidal_surface_tools import side_index, torus


def target_point(radius, u, v):
    return torus_point(radius, u, v, cad.Plane.XY)


def design():
    graph, stock, named, datum, receiver, _ = point_design()
    ring = frozen('Whole ring', torus(major=R, minor=r))
    sweep = frozen('Bounded sweep', torus(major=R, minor=r, sweep=130.))
    tube = frozen('Bounded tube', torus(major=R, minor=r, start=-45., end=75.))
    sector = frozen('Bounded sweep and tube', torus(major=R, minor=r, start=-45., end=75., sweep=130.))
    alternate = Feature.create('Alternative datum', 'datum_point', point_params(*target_point(5., 35., 45.)))
    graph = graph.inserting(len(graph.features) - 1, [ring, sweep, tube, sector, alternate])
    graph.edit(datum.id, parameters=point_params(*target_point(5., 60., 26.)))
    return graph, (ring, sweep, tube, sector), stock, named, datum, alternate, receiver


def support(graph, target):
    result = graph.results[target.id]
    return target.id, result, side_index(result), graph.body_names[target.id]


def project(graph, source, target, **settings):
    return make_toroidal_point_projection(source.id, graph.results[source.id], *support(graph, target), **settings)


def exact_meridian_foot(source, u):
    radial = target_point(0., u, 0.).normalized()
    center = radial*R
    plane_normal = cad.Vector(0., 0., 1.).cross(radial).normalized()
    radial_source = source-center
    meridian = radial_source-plane_normal*radial_source.dot(plane_normal)
    return center+meridian.normalized()*r


class ToroidalPointProjectionLinksTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual)-cad.Vector(expect)).length, 2.e-8)

    def test_graph_authors_all_four_families_and_keeps_source_point_separate_from_curve_paths(self):
        graph, targets, _, named, datum, _, receiver = design()
        links = []
        for target, family in zip(targets, ('full-ring', 'incomplete-sweep', 'incomplete-tube', 'bounded-both'), strict=True):
            with self.subTest(family=family):
                link, preview = project(graph, datum, target)
                self.assertEqual((link['kind'], link['direction_mode']), ('datum_point', TOROIDAL_DATUM_POINT_CLOSEST))
                self.assertEqual(link[TOROIDAL_POINT_REGION], family)
                self.assertTrue(link['target_face']['body_frame'])
                self.assertEqual(link['target_face']['version'], 3)
                self.assertFalse(preview.edges)
                self.assert_point(preview.points[0], target_point(r, 60., 26.))
                links.append(link)
        named_link, named_preview = project(graph, named, targets[0], point_name='mark')
        self.assertEqual((named_link['kind'], named_link['direction_mode']), ('sketch_point', TOROIDAL_NAMED_POINT_CLOSEST))
        self.assert_point(named_preview.points[0], exact_meridian_foot(cad.Vector(7., 4., 7.), math.degrees(math.atan2(4., 7.))))
        self.assertFalse(same_surface_projection(links[0], {**links[0], TOROIDAL_POINT_REGION: 'bounded-both'}))
        for bad in (None, '', ['full-ring'], 'full-tube'):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'valid fixed trim family'):
                validate_surface_projection({**links[0], TOROIDAL_POINT_REGION: bad})
        with self.assertRaisesRegex(ValueError, 'valid fixed trim family'):
            validate_surface_projection({key: value for key, value in links[0].items() if key != TOROIDAL_POINT_REGION})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [*links, named_link]})
        source = target_point(5., 146., 30.)
        graph.edit(datum.id, parameters=point_params(*source))
        self.assertFalse(lost_projections(graph, receiver.id))
        for i in (0, 2):
            self.assert_point(graph.results[receiver.id].linked_points[i], target_point(r, 146., 30.))
        for i in (1, 3):
            self.assert_point(graph.results[receiver.id].linked_points[i], exact_meridian_foot(source, 130.))

    def test_tie_preserves_last_good_and_same_geometry_enum_cannot_relink_a_different_family(self):
        graph, targets, _, _, datum, alternate, receiver = design()
        bounded = targets[3]
        link, _ = project(graph, datum, bounded)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(*target_point(5., 245., 25.)))
        issue, = lost_projections(graph, receiver.id)
        self.assertIn('two toroidal azimuth boundaries', issue.issue)
        self.assertTrue(issue.can_relink)
        self.assert_point(graph.results[receiver.id].linked_points[0], target_point(r, 60., 26.))
        baseline = graph.to_data()
        for other in targets[:3]:
            wrong, preview = project(graph, alternate, other, link_id=link['id'])
            self.assertEqual(wrong['direction_mode'], link['direction_mode'])
            with self.assertRaisesRegex(ValueError, 'original toroidal trim family'):
                relink_lost_projection(graph, receiver.id, link['id'], wrong, preview)
            bad = {**link, 'target_face': wrong['target_face']}
            with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'original trim family'):
                rebuild_surface_projection(bad, graph.results[alternate.id], graph.results[other.id],
                                           graph.body_names[other.id])
        replacement, preview = project(graph, alternate, bounded, link_id=link['id'])
        fixed = relink_lost_projection(graph, receiver.id, link['id'], replacement, preview)
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assert_point(fixed.results[receiver.id].linked_points[0], target_point(r, 35., 45.))
        self.assertEqual(graph.to_data(), baseline)

    def test_774_archive_restores_family_and_rejects_deliberate_downgrade(self):
        graph, targets, _, _, datum, _, receiver = design()
        link, _ = project(graph, datum, targets[3])
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(*target_point(5., 245., 25.)))
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Toroidal reference.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assert_point(opened.results[receiver.id].linked_points[0], target_point(r, 60., 26.))
            self.assertIn('two toroidal azimuth boundaries', lost_projections(opened, receiver.id)[0].issue)
            moved = target_point(5., 146., 30.)
            opened.edit(datum.id, parameters=point_params(*moved))
            self.assertFalse(lost_projections(opened, receiver.id))
            self.assert_point(opened.results[receiver.id].linked_points[0], exact_meridian_foot(moved, 130.))
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], TOROIDAL_POINT_ARCHIVE)
                        manifest['version'] = TOROIDAL_POINT_ARCHIVE - 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old)

    def test_russian_panel_exposes_toroidal_point_preview_and_trim_filtered_repair(self):
        graph, targets, stock, _, datum, _, receiver = design()
        bounded = targets[3]
        baseline = graph.to_data()
        for family, target in zip(('full-ring', 'incomplete-sweep', 'incomplete-tube', 'bounded-both'), targets, strict=True):
            selected = point_projection_supports(graph, receiver.id, kinds=('TORUS',),
                                                 round_recipe=TOROIDAL_POINT_RECIPE, torus_region=family)
            self.assertEqual(set(selected), {target.id})
            self.assertEqual(selected[target.id][1], (support(graph, target)[2],))
            self.assertNotIn(stock.id, selected)
        panel, manager = panel_fixture.DirectedPointPanelTest.open(self, graph, receiver)
        panel_fixture.DirectedPointPanelTest.choose(self, panel, datum, DATUM_PICK_ITEM, bounded, support(graph, bounded)[2])
        self.assertIn('Тороидальная грань', panel.face.currentText())
        self.assertIn('Ближайшая точка на торе', panel.message.text())
        self.assert_point(panel.session.review[3], target_point(r, 60., 26.))
        self.assertTrue(all(not actor.GetPickable() for actor in panel.session.markers))
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('Луч не пересекает сохранённую часть тора', panel.message.text())
        self.assertFalse(panel.session.markers)
        expected = target_point(r, 60., 26.)
        origin = target_point(5., 60., 26.)
        for axis, component in zip('XYZ', expected-origin, strict=True):
            panel.direction.components[axis].setText(format(component, '.16g'))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assert_point(panel.session.review[3], expected)
        recipe = panel.session.review[1]
        self.assertEqual(recipe['direction_mode'], TOROIDAL_RAY_RECIPE.mode(trimmed=True, named=False, axis=False))
        self.assertEqual(recipe[TOROIDAL_POINT_REGION], 'bounded-both')
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph
        link, = applied.feature_step(receiver.id).parameters['links']
        self.assertEqual((link['direction_mode'], link[TOROIDAL_POINT_REGION]),
                         (TOROIDAL_DATUM_POINT_CLOSEST, 'bounded-both'))
        self.assert_point(applied.results[receiver.id].linked_points[0], target_point(r, 60., 26.))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager._restore_constraint_change())
