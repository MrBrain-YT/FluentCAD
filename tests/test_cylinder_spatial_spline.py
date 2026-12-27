"""Interior closest cylinder rail with varying angle and height."""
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
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_SPATIAL_SPLINE_ARCHIVE, CYLINDER_SPATIAL_SPLINE_CLOSEST, matches_cylinder_spatial_spline,
    nearest_spatial_spline_on_cylinder,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot


def source_curve(dy=0., z_scale=1.):
    return cad.Edge.make_bezier((8., dy, 1.), (8., 4.+dy, 1.+.5*z_scale), (6., 8.+dy, 1.+z_scale))


def sector_body(low=-5., high=65.):
    return cad.Solid.make_cylinder(5., 3., angle=high-low).rotate(cad.Axis.Z, low)


def sector_face(low=-5., high=65.):
    return next(face for face in sector_body(low, high).faces() if face.geom_type == cad.GeomType.CYLINDER)


def fixture():
    body = sector_body()
    stock = Feature.create('Trimmed cylinder', 'frozen_body', {'brep': encode_body(body)})
    normal = [0., -1./math.sqrt(65.), 8./math.sqrt(65.)]
    datum = Feature.create('Tilted source', 'datum_plane', {'origin': [0., 0., 1.], 'normal': normal,
                                                           'x_dir': [1., 0., 0.]})
    points = {'a': [8., 0.], 'b': [8., math.sqrt(65.)/2.], 'c': [6., math.sqrt(65.)]}
    entity = {'type': 'nurbs', 'degree': 2, 'points': list(points), 'knots': [0.]*3+[1.]*3, 'weights': [1.]*3}
    source = Feature.create('Quadratic cylinder source', 'planar_sketch',
                            {'points': points, 'entities': [entity]}, datum.id)
    support = Feature.create('Receiver datum', 'datum_plane', {'origin': [0., 0., .4]})
    receiver = Feature.create('Spatial projected rail', 'planar_sketch', {'entities': []}, support.id)
    graph = FeatureGraph([stock, datum, source, support, receiver])
    (key, _), = named_surface_projection_curves(graph.results[source.id])
    index = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, stock, datum, source, receiver, key, index


def project(graph, stock, source, key, index, **settings):
    return make_surface_projection(source.id, graph.results[source.id], key, stock.id, graph.results[stock.id],
                                   index, graph.body_names[stock.id], closest=True, **settings)


class CylinderSpatialSplineTest(TestCase):
    def test_exact_rational_spatial_rail_in_two_poses_and_directions(self):
        independent = cad.Edge.make_bezier((5., 0., 1.), (5., 5./3., 4./3.),
                                           (55./13., 40./13., 21./13.), (3., 4., 2.),
                                           weights=[1., 1., 13./12., 5./4.])
        surface = sector_face(-5., 65.)
        poses = (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.))
        for pose in poses:
            for reverse in (False, True):
                with self.subTest(pose=pose, reverse=reverse):
                    original = source_curve()
                    expected = independent.reversed() if reverse else independent
                    source = (original.reversed() if reverse else original).moved(pose)
                    face = surface.moved(pose)
                    result = nearest_spatial_spline_on_cylinder(source, face)
                    self.assertTrue(result.is_valid)
                    self.assertFalse(result.is_closed)
                    self.assertEqual(result.geom_type, cad.GeomType.BEZIER)
                    self.assertTrue(result.geom_adaptor().Bezier().IsRational())
                    self.assertEqual(result.geom_adaptor().Bezier().Degree(), 3)
                    for i in range(21):
                        u = i/20.
                        t = (1.-u if reverse else u)/2.
                        analytic = cad.Vertex(5.*(1.-t*t)/(1.+t*t), 10.*t/(1.+t*t), 1.+2.*t).moved(pose)
                        produced = cad.Vector(result.geom_adaptor().Value(u).Coord())
                        oracle = cad.Vertex(*expected.moved(pose).position_at(u))
                        self.assertLess((analytic.center()-produced).length, 2.e-8)
                        self.assertLess(result.distance_to(oracle), 2.e-8)
                        start = cad.Vertex(8.*(1.-t*t), 16.*t, 1.+2.*t).moved(pose)
                        self.assertAlmostEqual(face.distance_to(start), (start.center()-produced).length, places=7)

    def test_rejects_non_square_and_source_leaving_the_strict_trim(self):
        surface = sector_face(-5., 65.)
        for raw, target, reason in (
                (source_curve(.08), surface, 'not a certified positive quadratic square'),
                (source_curve(), sector_face(-5., 40.), 'strictly between'),
                (source_curve(z_scale=2.5), surface, 'strictly inside'),
                (source_curve(z_scale=0.), surface, 'directed order')):
            with self.subTest(reason=reason):
                self.assertFalse(matches_cylinder_spatial_spline(raw, target))
                with self.assertRaisesRegex(ValueError, reason):
                    nearest_spatial_spline_on_cylinder(raw, target)

    def test_live_link_reopens_preserves_recipe_and_will_not_replay_perturbed_control_net(self):
        graph, stock, datum, source, receiver, key, index = fixture()
        draft, exact = project(graph, stock, source, key, index)
        self.assertEqual(draft['direction_mode'], CYLINDER_SPATIAL_SPLINE_CLOSEST)
        (name, original), = exact.edges
        self.assertTrue(name.endswith(':curve'))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [draft]})
        self.assertIn(name, graph.results[receiver.id].off_plane_edge_names)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Spatial cylinder rail.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CYLINDER_SPATIAL_SPLINE_ARCHIVE)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            old = Path(work, 'Unsupported rail.fcad')
            with ZipFile(old, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
        opened.edit(datum.id, parameters={**datum.parameters, 'origin': [0., 0., 1.3]})
        (new_name, shifted), = opened.results[receiver.id].linked_edges
        self.assertEqual(new_name, name)
        self.assertAlmostEqual(shifted.position_at(0.).Z - original.position_at(0.).Z, .3)
        fresh, _ = project(opened, stock, source, key, index, preserve_cylinder_spatial_spline=True)
        self.assertEqual(fresh['direction_mode'], CYLINDER_SPATIAL_SPLINE_CLOSEST)
        source_params = opened.feature_step(source.id).parameters
        points = {p: [x, y + .08 * math.sqrt(65.)/8.] for p, (x, y) in source_params['points'].items()}
        opened.edit(source.id, parameters={**source_params, 'points': points})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, draft['id'])
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0], name)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'not a certified positive quadratic square'):
            project(opened, stock, source, key, index, preserve_cylinder_spatial_spline=True)

    def test_native_russian_spatial_preview_retains_a_single_rational_rail_and_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, _, source, receiver, key, index = fixture()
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
        self.assertEqual(pending['direction_mode'], CYLINDER_SPATIAL_SPLINE_CLOSEST)
        self.assertTrue(any('Точный пространственный сплайн на цилиндре' in message for message in messages), messages)
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        (_, edge), = manager.history_edit_graph.results[receiver.id].linked_edges
        self.assertEqual(edge.geom_type, cad.GeomType.BEZIER)
        self.assertTrue(edge.geom_adaptor().Bezier().IsRational())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
