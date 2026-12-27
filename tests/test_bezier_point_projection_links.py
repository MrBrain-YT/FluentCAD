"""Typed native Bézier point projection in project history and the Russian command."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM, point_projection_supports
from UI.model.bezier_surface import BEZIER_SURFACE_KIND
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_bezier_point_projection, make_spherical_point_projection,
    rebuild_surface_projection, same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_bezier_point_projection import (
    BEZIER_DATUM_POINT_CLOSEST, BEZIER_NAMED_POINT_CLOSEST, BEZIER_POINT_ARCHIVE,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_projection_support import valid_surface_support_reference
from UI.model.sketch_round_point_recipe import BEZIER_POINT_RECIPE
from UI.model.sketch_spherical_point_projection import SPHERICAL_DATUM_POINT_CLOSEST
from UI.model.snapshot import load_snapshot, save_snapshot
import test_cylindrical_point_projection_panel as repair_fixture
import test_sketch_directed_point_panel as panel_fixture
from test_sketch_planar_datum_projection import point_params
from test_spherical_sector_point_links import design as sector_design, project


def surface_args(factor=1.):
    return {'origin': [0., 0., 0.], 'span': [12., 9.],
            'heights': [factor*(1.3*i*(i-1)/6.+.6*i*j/9.-.5*j*(j-1)/6.)
                        for j in range(4) for i in range(4)]}


def native_point(u, v, factor=1.):
    p = cad.Vector(12.*u, 9.*v, factor*(1.3*u*u+.6*u*v-.5*v*v))
    du = cad.Vector(12., 0., factor*(2.6*u+.6*v))
    dv = cad.Vector(0., 9., factor*(.6*u-v))
    return p, du, dv, du.cross(dv).normalized()


def normal_source(u, v, offset=1.1, factor=1.):
    point, _, _, normal = native_point(u, v, factor)
    return point + normal*offset


def edge_source():
    point, du, dv, normal = native_point(.6, 1.)
    tangent = (dv-du.normalized()*dv.dot(du.normalized())).normalized()
    return point+normal*.6+tangent*.8


def design():
    graph, _, sphere, _, named, datum, spare, receiver = sector_design()
    patch = Feature.create('Проверочная поверхность Безье', BEZIER_SURFACE_KIND, surface_args())
    graph = graph.inserting(len(graph.features) - 1, [patch])
    graph.edit(datum.id, parameters=point_params(*normal_source(.37, .62)))
    graph.edit(spare.id, parameters=point_params(*edge_source()))
    return graph, patch, sphere, named, datum, spare, receiver


def bezier_projection(graph, source, target, **settings):
    return make_bezier_point_projection(source.id, graph.results[source.id], target.id, graph.results[target.id],
                                        0, graph.body_names.get(target.id), **settings)


class BezierPointProjectionLinksTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual)-cad.Vector(expect)).length, 2.e-8)

    def test_exact_independent_support_rebuilds_when_source_and_native_poles_change(self):
        graph, patch, _, named, datum, _, receiver = design()
        first, a = bezier_projection(graph, datum, patch)
        second, b = bezier_projection(graph, named, patch, point_name='mark')
        self.assertEqual((first['kind'], first['direction_mode']), ('datum_point', BEZIER_DATUM_POINT_CLOSEST))
        self.assertEqual((second['kind'], second['direction_mode']), ('sketch_point', BEZIER_NAMED_POINT_CLOSEST))
        self.assertTrue(valid_surface_support_reference(first['target_face']))
        self.assertEqual(first['target_face']['geometry'], 'BEZIER')
        self.assertFalse(a.edges or b.edges)
        self.assert_point(a.points[0], native_point(.37, .62)[0])
        src = cad.Vector(7., 4., 7.)
        self.assertAlmostEqual((src-b.points[0]).length, graph.results[patch.id].face.distance_to(cad.Vertex(*src)))
        self.assertFalse(same_surface_projection(first, second))
        with self.assertRaisesRegex(ValueError, 'stable Bézier face'):
            validate_surface_projection({**first, 'direction_mode': BEZIER_NAMED_POINT_CLOSEST})
        with self.assertRaisesRegex(ValueError, 'Unexpected fields'):
            validate_surface_projection({**first, 'vector': [0, 0, -1]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [first, second]})
        self.assertTrue({patch.id, named.id, datum.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        graph.edit(datum.id, parameters=point_params(*normal_source(.73, .24, -.8)))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], native_point(.73, .24)[0])
        graph.edit(patch.id, parameters=surface_args(.7))
        graph.edit(datum.id, parameters=point_params(*normal_source(.59, .66, 1.4, .7)))
        self.assertFalse(lost_projections(graph, receiver.id))
        changed = graph.feature_step(receiver.id).parameters['links'][0]
        self.assertEqual(changed['target_face'], first['target_face'])
        self.assert_point(graph.results[receiver.id].linked_points[0], native_point(.59, .66, .7)[0])

    def test_uncertified_source_keeps_last_point_and_explicit_repair_rejects_another_surface_recipe(self):
        graph, patch, sphere, _, datum, spare, receiver = design()
        link, _ = bezier_projection(graph, datum, patch)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(4., 5., 500.))
        issue, = lost_projections(graph, receiver.id)
        self.assertIn('certify a unique nearest point', issue.issue)
        self.assertTrue(issue.can_relink)
        self.assert_point(graph.results[receiver.id].linked_points[0], native_point(.37, .62)[0])
        initial = graph.to_data()
        wrong, geom = project(graph, spare, sphere, make_spherical_point_projection, link_id=link['id'])
        tampered = {**link, 'target_face': wrong['target_face']}
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'full nonrational Bézier face'):
            rebuild_surface_projection(tampered, graph.results[spare.id], graph.results[sphere.id], graph.body_names[sphere.id])
        with self.assertRaisesRegex(ValueError, 'original surface projection direction and mode'):
            relink_lost_projection(graph, receiver.id, link['id'], wrong, geom)
        replacement, preview = bezier_projection(graph, spare, patch, link_id=link['id'])
        fixed = relink_lost_projection(graph, receiver.id, link['id'], replacement, preview)
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assert_point(fixed.results[receiver.id].linked_points[0], native_point(.6, 1.)[0])
        self.assertEqual(graph.to_data(), initial)

    def test_v776_mixed_archive_reopens_exact_stale_and_live_brep_and_rejects_downgrade(self):
        graph, patch, sphere, _, datum, spare, receiver = design()
        link, _ = bezier_projection(graph, datum, patch)
        periodic, geom = project(graph, spare, sphere, make_spherical_point_projection)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link, periodic]})
        graph.edit(datum.id, parameters=point_params(4., 5., 500.))
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Exact Bézier corner.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assertEqual([link['direction_mode'] for link in opened.feature_step(receiver.id).parameters['links']],
                             [BEZIER_DATUM_POINT_CLOSEST, SPHERICAL_DATUM_POINT_CLOSEST])
            self.assertIn('certify a unique nearest point', lost_projections(opened, receiver.id)[0].issue)
            self.assert_point(opened.results[receiver.id].linked_points[0], native_point(.37, .62)[0])
            self.assert_point(opened.results[receiver.id].linked_points[1], geom.points[0])
            opened.edit(datum.id, parameters=point_params(*edge_source()))
            self.assertFalse(lost_projections(opened, receiver.id))
            self.assert_point(opened.results[receiver.id].linked_points[0], native_point(.6, 1.)[0])
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], BEZIER_POINT_ARCHIVE)
                        manifest['version'] = BEZIER_POINT_ARCHIVE-1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old)

    def test_russian_panel_reviews_exact_independent_patch_vector_guard_and_undo(self):
        graph, patch, _, _, datum, _, receiver = design()
        baseline = graph.to_data()
        candidates = point_projection_supports(graph, receiver.id, kinds=('BEZIER',), round_recipe=BEZIER_POINT_RECIPE)
        self.assertEqual(candidates, {patch.id: (patch.name, (0,))})
        panel, manager = panel_fixture.DirectedPointPanelTest.open(self, graph, receiver)
        panel_fixture.DirectedPointPanelTest.choose(self, panel, datum, DATUM_PICK_ITEM, patch, 0)
        self.assertIn('Грань Безье', panel.face.currentText())
        self.assertIn('Ближайшая точка на грани Безье', panel.message.text())
        self.assert_point(panel.session.review[3], native_point(.37, .62)[0])
        self.assertTrue(all(not actor.GetPickable() for actor in panel.session.markers))
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('вдоль вектора нужна плоская грань', panel.message.text())
        self.assertFalse(panel.session.markers)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph
        link, = applied.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], BEZIER_DATUM_POINT_CLOSEST)
        self.assert_point(applied.results[receiver.id].linked_points[0], native_point(.37, .62)[0])
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager._restore_constraint_change())

    def test_russian_repair_offers_same_native_family_and_refuses_uncertified_preview(self):
        graph, patch, sphere, _, datum, spare, receiver = design()
        original, _ = bezier_projection(graph, datum, patch)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [original]})
        graph.edit(datum.id, parameters=point_params(4., 5., 500.))
        baseline = graph.to_data()
        owner, manager = repair_fixture.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        self.assertEqual(panel.target.findData(sphere.id), -1)
        self.assertIn('Сохранённая точка:', panel.saved.text())
        repair_fixture.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, patch.id, 0)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('Не удалось подтвердить единственную ближайшую точку', panel.message.text())
        repair_fixture.CylindricalPointPanelTest.choose(self, panel, spare.id, DATUM_PICK_ITEM, patch.id, 0)
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        fixed = manager.history_edit_graph
        link, = fixed.feature_step(receiver.id).parameters['links']
        self.assertEqual((link['id'], link['source_id']), (original['id'], spare.id))
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assert_point(fixed.results[receiver.id].linked_points[0], native_point(.6, 1.)[0])
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
