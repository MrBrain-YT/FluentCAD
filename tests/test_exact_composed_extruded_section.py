"""Composed station proof clips finite spline extrusions and their actual openings."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
from scipy.optimize import brentq

from UI.model.exact_affine_sketch_section import (
    EXACT_COMPOSED_EXTRUDED_SECTION, EXACT_COMPOSED_EXTRUDED_SECTION_ARCHIVE, EXACT_EXTRUDED_FACE_SECTION,
    exact_extruded_face_intersection,
)
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRUDE_SURFACE_KIND, SPLINE_SURFACE_EXTRUDE
from test_exact_affine_sketch_intersection import curves, f, fixture
from test_exact_extruded_face_intersection import ellipse_hole, face_graph
from test_spline_projection_openings import with_native_polygon_hole
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as section_fixture


def faces(height=6.):
    first, _ = curves()
    second = cad.Edge.make_bezier((0., 0., 0.), (3., 0., 4.), (10., 0., 0.))
    a = cad.Face.extrude(first.translate((0., 0., -.2)), (0., 0., height))
    b = cad.Face.extrude(second.translate((0., 5., 0.)), (0., -6., 0.))
    return a, b


def station(t):
    return 6. * t + 4. * t * t


def build(graph, first, second, **options):
    return make_face_pair_intersection(first.id, graph.results[first.id], None, 0,
                                       second.id, graph.results[second.id], None, 0,
                                       exact_extruded=True, **options)


def live_faces():
    graph, a, b, receiver = fixture()
    graph.edit(a.input_id, parameters={'origin': [0., 0., -.2]})
    graph.edit(b.input_id, parameters={'origin': [0., 8., 0.], 'normal': [0., -1., 0.],
                                       'x_dir': [1., 0., 0.]})
    graph.edit(b.id, parameters={**b.parameters, 'points': dict(zip(
        ('p0', 'p1', 'p2', 'p3'), ((2., 0.), (4., 4.), (6., 4.), (8., 0.)), strict=True))})
    ordered = []
    for sketch, distance in ((a, 1.2), (b, 'travel')):
        (key, _), = graph.results[sketch.id].projectable_curves
        ordered.append(Feature.create('Native generated surface', EXTRUDE_SURFACE_KIND,
                                      {'segment_key': key, 'distance': distance, SPLINE_SURFACE_EXTRUDE: True},
                                      sketch.id))
    graph = graph.inserting(len(graph.features)-1, ordered, parameters={**graph.parameters, 'travel': 16.})
    return graph, *ordered, receiver


class ComposedExtrudedGeometryTest(TestCase):
    def test_axial_trim_splits_the_exact_path_at_both_nonaffine_stations(self):
        first, second = faces(height=1.2)
        with self.assertRaisesRegex(ValueError, 'same native station law'):
            exact_extruded_face_intersection(first, second)
        segments = exact_extruded_face_intersection(first, second, allow_composed=True)
        self.assertEqual(len(segments), 2)
        r1, r2 = (1. - math.sqrt(.5))/2., (1. + math.sqrt(.5))/2.
        ends = sorted(e.position_at(t).X for e in segments for t in (0., 1.))
        np.testing.assert_allclose(ends, (0., station(r1), station(r2), 10.), atol=2.e-7)
        for segment in segments:
            self.assertEqual(segment.geom_type, cad.GeomType.BEZIER)
            self.assertLessEqual(segment.bounding_box(optimal=True).max.Z, 1. + 2.e-7)
            for t in (.1, .4, .8):
                point = cad.Vertex(*segment.position_at(t))
                self.assertLess(first.distance_to(point), 2.e-7)
                self.assertLess(second.distance_to(point), 2.e-7)

    def test_opening_on_the_nonlinear_trim_chart_is_clipped_in_true_world_station(self):
        first, second = faces()
        # At native parameters .32–.61 of the second face the overlap lies
        # entirely inside this axial UV strip. Its physical stations are not
        # 3.2 and 6.1: the base traverses x(t)=6t+4t².
        holed = with_native_polygon_hole(second, ((.32, -4.8), (.61, -4.8), (.61, -1.01), (.32, -1.01)))
        pose = cad.Pos(12., 4., -17.) * cad.Rot(22., -16., 53.)
        branches = exact_extruded_face_intersection(first.moved(pose), holed.moved(pose), allow_composed=True)
        self.assertEqual(len(branches), 2)
        inverse = pose.inverse()
        endpoints = sorted(cad.Vertex(*edge.position_at(t)).moved(inverse).center().X
                           for edge in branches for t in (0., 1.))
        np.testing.assert_allclose(endpoints, (0., station(.32), station(.61), 10.), atol=3.e-7)
        for percent, expect in ((.1, True), (.4, False), (.56, False), (.77, True), (.91, True)):
            x, z = station(percent), 8.*percent*(1.-percent)
            target = cad.Vertex(x, f(x), z).moved(pose)
            nearest = min(edge.distance_to(target) for edge in branches)
            if expect:
                self.assertLess(nearest, 3.e-7)
            else:
                self.assertGreater(nearest, .1)

    def test_exact_elliptic_opening_on_affine_face_uses_the_composed_section(self):
        first, second = faces()
        holed = ellipse_hole(first, (.52, -2.1), math.pi / 2., .5, .13)
        branches = exact_extruded_face_intersection(holed, second, allow_composed=True)
        self.assertEqual(len(branches), 2)

        def implicit(t):
            x, z = station(t), 8.*t*(1.-t)
            return ((x / 10. - .52) / .13)**2 + ((1.9-z) / .5)**2 - 1.

        left = brentq(implicit, .35, .61)
        right = brentq(implicit, .61, .9)
        actual = sorted(point.X for edge in branches for point in (edge.position_at(0.), edge.position_at(1.)))
        np.testing.assert_allclose(actual, (0., station(left), station(right), 10.), atol=3.e-7)
        for segment in branches:
            for t in (.2, .55, .85):
                point = cad.Vertex(*segment.position_at(t))
                self.assertLess(holed.distance_to(point), 2.e-7)
                self.assertLess(second.distance_to(point), 2.e-7)


class ComposedExtrudedHistoryTest(TestCase):
    def test_explicit_extruded_section_versions_the_composed_recipe_and_reopens(self):
        base, first, second, receiver = live_faces()
        original, _ = build(base, first, second)
        self.assertEqual(original['direction_mode'], EXACT_EXTRUDED_FACE_SECTION)
        base.set_parameters({**base.parameters, 'middle_x': '6 mm'})
        link, geometry = build(base, first, second)
        self.assertEqual(link['direction_mode'], EXACT_COMPOSED_EXTRUDED_SECTION)
        self.assertEqual(len(geometry.edges), 2)
        with self.assertRaisesRegex(ValueError, 'same native station law'):
            build(base, first, second, preserve_exact_extruded=EXACT_EXTRUDED_FACE_SECTION)
        base.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Clipped native crossing.fcad')
            downgraded = Path(folder, 'Legacy header.fcad')
            save_snapshot(path, base.latest_solid, [], [], feature_graph=base)
            with ZipFile(path) as archive, ZipFile(downgraded, 'w') as old:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_COMPOSED_EXTRUDED_SECTION_ARCHIVE)
                for name in archive.namelist():
                    old.writestr(name, json.dumps({**manifest, 'version': EXACT_COMPOSED_EXTRUDED_SECTION_ARCHIVE - 1}) if name == 'manifest.json'
                                 else archive.read(name))
            with self.assertRaisesRegex(ValueError, '[Ii]ntersection archive|surface projection archive'):
                load_snapshot(downgraded, include_feature_graph=True)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.set_parameters({**restored.parameters, 'middle_x': '6.3 mm'})
        self.assertFalse(lost_projections(restored, receiver.id))
        actual, = restored.feature_step(receiver.id).parameters['links']
        self.assertEqual((actual['direction_mode'], actual['section_topology']),
                         (EXACT_COMPOSED_EXTRUDED_SECTION, link['section_topology']))
        self.assertIn(receiver.id, [step.id for step in restored.deletion_order(second.id)])

    def test_native_face_picker_uses_exact_option_without_converting_the_rebuilt_edges(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, receiver = face_graph(clipped=True)
        graph.set_parameters({**graph.parameters, 'middle_x': '6 mm'})
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner, _ = section_fixture.SectionReviewControlsTest.owner(self, manager)
        section_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Body')
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        option = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactExtrusions')
        self.assertIsNotNone(option)
        option.setChecked(True)
        session = manager.sketch_modifier
        session.source = session.face = 0
        session._preview_faces((0,))
        preview, = session.preview_links
        self.assertEqual(preview['direction_mode'], EXACT_COMPOSED_EXTRUDED_SECTION)
        self.assertEqual(len(preview['section_topology']), 2)
        before = graph.to_data()
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        result = manager.history_edit_graph.results[receiver.id]
        self.assertEqual([edge.geom_type for _, edge in result.linked_edges], [cad.GeomType.BEZIER]*2)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
