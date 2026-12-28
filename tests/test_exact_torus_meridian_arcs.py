"""Measure split meridian arcs and reject an equal-length swap across the torus axis."""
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
from UI.model.exact_torus_meridian_section import (
    TORUS_MERIDIAN_ARCS_ARCHIVE, TORUS_MERIDIAN_ARCS_SECTION, TORUS_MERIDIAN_ARCHIVE,
    exact_torus_meridian_arcs, exact_torus_meridian_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, _analytic_round_pair_geometry,
    make_face_pair_intersection, validate_surface_projection,
)
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_torus_meridian_section import N, X, plate, selection, wall
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


def slot_plate(hole_x=10.):
    outside = plate(z=1., width=28., height=4.).outer_wire()
    hole = plate(x=hole_x, z=1.95, width=2., height=.9).outer_wire()
    return cad.Face(outside, [hole])


def circular_holed_plate(centers, cutter_radius=.52):
    outer = plate(width=28., height=14.).outer_wire()
    holes = [cad.Wire.make_circle(cutter_radius, cad.Plane((x, 0., z), x_dir=X, z_dir=N)) for x, z in centers]
    return cad.Face(outer, holes)


def fixture(hole_x=10.):
    torus = _frozen(cad.Solid.make_torus(10., 2.))
    sheet = _frozen(cad.Solid.extrude(slot_plate(hole_x), -N*.2))
    shifted = Feature.create('Shift meridian cutter', 'move', {'translation': [0., 'shift', 0.]}, sheet.id)
    support = Feature.create('Receiving workplane', 'datum_plane', {})
    sketch = Feature.create('Split meridian curves', 'planar_sketch', {'entities': []}, support.id)
    return FeatureGraph([torus, sheet, shifted, support, sketch], {'shift': '0 mm'}), torus, shifted, sketch


def cut_pair(graph, first, second, **kwargs):
    return make_face_pair_intersection(*selection(graph, first), *selection(graph, second, planar=True), **kwargs)


