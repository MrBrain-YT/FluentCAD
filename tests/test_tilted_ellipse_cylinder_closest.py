"""Finite cylindrical Closest Point for the proved tilted coaxial ellipse family."""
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
from test_sketch_exact_orthographic import at_fraction
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cylinder import (
    TILTED_ELLIPSE_CYLINDER_ARCHIVE, TILTED_ELLIPSE_CYLINDER_CLOSEST, closest_tilted_ellipse_on_cylinder,
)
from UI.model.snapshot import load_snapshot, save_snapshot


ANGLE = math.radians(38.)
COS, SIN = math.cos(ANGLE), math.sin(ANGLE)
MAJOR, MINOR = cad.Vector(0., COS, SIN), cad.Vector(1., 0., 0.)
NORMAL = MAJOR.cross(MINOR)


def cylinder(*, radius=3., height=18., angle=360.):
    return next(face for face in cad.Solid.make_cylinder(radius, height,
                 plane=cad.Plane(origin=(0., 0., -9.)), angle=angle).faces()
                if face.geom_type == cad.GeomType.CYLINDER)


def ellipse(*, offset=0., z=1., radial=5., minor=5., full=False):
    plane = cad.Plane(origin=(offset, 0., z), x_dir=MAJOR, z_dir=NORMAL)
    return cad.Edge.make_ellipse(radial / COS, minor, plane=plane, start_angle=28. if not full else 360.,
                                 end_angle=305. if not full else 360.)


def design():
    stock = Feature.create('Native complete cylinder', 'primitive', {
        'type': 'cylinder', 'dimensions': ['body_radius', 18.],
    })
    datum = Feature.create('Tilted source frame', 'datum_plane', {
        'origin': [0., 0., 1.], 'x_dir': list(MAJOR), 'normal': list(NORMAL),
    })
    sketch = Feature.create('Native tilted ellipse arc', 'planar_sketch', {'points': {'c': [0., 0.]}, 'entities': [{
        'type': 'ellipse', 'center': 'c', 'radius_x': 'radial_trace / ' + repr(COS), 'radius_y': 'minor',
        'rotation': 0., 'is_closed': False, 'start_angle': 28., 'end_angle': 305.,
    }]}, datum.id)
    receiving = Feature.create('Surface projection', 'planar_sketch', {'entities': []}, datum.id)
    graph = FeatureGraph([stock, datum, sketch, receiving], parameters={
        'radial_trace': 5., 'minor': 5., 'body_radius': 3.,
    })
    key, _ = named_surface_projection_curves(graph.results[sketch.id])[0]
    index = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, stock, sketch, receiving, key, index


