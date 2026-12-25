"""Exact tilted ellipse nearest curves with one complete native sector span."""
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
from test_tilted_ellipse_cylinder_closest import COS, MAJOR, NORMAL
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cylinder import (
    TILTED_ELLIPSE_CYLINDER_SECTOR_ARCHIVE, TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST,
    closest_tilted_ellipse_on_cylinder,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def stock(*, turn=300., angle=120., height=12.):
    return cad.Solid.make_cylinder(3., height, plane=cad.Plane(origin=(0., 0., -5.)),
                                   angle=angle).rotate(cad.Axis.Z, turn)


def side(body):
    return next(face for face in body.faces() if face.geom_type == cad.GeomType.CYLINDER)


def ellipse(a=38., b=125., *, z=2.):
    plane = cad.Plane(origin=(0., 0., z), x_dir=MAJOR, z_dir=NORMAL)
    return cad.Edge.make_ellipse(5. / COS, 5., plane=plane, start_angle=a, end_angle=b)


def fixture():
    support = Feature.create('Rotated finite cylindrical sector', 'frozen_body', {'brep': encode_body(stock())})
    datum = Feature.create('Tilted source frame', 'datum_plane', {
        'origin': [0., 0., 2.], 'x_dir': list(MAJOR), 'normal': list(NORMAL),
    })
    sketch = Feature.create('Sector constrained ellipse arc', 'planar_sketch', {'points': {'c': [0., 0.]}, 'entities': [{
        'type': 'ellipse', 'center': 'c', 'radius_x': 'radial_trace / ' + repr(COS), 'radius_y': 'radial_trace',
        'rotation': 0., 'is_closed': False, 'start_angle': 'start', 'end_angle': 'end',
    }]}, datum.id)
    receiver = Feature.create('Surface projection', 'planar_sketch', {'entities': []}, datum.id)
    graph = FeatureGraph([support, datum, sketch, receiver], parameters={
        'radial_trace': 5., 'start': 38., 'end': 125.,
    })
    key, _ = named_surface_projection_curves(graph.results[sketch.id])[0]
    index = next(i for i, face in enumerate(graph.results[support.id].faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, support, sketch, receiver, key, index


class TiltedEllipseCylinderSectorTest(TestCase):
    def assert_locus(self, raw, image, face, *, pose=cad.Location()):
        self.assertEqual(image.geom_type, cad.GeomType.ELLIPSE)
        self.assertFalse(image.is_closed)
        self.assertEqual(raw.is_forward, image.is_forward)
        for t in (0., .14, .29, .41, .67, .82, 1.):
            p, q = (at_fraction(edge, t) for edge in (raw, image))
            local = cad.Vertex(*p).moved(pose.inverse()).center()
            expected = cad.Vector(local.X * .6, local.Y * .6, local.Z)
            self.assertLess((cad.Vertex(*expected).moved(pose).center() - q).length, 1.e-7)
            self.assertAlmostEqual(face.distance_to(cad.Vertex(*p)), 2., places=7)
            self.assertLess(face.distance_to(cad.Vertex(*q)), 1.e-7)

    def test_sector_wrap_in_world_coordinates_keeps_native_directed_angular_range(self):
        raw, face = ellipse(), side(stock())
        self.assert_locus(raw, closest_tilted_ellipse_on_cylinder(raw, face, sector=True), face)
        pose = cad.Pos(5., -7., 13.) * cad.Rot(-13., 23., 67.)
        reverse, moved_face = raw.reversed().moved(pose), face.moved(pose)
        self.assert_locus(reverse, closest_tilted_ellipse_on_cylinder(reverse, moved_face, sector=True),
                          moved_face, pose=pose)

    def test_inside_endpoints_do_not_hide_an_angular_gap_or_axial_rim(self):
        face = side(stock())
        for arc, message in ((ellipse(110., 410.), 'angular cylinder sector'),
                             (ellipse(28., 170.), 'angular cylinder sector'),
                             (ellipse(z=6.9), 'axial cylinder band')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                closest_tilted_ellipse_on_cylinder(arc, face, sector=True)
        with self.assertRaisesRegex(ValueError, 'finite cylindrical angular sector'):
            closest_tilted_ellipse_on_cylinder(ellipse(), side(stock(angle=360.)), sector=True)

    def test_pinned_sector_survives_roundtrip_and_refuses_new_crossing_until_restored(self):
        graph, support, sketch, receiver, key, index = fixture()
        source, target = graph.results[sketch.id], graph.results[support.id]
        link, geometry = make_surface_projection(sketch.id, source, key, support.id, target, index,
                                                 graph.body_names[support.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST)
        name, result = geometry.edges[0]
        self.assert_locus(dict(named_surface_projection_curves(source))[key], result, target.faces()[index])
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact tilted ellipse on a sector.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], TILTED_ELLIPSE_CYLINDER_SECTOR_ARCHIVE)
        self.assertEqual(opened.to_data(), graph.to_data())
        baseline = dict(opened.parameters)
        opened.set_parameters({**baseline, 'start': 45., 'end': 119.})
        current, image = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(current, name)
        self.assertLess(image.length, result.length)
        opened.set_parameters({**baseline, 'end': 153.})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'angular cylinder sector'):
            make_surface_projection(sketch.id, opened.results[sketch.id], key, support.id,
                                    opened.results[support.id], index, opened.body_names[support.id],
                                    closest=True, preserve_tilted_ellipse_sector=True)
        opened.set_parameters(baseline)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0], name)

    def test_native_panel_previews_exact_sector_ellipse_without_history_mutation(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, support, sketch, receiver, key, index = fixture()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        initial = manager.history_edit_graph.to_data()

        def choose(kind, title, *, allowed):
            selected = sketch.id if kind == 'sketch_curve' else support.id
            self.assertIn(selected, allowed)
            return selected

        owner.choose_sketch_link_source = choose
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        controller = panel.findChild(QtWidgets.QComboBox)
        controller.setCurrentIndex(controller.findData('closest'))
        session._picked_source = lambda: key
        session._picked_target = lambda: index
        manager._on_click()
        manager._on_click()
        preview, = session.preview_links
        self.assertEqual(preview['direction_mode'], TILTED_ELLIPSE_CYLINDER_SECTOR_CLOSEST)
        self.assertEqual(session.preview_geometry[0].edges[0][1].geom_type, cad.GeomType.ELLIPSE)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
