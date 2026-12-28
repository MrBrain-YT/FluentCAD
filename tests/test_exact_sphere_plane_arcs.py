"""Exact unequal arcs of a tilted circle clipped by a perforated planar face."""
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
from UI.model.exact_sphere_plane_section import (
    SPHERE_PLANE_ARCHIVE, SPHERE_PLANE_ARCS_ARCHIVE, SPHERE_PLANE_ARCS_SECTION,
    exact_sphere_plane_arcs, exact_sphere_plane_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, _analytic_round_pair_geometry, live_spherical_section_source,
    make_face_pair_intersection, validate_surface_projection,
)
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_sphere_plane_section import wall
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


N = cad.Vector(.37, -.28, .886).normalized()
X = cad.Vector(1., 0., 0.)
X = (X-N*N.dot(X)).normalized()
Y = N.cross(X)
STATION = 2.35
RADIUS = math.sqrt(8.**2-STATION**2)
HOLES = ((0., .66), (2.12, .91), (3.77, .70))
SECTORS = ['sphere-plane-sector-2:1', 'sphere-plane-sector-5:1', 'sphere-plane-sector-7:1']


def center_at(phase, radius=RADIUS):
    return STATION*N + radius*(math.cos(phase)*X + math.sin(phase)*Y)


def perforated(holes=HOLES):
    outer = cad.Face.make_rect(30., 30., cad.Plane(STATION*N, x_dir=X, z_dir=N)).outer_wire()
    inners = [cad.Wire.make_circle(hole, cad.Plane(center_at(phase), x_dir=X, z_dir=N))
              for phase, hole in holes]
    return cad.Face(outer, inners)


def fixture(holes=HOLES):
    sphere = _frozen(cad.Solid.make_sphere(8.))
    sheet = _frozen(cad.Solid.extrude(perforated(holes), -.2*N))
    moved = Feature.create('Section plate station', 'move',
                           {'translation': [f'{t:.17g} * shift' for t in N]}, sheet.id)
    support = Feature.create('Receiving workplane', 'datum_plane', {})
    sketch = Feature.create('Split spherical arc links', 'planar_sketch', {'entities': []}, support.id)
    return FeatureGraph([sphere, sheet, moved, support, sketch], {'shift': '0 mm'}), sphere, moved, sketch


def selection(graph, step, *, planar=False):
    shape = graph.results[step.id]
    faces = shape.faces()
    index = (max(range(len(faces)), key=lambda i: faces[i].normal_at().dot(N)) if planar else
             next(i for i, face in enumerate(faces) if face.geom_type == cad.GeomType.SPHERE))
    return step.id, shape, graph.body_names[step.id], index


def link_for(graph, source, target, **settings):
    return make_face_pair_intersection(*selection(graph, source), *selection(graph, target, planar=True), **settings)


