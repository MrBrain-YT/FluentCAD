"""Along Vector follows a witnessed construction axis, never a stale XYZ copy."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.sketch_projection_vector_source import SketchProjectionVectorSource
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import same_surface_projection, validate_surface_projection
from UI.model.sketch_projection_direction import (
    PROJECTION_DIRECTION_ARCHIVE, construction_projection_directions, make_projection_direction, make_projection_line_direction,
    resolve_projection_direction, validate_projection_direction,
)
from UI.model.snapshot import load_snapshot, save_snapshot

import test_projection_target_features as target_fixture


_ORIGINAL_TARGETS = target_fixture.target_features


def with_guide(*args, **kwargs):
    graph, source, receiver, first, second = _ORIGINAL_TARGETS(*args, **kwargs)
    guide = Feature.create('Direction guide', 'datum_plane', {'normal': ['tilt', 0., -1.]})
    later = Feature.create('After receiving sketch', 'datum_plane', {})
    index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    data = graph.to_data()
    rebuilt = FeatureGraph(graph.features, {**graph.parameters, 'tilt': .25}, previous=graph)
    assert rebuilt.to_data() != data
    return rebuilt.inserting(index, [guide]).inserting(len(rebuilt.features) + 1, [later]), source, receiver, first, second


class ConstructionDirectionValidationTest(TestCase):
    def test_direction_reference_is_signed_and_type_checked(self):
        guide = cad.Axis((1., 2., 3.), (0., 3., -4.))
        ref = make_projection_direction('axis', 'axis', reverse=True)
        for actual, expected in zip(resolve_projection_direction(ref, {'axis': guide}), (0., -.6, .8), strict=True):
            self.assertAlmostEqual(actual, expected)
        plane = cad.Plane((4., 8., 3.), x_dir=(0., 1., 0.), z_dir=(0., 0., 1.))
        self.assertEqual(resolve_projection_direction(make_projection_direction('p', 'x'), {'p': plane}),
                         (0., 1., 0.))
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            resolve_projection_direction(make_projection_direction('p', 'axis'), {'p': plane})
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            resolve_projection_direction(ref, {})
        for field, bad in [('axis', 'normal'), ('sense', True), ('sense', 0), ('feature_id', '')]:
            with self.subTest(field=field, bad=bad), self.assertRaisesRegex(ValueError, 'Invalid construction'):
                validate_projection_direction({**ref, field: bad})

    def test_numeric_vector_and_separate_associative_directions_have_independent_identities(self):
        base = {'operation': 'project_surface', 'kind': 'sketch_curve', 'source_id': 'curve1', 'curve': 'edge1',
                'target_face': {'feature_id': 'body1'}, 'direction_mode': 'vector', 'vector': [0., 0., 1.]}
        authored = {**base, 'direction_reference': make_projection_direction('guide', 'z')}
        reversed_axis = {**base, 'direction_reference': make_projection_direction('guide', 'z', True)}
        self.assertTrue(same_surface_projection(authored, {**authored, 'vector': [0., 1., 0.]}))
        self.assertFalse(same_surface_projection(authored, base))
        self.assertFalse(same_surface_projection(authored, reversed_axis))
        with self.assertRaisesRegex(ValueError, 'Only Along Vector'):
            validate_surface_projection({**authored, 'direction_mode': 'normal'})


class AssociativeProjectionDirectionTest(TestCase):
    @classmethod
    def setUpClass(cls):
        target_fixture.ProjectionTargetFeaturesTest.setUpClass()

    open_session = target_fixture.ProjectionTargetFeaturesTest.open_session
    click = target_fixture.ProjectionTargetFeaturesTest.click
    switch = target_fixture.ProjectionTargetFeaturesTest.switch

    def open_with_guide(self, *, many=True):
        with patch.object(target_fixture, 'target_features', with_guide):
            self.open_session(many=many)
        self.guide = next(step for step in self.manager.history_edit_graph.features if step.name == 'Direction guide')
        self.vector_source = SketchProjectionVectorSource(
            construction_projection_directions(self.manager.history_edit_graph, self.receiver.id),
            lambda: self.manager.history_edit_graph)
        self.addCleanup(self.vector_source.close)
        chooser = self.vector_source.feature
        self.assertEqual(chooser.currentData(), None)
        self.assertNotIn('After receiving sketch', [chooser.itemText(i).partition('. ')[2] for i in range(chooser.count())])
        chooser.setCurrentIndex(chooser.findData(self.guide.id))
        self.assertEqual(self.vector_source.axis.currentData(), 'z')
        self.session.direction_reference = self.vector_source.reference
        return chooser

    def test_two_live_targets_follow_rotating_plane_and_store_archive_version(self):
        self.open_with_guide(many=False)
        before = self.manager.history_edit_graph.to_data()
        self.click(0., 0., 0.)
        self.switch(self.second)
        self.click(0., 0., -4.)
        self.assertEqual(len(self.session.preview_links), 2)
        initial = {edge.center().Z: edge.center().X for geometry in self.session.preview_geometry
                   for _, edge in geometry.edges}
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertAlmostEqual(initial[0.], 1.25)
        self.assertAlmostEqual(initial[-4.], 2.25)
        self.assertTrue(self.session.confirm())
        updated = self.manager.history_edit_graph
        receiving = updated.feature_step(self.receiver.id)
        self.assertIn(self.guide.id, feature_dependencies(receiving))
        self.assertEqual([link['direction_reference'] for link in receiving.parameters['links']],
                         [make_projection_direction(self.guide.id, 'z')] * 2)
        with TemporaryDirectory() as folder:
            archive = Path(folder, 'Construction projection direction.fcad')
            save_snapshot(archive, updated.latest_solid, [], [], feature_graph=updated)
            with ZipFile(archive) as raw:
                contents = {name: raw.read(name) for name in raw.namelist()}
                manifest = json.loads(contents['manifest.json'])
                self.assertEqual(manifest['version'], PROJECTION_DIRECTION_ARCHIVE)
            loaded = load_snapshot(archive, include_feature_graph=True)[-1]
            manifest['version'] -= 1
            contents['manifest.json'] = json.dumps(manifest)
            older = Path(folder, 'Incompatible archive.fcad')
            with ZipFile(older, 'w') as raw:
                for name, contents_bytes in contents.items():
                    raw.writestr(name, contents_bytes)
            with self.assertRaisesRegex(ValueError, 'archive'):
                load_snapshot(older, include_feature_graph=True)
        loaded.set_parameters({'tilt': -.4})
        final = {edge.center().Z: edge.center().X for _, edge in loaded.results[self.receiver.id].linked_edges}
        self.assertAlmostEqual(final[0.], -2.)
        self.assertAlmostEqual(final[-4.], -3.6)
        self.assertFalse(loaded.link_issues)
        lost = loaded.without_features([self.guide])
        self.assertEqual(len(lost.link_issues[self.receiver.id]), 2)
        self.assertEqual({edge.center().Z: edge.center().X
                          for _, edge in lost.results[self.receiver.id].linked_edges}, final)

    def test_live_preview_is_invalidated_when_the_referenced_plane_turns_on_same_graph(self):
        self.open_with_guide(many=False)
        self.click(0., 0., 0.)
        graph = self.manager.history_edit_graph
        self.assertAlmostEqual(self.session.preview_geometry[0].edges[0][1].center().X, 1.25)
        graph.set_parameters({'tilt': -.2})
        self.session.refresh_preview()
        self.assertIs(self.manager.history_edit_graph, graph)
        self.assertAlmostEqual(self.session.preview_geometry[0].edges[0][1].center().X, -1.)
        self.assertTrue(self.session.confirm())
        self.assertAlmostEqual(self.manager.history_edit_graph.results[self.receiver.id].linked_edges[0][1].center().X, -1.)

    def test_world_arrow_follows_orientation_and_never_participates_in_native_picking(self):
        self.open_with_guide(many=False)
        graph = self.manager.history_edit_graph
        before = graph.to_data()
        self.session.set_vector_arrow(True)
        glyph = self.session.vector_arrow
        self.assertEqual(len(glyph.actors), 5)
        self.assertTrue(all(not actor.GetPickable() for actor in glyph.actors))
        start = self.session.lines[self.session.source].position_at(.5)
        delta = glyph.tip - start
        self.assertGreater(delta.X, 0.)
        self.assertLess(delta.Z, 0.)
        self.assertAlmostEqual(delta.X / -delta.Z, .25)
        self.vector_source.reverse.setChecked(True)
        self.session.refresh_preview()
        reversed_delta = glyph.tip - start
        self.assertLess((delta + reversed_delta).length, 1.e-8)
        self.session.direction_reference = None
        self.session.settings = lambda: ('vector', (0., 0., 0.))
        self.session.refresh_preview()
        self.assertFalse(glyph.actors)
        self.session.settings = lambda: ('vector', (0., -3., -4.))
        self.session.refresh_preview()
        self.assertAlmostEqual((glyph.tip - start).normalized().Y, -.6)
        self.assertEqual(graph.to_data(), before)
        self.session.reset_selection()
        self.assertFalse(glyph.actors)
        self.assertFalse(self.manager.undo_solid())

    def test_an_authored_straight_sketch_segment_defines_a_live_signed_vector(self):
        def with_line(*args, **kwargs):
            graph, source, receiver, first, second = with_guide(*args, **kwargs)
            plane = Feature.create('Cross section', 'datum_plane', {'normal': [0., -1., 0.], 'x_dir': [1., 0., 0.]})
            guide_line = Feature.create('Signed slope guide', 'planar_sketch', {
                'points': {'start': [0., 0.], 'end': ['tilt', -1.]},
                'entities': [{'type': 'line', 'points': ['start', 'end']}],
            }, plane.id)
            index = next(i for i, item in enumerate(graph.features) if item.id == receiver.id)
            return graph.inserting(index, [plane, guide_line]), source, receiver, first, second

        with patch.object(target_fixture, 'target_features', with_line):
            self.open_session(many=False)
        graph = self.manager.history_edit_graph
        guide = next(step for step in graph.features if step.name == 'Signed slope guide')
        widget = SketchProjectionVectorSource(construction_projection_directions(graph, self.receiver.id), lambda: graph)
        self.addCleanup(widget.close)
        widget.feature.setCurrentIndex(widget.feature.findData(guide.id))
        self.assertEqual(widget.axis.count(), 1)
        self.assertEqual(widget.axis.currentText(), 'Straight segment 1')
        self.assertEqual(widget.reference()['feature_id'], guide.id)
        self.assertIn('curve', widget.reference())
        self.session.direction_reference = widget.reference
        self.click(0., 0., 0.)
        self.assertEqual(len(self.session.preview_links), 1)
        self.assertAlmostEqual(self.session.preview_geometry[0].edges[0][1].center().X, 1.25)
        self.assertTrue(self.session.confirm())
        new = self.manager.history_edit_graph
        ref = new.feature_step(self.receiver.id).parameters['links'][0]['direction_reference']
        self.assertEqual(ref, make_projection_line_direction(guide.id, widget.reference()['curve']))
        self.assertIn(guide.id, feature_dependencies(new.feature_step(self.receiver.id)))
        new.set_parameters({'tilt': -.45})
        last, = new.results[self.receiver.id].linked_edges
        self.assertAlmostEqual(last[1].center().X, -2.25)
        revised = new.feature_step(guide.id).parameters
        revised['points']['renamed'] = revised['points'].pop('end')
        revised['entities'][0]['points'] = ['start', 'renamed']
        new.edit(guide.id, parameters=revised)
        self.assertAlmostEqual(new.results[self.receiver.id].linked_edges[0][1].center().X, -2.25)
        self.assertIn('named straight segment', next(iter(new.link_issues[self.receiver.id].values())))

    def test_missing_direction_cannot_be_replaced_by_manual_xyz_during_preview(self):
        self.open_with_guide()
        self.click(0., 0., 0.)
        self.assertEqual(len(self.session.preview_links), 2)
        before = self.manager.history_edit_graph.to_data()
        ref = make_projection_direction('missing-guide', 'z')
        self.session.direction_reference = lambda: ref
        self.session.refresh_preview()
        self.assertFalse(self.session.preview_links)
        self.assertEqual(len(self.session.pair_findings), 2)
        self.assertTrue(all('unavailable' in pair.reason for pair in self.session.pair_findings))
        self.assertFalse(self.session.confirm())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)

    def test_independent_curve_freezes_the_current_guide_without_a_datum_dependency(self):
        self.open_with_guide(many=False)
        self.click(0., 0., 0.)
        self.assertTrue(self.session.set_projection_link(False))
        self.assertTrue(self.session.confirm())
        now = self.manager.history_edit_graph
        feature = now.feature_step(self.receiver.id)
        self.assertFalse(feature.parameters['links'])
        self.assertNotIn(self.guide.id, feature_dependencies(feature))
        now.set_parameters({'tilt': -.5})
        _, edge = now.results[self.receiver.id].detached_edges[0]
        self.assertAlmostEqual(edge.center().X, 1.25)
