"""Trim certification for a native central-plane spline projected on a sphere."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np

from test_round_face_modifications import _frozen
from test_sketch_central_conic_sphere import sphere
from test_sketch_central_spline_sphere import N, U, V, fixture, point3, selection, source_curve
from UI.model.feature_graph import FeatureGraph
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves
from UI.model.sketch_central_spline_sphere import (
    CENTRAL_SPLINE_SPHERE_CLOSEST, CENTRAL_SPLINE_SPHERE_TRIM_ARCHIVE, CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST,
    closest_central_spline_on_sphere, oblique_central_spline_mode,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot


def central_plane():
    return cad.Plane(origin=(0., 0., 0.), x_dir=U, z_dir=N)


def sector_body(*, start=-60., width=120., lower=-65., upper=22.):
    return cad.Solid.make_sphere(5., angle1=lower, angle2=upper, angle3=width).rotate(cad.Axis.Z, start)


def face_of(body):
    return next(face for face in body.faces() if face.geom_type == cad.GeomType.SPHERE)


def trimmed_fixture():
    baseline, old_body, spline, receiver = fixture()
    body = _frozen(sector_body())
    steps = [body if step.id == old_body.id else step for step in baseline.features]
    return FeatureGraph(steps, {'rad': 5., 'shift': 0.}), body, spline, receiver


class CentralSplineSphereTrimGeometryTest(TestCase):
    def assert_radial_arc(self, source, support, result, center=(0., 0., 0.)):
        center = cad.Vector(center)
        self.assertTrue(result.is_valid)
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        for t in np.linspace(0., 1., 25):
            q = source.position_at(float(t))
            expected = center + 5. * (q - center).normalized()
            self.assertLess(result.distance_to(point3(expected)), 2.e-8)
            self.assertLess(support.distance_to(point3(expected)), 2.e-8)
            self.assertAlmostEqual(support.distance_to(point3(q)), (q - expected).length, places=8)
        for station in (0., 1.):
            ray = source.position_at(station) - center
            got = result.position_at(station)
            self.assertLess((got - center - 5. * ray.normalized()).length, 2.e-8)

    def test_native_sector_across_longitude_wrap_and_band_keep_the_same_directed_arc(self):
        src, plane = source_curve(), central_plane()
        for support in (face_of(sector_body()), sphere(lower=-65., upper=22.), sphere(lower=-60.)):
            self.assertEqual(oblique_central_spline_mode(src, plane, support), CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST)
            for curve in (src, src.reversed()):
                result = closest_central_spline_on_sphere(curve, plane, support, trimmed=True)
                self.assertAlmostEqual(result.length, 5. * math.pi / 2., places=8)
                self.assert_radial_arc(curve, support, result)

    def test_rotated_trim_uses_native_sphere_axes_not_world_z(self):
        source, face = source_curve(), face_of(sector_body())
        pose = cad.Pos(9., 7., -4.) * cad.Rot(35., -20., 73.)
        origin = point3((0., 0., 0.)).moved(pose).center()
        x = point3(U).moved(pose).center() - origin
        z = point3(N).moved(pose).center() - origin
        result = closest_central_spline_on_sphere(source.moved(pose), cad.Plane(origin, x_dir=x, z_dir=z),
                                                  face.moved(pose), trimmed=True)
        self.assertAlmostEqual(result.length, 5. * math.pi / 2., places=8)
        self.assert_radial_arc(source.moved(pose), face.moved(pose), result, origin)

    def test_exact_latitude_and_longitude_proof_rejects_an_interior_excursion(self):
        original = source_curve()
        shifted = original.rotate(cad.Axis((0., 0., 0.), N), 60.)
        band = sphere(lower=-50., upper=60.)
        # Both endpoints of the tilted arc lie inside the band, its lowest
        # point does not. The original quadrant also crosses a missing wedge
        # whose two side rays must be discovered independently of endpoints.
        wedge = face_of(sector_body(start=15., width=330., lower=-70., upper=70.))
        for curve, support, error in ((shifted, band, 'latitude bounds'), (original, wedge, 'longitude bounds')):
            for t in (0., 1.):
                self.assertLess(support.distance_to(point3(5. * curve.position_at(t).normalized())), 1.e-7)
            self.assertGreater(support.distance_to(point3(5. * curve.position_at(.5).normalized())), .05)
            with self.assertRaisesRegex(ValueError, error):
                closest_central_spline_on_sphere(curve, central_plane(), support, trimmed=True)

    def test_polar_arc_remains_valid_only_if_azimuth_is_unrestricted(self):
        path = cad.Edge.make_bezier((2., 0., 0.), (3., 0., 1.), (1., 0., 3.), (0., 0., 2.))
        plane = cad.Plane((0., 0., 0.), x_dir=(1., 0., 0.), z_dir=(0., -1., 0.))
        cap = sphere(lower=-10.)
        result = closest_central_spline_on_sphere(path, plane, cap, trimmed=True)
        self.assert_radial_arc(path, cap, result)
        with self.assertRaisesRegex(ValueError, 'reaching a pole'):
            closest_central_spline_on_sphere(
                path, plane, face_of(sector_body(lower=-10., upper=90.)), trimmed=True)


class CentralSplineSphereTrimHistoryTest(TestCase):
    def test_trimmed_recipe_roundtrips_and_refuses_full_mode_or_a_lost_longitude(self):
        graph, body, spline, receiver = trimmed_fixture()
        args = selection(graph, body, spline)
        link, geometry = make_surface_projection(*args, closest=True)
        self.assertEqual(link['direction_mode'], CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST)
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['CIRCLE']}])
        identical, _ = make_surface_projection(*args, closest=True, preserve_central_sphere_spline_trim=True,
                                               link_id=link['id'])
        self.assertEqual(identical, link)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'complete spherical face'):
            make_surface_projection(*args, closest=True, preserve_central_sphere_spline=True)
        full, full_body, full_src, _ = fixture()
        full_args = selection(full, full_body, full_src)
        full_link, _ = make_surface_projection(*full_args, closest=True)
        self.assertEqual(full_link['direction_mode'], CENTRAL_SPLINE_SPHERE_CLOSEST)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'regular trimmed spherical face'):
            make_surface_projection(*full_args, closest=True, preserve_central_sphere_spline_trim=True)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            original, down = Path(folder, 'sector arc.fcad'), Path(folder, 'old.fcad')
            save_snapshot(original, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(original, include_feature_graph=True)[-1]
            with ZipFile(original) as archive, ZipFile(down, 'w') as legacy:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], CENTRAL_SPLINE_SPHERE_TRIM_ARCHIVE)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 645}) if name == 'manifest.json'
                                    else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(down)
        old = opened.feature_step(spline.id)
        turn = math.radians(65.)
        moved = {name: [x * math.cos(turn) - y * math.sin(turn), x * math.sin(turn) + y * math.cos(turn)]
                 for name, (x, y) in old.parameters['points'].items()}
        opened.edit(spline.id, parameters={**old.parameters, 'points': moved})
        (lost,) = lost_projections(opened, receiver.id)
        self.assertEqual(lost.identifier, link['id'])
        (stale,) = opened.results[receiver.id].linked_edges
        self.assertEqual(stale[0], geometry.edges[0][0])
        self.assertAlmostEqual(stale[1].length, geometry.edges[0][1].length)
        sources = dict(named_surface_projection_curves(opened.results[receiver.id]))
        self.assertNotIn(f'derived:{stale[0]}', sources)
        opened.edit(spline.id, parameters=old.parameters)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0], stale[0])

    def test_native_review_creates_one_arc_as_one_undo(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview
        import test_independent_sketch_projection as panel_fixture
        import test_sketch_scene_constraints as viewport_fixture

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, body, source, receiver = trimmed_fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = panel_fixture.IndependentSketchProjectionTest.owner(self, editor)
        owner.choose_sketch_link_source = lambda kind, _title, *, allowed: (source.id if kind == 'sketch_curve' else body.id)
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        picker = panel.findChild(QtWidgets.QComboBox)
        picker.setCurrentIndex(picker.findData('closest'))
        args = selection(graph, body, source)
        session = editor.sketch_modifier
        session._picked_source = lambda: args[2]
        session._picked_target = lambda: args[5]
        editor._on_click()
        editor._on_click()
        self.assertEqual(session.preview_link['direction_mode'], CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST)
        self.assertEqual(panel.findChild(SketchIntersectionReview).rows.topLevelItemCount(), 1)
        self.assertEqual(editor.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        (saved,) = editor.history_edit_graph.results[receiver.id].linked_edges
        self.assertEqual(saved[1].geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(saved[1].length, 5. * math.pi / 2.)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
