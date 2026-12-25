"""Finite longitude trims are checked over a whole nearest latitude arc."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np

from test_round_face_modifications import _frozen
from test_sketch_central_spline_sphere import fixture, point3, selection, source_curve
import test_sketch_central_spline_sphere_rim as rim_fixture
from test_sketch_central_spline_sphere_rim import (
    LOWER_POINTS, UPPER_POINTS,
)
from test_sketch_central_spline_sphere_trim import central_plane, face_of, sector_body
from UI.model.feature_graph import FeatureGraph
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves
from UI.model.sketch_central_spline_sphere import (
    CENTRAL_SPLINE_SPHERE_LOWER_RIM, CENTRAL_SPLINE_SPHERE_SECTOR_LOWER_RIM,
    CENTRAL_SPLINE_SPHERE_SECTOR_RIM_ARCHIVE, CENTRAL_SPLINE_SPHERE_SECTOR_UPPER_RIM,
    closest_central_spline_on_sphere_rim, oblique_central_spline_mode,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture_for_rim(*, start=-30., width=75., upper=False):
    base, old_body, spline, receiver = fixture()
    band = _frozen(sector_body(start=start, width=width, lower=-15., upper=16.))
    graph = FeatureGraph([step if step.id != old_body.id else band for step in base.features], base.parameters)
    points = UPPER_POINTS if upper else LOWER_POINTS
    graph.edit(spline.id, parameters={**spline.parameters, 'points': {f'p{i}': list(point)
                                                                  for i, point in enumerate(points)}})
    return graph, band, spline, receiver


class CentralSplineSphereSectorRimTest(TestCase):
    assert_native_rim = rim_fixture.CentralSplineSphereRimTest.assert_native_rim

    def test_native_lower_and_upper_rims_on_finite_longitudes_with_reversal(self):
        for points, start, width, latitude, mode in (
                (LOWER_POINTS, -30., 75., -15., CENTRAL_SPLINE_SPHERE_SECTOR_LOWER_RIM),
                (UPPER_POINTS, -140., 77., 16., CENTRAL_SPLINE_SPHERE_SECTOR_UPPER_RIM)):
            source = source_curve(points)
            face = face_of(sector_body(start=start, width=width, lower=-15., upper=16.))
            with self.subTest(mode=mode):
                self.assertEqual(oblique_central_spline_mode(source, central_plane(), face), mode)
                for edge in (source, source.reversed()):
                    projected = closest_central_spline_on_sphere_rim(edge, central_plane(), face, mode)
                    self.assert_native_rim(edge, face, projected, latitude)

    def test_accepted_exact_endpoint_on_each_side_keeps_the_same_directed_arc(self):
        source, plane = source_curve(LOWER_POINTS), central_plane()
        first, end = [source.position_at(t) for t in (0., 1.)]
        angle = lambda p: math.degrees(math.atan2(p.Y, p.X))
        low, high = sorted((angle(first), angle(end)))
        face = face_of(sector_body(start=low, width=high - low, lower=-15., upper=16.))
        projected = closest_central_spline_on_sphere_rim(source, plane, face, CENTRAL_SPLINE_SPHERE_SECTOR_LOWER_RIM)
        self.assert_native_rim(source, face, projected, -15.)
        for t in (0., 1.):
            endpoint = projected.position_at(t)
            ray = source.position_at(t)
            self.assertAlmostEqual(math.atan2(endpoint.Y, endpoint.X), math.atan2(ray.Y, ray.X), places=8)

    def test_endpoints_inside_do_not_hide_a_crossing_through_a_missing_wedge(self):
        source, plane = source_curve(LOWER_POINTS), central_plane()
        face = face_of(sector_body(start=2., width=356., lower=-15., upper=16.))
        full = face_of(sector_body(start=0., width=360., lower=-15., upper=16.))
        rim = closest_central_spline_on_sphere_rim(source, plane, full, CENTRAL_SPLINE_SPHERE_LOWER_RIM)
        for t in (0., 1.):
            self.assertLess(face.distance_to(point3(rim.position_at(t))), 1.e-7)
        self.assertGreater(max(face.distance_to(point3(rim.position_at(t))) for t in np.linspace(.1, .9, 41)), .05)
        for curve in (source, source.reversed()):
            with self.assertRaisesRegex(ValueError, 'longitude bounds'):
                closest_central_spline_on_sphere_rim(curve, plane, face, CENTRAL_SPLINE_SPHERE_SECTOR_LOWER_RIM)
        graph, body, spline, _ = fixture_for_rim(start=2., width=356.)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'longitude bounds'):
            make_surface_projection(*selection(graph, body, spline), closest=True)

    def test_distinct_full_and_sector_modes_cannot_be_substituted_on_relink(self):
        sector, body, spline, _ = fixture_for_rim()
        full, band, other, _ = fixture_for_rim(start=0., width=360.)
        cap_args, band_args = selection(sector, body, spline), selection(full, band, other)
        for args, wrong, message in ((cap_args, CENTRAL_SPLINE_SPHERE_LOWER_RIM, 'full-longitude'),
                                     (band_args, CENTRAL_SPLINE_SPHERE_SECTOR_LOWER_RIM, 'partial-longitude')):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(SurfaceProjectionReferenceLost, message):
                make_surface_projection(*args, closest=True, preserve_central_sphere_spline_rim=wrong)
        sector_link, _ = make_surface_projection(*cap_args, closest=True)
        band_link, _ = make_surface_projection(*band_args, closest=True)
        self.assertEqual(sector_link['direction_mode'], CENTRAL_SPLINE_SPHERE_SECTOR_LOWER_RIM)
        self.assertEqual(band_link['direction_mode'], CENTRAL_SPLINE_SPHERE_LOWER_RIM)

    def test_archive_replay_keeps_side_and_drops_source_when_azimuth_leaves_sector(self):
        graph, body, spline, receiver = fixture_for_rim()
        args = selection(graph, body, spline)
        mode = CENTRAL_SPLINE_SPHERE_SECTOR_LOWER_RIM
        link, geometry = make_surface_projection(*args, closest=True)
        same, _ = make_surface_projection(*args, closest=True, link_id=link['id'], preserve_central_sphere_spline_rim=mode)
        self.assertEqual(same, link)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot, old = Path(work, 'Finite longitude rim.fcad'), Path(work, 'Version without sector rim.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive, ZipFile(old, 'w') as legacy:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], CENTRAL_SPLINE_SPHERE_SECTOR_RIM_ARCHIVE)
                for name in archive.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 648}) if name == 'manifest.json'
                                    else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(old)
        (name, expected), = geometry.edges
        (actual_name, actual), = opened.results[receiver.id].linked_edges
        self.assertEqual(actual_name, name)
        self.assertAlmostEqual(actual.length, expected.length, places=8)
        prior = opened.feature_step(spline.id)
        opened.edit(spline.id, parameters={**prior.parameters, 'points': {**prior.parameters['points'], 'p0': [-.4, 2.]}})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'longitude bounds'):
            make_surface_projection(*selection(opened, body, spline), closest=True,
                                    preserve_central_sphere_spline_rim=mode)
        (lost,) = lost_projections(opened, receiver.id)
        self.assertEqual(lost.identifier, link['id'])
        self.assertNotIn(f'derived:{name}', dict(named_surface_projection_curves(opened.results[receiver.id])))
        opened.edit(spline.id, parameters=prior.parameters)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0], name)

    def test_interactive_upper_sector_review_has_the_correct_rim_label_and_cancel_is_read_only(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview
        import test_independent_sketch_projection as panel_fixture
        import test_sketch_scene_constraints as viewport_fixture

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, body, source, receiver = fixture_for_rim(start=-140., width=77., upper=True)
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
        self.assertEqual(session.preview_link['direction_mode'], CENTRAL_SPLINE_SPHERE_SECTOR_UPPER_RIM)
        rows = panel.findChild(SketchIntersectionReview).rows
        self.assertEqual(rows.topLevelItemCount(), 1)
        row = rows.topLevelItem(0)
        captions = [row.text(0), row.toolTip(0)] + [row.child(i).text(0) for i in range(row.childCount())]
        self.assertTrue(any('Upper spherical rim' in caption for caption in captions), captions)
        self.assertEqual(editor.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(editor.sketch_modifier)
        self.assertEqual(editor.history_edit_graph.to_data(), before)
