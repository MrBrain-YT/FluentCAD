"""Shared reception verifies exact archive, pins and destination without overwriting."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from UI.model.offline_project_copy import OfflineWorkspace
from UI.model.portable_project import export_package, review_export, validate_pin
from UI.model.shared_package_receive import receive_shared_package, review_shared_package_receipt
from UI.model.shared_project_folder import SharedProjectFolder
from test_portable_project import linked_project


class SharedPackageReceiveTest(TestCase):
    def setUp(self):
        temporary=TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name).resolve()
        share,destination=(self.root/name for name in ('Shared','Local'))
        share.mkdir();destination.mkdir()
        self.shared=SharedProjectFolder.from_path(share)
        self.workspace=OfflineWorkspace.from_path(destination,share)
        self.project,self.source,_=linked_project(share)
        export=review_export(self.project)
        self.pin,=export.pins
        self.archive=export_package(export,{self.pin:(self.source,validate_pin(self.source,self.pin))},
                                   share/'A revision.fcadpack')

    def review(self):
        return review_shared_package_receipt(self.shared,self.workspace,self.archive)

    def test_package_listing_is_opt_in_and_does_not_open_archives_or_list_special_entries(self):
        share=self.shared.path
        (share/'Subfolder.fcadpack').mkdir()
        (share/'.Pending.fcadpack').write_bytes(b'private pending data')
        bad=share/'Unopened.FCADPACK'
        bad.write_bytes(b'invalid archive not parsed by listing')
        self.assertEqual(set(self.shared.projects()),{self.project,self.source})
        self.assertEqual(set(self.shared.projects(include_packages=True)),{self.project,self.source,self.archive,bad})

    def test_repeated_receipt_creates_unique_complete_resident_bundles_without_touching_shared(self):
        before=self.archive.read_bytes()
        receipt=self.review()
        expected=self.source.read_bytes()
        self.source.unlink()
        received=receive_shared_package(receipt)
        duplicate=receive_shared_package(receipt)
        self.assertNotEqual(received.parent,duplicate.parent)
        for path in (received,duplicate):
            self.assertEqual(path.read_bytes(),self.project.read_bytes())
            resident=path.parent/'Sources'/self.pin.digest/self.pin.name
            self.assertEqual(resident.read_bytes(),expected)
            self.assertAlmostEqual(self.workspace.open_project(path)[0][0].volume,720.)
        self.assertEqual(self.archive.read_bytes(),before)

    def test_review_refuses_outside_or_stale_destination_and_does_not_extract(self):
        outside=self.root/'Not shared.fcadpack'
        outside.write_bytes(self.archive.read_bytes())
        with self.assertRaisesRegex(ValueError,'directly in the shared'):
            review_shared_package_receipt(self.shared,self.workspace,outside)
        proof=self.review()
        with self.assertRaisesRegex(ValueError,'offline folder changed'):
            receive_shared_package(proof,current=lambda:False)
        renamed=self.root/'Prior local'
        self.workspace.path.rename(renamed)
        self.workspace.path.mkdir()
        with self.assertRaisesRegex(ValueError,'offline folder changed'):
            receive_shared_package(proof)
        self.assertEqual(tuple(renamed.iterdir()),())
        self.assertEqual(tuple(self.workspace.path.iterdir()),())

    def test_archive_replacement_after_staging_removes_only_new_local_extraction(self):
        receipt=self.review()
        kept=self.workspace.path/'Do not touch.txt'
        kept.write_bytes(b'keep')
        from UI.model.portable_project import _publish_reviewed_bundle
        def race(parent,name,project,sources,current,**kwargs):
            calls=0
            original=self.archive.read_bytes()
            def current_after_staging():
                nonlocal calls
                calls+=1
                if calls==3:
                    fresh=self.root/'Replacement.fcadpack'
                    fresh.write_bytes(original)
                    fresh.replace(self.archive)
                return current()
            return _publish_reviewed_bundle(parent,name,project,sources,current_after_staging,**kwargs)
        with patch('UI.model.portable_project._publish_reviewed_bundle',side_effect=race):
            with self.assertRaisesRegex(ValueError,'changed'):
                receive_shared_package(receipt)
        self.assertEqual(tuple(self.workspace.path.iterdir()),(kept,))
        self.assertEqual(kept.read_bytes(),b'keep')
