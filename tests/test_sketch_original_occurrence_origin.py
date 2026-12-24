"""The canonical occurrence is an exact source both at zero and with linked copies."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np

from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature, RebuildError
from UI.model.linked_occurrence import edit_linked_offset
from UI.model.sketch_component_origin import (
    LINKED_ORIGIN_WITNESS, ORIGIN_WITNESS, ORIGIN_WITNESS_ARCHIVE,
    SHARED_ROOT_ORIGIN_ARCHIVE, SHARED_ROOT_ORIGIN_WITNESS, origin_choices,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_placement import fixture
from test_sketch_linked_instance_origin import link_for, placed_copy, point_of, receiver
from test_sketch_witnessed_component_origin import scoped_sketch


class OriginalOccurrenceOriginTest(TestCase):
    def test_unplaced_components_keep_distinct_zero_anchors_and_can_describe_each_other(self):
        graph, original, _ = fixture()
        another = Feature.create('Second unplaced component', 'component_create', new_component_parameters('Fastener'))
        graph = graph.inserting(len(graph.features), [another])
        first, second = (item.parameters['occurrence_id'] for item in (original, another))
        choices = origin_choices(graph, None, None, detailed=True)
        self.assertEqual(set(choices), {original.id, another.id})
        self.assertEqual(choices[original.id][1:5], (first, original.id, (0., 0., 0.), ORIGIN_WITNESS))
        self.assertEqual(choices[another.id][1:5], (second, another.id, (0., 0., 0.), ORIGIN_WITNESS))
        self.assertEqual(set(origin_choices(graph, None, first)), {another.id})
        self.assertEqual(set(origin_choices(graph, None, second)), {original.id})
        link = link_for(graph, original.id)
        document, plane, sketch = scoped_sketch(graph, link, second)
        point = point_of(document, sketch.id)
        support = document.results[plane.id]
        self.assertAlmostEqual(support.to_local_coords(tuple(point)).Z, 0.)
        self.assertFalse(document.results[sketch.id].profiles)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Independent authored zero.fcad')
            save_snapshot(path, document.latest_solid, [], [], feature_graph=document)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], ORIGIN_WITNESS_ARCHIVE)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        np.testing.assert_allclose(point_of(reopened, sketch.id), point, atol=1.e-8)
        self.assertIn(sketch.id, [item.id for item in document.deletion_order(original.id)])

    def test_canonical_and_linked_origin_are_independent_geometry_links(self):
        graph, placement, original, copy, linked_id = placed_copy()
        original_link, linked_link = (link_for(graph, key) for key in (original.id, copy))
        self.assertEqual(original_link['pose_model'], SHARED_ROOT_ORIGIN_WITNESS)
        self.assertEqual(original_link['pose_source'], placement.id)
        self.assertEqual(linked_link['pose_model'], LINKED_ORIGIN_WITNESS)
        self.assertEqual(linked_link['occurrence'], linked_id)
        self.assertNotEqual(original_link['id'], linked_link['id'])
        first, _, sketch = receiver(graph, [original_link, linked_link], tilt=False)
        self.assertEqual(len(first.results[sketch.id].linked_points), 2)
        np.testing.assert_allclose([tuple(p) for p in first.results[sketch.id].linked_points],
                                   [(4., -3., 3.), (12., 27., 3.)], atol=1.e-8)
        moved = edit_linked_offset(first, copy, (11., 22., 15.))
        np.testing.assert_allclose([tuple(p) for p in moved.results[sketch.id].linked_points],
                                   [(4., -3., 3.), (15., 19., 3.)], atol=1.e-8)
        self.assertIn(sketch.id, [flag.id for flag in moved.deletion_order(original.id)])
        self.assertIn(sketch.id, [flag.id for flag in moved.deletion_order(copy)])

    def test_suppressing_copy_does_not_block_the_originals_existing_reference(self):
        graph, placement, original, copy, _ = placed_copy()
        configured, _, sketch = receiver(graph, [link_for(graph, original.id)], tilt=False)
        no_copy = configured.with_suppression([copy], True)
        self.assertIn(sketch.id, no_copy.results)
        self.assertNotIn(copy, origin_choices(no_copy, None, None))
        self.assertEqual(no_copy.feature_step(sketch.id).parameters['links'][0]['pose_model'],
                         SHARED_ROOT_ORIGIN_WITNESS)
        no_copy.edit(placement.id, parameters={**placement.parameters, 'translation': [5., 9., 2.]})
        np.testing.assert_allclose(point_of(no_copy, sketch.id), (5., 9., 3.), atol=1.e-8)
        restored = no_copy.with_suppression([copy], False)
        self.assertIn(copy, origin_choices(restored, None, None))
        np.testing.assert_allclose(point_of(restored, sketch.id), (5., 9., 3.), atol=1.e-8)

    def test_shared_original_archive_cannot_be_read_with_earlier_linked_only_version(self):
        graph, _, original, copy, _ = placed_copy()
        root, follower = (link_for(graph, key) for key in (original.id, copy))
        configured, _, sketch = receiver(graph, [root, follower])
        with self.assertRaisesRegex(RebuildError, 'removed, shared, or replaced'):
            receiver(graph, [{**follower, 'pose_model': SHARED_ROOT_ORIGIN_WITNESS}])
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Shared prototype.fcad')
            legacy = Path(folder, 'Relabeled prototype.fcad')
            save_snapshot(path, configured.latest_solid, [], [], feature_graph=configured)
            with ZipFile(path) as archive, ZipFile(legacy, 'w') as old:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], SHARED_ROOT_ORIGIN_ARCHIVE)
                for name in archive.namelist():
                    old.writestr(name, json.dumps({**manifest, 'version': 561}) if name == 'manifest.json'
                                 else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'original occurrence origin projection archive version'):
                load_snapshot(legacy, include_feature_graph=True)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual([link['id'] for link in reopened.feature_step(sketch.id).parameters['links']],
                         [root['id'], follower['id']])
        self.assertEqual(len(reopened.results[sketch.id].linked_points), 2)
