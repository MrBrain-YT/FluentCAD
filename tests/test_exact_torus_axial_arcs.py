"""Finite transverse torus arcs keep radial families and angular identities."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_torus_axial_section import (
    TORUS_AXIAL_ARCS_ARCHIVE, TORUS_AXIAL_ARCS_SECTION, TORUS_AXIAL_ARCHIVE,
    exact_torus_axial_arcs, exact_torus_axial_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_torus_axial_section import selection, wall
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


CENTERS = ((9.9, 0.), (-9.9, 0.))
HOLE_RADIUS = .85
EXPECTED = ['torus-inner:1', 'torus-outer-sector-3:1', 'torus-outer-sector-7:1']


def perforated(centers=CENTERS, z=.5, hole=HOLE_RADIUS):
    outer = cad.Face.make_rect(30., 30., cad.Plane((0., 0., z))).outer_wire()
    holes = [cad.Wire.make_circle(hole, cad.Plane((x, y, z))) for x, y in centers]
    return cad.Face(outer, holes)


def fixture(centers=CENTERS):
    torus = _frozen(cad.Solid.make_torus(8., 2.))
    sheet = _frozen(cad.Solid.extrude(perforated(centers), (0., 0., -.2)))
    shifted = Feature.create('Shift perforated sheet', 'move', {'translation': [0., 0., 'shift']}, sheet.id)
    support = Feature.create('Receiving workplane', 'datum_plane', {})
    sketch = Feature.create('Torus clipped sections', 'planar_sketch', {'entities': []}, support.id)
    return FeatureGraph([torus, sheet, shifted, support, sketch], {'shift': '0 mm'}), torus, shifted, sketch


def cut_pair(graph, first, second):
    return make_face_pair_intersection(*selection(graph, first), *selection(graph, second, planar=True),
                                       exact_torus_axial_arcs=True)


class ExactTorusAxialArcsTest(TestCase):
    def assert_radial_geometry(self, part, torus, plate, z, *, pose=None):
        radius = 8. + (-1 if part.role.startswith('torus-inner') else 1) * math.sqrt(4. - z*z)
        self.assertEqual(part.edge.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(part.edge.radius, radius, places=7)
        for t in (0., .17, .41, .83, 1.):
            p = part.edge.position_at(t)
            v = cad.Vertex(*p)
            self.assertLess(v.distance_to(torus), 2.e-6)
            self.assertLess(v.distance_to(plate), 2.e-6)
            if pose is not None:
                p = v.moved(pose.inverse()).center()
            self.assertAlmostEqual(math.hypot(p.X, p.Y), radius, places=7)
            self.assertAlmostEqual(p.Z, z, places=7)

    def test_two_or_three_exact_outer_arcs_have_expected_endpoint_and_arc_measures(self):
        torus = wall(cad.Solid.make_torus(8., 2.))
        for centers, roles, sweeps in (
            (CENTERS, EXPECTED, (math.pi, math.pi)),
            ((*CENTERS, (0., 9.9)), ['torus-inner:1', 'torus-outer-sector-2:1',
                                    'torus-outer-sector-4:1', 'torus-outer-sector-7:1'],
             (math.pi/2, math.pi/2, math.pi)),
        ):
            with self.subTest(holes=len(centers)):
                plate = perforated(centers)
                parts = exact_torus_axial_arcs(torus, plate)
                self.assertEqual([x.role for x in parts], roles)
                self.assertTrue(parts[0].edge.is_closed)
                radius = parts[1].edge.radius
                half_cut = math.acos((radius**2 + 9.9**2 - HOLE_RADIUS**2)/(2.*radius*9.9))
                for part, uncut in zip(parts[1:], sweeps, strict=True):
                    self.assertFalse(part.edge.is_closed)
                    self.assertAlmostEqual(part.edge.length, radius*(uncut - 2*half_cut), places=6)
                    for endpoint in part.edge.vertices():
                        point = endpoint.center()
                        self.assertAlmostEqual(min(math.hypot(point.X-x, point.Y-y) for x, y in centers),
                                               HOLE_RADIUS, places=6)
                for part in parts:
                    self.assert_radial_geometry(part, torus, plate, .5)
                with self.assertRaisesRegex(ValueError, 'one unambiguous'):
                    exact_torus_axial_sections(torus, plate)

    def test_boundaries_and_periodic_seam_do_not_reorder_sectors_under_rotation(self):
        torus = wall(cad.Solid.make_torus(8., 2.))
        for z, center_radius in ((0., 10.), (-.75, 9.9), (.75, 9.9)):
            with self.subTest(z=z):
                # Holes at ±Y leave the right hand arc crossing zero azimuth.
                face = perforated(((0., center_radius), (0., -center_radius)), z)
                original = exact_torus_axial_arcs(face, torus)
                pose = cad.Location((16., -13., 7.), (-23., 38., 17.))
                rotated_face, rotated_torus = face.moved(pose), torus.moved(pose)
                rotated = exact_torus_axial_arcs(rotated_torus, rotated_face)
                roles = ['torus-inner:1', 'torus-outer-sector-1:1', 'torus-outer-sector-5:1']
                self.assertEqual([part.role for part in original], roles)
                self.assertEqual([part.role for part in rotated], roles)
                for one, two in zip(original, rotated, strict=True):
                    self.assert_radial_geometry(two, rotated_torus, rotated_face, z, pose=pose)
                    for t in (0., .23, .6, 1.):
                        start = cad.Vertex(*one.edge.position_at(t)).moved(pose).center()
                        self.assertLess((start - two.edge.position_at(t)).length, 2.e-6)

    def test_changed_sector_assignment_and_tangent_plate_contacts_fail_closed(self):
        torus = wall(cad.Solid.make_torus(8., 2.))
        radius = 8. + math.sqrt(4. - .5**2)
        def centers(angles, r=radius):
            return [(r*math.cos(a),r*math.sin(a)) for a in angles]
        with self.assertRaisesRegex(ValueError, 'angular sector'):
            exact_torus_axial_arcs(torus, perforated(centers((math.pi/8, math.pi+math.pi/8))))
        with self.assertRaisesRegex(ValueError, 'same angular sector'):
            exact_torus_axial_arcs(torus, perforated(centers((.01, .13, .26)), hole=.14))
        with self.assertRaisesRegex(ValueError, 'tangent|transverse plate'):
            exact_torus_axial_arcs(torus, perforated((*CENTERS, *centers((1.1,), radius-HOLE_RADIUS))))
        with self.assertRaisesRegex(ValueError, 'tangent station'):
            exact_torus_axial_arcs(torus, perforated(z=2.))
        with self.assertRaisesRegex(ValueError, 'needs a split'):
            exact_torus_axial_arcs(torus, perforated(CENTERS[:1]))

    def test_v712_preserves_sectors_on_move_and_restores_last_live_cached_geometry(self):
        graph, first, second, sketch = fixture()
        link, geometry = cut_pair(graph, first, second)
        self.assertEqual(link['direction_mode'], TORUS_AXIAL_ARCS_SECTION)
        self.assertEqual(GroupSurfaceRepairPlan(link).settings, (TORUS_AXIAL_ARCS_SECTION, None))
        self.assertEqual(link['section_roles'], EXPECTED)
        for bad in (list(reversed(EXPECTED)), [*EXPECTED[:-1], EXPECTED[1]],
                    ['torus-inner:1', 'torus-outer-sector-3:3', 'torus-outer-sector-7:1']):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'distinct angular sectors'):
                validate_surface_projection({**link, 'section_roles': bad})
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '.2 mm'})
        live = graph.results[sketch.id].linked_edges
        self.assertEqual([name for name, _ in live], [name for name, _ in geometry.edges])
        self.assertGreater(abs(live[1][1].radius - geometry.edges[1][1].radius), .03)
        graph.set_parameters({'shift': '1.5 mm'})
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(live, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Split torus arcs.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], TORUS_AXIAL_ARCS_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': TORUS_AXIAL_ARCHIVE})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(filename, include_feature_graph=True)
        opened.set_parameters({'shift': '0 mm'})
        self.assertFalse(lost_projections(opened, sketch.id))
        group_fixture.assert_same_named_geometry(geometry.edges, opened.results[sketch.id].linked_edges)

    def test_relink_refuses_a_count_preserving_but_wrong_sector_replacement(self):
        graph, first, second, _ = fixture()
        archived, _ = cut_pair(graph, first, second)
        rotated, torus, plate, _ = fixture(((0., 9.9), (0., -9.9)))
        proposed, _ = cut_pair(rotated, torus, plate)
        self.assertEqual(proposed['section_topology'], archived['section_topology'])
        self.assertNotEqual(proposed['section_roles'], archived['section_roles'])
        def controller(target_graph, source, target):
            return SimpleNamespace(
                source=selection(target_graph, source)[3], face_pair=True,
                source_id=source.id, target_id=target.id, repair_id=archived['id'],
                original_mode=TORUS_AXIAL_ARCS_SECTION, locked_section_source=None,
                original_sphere_pair=None, original_round_slot_topology=None,
                original_plate_section=None, original_cone_window_section=None,
                original_bounded_spline=False,
                original_round_recipe=(archived['section_topology'], archived['section_roles'], None))
        restored, _ = SketchSurfaceProjectionSession._build_link(
            controller(graph, first, second), selection(graph, second, planar=True)[3],
            graph, TORUS_AXIAL_ARCS_SECTION, None)
        self.assertEqual(restored['section_roles'], EXPECTED)
        with self.assertRaisesRegex(ValueError, 'preserve the split circular section sectors'):
            SketchSurfaceProjectionSession._build_link(
                controller(rotated, torus, plate), selection(rotated, plate, planar=True)[3],
                rotated, TORUS_AXIAL_ARCS_SECTION, None)

    def test_native_panel_previews_distinct_slots_and_commits_as_one_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        arcs = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactTorusAxialArcs')
        single = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactTorusAxial')
        self.assertTrue(single.isEnabled())
        arcs.setChecked(True)
        self.assertFalse(single.isEnabled())
        session = editor.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second, planar=True)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], TORUS_AXIAL_ARCS_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(review.rows.topLevelItemCount())],
                         ['Inner torus circle', 'Outer torus arc, sector 3', 'Outer torus arc, sector 7'])
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges), 3)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
