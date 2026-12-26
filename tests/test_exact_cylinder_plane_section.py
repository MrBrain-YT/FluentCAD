"""Finite cylindrical slices retain one exact native elliptical curve."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_cylinder_plane_section import (
    CYLINDER_PLANE_ARCHIVE, CYLINDER_PLANE_SECTION, exact_cylinder_plane_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


N = cad.Vector(-.6, 0., .8)
U = cad.Vector(.8, 0., .6)


def plate(z=4., *, y=0., width=18., height=18.):
    return cad.Face.make_rect(width, height, cad.Plane((0., y, z), x_dir=U, z_dir=N))


def wall(shape):
    return next(face for face in shape.faces() if face.geom_type == cad.GeomType.CYLINDER)


def fixture():
    cylinder = _frozen(cad.Solid.make_cylinder(4., 9.))
    sheet = _frozen(cad.Solid.extrude(plate(), -N * .2))
    shifted = Feature.create('Shift the section plate', 'move', {'translation': [0., 0., 'shift']}, sheet.id)
    support = Feature.create('Receiving workplane', 'datum_plane', {})
    sketch = Feature.create('Linked inclined section', 'planar_sketch', {'entities': []}, support.id)
    return FeatureGraph([cylinder, sheet, shifted, support, sketch], {'shift': '0 mm'}), cylinder, shifted, sketch


def selection(graph, step, *, planar=False):
    shape = graph.results[step.id]
    faces = shape.faces()
    index = (max(range(len(faces)), key=lambda i: faces[i].normal_at().dot(N)) if planar else
             next(i for i, face in enumerate(faces) if face.geom_type == cad.GeomType.CYLINDER))
    return step.id, shape, graph.body_names[step.id], index


class ExactCylinderPlaneSectionTest(TestCase):
    def assert_section(self, edge, cylinder, face, *, pose=None):
        self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
        native = BRepAdaptor_Curve(edge.wrapped).Ellipse()
        self.assertAlmostEqual(native.MajorRadius(), 5., places=7)
        self.assertAlmostEqual(native.MinorRadius(), 4., places=7)
        for t in (0., .19, .43, .81, 1.):
            p = edge.position_at(t)
            self.assertLess(cad.Vertex(*p).distance_to(cylinder), 2.e-6)
            self.assertLess(cad.Vertex(*p).distance_to(face), 2.e-6)
            if pose is not None:
                p = cad.Vertex(*p).moved(pose.inverse()).center()
            self.assertAlmostEqual(p.Z, 4. + .75 * p.X, places=7)
            self.assertAlmostEqual(p.X ** 2 + p.Y ** 2, 16., places=7)

    def test_exact_full_ellipse_and_two_separate_trim_endpoints_survive_rigid_pose(self):
        cylinder, face = wall(cad.Solid.make_cylinder(4., 9.)), plate()
        (ellipse,) = exact_cylinder_plane_sections(cylinder, face)
        self.assertEqual(ellipse.role, 'cylinder-plane:1')
        self.assertTrue(ellipse.edge.is_closed)
        self.assert_section(ellipse.edge, cylinder, face)
        short_cylinder, half_plate = wall(cad.Solid.make_cylinder(4., 5.5)), plate(y=4.5, height=7.)
        (partial,) = exact_cylinder_plane_sections(half_plate, short_cylinder)
        self.assertFalse(partial.edge.is_closed)
        self.assert_section(partial.edge, short_cylinder, half_plate)
        a, b = sorted((vertex.center() for vertex in partial.edge.vertices()), key=lambda p: p.X)
        self.assertLess((a - cad.Vector(-math.sqrt(15.), 1., 4. - .75 * math.sqrt(15.))).length, 2.e-7)
        self.assertLess((b - cad.Vector(2., math.sqrt(12.), 5.5)).length, 2.e-7)
        pose = cad.Location((11., -7., 8.), (29., -31., 17.))
        moved_solid, moved_plate = short_cylinder.moved(pose), half_plate.moved(pose)
        (moved,) = exact_cylinder_plane_sections(moved_solid, moved_plate)
        self.assert_section(moved.edge, moved_solid, moved_plate, pose=pose)
        for t in (0., .15, .41, .8, 1.):
            moved_point = cad.Vertex(*partial.edge.position_at(t)).moved(pose).center()
            self.assertLess((moved_point - moved.edge.position_at(t)).length, 2.e-6)

    def test_neither_degenerate_plane_nor_unreviewed_multiple_arcs_is_accepted(self):
        cylinder = wall(cad.Solid.make_cylinder(4., 9.))
        for normal in ((0, 0, 1), (0, 1, 0)):
            face = cad.Face.make_rect(14., 14., cad.Plane((0, 0, 4), z_dir=normal))
            with self.subTest(normal=normal), self.assertRaisesRegex(ValueError, 'inclined plane'):
                exact_cylinder_plane_sections(cylinder, face)
        with self.assertRaisesRegex(ValueError, 'one unambiguous'):
            exact_cylinder_plane_sections(cylinder, plate(height=2.))

    def test_v702_replays_live_ellipse_and_preserves_last_good_when_trim_opens_loop(self):
        graph, first, second, sketch = fixture()
        link, geometry = make_face_pair_intersection(*selection(graph, first), *selection(graph, second, planar=True),
                                                     exact_cylinder_plane=True)
        self.assertEqual(link['direction_mode'], CYLINDER_PLANE_SECTION)
        self.assertEqual(link['section_topology'], [{'closed': True, 'types': ['ELLIPSE']}])
        self.assertEqual(GroupSurfaceRepairPlan(link).settings, (CYLINDER_PLANE_SECTION, None))
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '1 mm'})
        live = graph.results[sketch.id].linked_edges
        self.assertEqual(live[0][0], geometry.edges[0][0])
        center = BRepAdaptor_Curve(live[0][1].wrapped).Ellipse().Location().Coord()
        self.assertAlmostEqual(center[2], 5., places=7)
        graph.set_parameters({'shift': '4 mm'})
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(live, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Cylinder ellipse.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], CYLINDER_PLANE_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': 701})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(filename, include_feature_graph=True)
        opened.set_parameters({'shift': '0 mm'})
        self.assertFalse(lost_projections(opened, sketch.id))
        group_fixture.assert_same_named_geometry(geometry.edges, opened.results[sketch.id].linked_edges)

    def test_native_panel_previews_exact_ellipse_and_undoes_one_change(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderPlane')
        self.assertIsNotNone(exact)
        exact.setChecked(True)
        session = editor.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second, planar=True)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], CYLINDER_PLANE_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 1)
        self.assertEqual(review.rows.topLevelItem(0).text(0), 'Cylinder section ellipse')
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges), 1)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
