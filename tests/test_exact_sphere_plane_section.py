"""Finite exact sphere-plane curves stay native through linking and replay."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_sphere_plane_section import (
    SPHERE_PLANE_ARCHIVE, SPHERE_PLANE_SECTION, exact_sphere_plane_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import live_spherical_section_source, make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


def wall(shape):
    return next(face for face in shape.faces() if face.geom_type == cad.GeomType.SPHERE)


def section_plate(z=3., *, x=0., width=14., height=14., hole=False):
    plate = cad.Face.make_rect(width, height, cad.Plane((x, 0, z)))
    if hole:
        plate = plate.cut(cad.Face.make_rect(2., 2., cad.Plane((4., 0., z))))
    return plate


def fixture():
    sphere = _frozen(cad.Solid.make_sphere(5.))
    sheet = _frozen(cad.Solid.extrude(section_plate(), (0., 0., -.2)))
    shifted = Feature.create('Shift the section plate', 'move', {'translation': [0., 0., 'shift']}, sheet.id)
    support = Feature.create('Receiving workplane', 'datum_plane', {})
    sketch = Feature.create('Linked spherical section', 'planar_sketch', {'entities': []}, support.id)
    return FeatureGraph([sphere, sheet, shifted, support, sketch], {'shift': '0 mm'}), sphere, shifted, sketch


def selection(graph, step, *, planar=False):
    shape = graph.results[step.id]
    faces = shape.faces()
    index = (max(range(len(faces)), key=lambda i: faces[i].normal_at().Z) if planar else
             next(i for i, face in enumerate(faces) if face.geom_type == cad.GeomType.SPHERE))
    return step.id, shape, graph.body_names[step.id], index


class ExactSpherePlaneSectionTest(TestCase):
    def assert_native_section(self, edge, sphere, plate, *, pose=None):
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(edge.radius, 4., places=7)
        for t in (0., .14, .33, .71, 1.):
            p = edge.position_at(t)
            self.assertLess(cad.Vertex(*p).distance_to(sphere), 2.e-6)
            self.assertLess(cad.Vertex(*p).distance_to(plate), 2.e-6)
            if pose is not None:
                p = cad.Vertex(*p).moved(pose.inverse()).center()
            self.assertAlmostEqual(p.Z, 3., places=7)
            self.assertAlmostEqual(p.X ** 2 + p.Y ** 2, 16., places=7)

    def test_exact_off_center_circle_and_clipped_half_circle_survive_rigid_pose(self):
        sphere = wall(cad.Solid.make_sphere(5.))
        full = section_plate()
        (circle,) = exact_sphere_plane_sections(sphere, full)
        self.assertEqual(circle.role, 'sphere-plane:1')
        self.assertTrue(circle.edge.is_closed)
        self.assertAlmostEqual(circle.edge.length, 8. * math.pi, places=7)
        self.assert_native_section(circle.edge, sphere, full)
        half = section_plate(x=3.5, width=7.)
        (arc,) = exact_sphere_plane_sections(half, sphere)
        self.assertFalse(arc.edge.is_closed)
        self.assertAlmostEqual(arc.edge.length, 4. * math.pi, places=7)
        self.assertGreater(arc.edge.center().X, 2.)
        pose = cad.Location((11., -7., 8.), (29., -31., 17.))
        shifted_sphere, shifted_half = sphere.moved(pose), half.moved(pose)
        (moved,) = exact_sphere_plane_sections(shifted_sphere, shifted_half)
        self.assertEqual(arc.role, moved.role)
        self.assert_native_section(moved.edge, shifted_sphere, shifted_half, pose=pose)
        for t in (0., .19, .43, .81, 1.):
            point = cad.Vertex(*arc.edge.position_at(t)).moved(pose).center()
            self.assertLess((moved.edge.position_at(t) - point).length, 2.e-6)

    def test_actual_planar_hole_shortens_arc_and_ambiguous_two_arc_result_refuses(self):
        sphere = wall(cad.Solid.make_sphere(5.))
        holed = section_plate(hole=True)
        self.assertEqual(len(holed.inner_wires()), 1)
        (arc,) = exact_sphere_plane_sections(sphere, holed)
        self.assertFalse(arc.edge.is_closed)
        self.assertAlmostEqual(arc.edge.length, 4. * (math.tau - 2. * math.asin(.25)), places=6)
        self.assert_native_section(arc.edge, sphere, holed)
        ends = sorted(round(vertex.center().Y, 8) for vertex in arc.edge.vertices())
        self.assertEqual(ends, [-1., 1.])
        for z in (5., 5.1):
            with self.subTest(z=z), self.assertRaisesRegex(ValueError, 'tangent contact'):
                exact_sphere_plane_sections(sphere, section_plate(z=z))
        with self.assertRaisesRegex(ValueError, 'one unambiguous'):
            exact_sphere_plane_sections(sphere, section_plate(width=3., height=14.))

    def test_archive_rejects_older_version_and_cache_recovers_after_tangent_edit(self):
        graph, first, second, sketch = fixture()
        link, geometry = make_face_pair_intersection(*selection(graph, first), *selection(graph, second, planar=True),
                                                     exact_sphere_plane=True)
        self.assertEqual(link['direction_mode'], SPHERE_PLANE_SECTION)
        self.assertEqual(link['section_topology'], [{'closed': True, 'types': ['CIRCLE']}])
        self.assertEqual(GroupSurfaceRepairPlan(link).settings, (SPHERE_PLANE_SECTION, None))
        with self.assertRaisesRegex(ValueError, 'one native circle'):
            validate_surface_projection({**link, 'section_roles': ['sphere-plane:2']})
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '1 mm'})
        live = graph.results[sketch.id].linked_edges
        self.assertEqual(live[0][0], geometry.edges[0][0])
        self.assertAlmostEqual(live[0][1].radius, 3.)
        graph.set_parameters({'shift': '2 mm'})
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(live, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Spherical section.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], SPHERE_PLANE_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': 700})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(filename, include_feature_graph=True)
        opened.set_parameters({'shift': '0 mm'})
        self.assertFalse(lost_projections(opened, sketch.id))
        group_fixture.assert_same_named_geometry(geometry.edges, opened.results[sketch.id].linked_edges)

    def test_spherical_sector_and_offset_plate_clip_different_ends(self):
        sector = wall(cad.Solid.make_sphere(5., angle3=60.))
        plate = cad.Face.make_rect(14., 7., cad.Plane((0., 4.5, 3.)))
        (arc,) = exact_sphere_plane_sections(sector, plate)
        self.assert_native_section(arc.edge, sector, plate)
        self.assertAlmostEqual(arc.edge.length, 4. * (math.pi / 3. - math.asin(.25)), places=7)
        lo, hi = sorted((vertex.center() for vertex in arc.edge.vertices()), key=lambda p: p.Y)
        self.assertAlmostEqual(lo.X, math.sqrt(15.), places=7)
        self.assertAlmostEqual(lo.Y, 1., places=7)
        self.assertAlmostEqual(hi.X, 2., places=7)
        self.assertAlmostEqual(hi.Y, 2. * math.sqrt(3.), places=7)
        self.assertGreater((hi - lo).length, 2.)

    def test_repair_second_face_preserves_exact_source_witness_and_rejects_an_identical_twin(self):
        graph, first, second, sketch = fixture()
        twin = _frozen(cad.Solid.make_sphere(5.))
        new_plate = _frozen(cad.Solid.extrude(section_plate(z=4.), (0, 0, -.2)))
        graph = graph.inserting(len(graph.features) - 1, [twin, new_plate])
        link, _ = make_face_pair_intersection(*selection(graph, first), *selection(graph, second, planar=True),
                                             exact_sphere_plane=True)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '2 mm'})
        self.assertEqual(live_spherical_section_source(graph, link), selection(graph, first)[3])
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        old = graph.to_data()
        picked = selection(graph, new_plate, planar=True)
        wrong, same_geometry = make_face_pair_intersection(*selection(graph, twin), *picked,
                                                            exact_sphere_plane=True, link_id=link['id'])
        with self.assertRaisesRegex(ValueError, 'original live face'):
            relink_lost_projection(graph, sketch.id, link['id'], wrong, same_geometry)
        with self.assertRaisesRegex(ValueError, 'original live face'):
            make_face_pair_intersection(*selection(graph, twin), *picked, link_id=link['id'],
                                        exact_sphere_plane=True, locked_sphere_plane_source=link['source_face'])
        fixed, geometry = make_face_pair_intersection(*selection(graph, first), *picked, link_id=link['id'],
            exact_sphere_plane=True, locked_sphere_plane_source=link['source_face'])
        self.assertEqual(wrong['section_topology'], fixed['section_topology'])
        group_fixture.assert_same_named_geometry(same_geometry.edges, geometry.edges)
        preview = relink_lost_projection(graph, sketch.id, link['id'], fixed, geometry)
        self.assertEqual(preview.feature_step(sketch.id).parameters['links'][0]['source_face'], link['source_face'])
        self.assertEqual(graph.to_data(), old)
        self.assertFalse(lost_projections(preview, sketch.id))
        (name, edge), = preview.results[sketch.id].linked_edges
        self.assertEqual(name, f"{link['id']}:section:1:1")
        self.assertAlmostEqual(edge.radius, 3.)
        self.assertAlmostEqual(edge.center().Z, 4.)

    def test_native_panel_previews_exact_spherical_circle_and_undoes_one_change(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactSpherePlane')
        self.assertIsNotNone(exact)
        exact.setChecked(True)
        session = editor.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second, planar=True)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], SPHERE_PLANE_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 1)
        self.assertEqual(review.rows.topLevelItem(0).text(0), 'Spherical section circle')
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges), 1)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)

    def test_native_panel_repairs_only_second_face_and_reset_keeps_first_locked(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        plate = _frozen(cad.Solid.extrude(section_plate(z=4.), (0, 0, -.2)))
        graph = graph.inserting(len(graph.features) - 1, [plate])
        link, _ = make_face_pair_intersection(*selection(graph, first), *selection(graph, second, planar=True),
                                             exact_sphere_plane=True)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '2 mm'})
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, _statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        choices = []

        def choose(kind, title, *, allowed=None):
            choices.append((kind, title))
            self.assertIn(plate.id, allowed)
            self.assertNotIn(first.id, allowed)
            return plate.id

        owner.choose_sketch_link_source = choose
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        self.assertEqual(len(choices), 1)
        session = editor.sketch_modifier
        panel = owner.sketch_modifier_panel
        self.assertFalse(session.source_actor.GetPickable())
        self.assertTrue(session.target_actor.GetPickable())
        self.assertEqual(session.source, selection(graph, first)[3])
        self.assertEqual(session.locked_section_source, link['source_face'])
        session.reset_selection()
        self.assertFalse(session.source_actor.GetPickable())
        self.assertEqual(session.source, selection(graph, first)[3])
        session._picked_target = lambda: selection(graph, plate, planar=True)[3]
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['source_face'], link['source_face'])
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        self.assertFalse(lost_projections(editor.history_edit_graph, sketch.id))
        (name, edge), = editor.history_edit_graph.results[sketch.id].linked_edges
        self.assertEqual(name, f"{link['id']}:section:1:1")
        self.assertAlmostEqual(edge.radius, 3.)
        self.assertAlmostEqual(edge.center().Z, 4.)
        editor.stop_sketch_modifier()
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
