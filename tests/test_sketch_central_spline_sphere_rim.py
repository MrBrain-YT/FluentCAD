"""Whole-trace native closest arcs on the upper or lower latitude rim."""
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
from test_sketch_central_spline_sphere import N, U, fixture, point3, selection, source_curve
from test_sketch_central_spline_sphere_trim import central_plane, sector_body
from UI.model.feature_graph import FeatureGraph
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves
from UI.model.sketch_central_spline_sphere import (
    CENTRAL_SPLINE_SPHERE_LOWER_RIM, CENTRAL_SPLINE_SPHERE_RIM_ARCHIVE, CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST,
    CENTRAL_SPLINE_SPHERE_UPPER_RIM, closest_central_spline_on_sphere_rim, oblique_central_spline_mode,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_spline_meridian_closest import MERIDIAN_SPLINE_MODES_BY_KIND
from UI.model.snapshot import load_snapshot, save_snapshot


LOWER_POINTS = ((.3, 2.), (.9, 2.5), (1.5, 2.8), (2., 2.))
UPPER_POINTS = tuple((x, -y) for x, y in LOWER_POINTS)


def rim_fixture():
    graph, source_body, spline, receiver = fixture()
    band = _frozen(sector_body(start=0., width=360., lower=-15., upper=16.))
    graph = FeatureGraph([step if step.id != source_body.id else band for step in graph.features], graph.parameters)
    graph.edit(spline.id, parameters={**spline.parameters, 'points': {f'p{i}': list(point)
                                                                  for i, point in enumerate(LOWER_POINTS)}})
    return graph, band, spline, receiver


class CentralSplineSphereRimTest(TestCase):
    def assert_native_rim(self, source, support, result, latitude):
        angle = math.radians(latitude)
        self.assertTrue(result.is_valid)
        self.assertFalse(result.is_closed)
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(result.radius, 5. * math.cos(angle), places=8)
        self.assertAlmostEqual(result.arc_center.Z, 5. * math.sin(angle), places=8)
        for t in np.linspace(0., 1., 21):
            ray = source.position_at(float(t))
            expected = 5. * math.sin(angle) * cad.Vector(0, 0, 1)
            expected += 5. * math.cos(angle) * cad.Vector(ray.X, ray.Y, 0.).normalized()
            self.assertLess(result.distance_to(point3(expected)), 2.e-8)
            self.assertLess(support.distance_to(point3(expected)), 2.e-8)
            self.assertAlmostEqual(support.distance_to(point3(ray)), (expected - ray).length, places=7)
            if t in (0., 1.):
                self.assertLess((result.position_at(float(t)) - expected).length, 2.e-8)

    def test_weighted_upper_and_lower_rims_are_directed_exact_native_arcs(self):
        support = sphere(lower=-15., upper=16.)
        for points, latitude, mode in ((LOWER_POINTS, -15., CENTRAL_SPLINE_SPHERE_LOWER_RIM),
                                       (UPPER_POINTS, 16., CENTRAL_SPLINE_SPHERE_UPPER_RIM)):
            source = source_curve(points)
            with self.subTest(mode=mode):
                self.assertEqual(oblique_central_spline_mode(source, central_plane(), support), mode)
                for edge in (source, source.reversed()):
                    projected = closest_central_spline_on_sphere_rim(edge, central_plane(), support, mode)
                    self.assert_native_rim(edge, support, projected, latitude)

    def test_rim_uses_rotated_sphere_axis_and_origin(self):
        source, support = source_curve(LOWER_POINTS), sphere(lower=-15., upper=16.)
        original = closest_central_spline_on_sphere_rim(source, central_plane(), support, CENTRAL_SPLINE_SPHERE_LOWER_RIM)
        pose = cad.Pos(11., -7., 8.) * cad.Rot(-51., 29., 124.)
        center = point3((0., 0., 0.)).moved(pose).center()
        u = point3(U).moved(pose).center() - center
        n = point3(N).moved(pose).center() - center
        result = closest_central_spline_on_sphere_rim(source.moved(pose), cad.Plane(center, x_dir=u, z_dir=n),
                                                    support.moved(pose), CENTRAL_SPLINE_SPHERE_LOWER_RIM)
        for t in (0., .11, .38, .73, 1.):
            self.assertLess((result.position_at(t) - point3(original.position_at(t)).moved(pose).center()).length, 2.e-8)

    def test_internal_knots_reproduce_the_same_directed_rim(self):
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        from OCP.GeomConvert import GeomConvert
        from UI.model.curve_spans import make_curve_edge

        source, support = source_curve(UPPER_POINTS), sphere(lower=-15., upper=16.)
        spline = GeomConvert.CurveToBSplineCurve_s(BRepAdaptor_Curve(source.wrapped).Bezier())
        spline.InsertKnot(.37, 2, 1.e-10, True)
        spline.InsertKnot(.68, 3, 1.e-10, True)
        multi = make_curve_edge(spline)
        mode = CENTRAL_SPLINE_SPHERE_UPPER_RIM
        expected = closest_central_spline_on_sphere_rim(source, central_plane(), support, mode)
        actual = closest_central_spline_on_sphere_rim(multi, central_plane(), support, mode)
        for t in (0., .2, .4, .58, .77, 1.):
            self.assertLess((actual.position_at(t) - expected.position_at(t)).length, 2.e-8)

    def test_interior_reentry_opposite_rim_wedge_and_azimuth_reversal_fail_closed(self):
        support = sphere(lower=-15., upper=16.)
        mode = CENTRAL_SPLINE_SPHERE_LOWER_RIM
        mixed = source_curve((LOWER_POINTS[0], (.9, -4.), (1.5, -4.), LOWER_POINTS[-1]))
        self.assertEqual(oblique_central_spline_mode(mixed, central_plane(), support), CENTRAL_SPLINE_SPHERE_TRIM_CLOSEST)
        with self.assertRaisesRegex(ValueError, 'same spherical latitude rim'):
            closest_central_spline_on_sphere_rim(mixed, central_plane(), support, mode)
        with self.assertRaisesRegex(ValueError, 'same spherical latitude rim'):
            closest_central_spline_on_sphere_rim(source_curve(UPPER_POINTS), central_plane(), support, mode)
        with self.assertRaisesRegex(ValueError, 'full-longitude'):
            closest_central_spline_on_sphere_rim(source_curve(LOWER_POINTS), central_plane(),
                                                sphere(angle=335., lower=-15., upper=16.), mode)
        confused = source_curve(((.3, 2.), (1., 3.), (2.5, 2.4), (2., 2.)))
        with self.assertRaisesRegex(ValueError, 'reverses'):
            closest_central_spline_on_sphere_rim(confused, central_plane(), support, mode)

    def test_history_reopens_and_never_switches_a_lost_lower_rim_to_the_upper_rim(self):
        graph, band, spline, receiver = rim_fixture()
        args = selection(graph, band, spline)
        mode = CENTRAL_SPLINE_SPHERE_LOWER_RIM
        link, geometry = make_surface_projection(*args, closest=True)
        self.assertEqual(link['direction_mode'], mode)
        self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['CIRCLE']}])
        repeated, _ = make_surface_projection(*args, closest=True, preserve_central_sphere_spline_rim=mode,
                                               link_id=link['id'])
        self.assertEqual(repeated, link)
        with self.assertRaisesRegex(ValueError, 'original mode'):
            make_surface_projection(*args, closest=True, preserve_central_sphere_spline_rim=mode,
                                    preserve_round_spline=MERIDIAN_SPLINE_MODES_BY_KIND[cad.GeomType.SPHERE])

        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'same spherical latitude rim'):
            make_surface_projection(*args, closest=True, preserve_central_sphere_spline_rim=CENTRAL_SPLINE_SPHERE_UPPER_RIM)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            original, downgrade = Path(folder, 'Lower latitude rim.fcad'), Path(folder, 'Previous version.fcad')
            save_snapshot(original, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(original, include_feature_graph=True)[-1]
            with ZipFile(original) as archive, ZipFile(downgrade, 'w') as legacy:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], CENTRAL_SPLINE_SPHERE_RIM_ARCHIVE)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 647}) if name == 'manifest.json'
                                    else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(downgrade)
        (old_name, old_edge), = geometry.edges
        (reopened_name, reopened_edge), = opened.results[receiver.id].linked_edges
        self.assertEqual(old_name, reopened_name)
        self.assertAlmostEqual(old_edge.length, reopened_edge.length, places=8)
        prior = opened.feature_step(spline.id)
        opened.edit(spline.id, parameters={**prior.parameters,
                    'points': {f'p{i}': list(point) for i, point in enumerate(UPPER_POINTS)}})
        current, _ = make_surface_projection(*selection(opened, band, spline), closest=True)
        self.assertEqual(current['direction_mode'], CENTRAL_SPLINE_SPHERE_UPPER_RIM)
        (lost,) = lost_projections(opened, receiver.id)
        self.assertEqual(lost.identifier, link['id'])
        self.assertNotIn(f'derived:{old_name}', dict(named_surface_projection_curves(opened.results[receiver.id])))
        opened.edit(spline.id, parameters=prior.parameters)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0], old_name)

    def test_closest_review_previews_then_commits_the_rim_in_one_undo(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview
        import test_independent_sketch_projection as panel_fixture
        import test_sketch_scene_constraints as viewport_fixture

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, body, source, receiver = rim_fixture()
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
        self.assertEqual(session.preview_link['direction_mode'], CENTRAL_SPLINE_SPHERE_LOWER_RIM)
        rows = panel.findChild(SketchIntersectionReview).rows
        self.assertEqual(rows.topLevelItemCount(), 1)
        row = rows.topLevelItem(0)
        captions = [row.text(0), row.toolTip(0)] + [row.child(i).text(0) for i in range(row.childCount())]
        self.assertTrue(any('Lower spherical rim' in caption for caption in captions), captions)
        self.assertEqual(editor.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        (saved,) = editor.history_edit_graph.results[receiver.id].linked_edges
        self.assertEqual(saved[1].geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(saved[1].arc_center.Z, 5. * math.sin(math.radians(-15.)), places=8)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
