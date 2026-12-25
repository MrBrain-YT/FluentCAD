"""Finite cone-plane intersections retain true parabola and hyperbola edges."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_open_cone_section import OPEN_CONE_ARCHIVE, OPEN_CONE_SECTION, exact_open_cone_sections
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_face_pair_intersection, validate_surface_projection
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


def plane_face(slope=.5, *, intercept=.3, width=10., length=8., z=2., y=0.):
    return cad.Face.make_rect(width, length, cad.Plane((intercept + z * slope, y, z),
                                                       x_dir=(0., 1., 0.), z_dir=(1., 0., -slope)))


def wall(solid):
    return next(face for face in solid.faces() if face.geom_type == cad.GeomType.CONE)


def fixture(slope=.5):
    body = _frozen(cad.Solid.make_cone(1., 4., 6.))
    plate = plane_face(slope)
    sheet = _frozen(cad.Solid.extrude(plate, -plate.normal_at() * .15))
    movable = Feature.create('Shift finite plane', 'move', {'translation': ['shift', 0., 0.]}, sheet.id)
    support = Feature.create('Receiving workplane', 'datum_plane', {})
    sketch = Feature.create('Conic sections', 'planar_sketch', {'entities': []}, support.id)
    return FeatureGraph([body, sheet, movable, support, sketch], {'shift': '0 mm'}), body, movable, sketch


def selection(graph, feature, slope=None):
    shape = graph.results[feature.id]
    face = next(i for i, face in enumerate(shape.faces()) if
                face.geom_type == cad.GeomType.CONE) if slope is None else min(
                    range(len(shape.faces())), key=lambda i: abs(shape.faces()[i].center().X -
                                                     slope * shape.faces()[i].center().Z - .3))
    return feature.id, shape, graph.body_names[feature.id], face


class OpenConeSectionTest(unittest.TestCase):
    def test_exact_native_open_conics_clip_the_cap_and_planar_window(self):
        target = wall(cad.Solid.make_cone(1., 4., 6.))
        for slope, kind in ((.5, 'parabola'), (0., 'hyperbola'), (.3, 'hyperbola')):
            with self.subTest(slope=slope):
                plane = plane_face(slope)
                arcs = exact_open_cone_sections(plane, target)
                self.assertEqual([arc.role for arc in arcs], [f'{kind}:1', f'{kind}:2'])
                self.assertGreater(arcs[0].edge.position_at(.5).Y, 0.)
                self.assertLess(arcs[1].edge.position_at(.5).Y, 0.)
                for arc in arcs:
                    self.assertEqual(arc.edge.geom_type.name, kind.upper())
                    self.assertFalse(arc.edge.is_closed)
                    endpoints = [arc.edge.position_at(t) for t in (0., 1.)]
                    self.assertAlmostEqual(min(p.Z for p in endpoints), 0., places=6)
                    for t in (0., .18, .42, .73, 1.):
                        p = arc.edge.position_at(t)
                        self.assertAlmostEqual(p.X - slope*p.Z, .3, places=7)
                        self.assertAlmostEqual(p.X**2 + p.Y**2, (1. + .5*p.Z)**2, places=7)
                        self.assertLess(cad.Vertex(*p).distance_to(plane), 2.e-6)
                flipped = exact_open_cone_sections(target, plane)
                group_fixture.assert_same_named_geometry(
                    tuple((a.role, a.edge) for a in arcs), tuple((a.role, a.edge) for a in flipped))
        restricted = plane_face(.5, width=3., y=1.5)
        self.assertEqual([arc.role for arc in exact_open_cone_sections(restricted, target)], ['parabola:1'])

    def test_a_planar_opening_splits_only_the_parabolic_branch_that_meets_it(self):
        support = cad.Plane((1.3, 0., 2.), x_dir=(0., 1., 0.), z_dir=(1., 0., -.5))
        outside = cad.Face.make_rect(10., 8., support).outer_wire()
        opening = cad.Wire.make_polygon(
            [support.from_local_coords((x, y, 0.)) for x, y in ((1.3, -.4), (1.9, -.4), (1.9, .4), (1.3, .4))],
            close=True)
        plane = cad.Face(outside, [opening])
        cone = wall(cad.Solid.make_cone(1., 4., 6.))
        parts = exact_open_cone_sections(plane, cone)
        self.assertEqual([arc.role for arc in parts], ['parabola:1', 'parabola:2', 'parabola:3'])
        self.assertEqual(sum(arc.edge.position_at(.5).Y > 0. for arc in parts), 2)
        for arc in parts:
            self.assertEqual(arc.edge.geom_type, cad.GeomType.PARABOLA)
            for t in (0., .3, .7, 1.):
                self.assertLess(cad.Vertex(*arc.edge.position_at(t)).distance_to(plane), 2.e-6)

    def test_closed_tangent_apex_and_disjoint_supports_are_refused(self):
        cone = wall(cad.Solid.make_cone(1., 4., 6.))
        with self.assertRaisesRegex(ValueError, 'open parabola or hyperbola'):
            exact_open_cone_sections(cad.Face.make_rect(10., 10., cad.Plane((0., 0., 2.))), cone)
        with self.assertRaisesRegex(ValueError, 'away from the cone apex'):
            exact_open_cone_sections(cone, plane_face(.5, intercept=1.))
        with self.assertRaisesRegex(ValueError, 'no supported finite open conic'):
            exact_open_cone_sections(cone, plane_face(.5, y=18.))
        with self.assertRaisesRegex(ValueError, 'finite regular cone'):
            exact_open_cone_sections(plane_face(), wall(cad.Solid.make_cone(0., 3., 6.)))

    def test_native_open_conics_replay_and_roundtrip_lost_cache_in_archive_615(self):
        for slope, kind in ((.5, 'parabola'), (0., 'hyperbola')):
            with self.subTest(slope=slope):
                graph, cone, sheet, sketch = fixture(slope)
                link, geometry = make_face_pair_intersection(*selection(graph, cone), *selection(graph, sheet, slope),
                                                             exact_open_cone=True)
                self.assertEqual(link['direction_mode'], OPEN_CONE_SECTION)
                self.assertEqual(link['section_roles'], [f'{kind}:1', f'{kind}:2'])
                self.assertEqual(GroupSurfaceRepairPlan(link).settings, (OPEN_CONE_SECTION, None))
                with self.assertRaisesRegex(ValueError, 'ordered native conic arcs'):
                    validate_surface_projection({**link, 'section_roles': [f'{kind}:2', f'{kind}:1']})
                graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
                graph.set_parameters({'shift': '15 mm'})
                self.assertEqual(lost_projections(graph, sketch.id)[0].identifier, link['id'])
                group_fixture.assert_same_named_geometry(geometry.edges, graph.results[sketch.id].linked_edges)
                with TemporaryDirectory() as folder:
                    filename = Path(folder, 'Open conic with cached geometry.fcad')
                    save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
                    opened = load_snapshot(filename, include_feature_graph=True)[-1]
                    self.assertEqual(opened.to_data(), graph.to_data())
                    with ZipFile(filename) as saved:
                        entries = {name: saved.read(name) for name in saved.namelist()}
                    manifest = json.loads(entries['manifest.json'])
                    self.assertEqual(manifest['version'], OPEN_CONE_ARCHIVE)
                    entries['manifest.json'] = json.dumps({**manifest, 'version': 614})
                    with ZipFile(filename, 'w') as saved:
                        for name, data in entries.items():
                            saved.writestr(name, data)
                    with self.assertRaisesRegex(ValueError, 'projection archive data'):
                        load_snapshot(filename, include_feature_graph=True)
                opened.set_parameters({'shift': '0 mm'})
                self.assertFalse(lost_projections(opened, sketch.id))
                group_fixture.assert_same_named_geometry(geometry.edges, opened.results[sketch.id].linked_edges)

    def test_native_review_keeps_parabolic_branches_and_one_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, sketch = fixture()
        editor, _hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner, statuses = group_fixture.SectionReviewControlsTest.owner(self, editor)
        group_fixture.SectionReviewControlsTest.choose(self, owner, first, second, second_title='Choose the Second Solid')
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactOpenCone')
        self.assertIsNotNone(exact)
        exact.setChecked(True)
        session = editor.sketch_modifier
        session._picked_source = lambda: selection(graph, first)[3]
        session._picked_target = lambda: selection(graph, second, .5)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], OPEN_CONE_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 2)
        self.assertEqual(review.rows.topLevelItem(0).text(0), 'Parabola arc 1')
        self.assertEqual(graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertTrue(all(edge.geom_type == cad.GeomType.PARABOLA
                            for _, edge in editor.history_edit_graph.results[sketch.id].linked_edges))
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(), before)
