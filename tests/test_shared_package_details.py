"""Package metadata verifies the root and never rebuilds or extracts geometry."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from UI.model.portable_project import export_package, review_export, validate_pin
from UI.model.shared_package_details import shared_package_details
from UI.model.shared_project_folder import SharedProjectFolder
from test_portable_project import linked_project


class SharedPackageDetailsTest(TestCase):
    def setUp(self):
        work=TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root=Path(work.name).resolve()
        folder=self.root/'Share'
        folder.mkdir()
        self.share=SharedProjectFolder.from_path(folder)
        self.project,self.source,_=linked_project(folder)
        export=review_export(self.project)
        self.pin,=export.pins
        self.archive=export_package(export,{self.pin:(self.source,validate_pin(self.source,self.pin))},
                                   folder/'Transfer.fcadpack')

    def test_inspection_does_not_extract_or_rebuild_and_reports_declared_pins(self):
        files={p:p.read_bytes() for p in self.share.path.iterdir()}
        with patch('UI.model.portable_project.load_snapshot',side_effect=AssertionError('no model rebuild')):
            info=shared_package_details(self.share,self.archive)
        self.assertEqual(info.root.name,self.project.name)
        self.assertEqual(info.root_size,len(files[self.project]))
        self.assertEqual(info.root_details.size,len(files[self.archive]))
        self.assertEqual(info.root_details.features,1)
        self.assertEqual(info.root_details.document_kind,'Parametric Design')
        self.assertTrue(info.root_details.has_solid)
        self.assertEqual(info.declared_sources,(self.pin,))
        self.assertEqual(info.declared_source_bytes,len(files[self.source]))
        self.assertEqual({p:p.read_bytes() for p in self.share.path.iterdir()},files)

    def test_tampered_root_is_refused_even_without_full_source_verification(self):
        neighbor=self.share.path/'Changed.fcadpack'
        with ZipFile(self.archive) as original,ZipFile(neighbor,'w') as changed:
            for entry in original.namelist():
                data=original.read(entry)
                changed.writestr(entry,data+b'changed' if entry.startswith('project/') else data)
        with self.assertRaisesRegex(ValueError,'digest or pinned revisions'):
            shared_package_details(self.share,neighbor)
        self.assertFalse(any(p.is_dir() for p in self.share.path.iterdir()))
