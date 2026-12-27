"""Interior cylinder projection of a certified weighted quadratic native span."""
import json
import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_cylinder_spatial_spline as interior
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from UI.main.shell_language import ShellLanguage
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, named_surface_projection_curves
from UI.model.sketch_cylinder_spatial_spline import (
    CYLINDER_WEIGHTED_SPATIAL_SPLINE, CYLINDER_WEIGHTED_SPATIAL_SPLINE_ARCHIVE,
    matches_weighted_spatial_spline, nearest_spatial_spline_on_cylinder, nearest_weighted_spatial_spline_on_cylinder,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


QUARTER = ((8., 0., 1.), (8., 8., 1.5), (0., 8., 2.))
QUARTER_WEIGHTS = (1., math.sqrt(.5), 1.)
VARIABLE = ((8., 0., 1.), (8./.75, 4./.75, 1.5), (6./1.2, 8./1.2, 2.))
VARIABLE_WEIGHTS = (1., .75, 1.2)


def layout(controls=VARIABLE):
    graph, stock, datum, source, receiver, _, _ = interior.fixture()
    stock = replace(stock, parameters={'brep': encode_body(interior.sector_body(-5., 100.))})
    first, middle, last = map(cad.Vector, controls)
    x = (middle-first).normalized()
    normal = x.cross(last-first).normalized()
    plane = cad.Plane(first, x_dir=x, z_dir=normal)
    datum = replace(datum, parameters={'origin': list(first), 'x_dir': list(x), 'normal': list(normal)})
    points = {name: list(plane.to_local_coords(point))[:2]
              for name, point in zip(('a', 'b', 'c'), (first, middle, last), strict=True)}
    source = replace(source, parameters={'points': points, 'entities': [{
        'type': 'nurbs', 'degree': 2, 'points': list(points), 'knots': [0.]*3+[1.]*3,
        'weights': list(VARIABLE_WEIGHTS),
    }]})
    graph = graph.replacing_many({stock.id: stock, datum.id: datum, source.id: source})
    (key, _), = named_surface_projection_curves(graph.results[source.id])
    idx = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, stock, datum, source, receiver, key, idx


class CylinderWeightedSpatialSplineTest(TestCase):
    def test_exact_native_homogeneous_rail_keeps_radial_and_axial_witnesses(self):
        for controls, weights in ((QUARTER, QUARTER_WEIGHTS), (VARIABLE, VARIABLE_WEIGHTS)):
            canonical = cad.Edge.make_bezier(*controls, weights=list(weights))
            for rigid in (cad.Location(), cad.Pos(12., -8., 4.) * cad.Rot(19., 37., -12.)):
                for reverse in (False, True):
                    with self.subTest(weights=weights, rigid=rigid, reverse=reverse):
                        source = (canonical.reversed() if reverse else canonical).moved(rigid)
                        face = interior.sector_face(-5., 100.).moved(rigid)
                        self.assertTrue(matches_weighted_spatial_spline(source, face))
                        result = nearest_weighted_spatial_spline_on_cylinder(source, face)
                        bead = result.geom_adaptor().Bezier()
                        self.assertEqual(result.geom_type, cad.GeomType.BEZIER)
                        self.assertTrue(bead.IsRational())
                        self.assertEqual(bead.Degree(), 4)
                        for i in range(19):
                            u = i/18.
                            p = cad.Vector(canonical.geom_adaptor().Value(1.-u if reverse else u).Coord())
                            r = math.hypot(p.X, p.Y)
                            foot = cad.Vertex(p.X*5./r, p.Y*5./r, p.Z).moved(rigid)
                            raw = cad.Vertex(*p).moved(rigid)
                            actual = cad.Vector(result.geom_adaptor().Value(u).Coord())
                            self.assertLess((actual-foot.center()).length, 2.e-8)
                            self.assertAlmostEqual(face.distance_to(raw), (foot.center()-raw.center()).length,
                                                   places=7)

    def test_rejects_unweighted_perturbed_flat_or_outside_support(self):
        face = interior.sector_face(-5., 100.)
        genuine = cad.Edge.make_bezier(*VARIABLE, weights=list(VARIABLE_WEIGHTS))
        perturbed = cad.Edge.make_bezier(*VARIABLE, weights=[1., .73, 1.2])
        flat = cad.Edge.make_bezier(*(p[:2]+(1.,) for p in VARIABLE), weights=list(VARIABLE_WEIGHTS))
        for edge, target, reason in (
                (interior.source_curve(), face, 'non-uniform weights'),
                (perturbed, face, 'positive quadratic square'),
                (flat, face, 'heights must keep'),
                (genuine.translate((0., 0., 2.)), face, 'strictly inside'),
                (genuine, interior.sector_face(20., 65.), 'strictly between')):
            with self.subTest(reason=reason):
                self.assertFalse(matches_weighted_spatial_spline(edge, target))
                with self.assertRaisesRegex(ValueError, reason):
                    nearest_weighted_spatial_spline_on_cylinder(edge, target)
        with self.assertRaisesRegex(ValueError, 'polynomial quadratic'):
            nearest_spatial_spline_on_cylinder(genuine, face)

    def test_weighted_link_redefine_reopens_and_loses_the_original_when_identity_breaks(self):
        graph, stock, datum, source, receiver, key, idx = layout()
        recipe, original = interior.project(graph, stock, source, key, idx)
        self.assertEqual(recipe['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_SPLINE)
        (name, expected), = original.edges
        self.assertTrue(name.endswith(':curve'))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
        graph = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        (same, rail), = graph.results[receiver.id].linked_edges
        self.assertEqual(same, name)
        for t in (0., .3, .7, 1.):
            self.assertLess(expected.distance_to(cad.Vertex(*rail.position_at(t))), 1.e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Weighted cylinder rail.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as package:
                files = {path: package.read(path) for path in package.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], CYLINDER_WEIGHTED_SPATIAL_SPLINE_ARCHIVE)
            files['manifest.json'] = json.dumps({**meta, 'version': meta['version']-1})
            previous = Path(work, 'Unsupported weighted rail.fcad')
            with ZipFile(previous, 'w') as package:
                for path, data in files.items():
                    package.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(previous, include_feature_graph=True)
        a, b, z = datum.parameters['origin']
        opened.edit(datum.id, parameters={**datum.parameters, 'origin': [a, b, z+.15]})
        self.assertFalse(lost_projections(opened, receiver.id))
        (named, moved), = opened.results[receiver.id].linked_edges
        self.assertEqual(named, name)
        self.assertAlmostEqual(moved.position_at(0.).Z, expected.position_at(0.).Z+.15, places=7)
        fresh, _ = interior.project(opened, stock, source, key, idx, preserve_weighted_spatial_spline=True)
        self.assertEqual(fresh['direction_mode'], recipe['direction_mode'])
        entity, = source.parameters['entities']
        opened.edit(source.id, parameters={**source.parameters, 'entities': [{**entity, 'weights': [1., .73, 1.2]}]})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'positive quadratic square'):
            interior.project(opened, stock, source, key, idx, preserve_weighted_spatial_spline=True)
        opened.edit(source.id, parameters=source.parameters)
        self.assertFalse(lost_projections(opened, receiver.id))

    def test_native_russian_preview_identifies_weighted_spline_and_undoes_once(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, _, source, receiver, key, idx = layout()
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
        session._picked_target = lambda: idx
        manager._on_click()
        manager._on_click()
        (pending,) = session.preview_links
        self.assertEqual(pending['direction_mode'], CYLINDER_WEIGHTED_SPATIAL_SPLINE)
        self.assertTrue(any('Точный взвешенный сплайн на цилиндре' in message for message in messages), messages)
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        (_, edge), = manager.history_edit_graph.results[receiver.id].linked_edges
        self.assertEqual(edge.geom_adaptor().Bezier().Degree(), 4)
        self.assertTrue(edge.geom_adaptor().Bezier().IsRational())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
