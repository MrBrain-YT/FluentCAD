"""The finite axis-containing torus section keeps signed native tube circles."""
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
from UI.model.exact_torus_meridian_section import (
    TORUS_MERIDIAN_ARCHIVE, TORUS_MERIDIAN_SECTION, exact_torus_meridian_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


N = cad.Vector(0, 1, 0)
X = cad.Vector(1, 0, 0)


def plate(*, x=0., z=0., width=26., height=13., offset=0., angle=0.):
    theta = math.radians(angle)
    radial = cad.Vector(math.cos(theta), math.sin(theta), 0.)
    normal = cad.Vector(-math.sin(theta), math.cos(theta), 0.)
    center = radial * x + normal * offset + cad.Vector(0, 0, z)
    return cad.Face.make_rect(width, height, cad.Plane(center, x_dir=radial, z_dir=normal))


def wall(shape):
    return next(face for face in shape.faces() if face.geom_type == cad.GeomType.TORUS)


def fixture():
    ring = _frozen(cad.Solid.make_torus(8., 2.))
    sheet = _frozen(cad.Solid.extrude(plate(), -N * .2))
    shifted = Feature.create('Shift meridian plate', 'move', {'translation': [0., 'shift', 0.]}, sheet.id)
    support = Feature.create('Receiving workplane', 'datum_plane', {})
    sketch = Feature.create('Linked meridian circles', 'planar_sketch', {'entities': []}, support.id)
    return FeatureGraph([ring, sheet, shifted, support, sketch], {'shift': '0 mm'}), ring, shifted, sketch


def selection(graph, step, *, planar=False):
    shape = graph.results[step.id]
    faces = shape.faces()
    index = (max(range(len(faces)), key=lambda i: faces[i].normal_at().dot(N)) if planar else
             next(i for i, face in enumerate(faces) if face.geom_type == cad.GeomType.TORUS))
    return step.id, shape, graph.body_names[step.id], index


class ExactTorusMeridianSectionTest(TestCase):
    def assert_section(self, part, torus, face, *, radial=X, pose=None):
        edge = part.edge
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(edge.radius, 2., places=7)
        sign = -1 if part.role == 'tube-negative:1' else 1
        for t in (0., .19, .43, .81, 1.):
            p = edge.position_at(t)
            self.assertLess(cad.Vertex(*p).distance_to(torus), 2.e-6)
            self.assertLess(cad.Vertex(*p).distance_to(face), 2.e-6)
            if pose is not None:
                p = cad.Vertex(*p).moved(pose.inverse()).center()
            self.assertAlmostEqual((p - radial * (sign * 8.)).length, 2., places=7)
            self.assertGreater(sign * p.dot(radial), 5.99)

    def test_exact_signed_tube_circles_on_periodic_seam_and_after_rigid_pose(self):
        torus, face = wall(cad.Solid.make_torus(8., 2.)), plate()
        parts = exact_torus_meridian_sections(torus, face)
        self.assertEqual([part.role for part in parts], ['tube-negative:1', 'tube-positive:1'])
        for part in parts:
            self.assertTrue(part.edge.is_closed)
            self.assertAlmostEqual(part.edge.length, 4. * math.pi, places=7)
            self.assert_section(part, torus, face)
        pose = cad.Location((11., -7., 8.), (29., -31., 17.))
        moved_torus, moved_face = torus.moved(pose), face.moved(pose)
        moved = exact_torus_meridian_sections(moved_face, moved_torus)
        self.assertEqual([part.role for part in moved], [part.role for part in parts])
        for before, after in zip(parts, moved, strict=True):
            self.assert_section(after, moved_torus, moved_face, pose=pose)
            p = cad.Vertex(*before.edge.position_at(.43)).moved(pose).center()
            self.assertLess((p - after.edge.position_at(.43)).length, 2.e-6)

    def test_torus_sector_removes_one_branch_plate_clips_other_and_real_boundary_refuses(self):
        sector_frame = cad.Plane((0, 0, 0), x_dir=(math.cos(math.radians(-38)), math.sin(math.radians(-38)), 0.))
        sector = wall(cad.Solid.make_torus(8., 2., sector_frame, major_angle=76.))
        upper = plate(z=3., height=6.)
        (arc,) = exact_torus_meridian_sections(sector, upper)
        self.assertEqual(arc.role, 'tube-positive:1')
        self.assertFalse(arc.edge.is_closed)
        self.assertAlmostEqual(arc.edge.length, 2. * math.pi, places=7)
        self.assert_section(arc, sector, upper)
        self.assertEqual(sorted(round(v.center().X, 7) for v in arc.edge.vertices()), [6., 10.])
        with self.assertRaisesRegex(ValueError, 'face trims'):
            exact_torus_meridian_sections(sector, plate(angle=38.))
        with self.assertRaisesRegex(ValueError, 'contain the torus axis'):
            exact_torus_meridian_sections(sector, plate(offset=.25))
        with self.assertRaisesRegex(ValueError, 'one unambiguous'):
            exact_torus_meridian_sections(sector, plate(height=1.))

    def test_v704_signed_roles_survive_lost_cache_save_and_live_recovery(self):
        graph, first, second, sketch = fixture()
        link, geometry = make_face_pair_intersection(*selection(graph, first), *selection(graph, second, planar=True),
                                                     exact_torus_meridian=True)
        self.assertEqual(link['direction_mode'], TORUS_MERIDIAN_SECTION)
        self.assertEqual(GroupSurfaceRepairPlan(link).settings, (TORUS_MERIDIAN_SECTION, None))
        self.assertEqual(link['section_roles'], ['tube-negative:1', 'tube-positive:1'])
        with self.assertRaisesRegex(ValueError, 'signed native circular branches'):
            validate_surface_projection({**link, 'section_roles': list(reversed(link['section_roles']))})
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '.2 mm'})
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(geometry.edges, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Torus meridian.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], TORUS_MERIDIAN_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': 703})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(filename, include_feature_graph=True)
        opened.set_parameters({'shift': '0 mm'})
        self.assertFalse(lost_projections(opened, sketch.id))
        group_fixture.assert_same_named_geometry(geometry.edges, opened.results[sketch.id].linked_edges)
        for (_, edge), x in zip(opened.results[sketch.id].linked_edges, (-8., 8.), strict=True):
            center = BRepAdaptor_Curve(edge.wrapped).Circle().Location().Coord()
            self.assertAlmostEqual(center[0], x, places=7)

    def test_native_panel_previews_two_signed_circles_and_undoes_one_change(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactTorusMeridian')
        inclined = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactInclinedTorus')
        self.assertIsNotNone(exact)
        self.assertTrue(inclined.isEnabled())
        exact.setChecked(True)
        self.assertFalse(inclined.isEnabled())
        session = editor.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second, planar=True)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], TORUS_MERIDIAN_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(review.rows.topLevelItemCount())],
                         ['Negative tube circle', 'Positive tube circle'])
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges), 2)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
