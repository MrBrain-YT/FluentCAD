"""Actual T-mesh topology, independently evaluated native spline and history."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from scipy.interpolate import BSpline

from UI.model.form_plane import FORM_PLANE_KIND,form_chart,build_form_plane,transform_cage
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH,FORM_PLANE_T_MESH_ARCHIVE,create_t_mesh,move_t_mesh_anchors,t_mesh_transform
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_body_preflight import inspect_form_body
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.snapshot import save_snapshot,load_snapshot
from test_sheet_base_flange import archive_version
from test_elliptic_spline_projection_links import rewrite_manifest

SEGMENTS=[{'axis':'u','at':.25,'from':1/6,'to':2/6},
          {'axis':'v','at':.75,'from':4/6,'to':5/6}]


def local_basis(knots,t):
    # Independent Cox-de Boor element including the one-sided limits of
    # the clamped boundary control slots.
    if t==0.:return float(knots[:4]==(0.,)*4)
    if t==1.:return float(knots[1:]==(1.,)*4)
    if not knots[0]<t<knots[-1]:return 0.
    return float(BSpline.basis_element(knots,extrapolate=False)(t))


def base(*,edited=False):
    args={'origin':[1.,2.,3.],'span':[12.,14.],'spans':[6,6],'heights':[0.]*81}
    if edited:
        args['heights']=[.055*((i%5)-2)+.07*((i//9)%3) for i in range(81)]
        args['offsets_uv']=[[.008*((i%3)-1),.012*((i//9)%4-1)] for i in range(81)]
    return args


def native(args,frame=None):
    return BRepAdaptor_Surface(build_form_plane(args,frame).face.wrapped,True).BSpline()


class TMeshTest(TestCase):
    def assert_native_oracle(self,args,frame=None):
        mesh=form_chart(args).t_mesh;surface=native(args,frame)
        for u in (0.,.04,.17,.25,.37,.45,.54,.67,.75,.86,.97,1.):
            for v in (0.,.08,.2,.25,.38,.49,.61,.72,.83,.97,1.):
                total=0.;p=np.zeros(3)
                for anchor in mesh.anchors:
                    coefficient=anchor.weight*local_basis(anchor.u_knots,u)*local_basis(anchor.v_knots,v)
                    total+=coefficient;p+=coefficient*np.asarray(anchor.point)
                self.assertAlmostEqual(total,1.,places=11)
                if frame is not None:p=np.asarray(tuple(frame.from_local_coords(tuple(p))))
                np.testing.assert_allclose(surface.Value(u,v).Coord(),p,rtol=0.,atol=2.e-8)

    def test_two_direction_non_tensor_topology_actual_t_vertices_and_local_ray_knots(self):
        args=create_t_mesh(base(),SEGMENTS);chart=form_chart(args);proof=chart.t_mesh
        self.assertEqual(proof.authored_count,85);self.assertEqual(len(chart.native_rows)*len(chart.native_rows[0]),100)
        self.assertEqual(proof.junctions,((4,5),(5,5),(8,8),(8,9)))
        self.assertEqual(len(proof.cells),38);self.assertEqual(len(proof.edges),150)
        self.assertGreater(proof.rank_margin,.44);self.assertLess(proof.partition_error,1.e-12)
        self.assertTrue(all(anchor.weight>0 for anchor in proof.anchors))
        self.assertEqual(len(set(anchor.index for anchor in proof.anchors)),85)
        anchor=next(item for item in proof.anchors if item.index==(5,5))
        self.assertEqual(anchor.u_knots,(0.,1/6,2/6,.5,4/6))
        self.assertEqual(anchor.v_knots,(0.,1/6,.25,2/6,.5))
        anchor=next(item for item in proof.anchors if item.index==(8,8))
        self.assertEqual(anchor.u_knots,(.5,4/6,.75,5/6,1.))
        self.assertEqual(anchor.v_knots,(2/6,.5,4/6,5/6,1.))
        for junction in proof.junctions:
            self.assertEqual(sum(junction in edge for edge in proof.edges),3)
        self.assert_native_oracle(args)

    def test_exact_refinement_of_nonflat_and_shifted_original_regular_cage(self):
        source=base(edited=True);original=deepcopy(source)
        args=create_t_mesh(source,SEGMENTS)
        old,new=native(source),native(args)
        for u in (0.,.13,.25,.4,.5,.75,.92,1.):
            for v in (0.,.17,.25,.37,.68,.83,1.):
                self.assertLess(old.Value(u,v).Distance(new.Value(u,v)),2.e-8)
        self.assertEqual(source,original);self.assert_native_oracle(args,cad.Plane(origin=(11,-3,8),z_dir=(0,.6,.8),x_dir=(1,0,0)))

    def test_move_two_independent_t_points_with_compact_exact_support_and_original_edges(self):
        args=create_t_mesh(base(edited=True),SEGMENTS);source=deepcopy(args)
        proof=form_chart(args).t_mesh
        a,b=(next(anchor for anchor in proof.anchors if anchor.index==key) for key in (proof.junctions[0],proof.junctions[-1]))
        moved=move_t_mesh_anchors(args,[a.index],(.01,-.02,.5))
        moved=move_t_mesh_anchors(moved,[b.index],(0.,0.,-.35))
        new=form_chart(moved).t_mesh;self.assertEqual(proof.edges,new.edges);self.assertEqual(proof.junctions,new.junctions)
        for before,after in zip(proof.anchors,new.anchors,strict=True):
            if before.index not in (a.index,b.index):self.assertEqual(before,after)
            else:self.assertEqual(before.support,after.support)
        old,new_surface=native(args),native(moved)
        for u,v in ((.22,.25),(.74,.82),(.04,.04),(.96,.04),(.05,.95),(.6,.4),(.45,.25),(.88,.7)):
            first=a.weight*local_basis(a.u_knots,u)*local_basis(a.v_knots,v)
            second=b.weight*local_basis(b.u_knots,u)*local_basis(b.v_knots,v)
            expected=first*np.array([.01,-.02,.5])+second*np.array([0.,0.,-.35])
            observed=np.array(new_surface.Value(u,v).Coord())-np.array(old.Value(u,v).Coord())
            np.testing.assert_allclose(observed,expected,rtol=0.,atol=2.e-8)
        self.assertEqual(args,source)
        self.assert_native_oracle(moved)
        with self.assertRaises(ValueError):move_t_mesh_anchors(args,[(0,0)],(1.,0.,0.))
        with self.assertRaises(ValueError):move_t_mesh_anchors(args,[a.index],(120.,0.,0.))
        with self.assertRaisesRegex(ValueError,'original T-mesh anchor'):
            transform_cage(args,1,1,'vertex',translation=(0.,0.,.1),rotation_axis='z',degrees=0.,factor=1.)

    def test_refuses_crossing_perpendicular_extensions_invalid_termination_and_dangling_faces(self):
        for segments in (
            [{'axis':'u','at':.25,'from':.5,'to':4/6},
             {'axis':'v','at':.75,'from':2/6,'to':.5}],
            [{'axis':'u','at':.25,'from':.19,'to':.5}],
            [{'axis':'u','at':.25,'from':1/6,'to':2/6},
             {'axis':'u','at':.25,'from':2/6,'to':.5}],
            [{'axis':'u','at':.25,'from':0.,'to':1.}],
            [{'axis':'u','at':.25,'from':.75,'to':5/6},
             {'axis':'v','at':.75,'from':4/6,'to':5/6}],
        ):
            with self.subTest(segments=segments),self.assertRaises(ValueError):
                create_t_mesh(base(),segments)

    def test_archive_finish_and_actual_repair_body_owner_rebuild(self):
        args=create_t_mesh(base(edited=True),SEGMENTS)
        key=form_chart(args).t_mesh.junctions[0]
        args=move_t_mesh_anchors(args,[key],(0.,0.,.4))
        frame=Feature.create('Опора','datum_plane',{'origin':[1.,2.,4.],'normal':[0.,.6,.8]})
        feature=Feature.create('Настоящая T-сетка',FORM_PLANE_KIND,args,frame.id)
        output=Feature.create('Готовая поверхность',FORM_PLANE_OUTPUT_KIND,{},feature.id)
        graph=FeatureGraph([frame,feature,output])
        self.assertTrue(inspect_form_body(graph,feature.id).passed)
        self.assertTrue(inspect_form_body(graph,output.id).passed)
        current=graph.results[feature.id].face;finished=graph.results[output.id].face
        self.assertFalse(current.is_same(finished))
        self.assertAlmostEqual(current.area,finished.area,places=9)
        with TemporaryDirectory() as work:
            path,invalid=Path(work,'tmesh.fcad'),Path(work,'old.fcad')
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),FORM_PLANE_T_MESH_ARCHIVE)
            rewrite_manifest(path,invalid,lambda m:m.update(version=903))
            with self.assertRaisesRegex(ValueError,'archive'):
                load_snapshot(invalid,include_feature_graph=True)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),graph.to_data())
        reopened.edit(feature.id,parameters=move_t_mesh_anchors(args,[key],(0.,0.,.25)))
        self.assertTrue(inspect_form_body(reopened,output.id).passed)
        self.assertNotAlmostEqual(reopened.results[output.id].face.area,finished.area,places=5)
        self.assert_native_oracle(reopened.feature_step(feature.id).parameters,reopened.results[frame.id])