class TiltedEllipseCylinderTest(TestCase):
    def assert_locus(self, source, result, face):
        self.assertEqual(result.geom_type, cad.GeomType.ELLIPSE)
        self.assertEqual(result.is_closed, source.is_closed)
        support = face.geom_adaptor().Cylinder()
        axis = cad.Vector(support.Axis().Direction().Coord())
        origin = cad.Vector(support.Location().Coord())
        for t in (0., .18, .34, .58, .77, .92, 1.):
            p, q = (at_fraction(edge, t) for edge in (source, result))
            delta = p - origin
            h = delta.dot(axis)
            radial = delta - axis * h
            expected = origin + axis * h + radial.normalized() * support.Radius()
            self.assertLess((q - expected).length, 1.e-7)
            self.assertLess(face.distance_to(cad.Vertex(*q)), 1.e-7)
            self.assertAlmostEqual((p - q).length, face.distance_to(cad.Vertex(*p)), places=7)

    def test_exact_tilted_arc_and_closed_conic_under_reversal_and_rigid_placement(self):
        pose = cad.Pos(9., 7., -4.) * cad.Rot(23., -19., 54.)
        for full in (False, True):
            with self.subTest(full=full):
                raw = ellipse(full=full)
                self.assert_locus(raw, closest_tilted_ellipse_on_cylinder(raw, cylinder()), cylinder())
                source, support = raw.reversed().moved(pose), cylinder().moved(pose)
                result = closest_tilted_ellipse_on_cylinder(source, support)
                self.assert_locus(source, result, support)
                self.assertEqual(source.is_forward, result.is_forward)

    def test_unsupported_axial_rim_trim_sector_offset_and_noncoaxial_trace_fail_closed(self):
        for source, face, expected in (
                (ellipse(z=8.5), cylinder(), 'axial cylinder band'),
                (ellipse(offset=.25), cylinder(), 'cylinder axis'),
                (ellipse(minor=4.8), cylinder(), 'circular transverse trace'),
                (ellipse(), cylinder(angle=180.), 'complete cylindrical band')):
            with self.subTest(expected=expected), self.assertRaisesRegex(ValueError, expected):
                closest_tilted_ellipse_on_cylinder(source, face)

    def test_projected_archive_pins_mode_and_recomputes_relative_to_actual_body(self):
        graph, stock, sketch, receiver, key, index = design()
        target, original = graph.results[stock.id], graph.results[sketch.id]
        link, geometry = make_surface_projection(sketch.id, original, key, stock.id, target, index,
                                                 graph.body_names[stock.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_CYLINDER_CLOSEST)
        self.assertTrue(geometry.spatial)
        source = dict(named_surface_projection_curves(original))[key]
        name, result = geometry.edges[0]
        self.assert_locus(source, result, target.faces()[index])
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact tilted ellipse on cylindrical band.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], TILTED_ELLIPSE_CYLINDER_ARCHIVE)
        self.assertEqual(graph.to_data(), opened.to_data())
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'body_radius': 3.8, 'radial_trace': 4.8, 'minor': 4.8})
        current, image = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(current, name)
        self.assertGreater(image.length, result.length)
        wanted = dict(named_surface_projection_curves(opened.results[sketch.id]))[key]
        self.assert_locus(wanted, image, opened.results[stock.id].faces()[index])
        opened.set_parameters({**params, 'minor': 4.7})
        row, = lost_projections(opened, receiver.id)
        self.assertEqual(row.identifier, link['id'])
        with self.assertRaises(SurfaceProjectionReferenceLost):
            make_surface_projection(sketch.id, opened.results[sketch.id], key, stock.id,
                                    opened.results[stock.id], index, opened.body_names[stock.id],
                                    closest=True, preserve_tilted_ellipse=True)
        opened.set_parameters(params)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0], name)

    def test_project_to_surface_review_shows_exact_ellipse_apply_and_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, sketch, receiver, key, index = design()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        initial = manager.history_edit_graph.to_data()

        def choose(kind, title, *, allowed):
            selected = sketch.id if kind == 'sketch_curve' else stock.id
            self.assertIn(selected, allowed)
            return selected

        owner.choose_sketch_link_source = choose
        statuses = []
        owner.report_status = statuses.append
        self.assertTrue(owner.start_sketch_surface_projection(), statuses)
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        controller = panel.findChild(QtWidgets.QComboBox)
        controller.setCurrentIndex(controller.findData('closest'))
        session._picked_source = lambda: key
        session._picked_target = lambda: index
        manager._on_click()
        manager._on_click()
        pending, = session.preview_links
        preview, = session.preview_geometry
        self.assertEqual(pending['direction_mode'], TILTED_ELLIPSE_CYLINDER_CLOSEST)
        self.assertEqual(len(preview.edges), 1)
        self.assertEqual(preview.edges[0][1].geom_type, cad.GeomType.ELLIPSE)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        result = manager.history_edit_graph
        link, = result.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_CYLINDER_CLOSEST)
        self.assertEqual(result.results[receiver.id].linked_edges[0][1].geom_type, cad.GeomType.ELLIPSE)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        self.assertFalse(manager.undo_solid())
