"""Saved file metadata does not open a model, rebuild solids or resolve links."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from build123d import Box

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.named_project_versions import project_revision, save_named_version
from UI.model.project_file_details import project_file_details
from UI.model.snapshot import save_snapshot


class ProjectFileDetailsTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.project = self.root / 'Sample.fcad'

    def test_exact_saved_metadata_without_reading_brep_or_rebuilding_graph(self):
        one = Feature.create('Bracket', 'primitive', {'type': 'box', 'dimensions': [2., 4., 5.]})
        second = Feature.create('Suppressed rib', 'primitive',
                                {'type': 'box', 'dimensions': [2., 5., 7.]}, one.id)
        graph = FeatureGraph([one, second]).with_suppression([second.id], True)
        save_snapshot(self.project, graph.latest_solid, [], [], feature_graph=graph, units='cm')
        stamp = project_revision(self.project)
        original = self.project.read_bytes()
        save_named_version(self.project, 'before details', stamp)
        with (patch('UI.model.feature_graph.FeatureGraph.from_data', side_effect=AssertionError('rebuild')),
              patch('UI.model.snapshot._read_shape', side_effect=AssertionError('BREP load'))):
            details = project_file_details(self.project)
        self.assertEqual(self.project.read_bytes(), original)
        self.assertEqual(details.path, self.project)
        self.assertEqual(details.revision, stamp)
        self.assertEqual(details.size, len(original))
        self.assertEqual(details.modified_ns, self.project.stat().st_mtime_ns)
        self.assertEqual((details.features, details.suppressed, details.meshes), (2, 1, 0))
        self.assertEqual(details.saved_units, 'cm')
        self.assertEqual(details.document_kind, 'Parametric Design')
        self.assertTrue(details.has_solid)
        self.assertFalse(details.sketch_draft)
        self.assertEqual(details.local_versions, 1)

    def test_shared_details_skip_private_sidecar_versions(self):
        save_snapshot(self.project, Box(1, 2, 3), [], [])
        with patch('UI.model.named_project_versions.list_named_versions',
                   side_effect=AssertionError('do not read sidecar')):
            details = project_file_details(self.project, include_versions=False)
        self.assertEqual(details.document_kind, 'Model Snapshot')
        self.assertEqual((details.features, details.suppressed), (0, 0))
        self.assertIsNone(details.local_versions)

    def test_nonproject_and_unsupported_content_are_not_presented_as_models(self):
        wrong = self.root / 'Step.stp'
        wrong.write_text('The project scanner does not parse STEP.')
        with self.assertRaisesRegex(ValueError, 'project file'):
            project_file_details(wrong)
        self.project.write_text('This is not a native archive.')
        with self.assertRaises(ValueError):
            project_file_details(self.project)
