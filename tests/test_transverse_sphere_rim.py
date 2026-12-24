"""Closest Point for elevated transverse conics on finite spherical rims."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_surface_projection
from UI.model.sketch_conic_sphere_band import (
    CONIC_SPHERE_BAND_CLOSEST, closest_transverse_conic_on_sphere_rim,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
from test_sketch_conic_sphere_sector import face_of, selected, sphere_sector
from test_zz_sketch_intersection_groups import assert_same_named_geometry
import test_independent_sketch_projection as panel_fixture
import test_sketch_scene_constraints as viewport_fixture


class TransverseSphereRimTest(unittest.TestCase):
    def assert_exact_rim(self, source, face, output, latitude):
        self.assertEqual(len(output.edges), 1)
        result = output.edges[0]
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(result.radius, 5.*math.cos(math.radians(latitude)))
        self.assertEqual(result.is_closed, source.is_closed)
        for i in range(37):
            query = cad.Vertex(*source.position_at(i/36.))
            self.assertAlmostEqual(face.distance_to(query), result.distance_to(query), delta=2.e-6)
        return result

    def test_closed_eccentric_ellipse_yields_exact_top_rim_with_source_seam(self):
        source = cad.Edge.make_ellipse(5., 2.5, plane=cad.Plane((1., -.4, 7.)))
        face = face_of(sphere_sector(360., -22., 31.))
        out = closest_transverse_conic_on_sphere_rim(source, face)
        self.assertEqual(out.roles, ('inside-top',))
        arc = self.assert_exact_rim(source, face, out, 31.)
        self.assertAlmostEqual(arc.length, 2.*math.pi*arc.radius)
        point = source.position_at(0.)
        point_azimuth = math.atan2(point.Y, point.X)
        self.assertAlmostEqual(arc.position_at(0.).X, arc.radius*math.cos(point_azimuth))
        self.assertAlmostEqual(arc.position_at(0.).Y, arc.radius*math.sin(point_azimuth))
        for t in (0., .15, .55, 1.):
            self.assertAlmostEqual(arc.position_at(t).Z, 5.*math.sin(math.radians(31.)))

    def test_open_displaced_circle_projects_to_lower_sector_arc_in_both_directions(self):
        source = cad.Edge.make_circle(3., plane=cad.Plane((.6, .3, -7.)), start_angle=12., end_angle=78.)
        face = face_of(sphere_sector(112., -30., 35.))
        out = closest_transverse_conic_on_sphere_rim(source, face)
        self.assertEqual(out.roles, ('inside-bottom',))
        arc = self.assert_exact_rim(source, face, out, -30.)
        back = closest_transverse_conic_on_sphere_rim(source.reversed(), face)
        self.assertEqual(back.roles, out.roles)
        pose = cad.Pos(11., -7., 4.) * cad.Rot(23., 42., -14.)
        moved = closest_transverse_conic_on_sphere_rim(source.moved(pose), face.moved(pose))
        for t in (0., .2, .5, .82, 1.):
            self.assertLess((arc.position_at(t)-back.edges[0].position_at(1.-t)).length, 2.e-7)
            self.assertLess((arc.moved(pose).position_at(t)-moved.edges[0].position_at(t)).length, 2.e-7)

    def test_short_arc_uses_the_actual_trim_and_not_the_unseen_wider_support(self):
        face = face_of(sphere_sector(360., -28., 40.))
        source = cad.Edge.make_circle(5., plane=cad.Plane((2., 0., 4.5)), start_angle=145., end_angle=215.)
        outcome = closest_transverse_conic_on_sphere_rim(source, face)
        self.assertEqual(outcome.roles, ('inside-top',))
        self.assert_exact_rim(source, face, outcome, 40.)
        complete = cad.Edge.make_circle(5., plane=cad.Plane((2., 0., 4.5)))
        with self.assertRaisesRegex(ValueError, 'not proven'):
            closest_transverse_conic_on_sphere_rim(complete, face)

    def test_rejects_reversal_poles_and_unsupported_clamping_instead_of_guessing(self):
        band = face_of(sphere_sector(360., -21., 34.))
        sector = face_of(sphere_sector(62., -21., 34.))
        source = cad.Edge.make_circle(4., plane=cad.Plane((.5, 0., 8.)), start_angle=10., end_angle=72.)
        with self.assertRaisesRegex(ValueError, 'longitude'):
            closest_transverse_conic_on_sphere_rim(source, sector)
        with self.assertRaisesRegex(ValueError, 'not proven'):
            closest_transverse_conic_on_sphere_rim(source, face_of(sphere_sector()))
        with self.assertRaisesRegex(ValueError, 'radial|azimuth|axis'):
            closest_transverse_conic_on_sphere_rim(cad.Edge.make_circle(3., plane=cad.Plane((5., 0., 8.))), band)
        with self.assertRaisesRegex(ValueError, 'above or below'):
            closest_transverse_conic_on_sphere_rim(source.translate((0., 0., -8.)), band)
        with self.assertRaisesRegex(ValueError, 'perpendicular'):
            closest_transverse_conic_on_sphere_rim(source.rotate(cad.Axis.X, 15.), band)


def _graph(*, circular):
    body = _frozen(sphere_sector(360., -28., 40.))
    source_plane = Feature.create('Transverse source plane', 'datum_plane', {'origin': [0., 0., 'lift']})
    entity = ({'type': 'circle', 'center': 'c', 'radius': 4.} if circular else
              {'type': 'ellipse', 'center': 'c', 'radius_x': 5., 'radius_y': 3., 'is_closed': True})
    source = Feature.create('Displaced closed conic', 'planar_sketch', {
        'points': {'c': [1., .2]}, 'entities': [entity],
    }, source_plane.id)
    datum = Feature.create('Receiving workplane', 'datum_plane', {'origin': [0., 0., 3.]})
    dest = Feature.create('Projected sphere rim', 'planar_sketch', {'entities': []}, datum.id)
    return FeatureGraph([body, source_plane, source, datum, dest], {'lift': 7.}), body, source, dest


class TransverseSphereRimLinkTest(unittest.TestCase):
    def test_named_circle_and_ellipse_preserve_native_rim_during_archive_and_relink(self):
        for circular in (True, False):
            with self.subTest(circular=circular):
                graph, body, source, dest = _graph(circular=circular)
                args = selected(graph, body, source)
                link, geometry = make_surface_projection(*args, closest=True)
                self.assertEqual(link['direction_mode'], CONIC_SPHERE_BAND_CLOSEST)
                self.assertEqual(link['section_roles'], ['inside-top'])
                self.assertEqual(link['section_topology'], [{'closed': True, 'types': ['CIRCLE']}])
                relink, candidate = make_surface_projection(
                    *args, closest=True, link_id=link['id'], preserve_sphere_band_conic=True)
                self.assertEqual(relink, link)
                assert_same_named_geometry(geometry.edges, candidate.edges)
                graph.edit(dest.id, parameters={'entities': [], 'links': [link]})
                graph.set_parameters({'lift': 2.})
                self.assertEqual(lost_projections(graph, dest.id)[0].identifier, link['id'])
                assert_same_named_geometry(geometry.edges, graph.results[dest.id].linked_edges)
                graph.set_parameters({'lift': 10.})
                self.assertEqual(lost_projections(graph, dest.id), ())
                with TemporaryDirectory() as work:
                    file = Path(work, 'Displaced conic .fcad')
                    save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
                    opened = load_snapshot(file, include_feature_graph=True)[-1]
                    self.assertEqual(opened.to_data(), graph.to_data())
                    assert_same_named_geometry(geometry.edges, opened.results[dest.id].linked_edges)

    def test_native_panel_previews_one_closed_rim_then_applies_one_graph_step(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, body, source, dest = _graph(circular=False)
        active, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, dest, graph)
        owner = panel_fixture.IndependentSketchProjectionTest.owner(self, active)

        def choose(kind, _title, *, allowed):
            identity = source.id if kind == 'sketch_curve' else body.id
            self.assertIn(identity, allowed)
            return identity

        owner.choose_sketch_link_source = choose
        before = active.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        mode = panel.findChild(QtWidgets.QComboBox, 'sketchSurfaceProjectionDirection')
        mode.setCurrentIndex(mode.findData('closest'))
        args = selected(graph, body, source)
        session = active.sketch_modifier
        session._picked_source = lambda: args[2]
        session._picked_target = lambda: args[5]
        active._on_click()
        active._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], CONIC_SPHERE_BAND_CLOSEST)
        self.assertEqual(active.history_edit_graph.to_data(), before)
        row = panel.findChild(SketchIntersectionReview).rows.topLevelItem(0)
        self.assertIn('Closed curve', row.text(0))
        self.assertEqual(row.childCount(), 1)
        self.assertIn('Upper boundary', row.child(0).text(0))
        panel.apply_button.click()
        panel.done_button.click()
        (_, edge), = active.history_edit_graph.results[dest.id].linked_edges
        self.assertTrue(edge.is_closed)
        self.assertTrue(active.undo_solid())
        self.assertEqual(active.history_edit_graph.to_data(), before)
