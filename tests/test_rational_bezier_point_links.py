"""Typed weighted Bézier projection in the graph, saved files and Russian panel."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM, point_projection_supports
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_rational_bezier_point_projection,
    make_rectangular_rational_bezier_point_projection, rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_rational_bezier_point_projection import (
    RATIONAL_BEZIER_DATUM_POINT_CLOSEST, RATIONAL_BEZIER_NAMED_POINT_CLOSEST, RATIONAL_BEZIER_POINT_ARCHIVE,
    RECTANGULAR_RATIONAL_BEZIER_DATUM_POINT_CLOSEST, RECTANGULAR_RATIONAL_BEZIER_NAMED_POINT_CLOSEST,
    RECTANGULAR_RATIONAL_BEZIER_POINT_ARCHIVE,
)
from UI.model.sketch_round_point_recipe import (
    RATIONAL_BEZIER_POINT_RECIPE, RECTANGULAR_RATIONAL_BEZIER_POINT_RECIPE,
)
from UI.model.snapshot import load_snapshot, save_snapshot
import test_bezier_point_projection_links as polynomial
import test_cylindrical_point_projection_panel as controls
from test_rectangular_bezier_point_links import top_cap
from test_sketch_bezier_point_projection import make_face
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bezier_point_projection import native_d1, weighted


def stock(name, bounds):
    face = make_face(weighted(frame=cad.Plane.XY), bounds)
    return Feature.create(name, 'frozen_body', {'brep': encode_body(cad.Solid.extrude(face, (0., 0., -3.)))})


def design():
    graph, old, _, named, datum, spare, receiver = polynomial.design()
    full = stock('Целая рациональная грань', (0., 1., 0., 1.))
    trimmed = stock('Обрезанная рациональная грань', (.19, .82, .22, .77))
    alternate = stock('Другая обрезанная рациональная грань', (.24, .79, .28, .73))
    graph = graph.inserting(len(graph.features)-1, [full, trimmed, alternate])
    expected, source = normal_source((.37, .62))
    graph.edit(datum.id, parameters=point_params(*source))
    graph.edit(spare.id, parameters=point_params(*normal_source((.56, .49))[1]))
    return graph, old, named, datum, spare, receiver, full, trimmed, alternate, expected


def normal_source(uv, height=1.1, exterior=False):
    point, du, dv = native_d1(weighted(frame=cad.Plane.XY), uv)
    source = point+du.cross(dv).normalized()*height
    if exterior:
        source -= (du-dv*(du.dot(dv)/dv.dot(dv))).normalized()*.8
    return point, source


def project(graph, source, support, *, trimmed=False, **settings):
    make = make_rectangular_rational_bezier_point_projection if trimmed else make_rational_bezier_point_projection
    return make(source.id, graph.results[source.id], support.id, graph.results[support.id],
                top_cap(graph, support), graph.body_names[support.id], **settings)


class RationalBezierPointLinksTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual)-cad.Vector(expect)).length, 2.e-8)

    def test_four_typed_modes_do_not_switch_between_full_and_trimmed_native_faces(self):
        graph, old, named, datum, _, receiver, full, trimmed, _, expected = design()
        whole, footprint = project(graph, datum, full)
        named_whole, _ = project(graph, named, full, point_name='mark')
        bounded, trimmed_footprint = project(graph, datum, trimmed, trimmed=True)
        named_trim, _ = project(graph, named, trimmed, trimmed=True, point_name='mark')
        self.assertEqual([row['direction_mode'] for row in (whole, named_whole, bounded, named_trim)], [
            RATIONAL_BEZIER_DATUM_POINT_CLOSEST, RATIONAL_BEZIER_NAMED_POINT_CLOSEST,
            RECTANGULAR_RATIONAL_BEZIER_DATUM_POINT_CLOSEST, RECTANGULAR_RATIONAL_BEZIER_NAMED_POINT_CLOSEST,
        ])
        self.assert_point(footprint.points[0], expected)
        self.assert_point(trimmed_footprint.points[0], expected)
        self.assertEqual(bounded['target_face']['version'], 3)
        self.assertTrue(bounded['target_face']['body_frame'])
        for existing, wrong_target, message in ((whole, bounded, 'full positive-weight'),
                                               (bounded, whole, 'proper positive-weight')):
            body = trimmed if wrong_target is bounded else full
            with self.assertRaisesRegex(SurfaceProjectionReferenceLost, message):
                rebuild_surface_projection({**existing, 'target_face': wrong_target['target_face']},
                                           graph.results[datum.id], graph.results[body.id], graph.body_names[body.id])
        with self.assertRaisesRegex(ValueError, 'stable trimmed weighted Bézier'):
            validate_surface_projection({**bounded, 'direction_mode': RECTANGULAR_RATIONAL_BEZIER_NAMED_POINT_CLOSEST})
        with self.assertRaisesRegex(ValueError, 'Unexpected fields'):
            validate_surface_projection({**bounded, 'vector': [0, 0, -1]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [whole, bounded, named_trim]})
        self.assertTrue({full.id, trimmed.id, datum.id, named.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        edge, source = normal_source((.19, .53), exterior=True)
        graph.edit(datum.id, parameters=point_params(*source))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[1], edge)
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][1]['target_face'], bounded['target_face'])

    def test_uncertified_source_keeps_cache_and_repair_requires_the_same_weighted_trim_family(self):
        graph, old, _, datum, spare, receiver, full, trimmed, alternate, expected = design()
        original, _ = project(graph, datum, trimmed, trimmed=True)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [original]})
        graph.edit(datum.id, parameters=point_params(4., 5., 700.))
        (issue,) = lost_projections(graph, receiver.id)
        self.assertTrue(issue.can_relink)
        self.assertIn('unique nearest point', issue.issue)
        self.assert_point(graph.results[receiver.id].linked_points[0], expected)
        saved = graph.to_data()
        wrong_options = (project(graph, spare, full, link_id=original['id']),
                         polynomial.bezier_projection(graph, spare, old, link_id=original['id']))
        for wrong, geometry in wrong_options:
            with self.assertRaisesRegex(ValueError, 'original surface projection direction and mode'):
                relink_lost_projection(graph, receiver.id, original['id'], wrong, geometry)
        self.assertEqual(graph.to_data(), saved)
        successor, geometry = project(graph, spare, alternate, trimmed=True, link_id=original['id'])
        fixed = relink_lost_projection(graph, receiver.id, original['id'], successor, geometry)
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assert_point(fixed.results[receiver.id].linked_points[0], normal_source((.56, .49))[0])

    def test_archive_distinguishes_full_v781_from_v782_even_when_trim_is_only_in_redo(self):
        graph, _, _, datum, _, receiver, full, trimmed, _, _ = design()
        whole, _ = project(graph, datum, full)
        sub, _ = project(graph, datum, trimmed, trimmed=True)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [whole]})
        baseline = graph.to_data()
        with_sub = FeatureGraph.from_data(baseline)
        with_sub.edit(receiver.id, parameters={'entities': [], 'links': [whole, sub]})
        history = {'undo': [], 'redo': [with_sub.to_data()]}
        with TemporaryDirectory() as directory:
            flat, saved, downgraded = (Path(directory)/name for name in ('whole.fcad', 'redo.fcad', 'unsupported.fcad'))
            save_snapshot(flat, graph.latest_solid, [], [], feature_graph=graph)
            save_snapshot(saved, graph.latest_solid, [], [], feature_graph=graph, graph_history=history)
            with ZipFile(flat) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], RATIONAL_BEZIER_POINT_ARCHIVE)
            reopened, history_read = load_snapshot(saved, include_feature_graph=True, include_graph_history=True)[-2:]
            self.assertEqual(reopened.to_data(), baseline)
            self.assertEqual(history_read, history)
            with ZipFile(saved) as read, ZipFile(downgraded, 'w') as output:
                for member in read.namelist():
                    content = read.read(member)
                    if member == 'manifest.json':
                        manifest = json.loads(content)
                        self.assertEqual(manifest['version'], RECTANGULAR_RATIONAL_BEZIER_POINT_ARCHIVE)
                        manifest['version'] = RATIONAL_BEZIER_POINT_ARCHIVE
                        content = json.dumps(manifest)
                    output.writestr(member, content)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(downgraded, include_feature_graph=True, include_graph_history=True)

    def test_russian_point_menu_checks_trimmed_closest_and_forward_ray(self):
        graph, old, _, datum, _, receiver, full, trimmed, _, expected = design()
        options = point_projection_supports(graph, receiver.id)
        self.assertIn(top_cap(graph, full), options[full.id][1])
        self.assertIn(top_cap(graph, trimmed), options[trimmed.id][1])
        self.assertNotIn(old.id, point_projection_supports(graph, receiver.id, kinds=('BEZIER',), round_recipe=RATIONAL_BEZIER_POINT_RECIPE))
        self.assertNotIn(full.id, point_projection_supports(graph, receiver.id, kinds=('BEZIER',), round_recipe=RECTANGULAR_RATIONAL_BEZIER_POINT_RECIPE))
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        baseline = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        controls.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, trimmed.id, top_cap(graph, trimmed))
        self.assertIn('Обрезанная рациональная грань Безье', panel.face.currentText())
        self.assertIn('Ближайшая точка на обрезанной рациональной грани Безье', panel.message.text())
        self.assertTrue(panel.apply_button.isEnabled())
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        _, origin = normal_source((.37, .62))
        for axis, component in zip('XYZ', expected-origin, strict=True):
            panel.direction.components[axis].setText(format(component, '.16g'))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertEqual(session.review[1]['direction_mode'], 'along_trimmed_rational_bezier_datum_point')
        self.assert_point(session.review[3], expected)
        QtTest.QTest.mouseClick(panel.direction.flip, QtCore.Qt.LeftButton)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('Луч не пересекает', panel.message.text())
        self.assertFalse(session.markers)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('axis'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(session.markers)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assert_point(manager.history_edit_graph.results[receiver.id].linked_points[0], expected)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
