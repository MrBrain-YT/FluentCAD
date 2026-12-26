"""One-nappe cone section preserves native ellipses across trims and replay."""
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
from UI.model.exact_cone_plane_ellipse import (
    CONE_PLANE_ELLIPSE_ARCHIVE, CONE_PLANE_ELLIPSE_SECTION, exact_cone_plane_ellipses,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_cylinder_plane_section import N, plate
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


def wall(shape):
    return next(face for face in shape.faces() if face.geom_type == cad.GeomType.CONE)


def frustum(height=8.):
    return cad.Solid.make_cone(4., 4. - height / 4., height)


def fixture():
    cone = _frozen(frustum())
    sheet = _frozen(cad.Solid.extrude(plate(), -N * .2))
    shifted = Feature.create('Shift the section plate', 'move', {'translation': [0., 0., 'shift']}, sheet.id)
    support = Feature.create('Receiving workplane', 'datum_plane', {})
    sketch = Feature.create('Linked cone ellipse', 'planar_sketch', {'entities': []}, support.id)
    return FeatureGraph([cone, sheet, shifted, support, sketch], {'shift': '0 mm'}), cone, shifted, sketch


def selection(graph, step, *, planar=False):
    shape = graph.results[step.id]
    faces = shape.faces()
    index = (max(range(len(faces)), key=lambda i: faces[i].normal_at().dot(N)) if planar else
             next(i for i, face in enumerate(faces) if face.geom_type == cad.GeomType.CONE))
    return step.id, shape, graph.body_names[step.id], index


class ExactConePlaneEllipseTest(TestCase):
    def assert_section(self, edge, cone, face, *, pose=None):
        self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
        native = BRepAdaptor_Curve(edge.wrapped).Ellipse()
        k = 3. / 16.
        self.assertAlmostEqual(native.MajorRadius(), 3. / ((1. - k * k) * .8), places=7)
        self.assertAlmostEqual(native.MinorRadius(), 3. / math.sqrt(1. - k * k), places=7)
        for t in (0., .19, .43, .81, 1.):
            p = edge.position_at(t)
            self.assertLess(cad.Vertex(*p).distance_to(cone), 2.e-6)
            self.assertLess(cad.Vertex(*p).distance_to(face), 2.e-6)
            if pose is not None:
                p = cad.Vertex(*p).moved(pose.inverse()).center()
            self.assertAlmostEqual(p.Z, 4. + .75 * p.X, places=7)
            self.assertAlmostEqual(math.hypot(p.X, p.Y), 4. - .25 * p.Z, places=7)

    def test_closed_ellipse_and_finite_arc_hit_two_distinct_trim_boundaries(self):
        full, face = wall(frustum()), plate()
        (loop,) = exact_cone_plane_ellipses(full, face)
        self.assertEqual(loop.role, 'cone-plane:1')
        self.assertTrue(loop.edge.is_closed)
        self.assert_section(loop.edge, full, face)
        short, half = wall(frustum(5.)), plate(y=4.5, height=7.)
        (partial,) = exact_cone_plane_ellipses(half, short)
        self.assertFalse(partial.edge.is_closed)
        self.assert_section(partial.edge, short, half)
        a, b = sorted((vertex.center() for vertex in partial.edge.vertices()), key=lambda p: p.X)
        self.assertAlmostEqual(a.Y, 1., places=7)
        self.assertLess(a.X, -3.)
        self.assertAlmostEqual(b.Z, 5., places=7)
        self.assertAlmostEqual(b.X, 4. / 3., places=7)
        self.assertAlmostEqual(b.Y, math.sqrt(2.75 ** 2 - (4. / 3.) ** 2), places=7)
        pose = cad.Location((11., -7., 8.), (29., -31., 17.))
        moved_solid, moved_plate = short.moved(pose), half.moved(pose)
        (moved,) = exact_cone_plane_ellipses(moved_solid, moved_plate)
        self.assert_section(moved.edge, moved_solid, moved_plate, pose=pose)
        for t in (0., .15, .41, .8, 1.):
            p = cad.Vertex(*partial.edge.position_at(t)).moved(pose).center()
            self.assertLess((p - moved.edge.position_at(t)).length, 2.e-6)

    def test_circular_open_or_apex_contacts_are_not_claimed_as_closed_ellipses(self):
        cone = wall(frustum())
        for normal in ((0, 0, 1), (0, 1, 0), (1, 0, .25)):
            face = cad.Face.make_rect(14., 14., cad.Plane((0, 0, 4), z_dir=normal))
            with self.subTest(normal=normal), self.assertRaisesRegex(ValueError, 'inclined conical section'):
                exact_cone_plane_ellipses(cone, face)
        with self.assertRaisesRegex(ValueError, 'apex'):
            exact_cone_plane_ellipses(cone, plate(z=16.))
        with self.assertRaisesRegex(ValueError, 'one unambiguous'):
            exact_cone_plane_ellipses(cone, plate(height=2.))

    def test_v703_rebuilds_smaller_live_ellipse_and_keeps_fallback_if_trim_opens_it(self):
        graph, first, second, sketch = fixture()
        link, geometry = make_face_pair_intersection(*selection(graph, first), *selection(graph, second, planar=True),
                                                     exact_cone_ellipse=True)
        self.assertEqual(link['direction_mode'], CONE_PLANE_ELLIPSE_SECTION)
        self.assertEqual(link['section_topology'], [{'closed': True, 'types': ['ELLIPSE']}])
        self.assertEqual(GroupSurfaceRepairPlan(link).settings, (CONE_PLANE_ELLIPSE_SECTION, None))
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': '1 mm'})
        live = graph.results[sketch.id].linked_edges
        self.assertEqual(live[0][0], geometry.edges[0][0])
        native = BRepAdaptor_Curve(live[0][1].wrapped).Ellipse()
        self.assertAlmostEqual(native.MinorRadius(), 2.75 / math.sqrt(1. - (3. / 16.) ** 2), places=7)
        graph.set_parameters({'shift': '4 mm'})
        self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
        group_fixture.assert_same_named_geometry(live, graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Cone ellipse.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], CONE_PLANE_ELLIPSE_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': 702})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive data'):
                load_snapshot(filename, include_feature_graph=True)
        opened.set_parameters({'shift': '0 mm'})
        self.assertFalse(lost_projections(opened, sketch.id))
        group_fixture.assert_same_named_geometry(geometry.edges, opened.results[sketch.id].linked_edges)

    def test_native_panel_distinguishes_closed_ellipse_from_open_conic_and_undoes(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactConeEllipse')
        open_conic = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactOpenCone')
        self.assertIsNotNone(exact)
        self.assertTrue(open_conic.isEnabled())
        exact.setChecked(True)
        self.assertFalse(open_conic.isEnabled())
        session = editor.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second, planar=True)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], CONE_PLANE_ELLIPSE_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 1)
        self.assertEqual(review.rows.topLevelItem(0).text(0), 'Cone section ellipse')
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges), 1)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