class ExactTorusMeridianArcsTest(TestCase):
    def assert_geometry(self, part, torus, face, *, major=10., pose=None):
        sign = -1 if part.role.startswith('tube-negative') else 1
        self.assertEqual(part.edge.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(part.edge.radius, 2., places=7)
        for t in (0., .14, .37, .82, 1.):
            p = part.edge.position_at(t)
            v = cad.Vertex(*p)
            self.assertLess(v.distance_to(torus), 2.e-6)
            self.assertLess(v.distance_to(face), 2.e-6)
            if pose:
                p = v.moved(pose.inverse()).center()
            self.assertAlmostEqual(math.hypot(p.X - sign*major, p.Z), 2., places=7)
            self.assertAlmostEqual(p.Y, 0., places=7)
            self.assertGreater(sign*p.X, major-2.00001)

    def test_equal_measures_on_opposite_signed_partitions_never_identify_the_same_arcs(self):
        torus = wall(cad.Solid.make_torus(10., 2.))
        for sign in (-1, 1):
            with self.subTest(sign=sign):
                face = slot_plate(sign*10.)
                arcs = exact_torus_meridian_arcs(torus, face)
                levels = []
                for part in arcs:
                    self.assert_geometry(part, torus, face)
                    self.assertFalse(part.edge.is_closed)
                    endpoints = [p.center().Z for p in part.edge.vertices()]
                    levels.append(tuple(sorted(round(z, 7) for z in endpoints)))
                    split = part.role.startswith('tube-positive' if sign > 0 else 'tube-negative')
                    length = math.pi if split else math.pi*8./3.
                    self.assertAlmostEqual(part.edge.length, length, places=6)
                self.assertEqual(sorted(levels), [(-1., -1.), (-1., round(math.sqrt(3.), 7)), (-1., round(math.sqrt(3.), 7))])
                with self.assertRaisesRegex(ValueError, 'one unambiguous'):
                    exact_torus_meridian_sections(torus, face)

    def test_both_signed_tubes_split_and_share_a_rigid_pose_without_seam_reordering(self):
        torus = wall(cad.Solid.make_torus(10., 2.))
        face = circular_holed_plate(((-10., -2.), (-10., 2.), (8., 0.), (12., 0.)))
        pose = cad.Location((16., -13., 7.), (-23., 38., 17.))
        moved_torus, moved_face = torus.moved(pose), face.moved(pose)
        original = exact_torus_meridian_arcs(torus, face)
        moved = exact_torus_meridian_arcs(moved_face, moved_torus)
        roles = ['tube-negative-sector-1:1', 'tube-negative-sector-5:1',
                 'tube-positive-sector-3:1', 'tube-positive-sector-7:1']
        self.assertEqual([x.role for x in original], roles)
        self.assertEqual([x.role for x in moved], roles)
        for part, after in zip(original, moved, strict=True):
            self.assert_geometry(after, moved_torus, moved_face, pose=pose)
            self.assertAlmostEqual(part.edge.length, 2.*(math.pi-4.*math.asin(.52/4.)), places=6)
            for t in (0., .19, .45, .77, 1.):
                moved_point = cad.Vertex(*part.edge.position_at(t)).moved(pose).center()
                self.assertLess((moved_point-after.edge.position_at(t)).length, 2.e-6)

    def test_real_tangent_contact_and_missing_axis_are_not_seams(self):
        torus = wall(cad.Solid.make_torus(10., 2.))
        # Two transverse holes split A. This third hole is tangent to B
        # on an otherwise retained native circle and must not be hidden.
        with self.assertRaisesRegex(ValueError, 'tangent|transverse plate'):
            exact_torus_meridian_arcs(torus, circular_holed_plate(((-10., -2.), (-10., 2.), (12.52, 0.))))
        with self.assertRaisesRegex(ValueError, 'needs at least one divided'):
            exact_torus_meridian_arcs(torus, circular_holed_plate(((-10., -2.),)))
        with self.assertRaisesRegex(ValueError, 'contain the torus axis'):
            exact_torus_meridian_arcs(torus, slot_plate().moved(cad.Location((0., .05, 0.))))

    def test_roles_archive_preview_cache_and_exact_restoration(self):
        graph, first, second, sketch = fixture()
        link, geometry = cut_pair(graph, first, second, exact_torus_meridian_arcs=True)
        self.assertEqual(GroupSurfaceRepairPlan(link).settings, (TORUS_MERIDIAN_ARCS_SECTION, None))
        roles = link['section_roles']
        for invalid in ([roles[1], roles[0], roles[2]], [roles[0], roles[1], roles[1]],
                        [roles[0], 'tube-positive-sector-9:1', roles[2]]):
            with self.assertRaisesRegex(ValueError, 'distinct angular sectors'):
                validate_surface_projection({**link, 'section_roles': invalid})
        with self.assertRaisesRegex(ValueError, 'one exact face section mode'):
            cut_pair(graph, first, second, exact_torus_meridian_arcs=True, exact_torus_meridian=True)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '.12 mm'})
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(geometry.edges, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Split meridian link.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], TORUS_MERIDIAN_ARCS_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': TORUS_MERIDIAN_ARCHIVE})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(filename, include_feature_graph=True)
        opened.set_parameters({'shift': '0 mm'})
        self.assertFalse(lost_projections(opened, sketch.id))
        group_fixture.assert_same_named_geometry(geometry.edges, opened.results[sketch.id].linked_edges)

    def test_relink_rejects_equal_count_topology_and_lengths_after_signed_branch_swap(self):
        graph, first, second, _ = fixture()
        archived, original = cut_pair(graph, first, second, exact_torus_meridian_arcs=True)
        swapped, torus, plate_step, _ = fixture(-10.)
        proposed, new = cut_pair(swapped, torus, plate_step, exact_torus_meridian_arcs=True)
        self.assertEqual(proposed['section_topology'], archived['section_topology'])
        self.assertNotEqual(proposed['section_roles'], archived['section_roles'])
        self.assertEqual(sorted(round(e.length, 7) for _, e in original.edges),
                         sorted(round(e.length, 7) for _, e in new.edges))
        def repair(g, source, target):
            session = SimpleNamespace(source=selection(g, source)[3], face_pair=True,
                                      source_id=source.id, target_id=target.id, repair_id=archived['id'],
                                      original_mode=TORUS_MERIDIAN_ARCS_SECTION, locked_section_source=None,
                                      original_sphere_pair=None, original_round_slot_topology=None,
                                      original_plate_section=None, original_cone_window_section=None,
                                      original_bounded_spline=False,
                                      original_round_recipe=(archived['section_topology'], archived['section_roles'], None))
            return SketchSurfaceProjectionSession._build_link(
                session, selection(g, target, planar=True)[3], g, TORUS_MERIDIAN_ARCS_SECTION, None)
        # Rebuild still fails once both faces have resolved successfully.
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'lost or split'):
            _analytic_round_pair_geometry(archived, wall(swapped.results[torus.id]),
                                          slot_plate(-10.), creating=False)
        with self.assertRaisesRegex(ValueError, 'preserve the split circular section sectors'):
            repair(swapped, torus, plate_step)
        restored, restored_geometry = repair(graph, first, second)
        self.assertEqual(restored['section_roles'], archived['section_roles'])
        group_fixture.assert_same_named_geometry(original.edges, restored_geometry.edges)

    def test_native_panel_previews_meridian_sectors_and_has_one_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        arcs = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactTorusMeridianArcs')
        single = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactTorusMeridian')
        axial = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactTorusAxialArcs')
        self.assertTrue(single.isEnabled() and axial.isEnabled())
        arcs.setChecked(True)
        self.assertFalse(single.isEnabled() or axial.isEnabled())
        session = editor.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second, planar=True)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], TORUS_MERIDIAN_ARCS_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 3)
        headings = [review.rows.topLevelItem(i).text(0) for i in range(3)]
        self.assertTrue(headings[0].startswith('Negative tube arc, sector '), headings)
        self.assertTrue(all(x.startswith('Positive tube arc, sector ') for x in headings[1:]), headings)
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges), 3)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
