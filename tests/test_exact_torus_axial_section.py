"""Finite offset torus slices retain distinct inner/outer circles."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_torus_axial_section import (
    TORUS_AXIAL_ARCHIVE, TORUS_AXIAL_SECTION, exact_torus_axial_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


def plate(z=1., *, x=0., width=28., height=28., normal=(0, 0, 1)):
    return cad.Face.make_rect(width, height, cad.Plane((x, 0, z), z_dir=normal))


def wall(shape):
    return next(face for face in shape.faces() if face.geom_type == cad.GeomType.TORUS)


def fixture():
    ring = _frozen(cad.Solid.make_torus(8., 2.))
    sheet = _frozen(cad.Solid.extrude(plate(.5), (0., 0., -.2)))
    shifted = Feature.create('Shift the cross-section plate', 'move', {'translation': [0., 0., 'shift']}, sheet.id)
    support = Feature.create('Receiving workplane', 'datum_plane', {})
    sketch = Feature.create('Linked transverse circles', 'planar_sketch', {'entities': []}, support.id)
    return FeatureGraph([ring, sheet, shifted, support, sketch], {'shift': '0 mm'}), ring, shifted, sketch


def selection(graph, step, *, planar=False):
    shape = graph.results[step.id]
    faces = shape.faces()
    index = (max(range(len(faces)), key=lambda i: faces[i].normal_at().Z) if planar else
             next(i for i, face in enumerate(faces) if face.geom_type == cad.GeomType.TORUS))
    return step.id, shape, graph.body_names[step.id], index


class ExactTorusAxialSectionTest(TestCase):
    def assert_section(self, part, torus, face, station, *, pose=None):
        edge = part.edge
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        sign = -1 if part.role == 'torus-inner:1' else 1
        radius = 8. + sign * math.sqrt(4. - station ** 2)
        self.assertAlmostEqual(edge.radius, radius, places=7)
        for t in (0., .19, .43, .81, 1.):
            p = edge.position_at(t)
            self.assertLess(cad.Vertex(*p).distance_to(torus), 2.e-6)
            self.assertLess(cad.Vertex(*p).distance_to(face), 2.e-6)
            if pose is not None:
                p = cad.Vertex(*p).moved(pose.inverse()).center()
            self.assertAlmostEqual(p.Z, station, places=7)
            self.assertAlmostEqual(math.hypot(p.X, p.Y), radius, places=7)

    def test_exact_concentric_circles_on_both_sides_of_equator_and_on_native_seam(self):
        torus = wall(cad.Solid.make_torus(8., 2.))
        for station in (-1.25, 0., .75):
            with self.subTest(station=station):
                face = plate(station)
                parts = exact_torus_axial_sections(face, torus)
                self.assertEqual([x.role for x in parts], ['torus-inner:1', 'torus-outer:1'])
                for part in parts:
                    self.assertTrue(part.edge.is_closed)
                    self.assertAlmostEqual(part.edge.length, math.tau * part.edge.radius, places=7)
                    self.assert_section(part, torus, face, station)

    def test_flat_window_and_torus_sector_end_distinctly_and_keep_arc_after_rotation(self):
        phi = math.radians(15.)
        torus_frame = cad.Plane((0., 0., 0.), x_dir=(math.cos(phi), math.sin(phi), 0.))
        torus = wall(cad.Solid.make_torus(8., 2., torus_frame, major_angle=105.))
        face = plate(x=7., width=14.)
        parts = exact_torus_axial_sections(torus, face)
        self.assertEqual([x.role for x in parts], ['torus-inner:1', 'torus-outer:1'])
        pose = cad.Location((11., -7., 8.), (29., -31., 17.))
        moved_torus, moved_face = torus.moved(pose), face.moved(pose)
        moved = exact_torus_axial_sections(moved_face, moved_torus)
        self.assertEqual([x.role for x in moved], [x.role for x in parts])
        for before, after in zip(parts, moved, strict=True):
            self.assertFalse(before.edge.is_closed)
            self.assertAlmostEqual(before.edge.length, before.edge.radius * math.radians(75.), places=7)
            ends = sorted(math.degrees(math.atan2(v.center().Y, v.center().X)) for v in before.edge.vertices())
            self.assertAlmostEqual(ends[0], 15., places=6)
            self.assertAlmostEqual(ends[1], 90., places=6)
            self.assert_section(after, moved_torus, moved_face, 1., pose=pose)
            p = cad.Vertex(*before.edge.position_at(.43)).moved(pose).center()
            self.assertLess((p - after.edge.position_at(.43)).length, 2.e-6)

    def test_transverse_section_refuses_tangent_tilt_and_unreviewed_multiple_arcs(self):
        torus = wall(cad.Solid.make_torus(8., 2.))
        for face, reason in ((plate(z=2.), 'tangent station'), (plate(z=2.1), 'tangent station'),
                             (plate(normal=(.01, 0, 1)), 'perpendicular'),
                             (plate(width=2.), 'one unambiguous')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                exact_torus_axial_sections(torus, face)

    def test_archive_replay_keeps_inner_and_outer_ids_and_caches_last_valid_station(self):
        graph, first, second, sketch = fixture()
        link, geometry = make_face_pair_intersection(*selection(graph, first), *selection(graph, second, planar=True),
                                                     exact_torus_axial=True)
        self.assertEqual(link['direction_mode'], TORUS_AXIAL_SECTION)
        self.assertEqual(GroupSurfaceRepairPlan(link).settings, (TORUS_AXIAL_SECTION, None))
        self.assertEqual(link['section_roles'], ['torus-inner:1', 'torus-outer:1'])
        with self.assertRaisesRegex(ValueError, 'signed native circular branches'):
            validate_surface_projection({**link, 'section_roles': list(reversed(link['section_roles']))})
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '1 mm'})
        live = graph.results[sketch.id].linked_edges
        self.assertEqual([name for name, _ in live], [name for name, _ in geometry.edges])
        for (_, edge), sign in zip(live, (-1, 1), strict=True):
            self.assertAlmostEqual(edge.radius, 8. + sign * math.sqrt(1.75), places=7)
        graph.set_parameters({'shift': '1.5 mm'})
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(live, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Torus axial.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], TORUS_AXIAL_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': 704})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(filename, include_feature_graph=True)
        opened.set_parameters({'shift': '0 mm'})
        self.assertFalse(lost_projections(opened, sketch.id))
        group_fixture.assert_same_named_geometry(geometry.edges, opened.results[sketch.id].linked_edges)

    def test_native_panel_previews_inner_and_outer_circles_and_undoes_one_change(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactTorusAxial')
        meridian = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactTorusMeridian')
        self.assertIsNotNone(exact)
        self.assertTrue(meridian.isEnabled())
        exact.setChecked(True)
        self.assertFalse(meridian.isEnabled())
        session = editor.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second, planar=True)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], TORUS_AXIAL_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(review.rows.topLevelItemCount())],
                         ['Inner torus circle', 'Outer torus circle'])
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges), 2)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
