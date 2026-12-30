"""Real OCCT handoff, Qt scope, and safe publication without Autodesk installed."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import build123d as cad
from PySide6 import QtWidgets

from test_component_copy_export import design
from UI.main.fusion_archive_dialog import FusionArchiveDialog, export_fusion_archive
from UI.model.fusion_archive import archive_groups, prepare_fusion_archive
from UI.model.linked_occurrence import prepare_linked_instance


class FusionArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.part = cad.Compound([cad.Box(2, 4, 8), cad.Pos(28, -10, 4) * cad.Cylinder(4, 17)])

    def owner(self):
        manager = SimpleNamespace(current_part=self.part, sketch_editing=False, interaction_locked=False)
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        return SimpleNamespace(window=window, action_manager=manager, documents=SimpleNamespace(current=object()))

    def test_self_contained_script_and_real_world_space_step_in_mm(self):
        destination = self.root / 'Геометрия сборки'
        destination.mkdir()
        with patch('sys._MEIPASS', str(Path(__file__).resolve().parents[1]), create=True):
            folder = prepare_fusion_archive(self.part, destination, 'f3d')
        self.assertEqual({p.name for p in folder.iterdir()}, {
            folder.name + '.py', folder.name + '.manifest', 'job.json', 'part_0001.step'})
        manifest = json.loads((folder / f'{folder.name}.manifest').read_text('utf-8'))
        self.assertEqual((manifest['autodeskProduct'], manifest['type']), ('Fusion', 'script'))
        job = json.loads((folder / 'job.json').read_text('utf-8'))
        self.assertFalse(job['cloud_consent'])
        self.assertEqual(len(job['parts']), 1)
        step = folder / 'part_0001.step'
        self.assertIn('SI_UNIT(.MILLI.,.METRE.)', step.read_text('ascii'))
        bodies = cad.import_step(step).solids()
        self.assertEqual(len(bodies), 2)
        for body, source in zip(bodies, self.part.solids()):
            self.assertTrue(body.is_valid)
            self.assertAlmostEqual((body.center() - source.center()).length, 0)
            self.assertAlmostEqual(body.volume, source.volume)
        self.assertIn(cad.GeomType.CYLINDER, [face.geom_type for face in bodies[1].faces()])
        second = prepare_fusion_archive(self.part, destination, 'f3d')
        self.assertNotEqual(second, folder)
        self.assertTrue(step.is_file())

    def test_groups_by_occurrence_including_a_translated_copy_and_unowned_solid(self):
        graph, identity, _ = design()
        graph, _ = prepare_linked_instance(graph, identity, (0., 40., 0.))
        groups = archive_groups(graph.latest_solid, graph)
        self.assertEqual(groups, ((0, 2), (1,), (3, 4)))
        folder = prepare_fusion_archive(graph.latest_solid, self.root, 'f3z', graph=graph, cloud_consent=True)
        solids = graph.latest_solid.solids()
        steps = sorted(folder.glob('*.step'))
        self.assertEqual(len(steps), 3)
        for indices, step in zip(groups, steps):
            imported = cad.import_step(step).solids()
            self.assertEqual(len(imported), len(indices))
            for body, index in zip(imported, indices):
                self.assertAlmostEqual((body.center() - solids[index].center()).length, 0)
                self.assertAlmostEqual(body.volume, solids[index].volume)
        self.assertFalse(list(folder.glob('*.f3*')))

    def test_ambiguous_names_do_not_merge_solids(self):
        graph, _, _ = design()
        names = graph.body_names[graph.latest_solid_id]
        ambiguous = SimpleNamespace(
            latest_solid=graph.latest_solid, latest_solid_id=graph.latest_solid_id,
            body_names={graph.latest_solid_id: (names[0], names[0], names[2])},
            features=graph.features, results=graph.results)
        self.assertEqual(archive_groups(graph.latest_solid, ambiguous), ((0,), (1,), (2,)))

    def test_invalid_requests_and_staging_failures_publish_nothing(self):
        for part, kind, consent in ((None, 'f3d', False), (self.part, 'zip', True),
                                    (self.part, 'f3z', False), (self.part, 'f3z', 1)):
            with self.assertRaises(ValueError):
                prepare_fusion_archive(part, self.root, kind, cloud_consent=consent)

        def changed():
            raise ValueError('changed model')

        with self.assertRaisesRegex(ValueError, 'changed model'):
            prepare_fusion_archive(self.part, self.root, 'f3d', verify_source=changed)
        with patch('UI.model.fusion_archive.save_step_solids', side_effect=OSError('STEP failed')):
            with self.assertRaisesRegex(OSError, 'STEP failed'):
                prepare_fusion_archive(self.part, self.root, 'f3z', cloud_consent=True)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_consent_off_by_default_and_reset_on_switch(self):
        dialog = FusionArchiveDialog(3, 2, russian=True)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.format.currentData(), 'f3d')
        self.assertTrue(dialog.prepare.isEnabled())
        self.assertTrue(dialog.consent.isHidden())
        dialog.format.setCurrentIndex(1)
        self.assertFalse(dialog.prepare.isEnabled())
        self.assertFalse(dialog.consent.isHidden())
        dialog.accept()
        self.assertNotEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        dialog.consent.click()
        self.assertTrue(dialog.prepare.isEnabled())
        dialog.format.setCurrentIndex(0)
        dialog.format.setCurrentIndex(1)
        self.assertFalse(dialog.consent.isChecked())
        self.assertFalse(dialog.prepare.isEnabled())

    def test_entry_point_requires_consent_and_shows_only_local_handoff(self):
        owner = self.owner()
        owner.shell_language = SimpleNamespace(locale='Russian', text=str)
        for kind in ('f3d', 'f3z'):
            seen = []

            def choose(host, dialog):
                self.assertIs(host, owner)
                if isinstance(dialog, FusionArchiveDialog):
                    dialog.format.setCurrentIndex(dialog.format.findData(kind))
                    if kind == 'f3z':
                        dialog.consent.click()
                    dialog.prepare.click()
                    return dialog.result()
                self.assertEqual(dialog.objectName(), 'fusionArchiveInstructions')
                seen.append(Path(dialog.findChild(QtWidgets.QLineEdit).text()))
                text = ' '.join(label.text() for label in dialog.findChildren(QtWidgets.QLabel))
                self.assertIn('Архив ещё не создан', text)
                self.assertIn('Scripts and Add-Ins', text)
                self.assertEqual('File → Export' in text, kind == 'f3z')
                return QtWidgets.QDialog.Accepted

            with patch('UI.main.fusion_archive_dialog.run_viewport_tool', side_effect=choose), \
                    patch.object(QtWidgets.QFileDialog, 'getExistingDirectory', return_value=str(self.root)):
                self.assertTrue(export_fusion_archive(owner))
            folder, = seen
            job = json.loads((folder / 'job.json').read_text('utf-8'))
            self.assertEqual(job['language'], 'ru')
            self.assertEqual(job['format'], kind)
            self.assertIs(job['cloud_consent'], kind == 'f3z')
            self.assertEqual(len(job['parts']), 1 if kind == 'f3d' else 2)

    def test_cancel_stale_source_missing_solid_and_busy_edit(self):
        owner = self.owner()

        def switch(*args):
            owner.documents.current = object()
            return str(self.root)

        with patch('UI.main.fusion_archive_dialog.viewport_notice') as notice, \
                patch('UI.main.fusion_archive_dialog.run_viewport_tool', return_value=QtWidgets.QDialog.Accepted), \
                patch.object(QtWidgets.QFileDialog, 'getExistingDirectory', return_value='') as choose:
            self.assertFalse(export_fusion_archive(owner))
            notice.assert_not_called()
            choose.side_effect = switch
            self.assertFalse(export_fusion_archive(owner))
            self.assertIn('model changed', notice.call_args.args[2])
            owner.action_manager.sketch_editing = True
            self.assertFalse(export_fusion_archive(owner))
            owner.action_manager.sketch_editing = False
            owner.action_manager.current_part = None
            self.assertFalse(export_fusion_archive(owner))
            self.assertEqual(choose.call_count, 2)
        self.assertEqual(list(self.root.iterdir()), [])
