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

from test_fusion_archive import nested_design, rotated_copy
from UI.model.fusion_archive import prepare_fusion_script


class Matrix:
    def __init__(self):
        self.rows = [[float(i == j) for j in range(4)] for i in range(4)]

    def setCell(self, row, column, value):
        self.rows[row][column] = value
        return True

    def getCell(self, row, column):
        return self.rows[row][column]

    def __eq__(self, other):
        return isinstance(other, Matrix) and self.rows == other.rows


class Component:
    def __init__(self, host):
        self.name = ''
        self.bRepBodies = []
        self.occurrences = Occurrences(host)

    @property
    def allOccurrences(self):
        for item in self.occurrences.items:
            yield item
            yield from item.component.allOccurrences


class Occurrences:
    def __init__(self, host):
        self.host = host
        self.items = []
        self.addNewComponent = Mock(side_effect=lambda pose: self.add(Component(host), pose))
        self.addExistingComponent = Mock(side_effect=self.add)
        self.addByInsert = Mock(side_effect=self.insert)

    @property
    def count(self):
        return len(self.items)

    def add(self, component, pose):
        occurrence = Record(component=component, transform2=pose, isReferencedComponent=False,
                            bRepBodies=component.bRepBodies)
        self.items.append(occurrence)
        return occurrence

    def insert(self, data_file, transform, external):
        if not data_file.isComplete or not self.host.saved[-1].dataFile.isComplete:
            raise RuntimeError('Insert before cloud processing finished')
        self.host.inserted.append(data_file)
        link = self.add(Component(self.host), transform)
        link.isReferencedComponent = external and self.host.external
        link.documentReference = Record(dataFile=data_file)
        return link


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
                               importToTarget=Mock(side_effect=self.import_target),
                               importToNewDocument=Mock(side_effect=self.import_step))
        self.exporter = Record(createFusionArchiveExportOptions=Mock(side_effect=Path),
                               execute=Mock(side_effect=self.export))
        self.pending = []
        self.saved = []
        self.inserted = []
        self.external = True
        self.include_children = True
        self.volume_scale = 0.001
        self.root = Component(self)
        self.occurrences = self.root.occurrences
        self.app = Record(userInterface=self.ui, importManager=self.importer, isOffLine=False,
                          documents=Record(add=Mock(side_effect=self.new_assembly)),
                          data=Record(activeFolder=self.folder))
        self.core = Record(Application=Record(get=lambda: self.app), DialogResults=Record(DialogOK=0),
                           DocumentTypes=Record(FusionDesignDocumentType=0),
                           Matrix3D=Record(create=Mock(side_effect=Matrix)))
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

    def import_target(self, filename, component):
        component.bRepBodies.extend(Record(isSolid=True, volume=body.volume * self.volume_scale)
                                    for body in cad.import_step(filename).solids())
        return True

    def new_assembly(self, kind):
        document = self.document(self.root)

        def save(description):
            if self.include_children:
                document.dataFile.childReferences = list({f.id: f for f in self.inserted}.values())
            document.dataFile.isComplete = False
            self.pending.append(document.dataFile)
            return True

        document.save = Mock(side_effect=save)
        return document

    def script(self, job):
        spec = importlib.util.spec_from_file_location(job.name, job / (job.name + '.py'))
        script = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'adsk': self.adsk, 'adsk.core': self.core, 'adsk.fusion': self.fusion}):
            spec.loader.exec_module(script)
        return script

    @property
    def message(self):
        return self.ui.messageBox.call_args.args[0]


