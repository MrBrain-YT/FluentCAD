"""Reviewed triangle sources stay native meshes and never replace shared projects."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from UI.model.shared_mesh_import import publish_shared_mesh, review_shared_mesh
from UI.model.shared_project_folder import SharedProjectFolder
from UI.model.snapshot import load_snapshot, save_snapshot
from test_document_mesh import _QUAD, _STL_ASCII
from test_mesh_3mf import _package, _xml


class SharedMeshImportTest(TestCase):
    def setUp(self):
        work=TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root=Path(work.name).resolve()
        shared=self.root/'Shared'
        shared.mkdir()
        self.folder=SharedProjectFolder.from_path(shared)

    def test_stl_source_center_and_units_persist_as_mesh_not_solid(self):
        path=self.root/'Линия.STL'
        path.write_text(_STL_ASCII,encoding='ascii')
        review=review_shared_mesh(path,self.folder,units='in')
        self.assertEqual(review.source_units,'in')
        self.assertEqual(review.mesh.geometry.triangle_count,1)
        np.testing.assert_allclose(review.mesh.geometry.points.min(axis=0),(25.4,50.8,76.2))
        np.testing.assert_allclose(review.mesh.geometry.points.max(axis=0),(76.2,101.6,76.2))
        result=publish_shared_mesh(review,'Сетка.fcad')
        solid,*_,meshes=load_snapshot(result,include_meshes=True)
        self.assertIsNone(solid)
        self.assertEqual(meshes,(review.mesh,))
        self.assertEqual(path.read_text(encoding='ascii'),_STL_ASCII)
        with self.assertRaises(FileExistsError):
            publish_shared_mesh(review,'СЕТКА.fcad')

    def test_obj_companion_directives_do_not_access_files_and_degeneration_is_rejected(self):
        path=self.root/'Четыре точки.obj'
        path.write_text(_QUAD,encoding='ascii')
        review=review_shared_mesh(path,self.folder,units='cm')
        self.assertEqual(review.mesh.geometry.point_count,4)
        self.assertEqual(review.mesh.geometry.triangle_count,2)
        np.testing.assert_allclose(review.mesh.geometry.points.min(axis=0),(10.,40.,30.))
        with self.assertRaisesRegex(ValueError,'explicit source units'):
            review_shared_mesh(path,self.folder,units=None)
        with self.assertRaisesRegex(ValueError,'explicit source units'):
            review_shared_mesh(path,self.folder,units=['cm'])
        path.write_text('v 0 0 0\nv 1 0 0\nv 2 0 0\nf 1 2 3\n',encoding='ascii')
        with self.assertRaises(ValueError):
            review_shared_mesh(path,self.folder,units='cm')
        self.assertEqual(self.folder.projects(),())

    def test_3mf_uses_internal_scale_without_unit_override_and_validates_both_revisions(self):
        path=self.root/'Крышка.3mf'
        _package(path,_xml(labels='unit="centimeter"'))
        review=review_shared_mesh(path,self.folder,units=None)
        self.assertIsNone(review.source_units)
        np.testing.assert_allclose(np.ptp(review.mesh.geometry.points,axis=0),(20.,10.,0.))
        with self.assertRaisesRegex(ValueError,'file units'):
            review_shared_mesh(path,self.folder,units='mm')
        with self.assertRaisesRegex(ValueError,'mesh source or shared folder changed'):
            publish_shared_mesh(review,'Отмена.fcad',current=lambda:False)
        good=publish_shared_mesh(review,'Утверждено.fcad')
        self.assertEqual(load_snapshot(good,include_meshes=True)[-1],(review.mesh,))
        prior=good.read_bytes()

        def changed(*args,**kwargs):
            save_snapshot(*args,**kwargs)
            _package(path,_xml(labels='unit="inch"'))

        with patch('UI.model.shared_mesh_import.save_snapshot',side_effect=changed):
            with self.assertRaises((OSError,ValueError)):
                publish_shared_mesh(review,'Гонка.fcad')
        self.assertEqual(self.folder.projects(),(good,))
        self.assertEqual(good.read_bytes(),prior)
