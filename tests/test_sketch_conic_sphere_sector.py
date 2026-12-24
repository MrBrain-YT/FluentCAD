"""Directed conic Closest Point pieces on finite spherical longitude sectors."""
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
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves, validate_surface_projection
from UI.model.sketch_conic_sphere_sector import (
    CONIC_SPHERE_SECTOR_ARCHIVE, CONIC_SPHERE_SECTOR_CLOSEST, closest_conic_on_sphere_sector,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
import test_independent_sketch_projection as panel_fixture
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


def source_arc(start=-38., end=147., tilt=24.):
    return cad.Edge.make_ellipse(8., 4., start_angle=start, end_angle=end).rotate(cad.Axis.X, tilt)


def sphere_sector(angle=84., lower=-90., upper=90.):
    return cad.Solid.make_sphere(5., angle1=lower, angle2=upper, angle3=angle)


def face_of(body):
    return next(face for face in body.faces() if face.geom_type == cad.GeomType.SPHERE)


class ConicSphereSectorTest(unittest.TestCase):
    def assert_nearest(self, source, face, result):
        for i in range(31):
            q = cad.Vertex(*source.position_at(i/30.))
            measured = face.distance_to(q)
            observed = min(edge.distance_to(q) for edge in result.edges)
            self.assertAlmostEqual(measured, observed, delta=3.e-6)

    def test_exact_great_circle_and_two_meridians_with_continuous_joint_points(self):
        arc, face = source_arc(), face_of(sphere_sector())
        path = closest_conic_on_sphere_sector(arc, face)
        self.assertEqual(path.roles, ('start-middle', 'inside-middle', 'end-middle'))
        self.assert_nearest(arc, face, path)
        for piece in path.pieces:
            self.assertAlmostEqual(piece.edge.radius, 5.)
            self.assertEqual(piece.edge.geom_type, cad.GeomType.CIRCLE)
        for left, right in zip(path.edges, path.edges[1:]):
            self.assertLess((left.position_at(1.)-right.position_at(0.)).length, 2.e-7)
        self.assertAlmostEqual(path.edges[0].position_at(.3).Y, 0.)
        phi = math.radians(84.)
        p = path.edges[-1].position_at(.6)
        self.assertAlmostEqual(p.Y*math.cos(phi) - p.X*math.sin(phi), 0.)

    def test_reversed_and_rigidly_moved_paths_keep_semantic_boundary_order(self):
        source, face = source_arc(), face_of(sphere_sector())
        forward = closest_conic_on_sphere_sector(source, face)
        reverse = closest_conic_on_sphere_sector(source.reversed(), face)
        self.assertEqual(reverse.roles, tuple(reversed(forward.roles)))
        for first, last in zip(forward.edges, reversed(reverse.edges), strict=True):
            self.assertLess((first.position_at(0.)-last.position_at(1.)).length, 2.e-7)
            self.assertAlmostEqual(first.length, last.length)
        rigid = cad.Pos(3., -9., 7.) * cad.Rot(24., 13., -27.)
        moved = closest_conic_on_sphere_sector(source.moved(rigid), face.moved(rigid))
        self.assertEqual(moved.roles, forward.roles)
        for first, next_edge in zip(forward.edges, moved.edges, strict=True):
            self.assertLess((first.moved(rigid).position_at(.65)-next_edge.position_at(.65)).length, 2.e-7)

    def test_ambiguity_poles_and_unsupported_latitude_bands_do_not_invent_geometry(self):
        face = face_of(sphere_sector())
        for arc, target, diagnostic in (
                (source_arc(-160., -100.), face, 'ambiguous between'),
                (source_arc(0., 180., 90.), face, 'reaching a pole'),
                (source_arc(tilt=0.), face, 'collapses to a point'),
                (source_arc(), face_of(sphere_sector(lower=-60.)), 'full latitude range'),
                (source_arc(10., 50.), face, 'does not use a spherical longitude'),
        ):
            with self.subTest(diagnostic=diagnostic), self.assertRaisesRegex(ValueError, diagnostic):
                closest_conic_on_sphere_sector(arc, target)


def fixture():
    body = _frozen(sphere_sector())
    angle = math.radians(24.)
    source_plane = Feature.create('Tilted source plane', 'datum_plane', {
        'normal': [0., -math.sin(angle), math.cos(angle)], 'x_dir': [1., 0., 0.],
    })
    source = Feature.create('Elliptic arc', 'planar_sketch', {
        'points': {'c': [0., 0.]},
        'entities': [{'type': 'ellipse', 'center': 'c', 'radius_x': 8., 'radius_y': 4.,
                      'rotation': 'turn', 'is_closed': False, 'start_angle': -38., 'end_angle': 147.}],
    }, source_plane.id)
    datum = Feature.create('Receiving workplane', 'datum_plane', {'origin': [0., 0., 3.]})
    dest = Feature.create('Projected path', 'planar_sketch', {'entities': []}, datum.id)
    return FeatureGraph([body, source_plane, source, datum, dest], {'turn': 0.}), body, source, dest


def selected(graph, body, source):
    solid = graph.results[body.id]
    i = next(i for i, face in enumerate(solid.faces()) if face.geom_type == cad.GeomType.SPHERE)
    (key, _), = named_surface_projection_curves(graph.results[source.id])
    return source.id, graph.results[source.id], key, body.id, solid, i, graph.body_names[body.id]


class LinkedConicSphereSectorTest(unittest.TestCase):
    def test_mode_witnesses_save_relink_and_keep_last_valid_after_role_change(self):
        graph, body, source, dest = fixture()
        args = selected(graph, body, source)
        link, geometry = make_surface_projection(*args, closest=True)
        self.assertEqual(link['direction_mode'], CONIC_SPHERE_SECTOR_CLOSEST)
        roles = ['start-middle', 'inside-middle', 'end-middle']
        self.assertEqual(link['section_roles'], roles)
        with self.assertRaisesRegex(ValueError, 'native round closest path'):
            validate_surface_projection({**link, 'section_roles': ['inside-middle'] * 3})
        with self.assertRaisesRegex(ValueError, 'native round closest path'):
            validate_surface_projection({**link, 'section_roles': ['inside-middle', 'start-middle', 'end-middle']})
        rebound, _ = make_surface_projection(*args, closest=True, link_id=link['id'], preserve_sphere_sector_conic=True)
        self.assertEqual(rebound, link)
        graph.edit(dest.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'turn': 3.})
        current = graph.results[dest.id].linked_edges
        self.assertEqual([name for name, _ in current], [name for name, _ in geometry.edges])
        self.assertNotAlmostEqual(current[0][1].length, geometry.edges[0][1].length)
        graph.set_parameters({'turn': 30.})
        self.assertEqual(lost_projections(graph, dest.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(current, graph.results[dest.id].linked_edges)
        with TemporaryDirectory() as work:
            path = Path(work, 'Conic sphere sector.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(path) as old:
                files = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CONIC_SPHERE_SECTOR_ARCHIVE)
            files['manifest.json'] = json.dumps({**manifest, 'version': CONIC_SPHERE_SECTOR_ARCHIVE - 1})
            with ZipFile(path, 'w') as archive:
                for name, data in files.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(path, include_feature_graph=True)

    def test_native_panel_previews_boundary_pieces_before_one_undoable_apply(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, body, source, dest = fixture()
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
        self.assertEqual(session.preview_link['direction_mode'], CONIC_SPHERE_SECTOR_CLOSEST)
        self.assertEqual(len(session.preview), 3)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItem(0).childCount(), 3)
        self.assertIn('Start side boundary', review.rows.topLevelItem(0).child(0).text(0))
        self.assertEqual(editor.history_edit_graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertEqual(len(editor.history_edit_graph.results[dest.id].linked_edges), 3)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
