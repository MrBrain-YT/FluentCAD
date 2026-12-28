"""A selected local STEP can become a distinct shared, history-enabled project."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad

from UI.model.shared_project_folder import SharedProjectFolder
from UI.model.shared_step_import import publish_shared_step, review_shared_step
from UI.model.snapshot import load_snapshot, save_snapshot


class SharedStepImportTest(TestCase):
    def setUp(self):
        root=TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root=Path(root.name).resolve(strict=True)
        self.shared=self.root/'shared'
        self.shared.mkdir()
        self.folder=SharedProjectFolder.from_path(self.shared)
        self.source=self.root/'Корпус.STP'
        bodies=[cad.Box(2,3,4),cad.Box(1,2,3).moved(cad.Location((10,0,0)))]
        generated=self.root/'fixture.step'
        self.assertTrue(cad.export_step(cad.Compound(bodies),generated))
        generated.rename(self.source)

    def test_exact_new_native_project_keeps_source_and_neighbor_bytes(self):
        source_data=self.source.read_bytes()
        existing=self.shared/'Чужая модель.fcad'
        save_snapshot(existing,cad.Box(2,2,2),[],[])
        prior=existing.read_bytes()
        review=review_shared_step(self.source,self.folder)
        self.assertEqual(review.body_count,2)
        self.assertEqual(self.folder.projects(),(existing,))
        result=publish_shared_step(review,'Новая модель.fcad')
        graph=load_snapshot(result,include_feature_graph=True)[-1]
        self.assertEqual(len(graph.features),1)
        self.assertEqual(graph.features[0].kind,'frozen_body')
        self.assertEqual(graph.features[0].name,'STEP: Корпус')
        bodies=graph.latest_solid.solids()
        self.assertEqual(len(bodies),2)
        self.assertEqual(sorted(round(body.volume,5) for body in bodies),[6.,24.])
        self.assertEqual(self.source.read_bytes(),source_data)
        self.assertEqual(existing.read_bytes(),prior)
        with self.assertRaises(FileExistsError):
            publish_shared_step(review,'НОВАЯ МОДЕЛЬ.fcad')
        self.assertEqual(len(self.folder.projects()),2)

    def test_replaced_source_cancels_after_snapshot_is_staged(self):
        review=review_shared_step(self.source,self.folder)
        fresh=self.source.with_name('fresh.step')
        self.assertTrue(cad.export_step(cad.Box(5,4,3),fresh))
        replacement=fresh.read_bytes()

        def race(*args,**kwargs):
            save_snapshot(*args,**kwargs)
            fresh.replace(self.source)

        with patch('UI.model.shared_step_import.save_snapshot',side_effect=race):
            with self.assertRaises((OSError,ValueError)):
                publish_shared_step(review,'Не публиковать.fcad')
        self.assertEqual(tuple(self.shared.iterdir()),())
        self.assertEqual(self.source.read_bytes(),replacement)

    def test_cancel_and_bad_geometry_leave_shared_workspace_clean(self):
        review=review_shared_step(self.source,self.folder)
        with self.assertRaisesRegex(ValueError,'STEP source or shared folder changed'):
            publish_shared_step(review,'Not approved.fcad',current=lambda:False)
        invalid=self.root/'not-step.step'
        invalid.write_bytes(b'not a STEP document')
        with self.assertRaisesRegex(ValueError,'Unable to read|valid solid'):
            review_shared_step(invalid,self.folder)
        with self.assertRaisesRegex(ValueError,'Choose a local STEP'):
            review_shared_step(self.source.with_suffix('.stl'),self.folder)
        self.assertEqual(tuple(self.shared.iterdir()),())
