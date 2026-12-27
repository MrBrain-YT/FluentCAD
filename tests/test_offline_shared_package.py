"""A shared handoff archive retains the exact resident linked revisions."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.offline_project_copy import OfflineWorkspace
from UI.model.offline_shared_package import publish_offline_shared_package, review_offline_shared_package
from UI.model.portable_project import export_package, review_export, review_import, unpack_package, validate_pin
from UI.model.shared_project_folder import SharedProjectFolder
from UI.model.snapshot import load_snapshot, save_snapshot
from test_portable_project import linked_project


class OfflineSharedPackageTest(TestCase):
    def setUp(self):
        temporary=TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name).resolve()
        shared,local=(self.root/name for name in ('Share','Offline'))
        shared.mkdir();local.mkdir()
        self.folder=SharedProjectFolder.from_path(shared)
        self.workspace=OfflineWorkspace.from_path(local,shared)
        self.baseline,self.online_pin,_=linked_project(shared)
        original=review_export(self.baseline)
        self.pin,=original.pins
        self.pin_bytes=self.online_pin.read_bytes()
        archive=export_package(original,{self.pin:(self.online_pin,validate_pin(self.online_pin,self.pin))},
                               self.root/'Original.fcadpack')
        self.local=unpack_package(review_import(archive),local)
        self.resident_pin=self.local.parent/'Sources'/self.pin.digest/self.pin.name
        graph=load_snapshot(self.local,include_feature_graph=True)[-1]
        next_step=Feature.create('Offline block','primitive',
                                 {'type':'box','dimensions':[2,3,5],'position':[40,0,0]},graph.latest_solid_id)
        edited=FeatureGraph([*graph.features,next_step])
        save_snapshot(self.local,edited.latest_solid,[],[],feature_graph=edited)

    def review(self):
        return review_offline_shared_package(self.workspace,self.local,self.folder,self.baseline)

    def test_package_roundtrip_does_not_require_online_source_and_matches_edited_project(self):
        self.online_pin.unlink()
        before=self.baseline.read_bytes()
        proof=self.review()
        self.assertEqual(proof.difference.added,1)
        result=publish_offline_shared_package(proof,'Изменённая сборка.fcadpack')
        reviewed=review_import(result)
        self.assertEqual(reviewed.pins,(self.pin,))
        destination=self.root/'Second offline'
        destination.mkdir()
        reopened=unpack_package(reviewed,destination)
        self.assertEqual(reopened.read_bytes(),self.local.read_bytes())
        self.assertEqual((reopened.parent/'Sources'/self.pin.digest/self.pin.name).read_bytes(),self.pin_bytes)
        self.assertEqual(self.baseline.read_bytes(),before)
        with self.assertRaises(FileExistsError):
            publish_offline_shared_package(proof,'ИЗМЕНЁННАЯ СБОРКА.FCADPACK')
        with self.assertRaisesRegex(ValueError,'fcadpack filename'):
            publish_offline_shared_package(proof,'Wrong.fcad')

    def test_pin_replacement_during_staging_leaves_no_shared_artifact(self):
        reviewed=self.review()
        actual_fsync=os.fsync
        def after_write(fd):
            actual_fsync(fd)
            self.resident_pin.write_bytes(b'new unrelated bytes')
        old=list(self.folder.path.iterdir())
        with patch('UI.model.portable_project.os.fsync',side_effect=after_write):
            with self.assertRaises(ValueError):
                publish_offline_shared_package(reviewed,'Не публиковать.fcadpack')
        self.assertCountEqual(self.folder.path.iterdir(),old)
