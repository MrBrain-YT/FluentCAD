"""Closest points on a finite cylindrical side for a varying-angle rational spline."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
import test_sketch_spline_sector_rim as sector_fixture
from UI.main.shell_language import ShellLanguage
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_spline_cylinder_side import (
    SPLINE_CYLINDER_GENERATOR_ARCHIVE, SPLINE_CYLINDER_GENERATOR_END, SPLINE_CYLINDER_GENERATOR_START,
    cylinder_spline_generator_mode, nearest_spline_on_cylinder_generator,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def spline(angles=(306., 319., 332., 340.), heights=(2., 3., 4., 7.)):
    return cad.Edge.make_bezier(
        *((*sector_fixture.point(r, angle), height)
          for r, angle, height in zip((6., 7., 8., 9.), angles, heights, strict=True)),
        weights=[1., .8, 1.3, 1.],
    )


def planar_source(graph, source, angles=(306., 319., 332., 340.), *, radii=(7., 8., 7., 9.)):
    params = graph.feature_step(source.id).parameters
    coords = {label: [x, y / .8] for label, (x, y) in
              zip('abcd', (sector_fixture.point(r, angle) for r, angle in zip(radii, angles, strict=True)), strict=True)}
    graph.edit(source.id, parameters={**params, 'points': coords})


def layout():
    graph, stock, datum, source, receiver, key, index = sector_fixture.fixture(z=7.)
    planar_source(graph, source)
    return graph, stock, datum, source, receiver, key, index


def project(graph, stock, source, key, index, **settings):
    return make_surface_projection(source.id, graph.results[source.id], key, stock.id, graph.results[stock.id],
                                   index, graph.body_names[stock.id], closest=True, **settings)


class CylinderSplineGeneratorTest(TestCase):
    def test_exact_varying_angle_generator_matches_native_nearest_distances_in_rotated_pose(self):
        target = sector_fixture.sector_face()
        pose = cad.Pos(13., -2., 9.) * cad.Rot(24., 41., -30.)
        for mode, angle, angles in (
                (SPLINE_CYLINDER_GENERATOR_START, 345., (306., 319., 332., 340.)),
                (SPLINE_CYLINDER_GENERATOR_END, 420., (67., 74., 83., 93.))):
            for reverse in (False, True):
                with self.subTest(mode=mode, reverse=reverse):
                    raw = spline(angles)
                    if reverse:
                        raw = raw.reversed()
                    edge, face = raw.moved(pose), target.moved(pose)
                    self.assertEqual(cylinder_spline_generator_mode(edge, face), mode)
                    result = nearest_spline_on_cylinder_generator(edge, face, mode=mode)
                    self.assertEqual(result.geom_type, cad.GeomType.LINE)
                    self.assertAlmostEqual(result.length, 5., places=8)
                    x, y = sector_fixture.point(5., angle)
                    for t in (0., .04, .1, .2, .4, .58, .69, .83, .95, 1.):
                        world_source = cad.Vertex(*edge.position_at(t))
                        expected = cad.Vertex(x, y, raw.position_at(t).Z).moved(pose)
                        self.assertLess(result.distance_to(expected), 1.e-7)
                        self.assertAlmostEqual(face.distance_to(world_source), (world_source.center() - expected.center()).length,
                                               places=7)
                        if t in (0., 1.):
                            self.assertLess((result.position_at(t) - expected.center()).length, 1.e-7)

    def test_no_axis_crossing_order_reversal_or_same_side_bisector_guess(self):
        target = sector_fixture.sector_face()
        for raw, message in (
                (spline((200., 230., 268., 300.)), 'angular bisector'),
                (spline((306., 364., 334., 340.)), 'one certified side'),
                (spline(heights=(.0, 3., 4., 7.)), 'strictly inside'),
                (spline(heights=(2., 6., 4., 7.)), 'one directed order'),
                (spline((330., 330., 330., 330.)), 'single radial plane')):
            with self.subTest(message=message):
                self.assertIsNone(cylinder_spline_generator_mode(raw, target))
                with self.assertRaisesRegex(ValueError, message):
                    nearest_spline_on_cylinder_generator(raw, target, mode=SPLINE_CYLINDER_GENERATOR_START)
        with self.assertRaisesRegex(ValueError, 'original cylindrical side'):
            nearest_spline_on_cylinder_generator(spline((67., 74., 83., 93.)), target,
                                                 mode=SPLINE_CYLINDER_GENERATOR_START)

    def test_roundtrip_keeps_native_name_allows_same_side_change_and_refuses_other_side(self):
        graph, stock, _, source, receiver, key, index = layout()
        link, geometry = project(graph, stock, source, key, index)
        name, edge = geometry.edges[0]
        self.assertEqual(link['direction_mode'], SPLINE_CYLINDER_GENERATOR_START)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact nearest cylindrical generator.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], SPLINE_CYLINDER_GENERATOR_ARCHIVE)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            downgraded = Path(work, 'Unsupported generator archive.fcad')
            with ZipFile(downgraded, 'w') as archive:
                for path, contents in files.items():
                    archive.writestr(path, contents)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(downgraded, include_feature_graph=True)
        planar_source(opened, source, angles=(306., 319., 332., 342.))
        (current_name, current), = opened.results[receiver.id].linked_edges
        self.assertEqual(current_name, name)
        self.assertGreater(current.length, edge.length)
        chosen, _ = project(opened, stock, source, key, index,
                            preserve_spline_cylinder_side=SPLINE_CYLINDER_GENERATOR_START)
        self.assertEqual(chosen['direction_mode'], SPLINE_CYLINDER_GENERATOR_START)
        planar_source(opened, source, angles=(67., 74., 83., 93.), radii=(.25, .4, .7, 1.))
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        fresh, _ = project(opened, stock, source, key, index)
        self.assertEqual(fresh['direction_mode'], SPLINE_CYLINDER_GENERATOR_END)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'original cylindrical side'):
            project(opened, stock, source, key, index,
                    preserve_spline_cylinder_side=SPLINE_CYLINDER_GENERATOR_START)

    def test_native_russian_side_preview_apply_and_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, _, source, receiver, key, index = layout()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        messages = []
        manager.status_callback = messages.append
        original = manager.history_edit_graph.to_data()
        owner.choose_sketch_link_source = lambda kind, title, allowed: source.id if kind == 'sketch_curve' else stock.id
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        controller = panel.findChild(QtWidgets.QComboBox)
        controller.setCurrentIndex(controller.findData('closest'))
        session._picked_source = lambda: key
        session._picked_target = lambda: index
        manager._on_click()
        manager._on_click()
        (pending,) = session.preview_links
        self.assertEqual(pending['direction_mode'], SPLINE_CYLINDER_GENERATOR_START)
        self.assertTrue(any('Точная образующая цилиндра: начальная боковая граница сектора' in msg
                            for msg in messages), messages)
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        (_, edge), = manager.history_edit_graph.results[receiver.id].linked_edges
        self.assertEqual(edge.geom_type, cad.GeomType.LINE)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
