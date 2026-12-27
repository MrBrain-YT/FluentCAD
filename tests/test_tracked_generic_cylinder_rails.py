"""Section identity of two ordinary cylindrical rails survives ordering crossings."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    FACE_PAIR_GROUP, make_face_pair_intersection, resolve_projection_face,
    same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_generic_cylinder_rails import (
    TRACKED_GENERIC_CYLINDER_RAILS, TRACKED_GENERIC_CYLINDER_RAILS_ARCHIVE,
)
from test_exact_cylinder_rail_section import selection
from test_zz_sketch_intersection_groups import round_support


def source_parameters(angle, separation=6.):
    theta = math.radians(angle)
    return {'dx': separation * math.cos(theta), 'dy': separation * math.sin(theta)}


def rail_position(angle, sign):
    theta = math.radians(angle)
    return cad.Vector(3.*math.cos(theta) - sign*4.*math.sin(theta),
                      3.*math.sin(theta) + sign*4.*math.cos(theta), 1.)


def design(angle):
    first = round_support('cylinder', [5., 12.])
    second = round_support('cylinder', [5., 8.], ('dx', 'dy', 1.))
    plane = Feature.create('Receiving workplane', 'datum_plane', {})
    receiver = Feature.create('Two finite rails', 'planar_sketch', {'entities': []}, plane.id)
    return FeatureGraph([first, second, plane, receiver], source_parameters(angle)), first, second, receiver


def section(graph, first, second, **options):
    return make_face_pair_intersection(*selection(graph, first), *selection(graph, second), **options)


def attach_pipe(graph, receiver, branch):
    tube = Feature.create('Pipe attached to numbered rail', 'pipe', {'path': [[receiver.id, 'derived:' + branch]],
                                                                     'size': .4}, receiver.id)
    return graph.inserting(len(graph.features), [tube]), tube


class TrackedGenericCylinderRailTest(TestCase):
    def assert_center(self, shape, expected):
        self.assertLess((shape.center() - expected).length, 2.e-6)

    def test_generic_numbered_branch_and_pipe_stay_on_original_side_from_either_order(self):
        for start_angle in (-30., 30.):
            with self.subTest(start=start_angle):
                graph, first, second, receiver = design(start_angle)
                link, preview = section(graph, first, second)
                self.assertEqual(link['direction_mode'], TRACKED_GENERIC_CYLINDER_RAILS)
                names = tuple(name for name, _ in preview.edges)
                edges = tuple(edge for _, edge in preview.edges)
                saved_roles = list(link['section_roles'])
                self.assertEqual(saved_roles[0].partition(':')[0], 'negative' if start_angle < 0 else 'positive')
                directions = tuple(edge.position_at(1.).Z > edge.position_at(0.).Z for edge in edges)
                graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
                graph, pipe = attach_pipe(graph, receiver, names[0])
                pipe_step = graph.feature_step(pipe.id)
                body_names = graph.body_names[pipe.id]
                for angle in (0., -start_angle, start_angle):
                    graph.set_parameters(source_parameters(angle))
                    for ref, source in ((link['source_face'], first), (link['target_face'], second)):
                        self.assertEqual(resolve_projection_face(ref, graph.results[source.id],
                                                                 graph.body_names[source.id]).geom_type,
                                         cad.GeomType.CYLINDER)
                    self.assertFalse(graph.link_issues)
                    self.assertFalse(graph.blocked)
                    self.assertEqual(graph.feature_step(pipe.id), pipe_step)
                    self.assertEqual(graph.body_names[pipe.id], body_names)
                    current = graph.results[receiver.id].linked_edges
                    self.assertEqual(tuple(name for name, _ in current), names)
                    self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['section_roles'], saved_roles)
                    expected = []
                    for (_, edge), role, direction in zip(current, saved_roles, directions, strict=True):
                        witness = rail_position(angle, -1 if role.startswith('negative') else 1)
                        expected.append(witness)
                        self.assert_center(edge, witness)
                        self.assertAlmostEqual(edge.length, 8.)
                        self.assertEqual(edge.position_at(1.).Z > edge.position_at(0.).Z, direction)
                    self.assert_center(graph.results[pipe.id], expected[0])

    def test_cut_loss_blocks_pipe_and_same_mode_relink_is_explicit(self):
        graph, first, second, receiver = design(-30.)
        link, geometry = section(graph, first, second)
        name = geometry.edges[0][0]
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        replacement_support = round_support('cylinder', [5., 8.], (6., 0., 1.))
        graph = graph.inserting(len(graph.features) - 1, [replacement_support])
        graph, pipe = attach_pipe(graph, receiver, name)
        graph.set_parameters(source_parameters(30.))
        last = dict(graph.results[receiver.id].linked_edges)[name]
        graph.set_parameters(source_parameters(30., 11.))
        self.assertIn(pipe.id, graph.blocked)
        self.assertEqual(lost_projections(graph, receiver.id)[0].identifier, link['id'])
        self.assert_center(dict(graph.results[receiver.id].linked_edges)[name], last.center())
        draft, confirmed_geometry = section(graph, first, replacement_support, link_id=link['id'],
                                            preserve_tracked_rail_order=link['section_roles'])
        self.assertEqual(draft['direction_mode'], TRACKED_GENERIC_CYLINDER_RAILS)
        self.assertEqual(draft['section_roles'], link['section_roles'])
        replacement = relink_lost_projection(graph, receiver.id, link['id'], draft, confirmed_geometry)
        self.assertFalse(lost_projections(replacement, receiver.id))
        self.assert_center(replacement.results[pipe.id], rail_position(0., -1))
        self.assertIn(pipe.id, graph.blocked)
        graph.set_parameters(source_parameters(30.))
        self.assertFalse(graph.blocked)
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_center(graph.results[pipe.id], rail_position(30., -1))

    def test_an_existing_legacy_record_is_not_silently_rewritten(self):
        graph, first, second, receiver = design(-30.)
        old, old_geometry = section(graph, first, second, link_id='legacy-record')
        tracked, _ = section(graph, second, first)
        self.assertEqual(old['direction_mode'], FACE_PAIR_GROUP)
        self.assertNotIn('section_roles', old)
        self.assertTrue(same_surface_projection(old, tracked))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [old]})
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['direction_mode'], FACE_PAIR_GROUP)
        self.assertEqual(len(old_geometry.edges), 2)
        with self.assertRaisesRegex(ValueError, 'saved directed'):
            section(graph, first, second, link_id='legacy-record', preserve_tracked_rail_order=['negative:forward'] * 2)

    def test_versioned_roundtrip_after_crossing_keeps_pipe_on_same_rail(self):
        graph, first, second, receiver = design(-30.)
        link, geometry = section(graph, first, second)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph, pipe = attach_pipe(graph, receiver, geometry.edges[0][0])
        graph.set_parameters(source_parameters(30.))
        for bad in ([link['section_roles'][0]] * 2, ['negative:1', 'positive:1'], ['negative:forward', ['positive:forward']]):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'directed rail identities'):
                validate_surface_projection({**link, 'section_roles': bad})
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Tracked rails.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assert_center(opened.results[pipe.id], rail_position(30., -1))
            for degrees in (0., -30.):
                opened.set_parameters(source_parameters(degrees))
                self.assert_center(opened.results[pipe.id], rail_position(degrees, -1))
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], TRACKED_GENERIC_CYLINDER_RAILS_ARCHIVE)
                        manifest['version'] -= 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(old)


class TrackedGenericCylinderRailPanelTest(TestCase):
    def test_ordinary_two_face_entry_commits_tracked_roles_without_exact_checkbox(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        from test_zz_sketch_intersection_groups import SectionReviewControlsTest as Fixture
        import test_sketch_scene_constraints as viewport_fixture

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, receiver = design(-30.)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner, errors = Fixture.owner(self, manager)
        self.choose = lambda *args, **kwargs: Fixture.choose(self, *args, **kwargs)
        baseline = graph.to_data()
        indices = selection(graph, first)[-1], selection(graph, second)[-1]
        panel, session = Fixture.face_preview(self, owner, manager, graph, first, second, indices=indices)
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactCylinderRails')
        self.assertIsNotNone(exact)
        self.assertFalse(exact.isChecked())
        self.assertEqual(len(session.review_rows), 2)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        installed = manager.history_edit_graph
        link, = installed.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], TRACKED_GENERIC_CYLINDER_RAILS)
        self.assertTrue(link['section_roles'][0].startswith('negative:'))
        self.assertFalse(errors)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
