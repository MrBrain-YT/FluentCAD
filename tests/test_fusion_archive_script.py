"""Exercise the copied script's run(context) with adsk doubles. No Autodesk I/O."""

import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Record
import unittest
from unittest.mock import Mock, patch

import build123d as cad

from UI.model.fusion_archive import prepare_fusion_archive


class FusionHost:
    """The STEP reader is OCCT. Cloud processing and the F3D writer are test doubles."""

    def __init__(self, directory):
        self.folder = Record(id='folder', name='Parts', isRoot=False, parentFolder=Record(isRoot=True),
                             parentProject=Record(name='Project', parentHub=Record(name='Hub')))
        self.chooser = Record(showSave=Mock(return_value=0), filename=str(directory / 'test.f3d'))
        self.progress = Record(show=Mock(return_value=True), hide=Mock(), wasCancelled=False)
        self.ui = Record(createFileDialog=lambda: self.chooser, messageBox=Mock(),
                         inputBox=Mock(return_value=('F3Z', False)), createProgressDialog=lambda: self.progress)
        self.importer = Record(createSTEPImportOptions=Mock(side_effect=Path),
                               importToNewDocument=Mock(side_effect=self.import_step))
        self.exporter = Record(createFusionArchiveExportOptions=Mock(side_effect=Path),
                               execute=Mock(side_effect=self.export))
        self.pending = []
        self.saved = []
        self.inserted = []
        self.external = True
        self.include_children = True
        self.volume_scale = 0.001
        self.occurrences = Record(count=0, addByInsert=Mock(side_effect=self.insert))
        self.app = Record(userInterface=self.ui, importManager=self.importer, isOffLine=False,
                          documents=Record(add=Mock(side_effect=self.new_assembly)),
                          data=Record(activeFolder=self.folder))
        self.core = Record(Application=Record(get=lambda: self.app), DialogResults=Record(DialogOK=0),
                           DocumentTypes=Record(FusionDesignDocumentType=0),
                           Matrix3D=Record(create=Mock(return_value='identity')))
        self.fusion = Record(Design=Record(cast=lambda design: design))
        self.adsk = Record(core=self.core, fusion=self.fusion, doEvents=Mock(side_effect=self.process))

    @staticmethod
    def export(output):
        # A sentinel in a temporary test directory only. Never parsed or presented
        # as an Autodesk file. The contract under test is publication after execute.
        output.write_bytes(b'API double')
        return True

    def process(self):
        if self.pending:
            data_file = self.pending.pop(0)
            data_file.isComplete = True

    def document(self, root):
        design = Record(rootComponent=root, exportManager=self.exporter)
        products = Record(itemByProductType=lambda kind: design if kind == 'DesignProductType' else None)
        document = Record(isActive=True, isSaved=False, isModified=False,
                          close=Mock(return_value=True), products=products)

        def save_as(name, folder, description, tag):
            document.isSaved = True
            document.dataFile = Record(id=name, name=name, isComplete=False, parentFolder=folder, childReferences=[])
            self.saved.append(document)
            self.pending.append(document.dataFile)
            return True

        document.saveAs = Mock(side_effect=save_as)
        return document

    def import_step(self, filename):
        bodies = [Record(isSolid=True, volume=body.volume * self.volume_scale)
                  for body in cad.import_step(filename).solids()]
        # Include nested geometry so checking only the imported root would fail.
        return self.document(Record(bRepBodies=bodies[:-1], allOccurrences=[
            Record(bRepBodies=bodies[-1:], isReferencedComponent=False)]))

    def new_assembly(self, kind):
        document = self.document(Record(occurrences=self.occurrences))

        def save(description):
            if self.include_children:
                document.dataFile.childReferences = self.inserted.copy()
            document.dataFile.isComplete = False
            self.pending.append(document.dataFile)
            return True

        document.save = Mock(side_effect=save)
        return document

    def insert(self, data_file, transform, external):
        if not data_file.isComplete or not self.saved[-1].dataFile.isComplete:
            raise RuntimeError('Insert before cloud processing finished')
        self.inserted.append(data_file)
        self.occurrences.count += 1
        return Record(isReferencedComponent=self.external)

    def script(self, job):
        spec = importlib.util.spec_from_file_location(job.name, job / (job.name + '.py'))
        script = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'adsk': self.adsk, 'adsk.core': self.core, 'adsk.fusion': self.fusion}):
            spec.loader.exec_module(script)
        return script

    @property
    def message(self):
        return self.ui.messageBox.call_args.args[0]


class FusionScriptTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.host = FusionHost(self.root)
        self.part = cad.Compound([cad.Box(2, 4, 8), cad.Pos(12, 0, 0) * cad.Cylinder(2, 5)])

    def job(self, kind='f3z'):
        return prepare_fusion_archive(self.part, self.root, kind, cloud_consent=kind == 'f3z')

    def test_f3d_calls_native_export_on_new_design_only(self):
        folder = self.job('f3d')
        self.host.script(folder).run(None)
        self.assertIn('F3D exported', self.host.message)
        self.host.importer.createSTEPImportOptions.assert_called_once_with(str(folder.resolve() / 'part_0001.step'))
        self.host.exporter.createFusionArchiveExportOptions.assert_called_once()
        output, = self.host.exporter.execute.call_args.args
        self.assertEqual(output.name, 'test.f3d')
        self.assertEqual(Path(self.host.chooser.filename).read_bytes(), b'API double')
        self.host.ui.inputBox.assert_not_called()
        self.assertFalse(self.host.saved)
        self.host.app.documents.add.assert_not_called()

    def test_cancel_overwrite_wrong_extension_failed_execute_and_no_output(self):
        script = self.host.script(self.job('f3d'))
        chooser = self.host.chooser
        target = Path(chooser.filename)
        chooser.showSave.return_value = 1
        script.run(None)
        self.host.ui.messageBox.assert_not_called()
        chooser.showSave.return_value = 0
        chooser.filename = str(target.with_suffix('.f3z'))
        script.run(None)
        chooser.filename = str(target)
        target.write_bytes(b'prior')
        script.run(None)
        self.assertEqual(target.read_bytes(), b'prior')
        self.host.importer.importToNewDocument.assert_not_called()
        chooser.filename = str(self.root / 'new.f3d')

        def partial(path):
            path.write_bytes(b'partial')
            return False

        for result in (False, True):
            self.host.exporter.execute.side_effect = None if result else partial
            self.host.exporter.execute.return_value = result
            script.run(None)
            self.assertIn('did not produce', self.host.message)
            self.assertFalse(Path(chooser.filename).exists())
            self.assertFalse(list(self.root.glob('.fluentcad-*')))

    def test_checks_job_consent_and_all_step_files_before_first_upload(self):
        folder = self.job()
        job = folder / 'job.json'
        original = json.loads(job.read_text('utf-8'))
        script = self.host.script(folder)
        for consent in (False, 1, 'yes'):
            job.write_text(json.dumps(dict(original, cloud_consent=consent)), encoding='utf-8')
            script.run(None)
            self.assertIn('missing cloud consent', self.host.message)
        job.write_text(json.dumps(original), encoding='utf-8')
        (folder / 'part_0002.step').write_bytes(b'changed')
        script.run(None)
        self.assertIn('Changed STEP file', self.host.message)
        self.host.ui.inputBox.assert_not_called()
        self.host.importer.importToNewDocument.assert_not_called()
        self.assertFalse(self.host.saved)

    def test_offline_missing_folder_cancel_and_wrong_answer_never_save(self):
        script = self.host.script(self.job())
        self.host.app.isOffLine = True
        script.run(None)
        self.assertIn('online', self.host.message)
        self.host.app.isOffLine = False
        self.host.app.data.activeFolder = None
        script.run(None)
        self.assertIn('Data Panel', self.host.message)
        self.host.app.data.activeFolder = self.host.folder
        for answer in (('F3Z', True), ('', False), ('yes', False)):
            self.host.ui.inputBox.return_value = answer
            script.run(None)
        self.assertIn('Hub / Project / Parts', self.host.ui.inputBox.call_args.args[0])
        self.host.importer.importToNewDocument.assert_not_called()
        self.assertFalse(self.host.saved)

    def test_verified_cloud_links_and_explicit_native_export_handoff(self):
        self.host.script(self.job()).run(None)
        self.assertIn('File → Export', self.host.message)
        self.assertIn('still pending', self.host.message)
        self.assertEqual(len(self.host.saved), 3)
        first, second, parent = self.host.saved
        for doc in self.host.saved:
            self.assertIs(doc.saveAs.call_args.args[1], self.host.folder)
            self.assertTrue(doc.dataFile.isComplete)
        for doc in first, second:
            doc.close.assert_called_once_with(False)
        self.assertEqual([call.args for call in self.host.occurrences.addByInsert.call_args_list], [
            (first.dataFile, 'identity', True), (second.dataFile, 'identity', True)])
        self.assertEqual(parent.dataFile.childReferences, [first.dataFile, second.dataFile])
        parent.close.assert_not_called()
        self.host.progress.hide.assert_called_once()
        self.host.exporter.execute.assert_not_called()
        self.assertFalse(list(self.root.rglob('*.f3*')))

    def test_single_solid_still_requests_a_linked_document(self):
        folder = prepare_fusion_archive(cad.Box(4, 5, 6), self.root, 'f3z', cloud_consent=True, russian=True)
        self.host.script(folder).run(None)
        self.assertIn(folder.name, self.host.ui.inputBox.call_args.args[0])
        self.assertIn('Архив F3Z ещё не создан', self.host.message)
        child, parent = self.host.saved
        self.host.occurrences.addByInsert.assert_called_once_with(child.dataFile, 'identity', True)
        self.assertEqual(parent.dataFile.childReferences, [child.dataFile])
        self.host.exporter.execute.assert_not_called()

    def test_save_failure_stops_before_creating_a_parent(self):
        script = self.host.script(self.job())
        imported = self.host.document(Record(bRepBodies=[Record(isSolid=True, volume=0.064)], allOccurrences=[]))
        imported.saveAs.side_effect = None
        imported.saveAs.return_value = False
        self.host.importer.importToNewDocument.side_effect = None
        self.host.importer.importToNewDocument.return_value = imported
        script.run(None)
        self.assertIn('could not save', self.host.message)
        imported.close.assert_not_called()
        self.host.app.documents.add.assert_not_called()
        self.host.occurrences.addByInsert.assert_not_called()

    def test_embedded_occurrence_is_rejected(self):
        self.host.external = False
        self.host.script(self.job()).run(None)
        self.assertIn('external component reference', self.host.message)
        self.host.saved[-1].save.assert_not_called()
        self.host.exporter.execute.assert_not_called()

    def test_incomplete_cloud_assembly_times_out_without_export_success(self):
        self.host.include_children = False
        script = self.host.script(self.job())
        with patch.object(script.time, 'monotonic', side_effect=range(0, 10000, 100)), \
                patch.object(script.time, 'sleep'):
            script.run(None)
        self.assertIn('Timed out', self.host.message)
        self.assertIn('already saved', self.host.message)
        self.host.progress.hide.assert_called_once()
        self.host.exporter.execute.assert_not_called()

    def test_wrong_units_and_cancelled_progress_do_not_save(self):
        script = self.host.script(self.job())
        self.host.volume_scale = 1.
        script.run(None)
        self.assertIn('volumes differ', self.host.message)
        self.host.volume_scale = 0.001
        self.host.progress.wasCancelled = True
        script.run(None)
        self.assertIn('Cancelled', self.host.message)
        self.assertFalse(self.host.saved)
