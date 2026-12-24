"""Automatic single/batch reconstruction uses only independently certified fits."""
import unittest
from unittest.mock import patch
from uuid import uuid4

import build123d as cad

from UI.model.document_mesh import MeshBody
from UI.model.document_mesh_axial import MeshFitDeviationError
from UI.model.document_mesh_reconstruction import (
    AutomaticFitDeviationError,ReconstructionRequest,_automatic_order,
    fit_automatic_mesh,review_native_reconstructions,
)
from UI.model.document_mesh_tessellate import tessellate_solid_groups
from test_mesh_cone_fit import cone_fixture
from test_mesh_sphere_fit import sphere_fixture
from test_mesh_torus_fit import torus_fixture
from test_mesh_volume_selection import open_triangle
from test_zz_mesh_axial import axial_fixture
from test_zz_mesh_prism_fit import prism_fixture


def tilted_box():
    shape=cad.Box(4.,7.,9.).moved(cad.Location((21.,4.,-7.),(27.,12.,31.)))
    geometry,labels=tessellate_solid_groups(shape,0,'standard')
    return MeshBody(uuid4().hex,'Tilted planar stock',geometry,face_groups=labels)


class AutomaticPrismaticTest(unittest.TestCase):
    def test_round_plane_and_handle_shapes_choose_a_verified_supported_route(self):
        cases=(
            (sphere_fixture(), 'sphere', .25, (cad.GeomType.SPHERE,)),
            (cone_fixture(placed=True), 'cone', .30, (cad.GeomType.CONE,cad.GeomType.PLANE)),
            (torus_fixture(placed=True), 'torus', .30, (cad.GeomType.TORUS,)),
            (tilted_box(), 'planar_regions', .001, (cad.GeomType.PLANE,)*6),
        )
        for source,mode,limit,kinds in cases:
            with self.subTest(mode=mode):
                saved=source.geometry.pack()
                chosen=fit_automatic_mesh(source,limit)
                self.assertEqual(chosen.mode,mode)
                self.assertLessEqual(chosen.fit.surface_bound,limit)
                self.assertGreater(chosen.fit.solid.volume,0.)
                self.assertCountEqual([face.geom_type for face in chosen.fit.solid.faces()],kinds)
                self.assertEqual(source.geometry.pack(),saved)

    def test_two_caps_prioritize_native_cylinders_instead_of_triangulated_facets(self):
        axial=axial_fixture()
        prism=prism_fixture()
        for source in (axial,prism):
            order=_automatic_order(source.geometry)
            self.assertEqual(order[0],'axial')
            self.assertLessEqual(len(order),7)
            self.assertEqual(len(order),len(set(order)))
        first=fit_automatic_mesh(axial,.3)
        second=fit_automatic_mesh(prism,.3)
        self.assertEqual(first.mode,'axial')
        self.assertEqual(second.mode,'prism')
        self.assertEqual(sum(f.geom_type==cad.GeomType.CYLINDER for f in second.fit.solid.faces()),2)

    def test_first_recognized_mode_above_limit_refuses_fallback_in_single_and_batch(self):
        source=sphere_fixture()
        with self.assertRaises(AutomaticFitDeviationError) as miss:
            fit_automatic_mesh(source,.05)
        self.assertEqual(miss.exception.mode,'sphere')
        self.assertGreater(miss.exception.bound,.05)
        review=review_native_reconstructions((source,),(ReconstructionRequest(source.identity,'automatic'),),.05)
        entry,=review.rows
        self.assertFalse(entry.accepted)
        self.assertEqual(entry.mode,'sphere')
        self.assertGreater(entry.deviation,.05)
        self.assertIsNone(fit_automatic_mesh(tilted_box(),.001,cancelled=lambda:True))
        with self.assertRaisesRegex(ValueError,'triangles'):
            fit_automatic_mesh(open_triangle(((0.,0.,0.),(4.,0.,0.),(0.,3.,0.))),.10)

    def test_cancellation_and_first_physical_miss_do_not_call_other_fitters(self):
        module='UI.model.document_mesh_reconstruction'
        fixtures={'sphere':lambda *_a,**_k:None,'torus':lambda *_a,**_k:self.fail('Unexpected fallback')}
        source=sphere_fixture()
        with patch(module+'.FITTERS',fixtures),patch(module+'._automatic_order',return_value=('sphere','torus')):
            self.assertIsNone(fit_automatic_mesh(source,.10))
        def miss(*_,**_kw):
            raise MeshFitDeviationError('Sphere',.12,.10)
        fixtures['sphere']=miss
        with patch(module+'.FITTERS',fixtures),patch(module+'._automatic_order',return_value=('sphere','torus')):
            with self.assertRaises(AutomaticFitDeviationError):
                fit_automatic_mesh(source,.10)