class ExactSpherePlaneArcsTest(TestCase):
    def assert_exact_trim(self, arcs, support, face, *, pose=None):
        self.assertEqual([x.role for x in arcs], SECTORS)
        cuts = [2.*math.asin(hole/(2.*RADIUS)) for _, hole in HOLES]
        for i, part in enumerate(arcs):
            edge = part.edge
            next_i = (i+1) % len(HOLES)
            start, end = HOLES[i][0]+cuts[i], HOLES[next_i][0]-cuts[next_i]
            self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
            self.assertFalse(edge.is_closed)
            self.assertAlmostEqual(edge.radius, RADIUS, places=7)
            self.assertAlmostEqual(edge.length, RADIUS*((end-start) % math.tau), places=6)
            for t, phase in ((0.,start), (1.,end)):
                p = center_at(phase)
                if pose:
                    p = cad.Vertex(*p).moved(pose).center()
                self.assertLess((edge.position_at(t)-p).length, 2.e-6)
            for t in (.23,.49,.79):
                v = cad.Vertex(*edge.position_at(t))
                self.assertLess(v.distance_to(support), 2.e-6)
                self.assertLess(v.distance_to(face), 2.e-6)

    def test_tilted_unequal_arcs_keep_analytic_endpoints_and_sectors_in_a_common_rigid_pose(self):
        support, face = wall(cad.Solid.make_sphere(8.)), perforated()
        self.assert_exact_trim(exact_sphere_plane_arcs(support, face), support, face)
        pose = cad.Location((16.,-21.,13.),(-25.,36.,17.))
        moved_sphere, moved_face = support.moved(pose), face.moved(pose)
        self.assert_exact_trim(exact_sphere_plane_arcs(moved_face, moved_sphere), moved_sphere, moved_face, pose=pose)
        with self.assertRaisesRegex(ValueError, 'one unambiguous'):
            exact_sphere_plane_sections(support, face)

    def test_two_and_four_slotted_arcs_keep_known_circumference_and_five_refuse(self):
        sphere = wall(cad.Solid.make_sphere(8.))
        for count, sectors in ((2, (3,7)), (4, (2,4,6,8))):
            with self.subTest(count=count):
                holes = tuple((math.tau*i/count, .55) for i in range(count))
                parts = exact_sphere_plane_arcs(sphere, perforated(holes))
                self.assertEqual([x.role for x in parts], [f'sphere-plane-sector-{j}:1' for j in sectors])
                gap = 4.*math.asin(.55/(2.*RADIUS))
                self.assertAlmostEqual(sum(x.edge.length for x in parts), RADIUS*(math.tau-count*gap), places=6)
        with self.assertRaisesRegex(ValueError, 'two to four'):
            exact_sphere_plane_arcs(sphere, perforated(tuple((math.tau*i/5., .55) for i in range(5))))

    def test_true_support_boundary_poles_and_unsplit_circle_are_not_valid_multi_arcs(self):
        sphere = wall(cad.Solid.make_sphere(8.))
        with self.assertRaisesRegex(ValueError, 'two to four'):
            exact_sphere_plane_arcs(sphere, perforated(HOLES[:1]))
        with self.assertRaisesRegex(ValueError, 'complete spherical support'):
            exact_sphere_plane_arcs(wall(cad.Solid.make_sphere(8., angle1=0.)), perforated())
        with self.assertRaisesRegex(ValueError, 'avoid the poles'):
            exact_sphere_plane_arcs(sphere, cad.Face.make_rect(25., 25., cad.Plane((0.,0.,0.), z_dir=(0.,1.,0.))))
        # This separate hole touches the section without removing an interval.
        touch = cad.Wire.make_circle(.42, cad.Plane(center_at(.94, RADIUS+.42), x_dir=X, z_dir=N))
        plate = perforated()
        tangent = cad.Face(plate.outer_wire(), [*plate.inner_wires(), touch])
        with self.assertRaisesRegex(ValueError, 'tangent|transverse'):
            exact_sphere_plane_arcs(sphere, tangent)

    def test_link_edits_without_identity_drift_and_v714_persists_last_live_arcs(self):
        graph, source, target, sketch = fixture()
        link, geometry = link_for(graph, source, target, exact_sphere_plane_arcs=True)
        self.assertEqual(link['section_roles'], SECTORS)
        self.assertEqual(live_spherical_section_source(graph, link), selection(graph, source)[3])
        self.assertEqual(GroupSurfaceRepairPlan(link).settings, (SPHERE_PLANE_ARCS_SECTION, None))
        for bad in ([SECTORS[1], SECTORS[0], SECTORS[2]], [SECTORS[0], SECTORS[0], SECTORS[2]],
                    [SECTORS[0], 'sphere-plane-sector-9:1', SECTORS[2]]):
            with self.assertRaisesRegex(ValueError, 'distinct angular sectors'):
                validate_surface_projection({**link, 'section_roles': bad})
        with self.assertRaisesRegex(ValueError, 'one exact face section mode'):
            link_for(graph, source, target, exact_sphere_plane=True, exact_sphere_plane_arcs=True)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '.22 mm'})
        live = graph.results[sketch.id].linked_edges
        self.assertFalse(lost_projections(graph, sketch.id))
        self.assertEqual([name for name, _ in live], [name for name, _ in geometry.edges])
        self.assertNotAlmostEqual(geometry.edges[0][1].radius, live[0][1].radius, places=4)
        graph.set_parameters({'shift': '6 mm'})
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(live, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Spherical arc stations.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], SPHERE_PLANE_ARCS_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': SPHERE_PLANE_ARCHIVE})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(filename, include_feature_graph=True)
        opened.set_parameters({'shift': '0 mm'})
        self.assertFalse(lost_projections(opened, sketch.id))
        group_fixture.assert_same_named_geometry(geometry.edges, opened.results[sketch.id].linked_edges)

    def test_rebuild_and_relink_do_not_reassign_equal_count_after_sector_changes(self):
        g, source, target, _ = fixture()
        saved, original = link_for(g, source, target, exact_sphere_plane_arcs=True)
        changed = tuple(((p+math.pi/2.) % math.tau, h) for p,h in HOLES)
        g2, source2, target2, _ = fixture(changed)
        other, moved = link_for(g2, source2, target2, exact_sphere_plane_arcs=True)
        self.assertEqual(other['section_topology'], saved['section_topology'])
        self.assertNotEqual(other['section_roles'], saved['section_roles'])
        self.assertEqual(sorted(round(e.length, 7) for _,e in original.edges),
                         sorted(round(e.length, 7) for _,e in moved.edges))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'lost or split'):
            _analytic_round_pair_geometry(saved, wall(g2.results[source2.id]), perforated(changed), creating=False)
        def preview(graph, one, two):
            session = SimpleNamespace(source=selection(graph, one)[3], face_pair=True,
                                      source_id=one.id, target_id=two.id, repair_id=saved['id'],
                                      original_mode=SPHERE_PLANE_ARCS_SECTION, locked_section_source=None,
                                      original_sphere_pair=None, original_round_slot_topology=None,
                                      original_plate_section=None, original_cone_window_section=None,
                                      original_bounded_spline=False,
                                      original_round_recipe=(saved['section_topology'], saved['section_roles'], None))
            return SketchSurfaceProjectionSession._build_link(
                session, selection(graph, two, planar=True)[3], graph, SPHERE_PLANE_ARCS_SECTION, None)
        with self.assertRaisesRegex(ValueError, 'preserve the split circular section sectors'):
            preview(g2, source2, target2)
        restored, restored_geometry = preview(g, source, target)
        self.assertEqual(restored['section_roles'], SECTORS)
        group_fixture.assert_same_named_geometry(original.edges, restored_geometry.edges)
        locked, pinned = link_for(g, source, target, link_id=saved['id'], exact_sphere_plane_arcs=True,
                                  locked_sphere_plane_source=saved['source_face'])
        self.assertEqual(locked['source_face'], saved['source_face'])
        group_fixture.assert_same_named_geometry(original.edges, pinned.edges)

    def test_native_preview_lists_sectors_before_apply_and_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, source, target, sketch = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, source, target, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        arcs = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactSpherePlaneArcs')
        single = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactSpherePlane')
        self.assertTrue(single.isEnabled() and arcs.isEnabled())
        arcs.setChecked(True)
        self.assertFalse(single.isEnabled())
        session = editor.sketch_modifier
        session._picked_source = lambda: selection(graph, source)[3]
        session._picked_target = lambda: selection(graph, target, planar=True)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], SPHERE_PLANE_ARCS_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(3)],
                         [f'Spherical section arc, sector {i}' for i in (2,5,7)])
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges), 3)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
