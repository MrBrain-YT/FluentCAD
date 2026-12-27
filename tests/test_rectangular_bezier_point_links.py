"""Trim-specific point recipes survive history and do not silently become whole-face projections."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM, point_projection_supports
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_rectangular_bezier_point_projection, rebuild_surface_projection,
    validate_surface_projection,
)
from UI.model.sketch_bezier_point_projection import (
    BEZIER_DATUM_POINT_CLOSEST, RECTANGULAR_BEZIER_DATUM_POINT_CLOSEST, RECTANGULAR_BEZIER_NAMED_POINT_CLOSEST,
    RECTANGULAR_BEZIER_POINT_ARCHIVE,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_round_point_recipe import BEZIER_POINT_RECIPE, RECTANGULAR_BEZIER_POINT_RECIPE
from UI.model.snapshot import load_snapshot, save_snapshot
from test_bezier_point_projection_links import bezier_projection, design as whole_design, native_point, normal_source
import test_cylindrical_point_projection_panel as repair
from test_sketch_bezier_point_projection import curved_chart, make_face
import test_sketch_directed_point_panel as direct
from test_sketch_planar_datum_projection import point_params


def cap_stock(bounds):
    face = make_face(curved_chart(cad.Plane.XY), bounds)
    return encode_body(cad.Solid.extrude(face, (0., 0., -3.)))


def design():
    graph, whole, _, named, datum, spare, receiver = whole_design()
    body = Feature.create('Блок с обрезанной гранью', 'frozen_body', {'brep': cap_stock((.19, .81, .21, .76))})
    alternate = Feature.create('Блок с другой границей', 'frozen_body', {'brep': cap_stock((.25, .79, .29, .72))})
    graph = graph.inserting(len(graph.features)-1, [body, alternate])
    graph.edit(spare.id, parameters=point_params(*normal_source(.57, .51, .8)))
    return graph, whole, named, datum, spare, receiver, body, alternate


def top_cap(graph, body):
    faces = graph.results[body.id].faces()
    return max((i for i, face in enumerate(faces) if face.geom_type == cad.GeomType.BEZIER),
               key=lambda i: faces[i].center().Z)


def project(graph, source, body, **kwargs):
    return make_rectangular_bezier_point_projection(source.id, graph.results[source.id], body.id, graph.results[body.id],
                                                    top_cap(graph, body), graph.body_names[body.id], **kwargs)


def edge_source(u, v):
    point, du, dv, normal = native_point(u, v)
    exterior = -(du-dv.normalized()*du.dot(dv.normalized())).normalized()
    return point+exterior*1.1+normal*.7


class RectangularBezierPointLinksTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual)-cad.Vector(expect)).length, 2.e-8)

    def test_graph_keeps_both_typed_sources_and_rebuilds_an_exact_trim_edge(self):
        graph, whole, named, datum, _, receiver, body, _ = design()
        first, geometry = project(graph, datum, body)
        second, _ = project(graph, named, body, point_name='mark')
        self.assertEqual(first['direction_mode'], RECTANGULAR_BEZIER_DATUM_POINT_CLOSEST)
        self.assertEqual(second['direction_mode'], RECTANGULAR_BEZIER_NAMED_POINT_CLOSEST)
        self.assertEqual(first['target_face']['version'], 3)
        self.assertTrue(first['target_face']['body_frame'])
        self.assertFalse(geometry.edges)
        self.assert_point(geometry.points[0], native_point(.37, .62)[0])
        wrong, _ = bezier_projection(graph, datum, whole)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'proper nonrational Bézier subtrim'):
            rebuild_surface_projection({**first, 'target_face': wrong['target_face']}, graph.results[datum.id],
                                       graph.results[whole.id], graph.body_names.get(whole.id))
        with self.assertRaisesRegex(ValueError, 'stable trimmed Bézier'):
            validate_surface_projection({**first, 'direction_mode': RECTANGULAR_BEZIER_NAMED_POINT_CLOSEST})
        with self.assertRaisesRegex(ValueError, 'Unexpected fields'):
            validate_surface_projection({**first, 'vector': [0, 0, -1]})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [first, second]})
        self.assertTrue({body.id, datum.id, named.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        graph.edit(datum.id, parameters=point_params(*edge_source(.19, .53)))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], native_point(.19, .53)[0])
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['target_face'], first['target_face'])

    def test_exact_body_placement_keeps_native_trim_and_point_reference(self):
        graph, _, _, datum, _, receiver, body, _ = design()
        placed = Feature.create('Поворот блока', 'move', {'translation': [0., 0., 0.]}, body.id)
        graph = graph.inserting(len(graph.features)-1, [placed])
        link, _ = project(graph, datum, placed)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        u, v = .19, .53
        source = edge_source(u, v)
        expected = native_point(u, v)[0]
        shift = cad.Vector(3., -2., 4.)
        graph.edit(placed.id, parameters={'translation': list(shift), 'rotation': [0., 0., 90.]})
        graph.edit(datum.id, parameters=point_params(*(cad.Vector(-source.Y, source.X, source.Z)+shift)))
        result = graph.feature_step(receiver.id).parameters['links'][0]
        self.assertEqual(result['target_face'], link['target_face'])
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0],
                          cad.Vector(-expected.Y, expected.X, expected.Z)+shift)

    def test_explicit_repair_never_substitutes_whole_chart_and_keeps_id_and_undo(self):
        graph, whole, _, datum, spare, receiver, body, alternate = design()
        original, _ = project(graph, datum, body)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [original]})
        graph.edit(datum.id, parameters=point_params(4., 5., 500.))
        issue, = lost_projections(graph, receiver.id)
        self.assertIn('unique nearest point', issue.issue)
        self.assert_point(graph.results[receiver.id].linked_points[0], native_point(.37, .62)[0])
        wrong, geometry = bezier_projection(graph, spare, whole, link_id=original['id'])
        with self.assertRaisesRegex(ValueError, 'original surface projection direction and mode'):
            relink_lost_projection(graph, receiver.id, original['id'], wrong, geometry)
        baseline = graph.to_data()
        owner, manager = repair.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        self.assertEqual(panel.target.findData(whole.id), -1)
        self.assertIn('Сохранённая точка', panel.saved.text())
        repair.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, body.id, top_cap(graph, body))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('единственную ближайшую точку', panel.message.text())
        repair.CylindricalPointPanelTest.choose(self, panel, spare.id, DATUM_PICK_ITEM, alternate.id, top_cap(graph, alternate))
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        fixed = manager.history_edit_graph
        link, = fixed.feature_step(receiver.id).parameters['links']
        self.assertEqual((link['id'], link['source_id']), (original['id'], spare.id))
        self.assertEqual(link['target_face']['feature_id'], alternate.id)
        self.assert_point(fixed.results[receiver.id].linked_points[0], native_point(.57, .51)[0])
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)

    def test_russian_chooser_differentiates_whole_and_subtrim_and_disables_vector(self):
        graph, whole, named, _, _, receiver, body, alternate = design()
        trimmed = point_projection_supports(graph, receiver.id, kinds=('BEZIER',),
                                            round_recipe=RECTANGULAR_BEZIER_POINT_RECIPE)
        full = point_projection_supports(graph, receiver.id, kinds=('BEZIER',), round_recipe=BEZIER_POINT_RECIPE)
        self.assertEqual(set(trimmed), {body.id, alternate.id})
        self.assertEqual(set(full), {whole.id})
        panel, manager = direct.DirectedPointPanelTest.open(self, graph, receiver)
        direct.DirectedPointPanelTest.choose(self, panel, named, 'mark', body, top_cap(graph, body))
        self.assertIn('Обрезанная грань Безье', panel.face.currentText())
        self.assertIn('Ближайшая точка на обрезанной грани Безье', panel.message.text())
        baseline = graph.to_data()
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('вдоль вектора нужна плоская грань', panel.message.text())
        self.assertFalse(panel.session.markers)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        link, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], RECTANGULAR_BEZIER_NAMED_POINT_CLOSEST)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)

    def test_mixed_777_archive_replays_both_geometries_and_rejects_downgrade(self):
        graph, whole, _, datum, spare, receiver, body, _ = design()
        trimmed, _ = project(graph, datum, body)
        full, _ = bezier_projection(graph, spare, whole)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [trimmed, full]})
        clean = graph.to_data()
        graph.edit(datum.id, parameters=point_params(4., 5., 500.))
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Trim.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph,
                          graph_history={'undo': [clean], 'redo': []})
            _, _, _, opened, history = load_snapshot(snapshot, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assertEqual(history['undo'], [clean])
            self.assertEqual([link['direction_mode'] for link in opened.feature_step(receiver.id).parameters['links']],
                             [RECTANGULAR_BEZIER_DATUM_POINT_CLOSEST, BEZIER_DATUM_POINT_CLOSEST])
            self.assertEqual(len(lost_projections(opened, receiver.id)), 1)
            self.assert_point(opened.results[receiver.id].linked_points[0], native_point(.37, .62)[0])
            self.assert_point(opened.results[receiver.id].linked_points[1], native_point(.57, .51)[0])
            opened.edit(datum.id, parameters=point_params(*edge_source(.19, .61)))
            self.assertFalse(lost_projections(opened, receiver.id))
            self.assert_point(opened.results[receiver.id].linked_points[0], native_point(.19, .61)[0])
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    content = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(content)
                        self.assertEqual(manifest['version'], RECTANGULAR_BEZIER_POINT_ARCHIVE)
                        manifest['version'] -= 1
                        content = json.dumps(manifest)
                    writer.writestr(name, content)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old)
