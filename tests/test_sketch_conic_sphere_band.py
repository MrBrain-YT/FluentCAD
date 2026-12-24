"""Finite Closest Point on native spherical latitude rims and mixed trims."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_surface_projection, validate_surface_projection
from UI.model.sketch_conic_sphere_band import (
    CONIC_SPHERE_BAND_ARCHIVE, CONIC_SPHERE_BAND_CLOSEST, closest_conic_on_sphere_band,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
from test_sketch_conic_sphere_sector import face_of, selected, source_arc, sphere_sector
import test_independent_sketch_projection as panel_fixture
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


class ConicSphereBandTest(unittest.TestCase):
    def assert_nearest(self, arc, face, result):
        for i in range(31):
            q = cad.Vertex(*arc.position_at(i/30.))
            self.assertAlmostEqual(face.distance_to(q), min(edge.distance_to(q) for edge in result.edges),
                                   delta=3.e-6)
        for left, right in zip(result.edges, result.edges[1:]):
            self.assertLess((left.position_at(1.)-right.position_at(0.)).length, 2.e-7)

    def test_exact_native_latitude_rims_and_great_circle_under_reversal(self):
        src, face = source_arc(-110., 80., 55.), face_of(sphere_sector(360., -22., 25.))
        out = closest_conic_on_sphere_band(src, face)
        self.assertEqual(out.roles, ('inside-bottom', 'inside-middle', 'inside-top'))
        self.assert_nearest(src, face, out)
        for i, latitude in ((0, -22.), (2, 25.)):
            edge = out.edges[i]
            self.assertAlmostEqual(edge.radius, 5.*math.cos(math.radians(latitude)))
            for t in (0., .33, .77, 1.):
                self.assertAlmostEqual(edge.position_at(t).Z, 5.*math.sin(math.radians(latitude)))
        self.assertAlmostEqual(out.edges[1].radius, 5.)
        reverse = closest_conic_on_sphere_band(src.reversed(), face)
        self.assertEqual(reverse.roles, tuple(reversed(out.roles)))
        for first, last in zip(out.edges, reversed(reverse.edges), strict=True):
            self.assertLess((first.position_at(0.)-last.position_at(1.)).length, 2.e-7)

    def test_separate_longitude_and_latitude_contacts_produce_ordered_exact_mixed_path(self):
        src, face = source_arc(-38., 96., 55.), face_of(sphere_sector(125., -40., 15.))
        out = closest_conic_on_sphere_band(src, face)
        self.assertEqual(out.roles, ('start-middle', 'inside-middle', 'inside-top'))
        self.assert_nearest(src, face, out)
        transform = cad.Pos(7., 2., -9.) * cad.Rot(23., -12., 46.)
        moved = closest_conic_on_sphere_band(src.moved(transform), face.moved(transform))
        self.assertEqual(out.roles, moved.roles)
        self.assert_nearest(src.moved(transform), face.moved(transform), moved)
        for first, second in zip(out.edges, moved.edges, strict=True):
            self.assertLess((first.moved(transform).position_at(.52)-second.position_at(.52)).length, 2.e-7)

    def test_long_trim_can_reenter_interior_without_relabeling_distinct_rims(self):
        arc, face = source_arc(-150., 170., 55.), face_of(sphere_sector(360., -22., 25.))
        result = closest_conic_on_sphere_band(arc, face)
        self.assertEqual(result.roles, ('inside-middle', 'inside-bottom', 'inside-middle', 'inside-top', 'inside-middle'))
        self.assert_nearest(arc, face, result)
        self.assertGreater(result.edges[1].length, 10.)
        self.assertGreater(result.edges[3].length, 10.)

    def test_wholly_clamped_and_corner_refusal_are_distinct(self):
        arc, face = source_arc(25., 70., 68.), face_of(sphere_sector(360., -10., 10.))
        out = closest_conic_on_sphere_band(arc, face)
        self.assertEqual(out.roles, ('inside-top',))
        self.assert_nearest(arc, face, out)
        with self.assertRaisesRegex(ValueError, 'reaches a trim corner'):
            closest_conic_on_sphere_band(source_arc(-38., 96., 55.), face_of(sphere_sector(125., -9., 15.)))
        with self.assertRaisesRegex(ValueError, 'reaching a pole'):
            closest_conic_on_sphere_band(source_arc(0., 180., 90.), face)
        with self.assertRaisesRegex(ValueError, 'uninterrupted longitude'):
            closest_conic_on_sphere_band(source_arc(0., 360., 55.), face_of(sphere_sector(330., -30., 25.)))

    def test_closed_ellipse_preserves_original_seam_and_wraps_both_rims(self):
        ellipse = source_arc(0., 360., 55.)
        face = face_of(sphere_sector(360., -22., 25.))
        outcome = closest_conic_on_sphere_band(ellipse, face)
        self.assertEqual(outcome.roles, (
            'inside-middle', 'inside-top', 'inside-middle', 'inside-bottom', 'inside-middle',
        ))
        self.assertEqual(outcome.pieces[0].domain[0], 0.)
        self.assertAlmostEqual(outcome.pieces[-1].domain[1], math.tau)
        self.assertTrue(cad.Wire(outcome.edges).is_closed)
        self.assertTrue(all(not arc.is_closed for arc in outcome.edges))
        seam = 5.*ellipse.position_at(0.).normalized()
        self.assertLess((outcome.edges[0].position_at(0.)-seam).length, 2.e-7)
        self.assertLess((outcome.edges[-1].position_at(1.)-seam).length, 2.e-7)
        self.assert_nearest(ellipse, face, outcome)
        reverse = closest_conic_on_sphere_band(ellipse.reversed(), face)
        self.assertEqual(reverse.roles, tuple(reversed(outcome.roles)))
        for first, last in zip(outcome.edges, reversed(reverse.edges), strict=True):
            self.assertLess((first.position_at(.2)-last.position_at(.8)).length, 2.e-7)
        pose = cad.Pos(-3., 12., 1.) * cad.Rot(20., -15., 45.)
        rotated = closest_conic_on_sphere_band(ellipse.moved(pose), face.moved(pose))
        for first, second in zip(outcome.edges, rotated.edges, strict=True):
            self.assertLess((first.moved(pose).position_at(.36)-second.position_at(.36)).length, 2.e-7)

    def test_complete_clamp_is_one_closed_small_circle_not_a_polygon(self):
        ellipse = source_arc(0., 360., 15.)
        face = face_of(sphere_sector(360., 30., 60.))
        outcome = closest_conic_on_sphere_band(ellipse, face)
        self.assertEqual(outcome.roles, ('inside-bottom',))
        rim, = outcome.edges
        self.assertTrue(rim.is_closed)
        self.assertEqual(rim.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(rim.radius, 5.*math.cos(math.pi/6.))
        self.assertAlmostEqual(rim.length, 2.*math.pi*rim.radius)
        self.assertAlmostEqual(rim.position_at(.47).Z, 2.5)
        self.assert_nearest(ellipse, face, outcome)

    def test_closed_circle_with_eccentric_center_still_follows_directed_radial_image(self):
        circle = cad.Edge.make_circle(4., plane=cad.Plane((1., 0., 0.))).rotate(cad.Axis.X, 42.)
        face = face_of(sphere_sector(360., -26., 31.))
        outcome = closest_conic_on_sphere_band(circle, face)
        self.assertTrue(cad.Wire(outcome.edges).is_closed)
        self.assertIn('inside-top', outcome.roles)
        self.assertIn('inside-bottom', outcome.roles)
        self.assert_nearest(circle, face, outcome)


def fixture(*, closed=False):
    body = _frozen(sphere_sector(360., -22., 25.))
    angle = math.radians(55.)
    source_plane = Feature.create('Tilted source plane', 'datum_plane', {
        'normal': [0., -math.sin(angle), math.cos(angle)], 'x_dir': [1., 0., 0.],
    })
    source = Feature.create('Elliptic arc', 'planar_sketch', {
        'points': {'c': [0., 0.]},
        'entities': [{'type': 'ellipse', 'center': 'c', 'radius_x': 8., 'radius_y': 4.,
                      'rotation': 'turn', 'is_closed': closed, 'start_angle': -110., 'end_angle': 80.}],
    }, source_plane.id)
    datum = Feature.create('Receiving workplane', 'datum_plane', {'origin': [0., 0., 3.]})
    dest = Feature.create('Projected path', 'planar_sketch', {'entities': []}, datum.id)
    return FeatureGraph([body, source_plane, source, datum, dest], {'turn': 0.}), body, source, dest


class LinkedConicSphereBandTest(unittest.TestCase):
    def test_same_mode_relink_archive_and_role_change_use_last_valid_exact_pieces(self):
        graph, body, source, dest = fixture()
        args = selected(graph, body, source)
        link, geometry = make_surface_projection(*args, closest=True)
        self.assertEqual(link['direction_mode'], CONIC_SPHERE_BAND_CLOSEST)
        roles = ['inside-bottom', 'inside-middle', 'inside-top']
        self.assertEqual(link['section_roles'], roles)
        for forged in (['inside-middle']*3, ['inside-top', 'inside-top', 'inside-middle']):
            with self.subTest(forged=forged), self.assertRaisesRegex(ValueError, 'native round closest path'):
                validate_surface_projection({**link, 'section_roles': forged})
        rebound, _ = make_surface_projection(*args, closest=True, link_id=link['id'], preserve_sphere_band_conic=True)
        self.assertEqual(rebound, link)
        graph.edit(dest.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'turn': 3.})
        current = graph.results[dest.id].linked_edges
        self.assertEqual([name for name, _ in current], [name for name, _ in geometry.edges])
        self.assertNotAlmostEqual(current[0][1].length, geometry.edges[0][1].length)
        graph.set_parameters({'turn': 180.})
        self.assertEqual(lost_projections(graph, dest.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(current, graph.results[dest.id].linked_edges)
        with TemporaryDirectory() as work:
            path = Path(work, 'Conic sphere latitude rim.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(path) as old:
                files = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CONIC_SPHERE_BAND_ARCHIVE)
            files['manifest.json'] = json.dumps({**manifest, 'version': CONIC_SPHERE_BAND_ARCHIVE - 1})
            with ZipFile(path, 'w') as archive:
                for name, data in files.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(path, include_feature_graph=True)

    def test_closed_topology_survives_archive_and_fails_closed_on_seam_role_change(self):
        graph, body, source, dest = fixture(closed=True)
        args = selected(graph, body, source)
        link, geometry = make_surface_projection(*args, closest=True)
        self.assertEqual(link['direction_mode'], CONIC_SPHERE_BAND_CLOSEST)
        self.assertEqual(link['section_topology'], [{'closed': True, 'types': ['CIRCLE']*5}])
        self.assertEqual(link['section_roles'][0], link['section_roles'][-1])
        invalid = [*link['section_roles']]
        invalid[0] = 'start-middle'
        with self.assertRaisesRegex(ValueError, 'native round closest path'):
            validate_surface_projection({**link, 'section_roles': invalid})
        rebound, _ = make_surface_projection(*args, closest=True, link_id=link['id'], preserve_sphere_band_conic=True)
        self.assertEqual(rebound, link)
        graph.edit(dest.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'turn': 3.})
        current = graph.results[dest.id].linked_edges
        self.assertEqual([name for name, _ in current], [name for name, _ in geometry.edges])
        self.assertNotAlmostEqual(current[0][1].length, geometry.edges[0][1].length)
        with TemporaryDirectory() as work:
            path = Path(work, 'Closed projected conic.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assertTrue(cad.Wire([edge for _, edge in opened.results[dest.id].linked_edges]).is_closed)
            group_fixture.assert_same_named_geometry(current, opened.results[dest.id].linked_edges)
        graph.set_parameters({'turn': 90.})
        self.assertEqual(lost_projections(graph, dest.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(current, graph.results[dest.id].linked_edges)

    def test_native_panel_review_displays_both_rims_and_commits_as_one_undo(self):
        self._check_native_panel(closed=False, pieces=3, lower=0, upper=2)

    def test_native_panel_labels_closed_chain_and_commits_the_whole_ring(self):
        self._check_native_panel(closed=True, pieces=5, lower=3, upper=1)

    def _check_native_panel(self, *, closed, pieces, lower, upper):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, body, source, dest = fixture(closed=closed)
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, dest, graph)
        owner = panel_fixture.IndependentSketchProjectionTest.owner(self, editor)

        def choose(kind, _title, *, allowed):
            chosen = source.id if kind == 'sketch_curve' else body.id
            self.assertIn(chosen, allowed)
            return chosen

        owner.choose_sketch_link_source = choose
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        mode = panel.findChild(QtWidgets.QComboBox, 'sketchSurfaceProjectionDirection')
        mode.setCurrentIndex(mode.findData('closest'))
        args = selected(graph, body, source)
        session = editor.sketch_modifier
        session._picked_source = lambda: args[2]
        session._picked_target = lambda: args[5]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], CONIC_SPHERE_BAND_CLOSEST)
        review = panel.findChild(SketchIntersectionReview)
        row = review.rows.topLevelItem(0)
        self.assertEqual(row.childCount(), pieces)
        self.assertIn('Lower boundary', row.child(lower).text(0))
        self.assertIn('Upper boundary', row.child(upper).text(0))
        self.assertEqual(session.preview_link['section_topology'][0]['closed'], closed)
        if closed:
            self.assertIn('Closed curve', ' '.join(row.text(i) for i in range(review.rows.columnCount())))
        self.assertEqual(editor.history_edit_graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        applied = editor.history_edit_graph.results[dest.id].linked_edges
        self.assertEqual(len(applied), pieces)
        self.assertEqual(cad.Wire([edge for _, edge in applied]).is_closed, closed)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
