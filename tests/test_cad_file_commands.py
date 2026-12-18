"""Contracts for reviewed STEP imports and staged model exports."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import build123d as cad

from UI.main.cad_file_commands import export_cad_model, import_cad_step


class CADFileCommandsTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        manager = SimpleNamespace(parametric_graph=None, current_part=cad.Box(4, 5, 6),
                                  active_component_occurrence=None)
        self.owner = SimpleNamespace(action_manager=manager, documents=SimpleNamespace(current=object()),
                                     window=None, report_status=Mock(), _direct_model_allowed=lambda: True)

    def test_import_never_appends_after_review_switches_document_or_changes_file(self):
        source = self.root / 'shape.stp'
        source.write_bytes(b'original')
        from UI.main import cad_file_commands as subject

        def switch(*_, **__):
            self.owner.documents.current = object()
            return True

        def modify(*_, **__):
            source.write_bytes(b'new STEP')
            return True

        with patch.object(subject.QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(source), '')), \
                patch.object(subject, 'import_step_body', return_value=cad.Box(2, 2, 2)), \
                patch.object(subject, 'append_frozen_solids') as append, \
                patch.object(subject, 'review_hosted_model_change') as review:
            for callback in (switch, modify):
                review.side_effect = callback
                self.assertFalse(import_cad_step(self.owner))
            append.assert_not_called()
            self.assertIn('STEP file changed', self.owner.report_status.call_args.args[0])

    def test_export_staged_bytes_are_discarded_if_destination_changes(self):
        from UI.main import cad_file_commands as subject

        chosen = self.root / 'stock'
        target = chosen.with_suffix('.step')
        target.write_bytes(b'original')
        checks = []

        def review(_owner, paths, **_):
            self.assertEqual(paths, (target,))
            def unchanged():
                checks.append(target.read_bytes())
                if target.read_bytes() != b'original':
                    raise ValueError('destination changed')
            return unchanged

        def exporter(part, path, format_name):
            self.assertIs(part, self.owner.action_manager.current_part)
            self.assertEqual(format_name, 'step')
            self.assertNotEqual(path, target)
            path.write_bytes(b'encoded STEP')
            target.write_bytes(b'new external file')

        with patch.object(subject.QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(chosen), '')), \
                patch.object(subject, 'review_export_targets', side_effect=review), \
                patch.object(subject, 'export_body', side_effect=exporter):
            self.assertFalse(export_cad_model(self.owner))
        self.assertEqual(checks, [b'original', b'new external file'])
        self.assertEqual(target.read_bytes(), b'new external file')
        self.assertEqual(list(self.root.iterdir()), [target])

    def test_export_cancel_after_normalized_suffix_writes_nothing(self):
        from UI.main import cad_file_commands as subject

        chosen = self.root / 'stock'
        target = chosen.with_suffix('.stl')
        target.write_bytes(b'original')
        with patch.object(subject.QtWidgets.QFileDialog, 'getSaveFileName',
                          return_value=(str(chosen), 'STL mesh (*.stl)')), \
                patch.object(subject, 'review_export_targets', return_value=None) as review, \
                patch.object(subject, 'export_body') as exporter:
            self.assertFalse(export_cad_model(self.owner))
        self.assertEqual(review.call_args.args[1], (target,))
        self.assertEqual(target.read_bytes(), b'original')
        exporter.assert_not_called()
