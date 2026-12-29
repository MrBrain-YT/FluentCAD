"""Finite ellipse projection command, native witness, replay, and atomic repair."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from zipfile import ZipFile

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_spline_elliptic_closest import (
    ELLIPTIC_SPLINE_WITNESS, PLANAR_SPLINE_ELLIPTIC_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_CLOSEST,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_sketch_independent_surface_projection import dest_sketch, projection


def scene(*, y=2.3, bore_x=0., bore_radius=1.):
    datum = Feature.create('Surface plane', 'datum_plane', {})
    cap_sketch = Feature.create('Elliptical profile', 'planar_sketch', {
        'points': {'outer': [0., 0.], 'bore': [bore_x, 0.], 'oval': [5., -2.]},
        'entities': [
            {'type': 'ellipse', 'center': 'outer', 'radius_x': 12., 'radius_y': 8.},
            {'type': 'circle', 'center': 'bore', 'radius': 'bore'},
            {'type': 'ellipse', 'center': 'oval', 'radius_x': 1.1, 'radius_y': .55, 'rotation': 30.},
        ],
    }, datum.id)
    graph = FeatureGraph([datum, cap_sketch], {'bore': bore_radius})
    cap_result = graph.results[cap_sketch.id]
    index = next(i for i, face in enumerate(cap_result.profiles) if len(face.inner_wires()) == 2)
    face = Feature.create('Perforated elliptical surface', PATCH_KIND,
                          {'profile_key': cap_result.profile_keys[index]}, cap_sketch.id)
    drawing = Feature.create('Source plane', 'datum_plane', {'origin': [0., 0., 3.]})
    path = Feature.create('Weighted spline', 'planar_sketch', {
        'points': dict(zip('abcde', [(-8., y), (-4., y + .5), (0., y), (4., y + .5), (8., y)])),
        'entities': [{'type': 'nurbs', 'degree': 2, 'points': list('abcde'), 'weights': [1., .8, 1., .9, 1.],
                      'knots': [0., 0., 0., .4, .4, 1., 1., 1.]}],
    }, drawing.id)
    graph = graph.inserting(len(graph.features), [face, drawing, path])
    return graph, drawing, path, face


def rewrite_manifest(source, target, mutate):
    with ZipFile(source) as first, ZipFile(target, 'w') as second:
        for entry in first.infolist():
            data = first.read(entry)
            if entry.filename == 'manifest.json':
                manifest = json.loads(data)
                mutate(manifest)
                data = json.dumps(manifest)
            second.writestr(entry, data)


class EllipticSplineProjectionLinksTest(TestCase):
    def test_exact_mode_selected_before_a_generic_path_and_true_hole_cut_refused(self):
        graph, _, path, face = scene()
        link, geometry = projection(graph, path, face, closest=True)
        self.assertEqual(link['direction_mode'], PLANAR_SPLINE_ELLIPTIC_CLOSEST)
        self.assertEqual(link[ELLIPTIC_SPLINE_WITNESS], {'degrees': [2, 2], 'openings': ['circle', 'ellipse']})
        self.assertEqual(len(geometry.edges), 2)
        blocked, _, path, face = scene(y=.2)
        with self.assertRaisesRegex(ValueError, 'enters an opening|too close'):
            projection(blocked, path, face, closest=True, preserve_spline_elliptic=True)

    def test_archive_roundtrip_last_good_hole_change_and_old_schema_refused(self):
        graph, drawing, path, face = scene()
        link, geometry = projection(graph, path, face, closest=True)
        graph, draft = dest_sketch(graph, drawing, link)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'elliptic-spline.fcad')
            obsolete = Path(folder, 'obsolete.fcad')
            save_snapshot(filename, None, [], [], feature_graph=graph)
            with ZipFile(filename) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], PLANAR_SPLINE_ELLIPTIC_ARCHIVE)
            rewrite_manifest(filename, obsolete, lambda data: data.update(version=PLANAR_SPLINE_ELLIPTIC_ARCHIVE - 1))
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(obsolete, include_feature_graph=True)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
        loaded.set_parameters({'bore': 1.6})
        self.assertFalse(loaded.link_issues)
        self.assertEqual([name for name, _ in loaded.results[draft.id].linked_edges],
                         [name for name, _ in geometry.edges])
        loaded.set_parameters({'bore': 2.8})
        self.assertIn(link['id'], loaded.link_issues[draft.id])
        for (want, edge), (got, last_good) in zip(geometry.edges, loaded.results[draft.id].linked_edges, strict=True):
            self.assertEqual(want, got)
            self.assertAlmostEqual(edge.length, last_good.length, places=8)
        loaded.set_parameters({'bore': .8})
        self.assertFalse(loaded.link_issues)

    def test_witness_requires_one_chain_and_exact_types_degree_count_and_opening_kinds(self):
        graph, _, path, face = scene()
        valid, _ = projection(graph, path, face, closest=True)
        for key, value in (('degrees', [True, 2]), ('degrees', [2]), ('degrees', [2, 10]),
                           ('openings', ['circle', 'polygon']), ('openings', ['ellipse'] * 5)):
            link = deepcopy(valid)
            link[ELLIPTIC_SPLINE_WITNESS][key] = value
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, 'witness'):
                validate_surface_projection(link)

    def test_repair_preview_keeps_original_mode_and_rejects_mismatched_opening_recipe(self):
        graph, drawing, path, face = scene()
        link, _ = projection(graph, path, face, closest=True)
        datum = Feature.create('Alternative plane', 'datum_plane', {})
        profile = Feature.create('Unpierced ellipse', 'planar_sketch', {
            'points': {'c': [0., 0.]},
            'entities': [{'type': 'ellipse', 'center': 'c', 'radius_x': 12., 'radius_y': 8.}],
        }, datum.id)
        graph = graph.inserting(len(graph.features), [datum, profile])
        alternate = Feature.create('Unpierced support', PATCH_KIND,
                                   {'profile_key': graph.results[profile.id].profile_keys[0]}, profile.id)
        graph = graph.inserting(len(graph.features), [alternate])
        graph, draft = dest_sketch(graph, drawing, link)
        manager = ActionManager(None)
        manager.sketch_editing = True
        manager.history_edit_graph, manager.history_edit_id = graph, draft.id
        manager.plotter = Mock()
        manager.draw_sketch_edge = Mock(side_effect=lambda *a, **kw: Mock())
        manager.refresh_camera_clipping = Mock()
        session = SketchSurfaceProjectionSession(manager, path.id, face.id, lambda: ('closest', None),
                                                 repair_id=link['id'])
        try:
            session.source = next(iter(session.lines))
            session.face = 0
            session._preview_faces((0,))
            self.assertEqual(session.preview_link['direction_mode'], PLANAR_SPLINE_ELLIPTIC_CLOSEST)
            self.assertEqual(session.preview_link['id'], link['id'])
            self.assertEqual(session.review_rows[0].pieces, 2)
            self.assertIs(manager.history_edit_graph, graph)
        finally:
            session.close()
        rejected = SketchSurfaceProjectionSession(manager, path.id, alternate.id, lambda: ('closest', None),
                                                  repair_id=link['id'])
        try:
            rejected.source = next(iter(rejected.lines))
            rejected.face = 0
            rejected._preview_faces((0,))
            self.assertIsNone(rejected.preview_link)
            self.assertIs(manager.history_edit_graph, graph)
        finally:
            rejected.close()

    def test_graph_relink_requires_original_witness_and_resolves_against_fixed_openings(self):
        graph, drawing, path, face = scene()
        original, _ = projection(graph, path, face, closest=True)
        surface = graph.feature_step(face.id)
        profile = graph.feature_step(surface.input_id)
        fixed = deepcopy(profile.parameters)
        fixed['entities'][1]['radius'] = 1.
        replacement_profile = Feature.create('Fixed opening profile', 'planar_sketch', fixed, profile.input_id)
        graph = graph.inserting(len(graph.features), [replacement_profile])
        result = graph.results[replacement_profile.id]
        index = next(i for i, patch in enumerate(result.profiles) if len(patch.inner_wires()) == 2)
        replacement_face = Feature.create('Fixed support', PATCH_KIND,
                                         {'profile_key': result.profile_keys[index]}, replacement_profile.id)
        graph = graph.inserting(len(graph.features), [replacement_face])
        graph, receiver = dest_sketch(graph, drawing, original)
        graph.set_parameters({'bore': 2.8})
        row, = lost_projections(graph, receiver.id)
        self.assertTrue(row.can_relink)
        link, geometry = projection(graph, path, replacement_face, closest=True,
                                    preserve_spline_elliptic=True, link_id=original['id'])
        forged = deepcopy(link)
        forged[ELLIPTIC_SPLINE_WITNESS]['openings'][0] = 'ellipse'
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'original elliptical opening types'):
            relink_lost_projection(graph, receiver.id, original['id'], forged, geometry)
        repaired = relink_lost_projection(graph, receiver.id, original['id'], link, geometry)
        saved, = repaired.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['id'], original['id'])
        self.assertEqual(saved['target_face']['feature_id'], replacement_face.id)
        self.assertFalse(repaired.link_issues)
        self.assertEqual(graph.to_data(), before)