class FusionHistoryScriptTest(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / 'integrations/fusion_archive/FluentCADHistory.py'
        spec = importlib.util.spec_from_file_location('history_replay_test', path)
        self.replay = importlib.util.module_from_spec(spec)
        core = Record(Point3D=Record(create=cad.Vector))
        fusion = Record(CalculationAccuracy=Record(VeryHighCalculationAccuracy=3))
        with patch.dict(sys.modules, {'adsk': Record(core=core, fusion=fusion),
                                      'adsk.core': core, 'adsk.fusion': fusion}):
            spec.loader.exec_module(self.replay)

    def test_in_plane_transform_preserves_expression_and_reverses_normal(self):
        projection = Record(modelToSketchSpace=lambda pt: Record(x=pt.X, y=pt.Y, z=0.))
        frame = dict(origin=[1, 2, 0], u=[0, 1, 0], v=[1, 0, 0])
        points, flip = self.replay._map_sketch(projection, frame, {'p': [[4, 'span'], [2, '']]})
        self.assertTrue(flip)
        self.assertAlmostEqual(points['p'][0][0], 3)
        self.assertAlmostEqual(points['p'][1][0], 6)
        self.assertIn('span', points['p'][1][1])

    def test_volume_difference_reported_before_rejection_threshold(self):
        class Bodies(list):
            count = 1

        box = Record(minPoint=Record(x=0, y=0, z=0), maxPoint=Record(x=.5, y=.5, z=.4))
        props = Record(volume=.1)
        body = Record(name='Panel', preciseBoundingBox=box, getPhysicalProperties=lambda _: props)
        root = Record(bRepBodies=Bodies([body]))
        expected = [[100, 0, 0, 0, 5, 5, 4]]
        self.assertEqual(self.replay._check_model(root, expected), [])
        props.volume = .100004
        warning, = self.replay._check_model(root, expected)
        self.assertEqual(warning['body'], 'Panel')
        self.assertAlmostEqual(warning['fusion_mm3'], 100.004)
        props.volume = .10004
        with self.assertRaisesRegex(ValueError, 'Unexpected body'):
            self.replay._check_model(root, expected)


class FusionScriptTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.host = FusionHost(self.root)
        self.part = cad.Compound([cad.Box(2, 4, 8), cad.Pos(12, 0, 0) * cad.Cylinder(2, 5)])

    def job(self, kind='f3z'):
        return prepare_fusion_script(self.part, self.root, kind, cloud_consent=kind == 'f3z')

    def assembly_job(self, graph, kind):
        return prepare_fusion_script(graph.latest_solid, self.root, kind, graph=graph, cloud_consent=kind == 'f3z')

    def check_placements(self):
        first, copy, free = self.host.occurrences.items
        self.assertEqual([row[3] for row in first.transform2.rows], [0.4, -0.3, 0.6, 1.])
        for row, expected in zip(copy.transform2.rows, [[0, -1, 0, 1.1], [1, 0, 0, 3.4],
                                                      [0, 0, 1, 0.4], [0, 0, 0, 1]], strict=True):
            for value, reference in zip(row, expected, strict=True):
                self.assertAlmostEqual(value, reference)
        self.assertEqual(free.transform2, Matrix())

    def test_local_reuse_imports_each_part_once_with_no_cloud_calls(self):
        folder = self.assembly_job(rotated_copy(), 'f3d')
        self.host.script(folder).run(None)
        self.assertIn('F3D exported', self.host.message)
        self.host.importer.importToNewDocument.assert_not_called()
        self.assertEqual(self.host.importer.importToTarget.call_count, 2)
        self.host.occurrences.addExistingComponent.assert_called_once()
        first, copy, free = self.host.occurrences.items
        self.assertIs(first.component, copy.component)
        self.assertEqual(first.component.name, 'Two blocks')
        self.assertIsNot(first.component, free.component)
        self.check_placements()
        self.host.exporter.execute.assert_called_once()
        self.host.ui.inputBox.assert_not_called()
        self.host.occurrences.addByInsert.assert_not_called()
        self.assertFalse(self.host.saved)

    def test_cloud_reuses_two_documents_for_three_links_including_rotated_copy(self):
        folder = self.assembly_job(rotated_copy(), 'f3z')
        self.host.script(folder).run(None)
        self.assertIn('still pending', self.host.message)
        prompt = self.host.ui.inputBox.call_args.args[0]
        self.assertIn('2 linked designs', prompt)
        self.assertIn('3 external occurrences', prompt)
        self.assertIn('Component names', prompt)
        first, free, assembly = self.host.saved
        self.assertTrue(first.dataFile.name.endswith('_Part_0001_Two blocks'))
        self.assertEqual(self.host.inserted, [first.dataFile, first.dataFile, free.dataFile])
        self.assertEqual(assembly.dataFile.childReferences, [first.dataFile, free.dataFile])
        self.check_placements()
        self.host.exporter.execute.assert_not_called()

    def test_local_tree_includes_empty_intermediate_and_unique_duplicate_names(self):
        folder = self.assembly_job(nested_design(), 'f3d')
        self.host.script(folder).run(None)
        self.assertIn('F3D exported', self.host.message)
        parent, = self.host.occurrences.items
        middle, = parent.component.occurrences.items
        leaf, = middle.component.occurrences.items
        self.assertEqual([o.component.name for o in (parent, middle, leaf)],
                         ['Two blocks', 'Узел_1_2', 'Two blocks (2)'])
        self.assertEqual([len(o.bRepBodies) for o in (parent, middle, leaf)], [2, 0, 1])
        self.assertEqual([row[3] for row in middle.transform2.rows], [-0.4, 0.3, -0.6, 1.])
        self.host.occurrences.addExistingComponent.assert_not_called()
        self.assertFalse(self.host.saved)

    def test_nested_links_belong_to_local_containers_and_one_saved_parent(self):
        folder = self.assembly_job(nested_design(), 'f3z')
        self.host.script(folder).run(None)
        self.assertIn('still pending', self.host.message)
        first, second, assembly = self.host.saved
        self.assertTrue(second.dataFile.name.endswith('_Part_0002_Two blocks (2)'))
        self.assertEqual(assembly.dataFile.childReferences, [first.dataFile, second.dataFile])
        parent, = self.host.occurrences.items
        own, middle = parent.component.occurrences.items
        leaf, = middle.component.occurrences.items
        self.assertEqual(parent.component.name, 'Two blocks')
        self.assertEqual(middle.component.name, 'Узел_1_2')
        self.assertEqual(own.transform2, Matrix())
        self.assertIs(own.documentReference.dataFile, first.dataFile)
        self.assertIs(leaf.documentReference.dataFile, second.dataFile)
        self.host.exporter.execute.assert_not_called()

    def test_invalid_component_graph_stops_before_prompt_or_import(self):
        folder = self.job()
        job = folder / 'job.json'
        original = json.loads(job.read_text('utf-8'))
        first, second = original['occurrences']
        identity = first['pose_mm']
        script = self.host.script(folder)
        for invalid in (dict(parent=0), dict(part=-1), dict(part=True), dict(part=2), dict(name='../bad'),
                        dict(name=second['name']), dict(pose_mm=identity[:-1]), dict(pose_mm=[-1, *identity[1:]]),
                        dict(pose_mm=[2, *identity[1:]]), dict(pose_mm=[float('nan'), *identity[1:]])):
            with self.subTest(invalid=invalid):
                job.write_text(json.dumps(dict(original, occurrences=[dict(first, **invalid), second])),
                               encoding='utf-8')
                script.run(None)
                self.assertIn('Export stopped', self.host.message)
        self.host.ui.inputBox.assert_not_called()
        self.host.importer.createSTEPImportOptions.assert_not_called()
        self.assertFalse(self.host.saved)

    def test_target_import_matrix_and_reuse_failures_do_not_publish(self):
        folder = self.assembly_job(rotated_copy(), 'f3d')
        for failure in ('import', 'matrix', 'copy'):
            with self.subTest(failure=failure):
                host = FusionHost(self.root)
                if failure == 'import':
                    host.importer.importToTarget.side_effect = lambda *args: False
                elif failure == 'matrix':
                    host.core.Matrix3D.create.side_effect = lambda: Record(setCell=lambda *args: False)
                else:
                    host.occurrences.addExistingComponent.side_effect = lambda *args: None
                host.script(folder).run(None)
                self.assertIn('Export stopped', host.message)
                host.exporter.execute.assert_not_called()
                self.assertFalse(Path(host.chooser.filename).exists())
                self.assertFalse(host.saved)

    def test_incorrect_pose_or_reference_is_rejected_before_final_save(self):
        folder = self.assembly_job(rotated_copy(), 'f3z')
        for failure in ('placement', 'reference'):
            host = FusionHost(self.root)

            def insert(*args):
                occurrence = host.occurrences.insert(*args)
                if failure == 'placement':
                    occurrence.transform2 = Matrix()
                else:
                    occurrence.documentReference.dataFile = host.saved[1].dataFile
                return occurrence

            host.occurrences.addByInsert.side_effect = insert
            host.script(folder).run(None)
            self.assertIn(failure, host.message)
            self.assertIn('already saved', host.message)
            host.saved[-1].save.assert_not_called()
            host.progress.hide.assert_called_once()
            host.exporter.execute.assert_not_called()

    def test_displaced_duplicate_during_save_is_detected_with_correct_child_set(self):
        folder = self.assembly_job(rotated_copy(), 'f3z')

        def process():
            self.host.process()
            if self.host.saved and self.host.saved[-1].dataFile.childReferences:
                self.host.occurrences.items[1].transform2 = Matrix()

        self.host.adsk.doEvents.side_effect = process
        self.host.script(folder).run(None)
        self.assertIn('changed a component placement', self.host.message)
        self.assertNotIn('still pending', self.host.message)
        self.assertEqual(len(self.host.saved[-1].dataFile.childReferences), 2)
        self.host.progress.hide.assert_called_once()

    def test_saved_design_cannot_be_used_as_local_assembly_target(self):
        folder = self.assembly_job(rotated_copy(), 'f3d')
        document = self.host.document(self.host.root)
        document.isSaved = True
        self.host.app.documents.add.side_effect = lambda kind: document
        self.host.script(folder).run(None)
        self.assertIn('new active Fusion document', self.host.message)
        self.host.occurrences.addNewComponent.assert_not_called()
        self.host.importer.importToTarget.assert_not_called()
        self.host.exporter.execute.assert_not_called()

    def test_existing_file_created_during_execute_survives(self):
        folder = self.assembly_job(rotated_copy(), 'f3d')
        target = Path(self.host.chooser.filename)

        def export(output):
            target.write_bytes(b'prior')
            return self.host.export(output)

        self.host.exporter.execute.side_effect = export
        self.host.script(folder).run(None)
        self.assertIn('Export stopped', self.host.message)
        self.assertEqual(target.read_bytes(), b'prior')
        self.assertFalse(list(self.root.glob('.fluentcad-*')))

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
            (first.dataFile, Matrix(), True), (second.dataFile, Matrix(), True)])
        self.assertEqual(parent.dataFile.childReferences, [first.dataFile, second.dataFile])
        parent.close.assert_not_called()
        self.host.progress.hide.assert_called_once()
        self.host.exporter.execute.assert_not_called()
        self.assertFalse(list(self.root.rglob('*.f3*')))

    def test_single_solid_still_requests_a_linked_document(self):
        folder = prepare_fusion_script(cad.Box(4, 5, 6), self.root, 'f3z', cloud_consent=True, russian=True)
        self.host.script(folder).run(None)
        self.assertIn(folder.name, self.host.ui.inputBox.call_args.args[0])
        self.assertIn('Архив F3Z ещё не создан', self.host.message)
        child, parent = self.host.saved
        self.host.occurrences.addByInsert.assert_called_once_with(child.dataFile, Matrix(), True)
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
