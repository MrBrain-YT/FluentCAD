"""Only a reviewed separate revision can go back to the selected shared folder."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.offline_project_copy import OfflineWorkspace, review_offline_project, write_offline_project
from UI.model.offline_shared_revision import (
    GraphDifference, publish_offline_shared_revision, review_offline_shared_revision,
)
from UI.model.shared_project_folder import SharedProjectFolder, _stage_shared_snapshot
from UI.model.snapshot import load_snapshot, save_snapshot


def save_steps(path,steps):
    graph=FeatureGraph(steps)
    save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)


def stock(name,depth=2,input_id=None):
    body=cad.Box(3,5,depth)
    if input_id is not None:
        body=body.translate((10,0,0))
    args={'brep':encode_body(body)}
    if input_id is not None:
        args['imported_project']=True
    return Feature.create(name,'frozen_body',args,input_id)


class OfflineSharedRevisionTest(TestCase):
    def setUp(self):
        directory=TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root=Path(directory.name).resolve()
        shared,local=(self.root/name for name in ('Shared','Offline'))
        shared.mkdir();local.mkdir()
        self.folder=SharedProjectFolder.from_path(shared)
        self.workspace=OfflineWorkspace.from_path(local,shared)
        self.baseline=shared/'Исходный проект.fcad'
        self.first=stock('Общее начало')
        self.second=stock('Старая деталь',3,self.first.id)
        save_steps(self.baseline,(self.first,self.second))
        offline=review_offline_project(self.baseline,self.folder,self.workspace.folder)
        self.local=write_offline_project(offline,'Работа без сети.fcad')

    def revise(self):
        renamed=replace(self.first,name='Новое имя первого тела')
        added=stock('Новая деталь',4,renamed.id)
        save_steps(self.local,(renamed,added))

    def review(self):
        return review_offline_shared_revision(self.workspace,self.local,self.folder,self.baseline)

    def test_keeps_both_source_revisions_and_new_copy_exact_with_report(self):
        with self.assertRaisesRegex(ValueError,'already match'):
            self.review()
        original=self.baseline.read_bytes()
        self.revise()
        edited=self.local.read_bytes()
        review=self.review()
        self.assertEqual(review.difference,GraphDifference(1,1,1))
        self.assertEqual(tuple(self.folder.projects()),(self.baseline,))
        path=publish_offline_shared_revision(review,'Из локальной правки.fcad')
        self.assertEqual(path.read_bytes(),edited)
        self.assertEqual(self.baseline.read_bytes(),original)
        self.assertEqual(self.local.read_bytes(),edited)
        graph=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual([item.name for item in graph.features],['Новое имя первого тела','Новая деталь'])
        with self.assertRaises(FileExistsError):
            publish_offline_shared_revision(review,'ИСХОДНЫЙ ПРОЕКТ.fcad')
        self.assertEqual(len(self.folder.projects()),2)

    def test_baseline_changed_during_staging_never_publishes_any_file(self):
        self.revise()
        review=self.review()
        with self.assertRaisesRegex(ValueError,'workspace changed'):
            publish_offline_shared_revision(review,'Отмена.fcad',current=lambda:False)
        peer=self.root/'Peer.fcad'
        save_steps(peer,(replace(self.first,name='Правка коллеги'),self.second))
        peer_bytes=peer.read_bytes()
        def race(folder,name,write,current):
            def staged(path):
                write(path)
                peer.replace(self.baseline)
            return _stage_shared_snapshot(folder,name,staged,current)
        with patch('UI.model.shared_project_folder._stage_shared_snapshot',side_effect=race):
            with self.assertRaises((OSError,ValueError)):
                publish_offline_shared_revision(review,'Опоздавшая копия.fcad')
        self.assertEqual(tuple(self.folder.path.iterdir()),(self.baseline,))
        self.assertEqual(self.baseline.read_bytes(),peer_bytes)

    def test_unrelated_same_name_and_external_workspace_are_not_ancestry(self):
        self.revise()
        save_steps(self.baseline,(stock(self.first.name),))
        with self.assertRaisesRegex(ValueError,'same starting feature'):
            self.review()
        rogue=self.root/'Other'
        rogue.mkdir()
        misplaced=rogue/self.local.name
        misplaced.write_bytes(self.local.read_bytes())
        with self.assertRaises(ValueError):
            review_offline_shared_revision(self.workspace,misplaced,self.folder,self.baseline)
        other=SharedProjectFolder.from_path(rogue)
        with self.assertRaisesRegex(ValueError,'workspace changed'):
            review_offline_shared_revision(self.workspace,self.local,other,misplaced)
