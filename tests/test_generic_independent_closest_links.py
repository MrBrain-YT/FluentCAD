"""Generic nearest links on authored surface members with native loop identity."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import (
    make_generic_closest_curve_projection,make_generic_numerical_point_projection,
    named_surface_projection_curves,rebuild_surface_projection,validate_surface_projection,SurfaceProjectionReferenceLost,
)
from UI.model.sketch_generic_trimmed_closest import (
    GENERIC_INDEPENDENT_TRIM_WITNESS,GENERIC_INDEPENDENT_TRIM_ARCHIVE,
    generic_independent_trim_witness,validate_generic_independent_trim_witness,closest_generic_trimmed_point,
)
from UI.model.sketch_projection_support import projection_support_faces
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import PATCH_KIND,OPEN_SHELL_STITCH_KIND,SurfaceBody
from test_cone_window_section_links import copy_with_version
from test_sheet_base_flange import archive_version
from test_sketch_independent_surface_projection import rectangle_panel,source_line
from test_sketch_planar_datum_projection import point_params
from test_generic_trimmed_closest import mixed_trim
from test_exact_spline_spline_outer_chamfer import polygonal_face
from test_chamfered_rational_bspline_point_projection import TRIMMED
from test_generic_approximate_closest_links import assert_reference_only


def triangle(graph):
    plane=Feature.create('Треугольная плоскость','datum_plane',{})
    sketch=Feature.create('Треугольный контур','planar_sketch',
                          {'points':{'a':[-4.,-4.],'b':[4.,-4.],'c':[0.,4.]},
                           'entities':[{'type':'line','points':list('abca')}]},plane.id)
    graph=graph.inserting(len(graph.features),[plane,sketch])
    return graph,sketch


def curve_link(graph,source,target,face_index=0):
    key,=dict(named_surface_projection_curves(graph.results[source.id]))
    return make_generic_closest_curve_projection(source.id,graph.results[source.id],key,target.id,
                    graph.results[target.id],face_index,graph.body_names.get(target.id))


def point_link(graph,datum,target,face_index=0):
    return make_generic_numerical_point_projection(datum.id,graph.results[datum.id],target.id,
                    graph.results[target.id],face_index,graph.body_names.get(target.id))


class GenericIndependentClosestLinksTest(TestCase):
    def test_authored_open_patch_recomputes_while_topology_is_unchanged_and_reopens_under_891(self):
        graph,tri=triangle(FeatureGraph())
        graph,support_plane,target=rectangle_panel(graph,'Независимая поверхность')
        graph,source_plane,source=source_line(graph,start=(-2.,0.),end=(2.,0.),center=(0.,0.,3.))
        datum=Feature.create('Исходная точка','datum_point',point_params(0.,2.,3.))
        graph=graph.inserting(len(graph.features),[datum])
        a,curve=curve_link(graph,source,target)
        b,point=point_link(graph,datum,target)
        self.assertEqual(a[GENERIC_INDEPENDENT_TRIM_WITNESS],b[GENERIC_INDEPENDENT_TRIM_WITNESS])
        self.assertEqual(a['target_face'],{'kind':'projection_surface_face','feature_id':target.id,'geometry':'PLANE'})
        self.assertEqual(len(a[GENERIC_INDEPENDENT_TRIM_WITNESS]['outer']),4)
        self.assertEqual(a[GENERIC_INDEPENDENT_TRIM_WITNESS]['holes'],[])
        receiver=Feature.create('Численные проекции на поверхность','planar_sketch',{'entities':[],'links':[a,b]},source_plane.id)
        graph=graph.inserting(len(graph.features),[receiver])
        assert_reference_only(self,graph.results[receiver.id],curve.edges[0][0])
        self.assertIsNone(graph.latest_solid)
        graph.edit(support_plane.id,parameters={**support_plane.parameters,'origin':[0.,0.,-2.]})
        self.assertFalse(lost_projections(graph,receiver.id))
        key,edge=graph.results[receiver.id].linked_edges[0]
        self.assertEqual(key,curve.edges[0][0])
        self.assertAlmostEqual(edge.center().Z,-2.,places=7)
        self.assertAlmostEqual(graph.results[receiver.id].linked_points[0].Z,-2.,places=7)
        with TemporaryDirectory() as work:
            fresh,old=map(lambda name:Path(work)/name,('independent.fcad','old.fcad'))
            save_snapshot(fresh,None,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),GENERIC_INDEPENDENT_TRIM_ARCHIVE)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
            copy_with_version(fresh,old,GENERIC_INDEPENDENT_TRIM_ARCHIVE-1)
            with self.assertRaisesRegex(ValueError,'projection archive data'):
                load_snapshot(old)
        self.assertFalse(lost_projections(loaded,receiver.id))
        self.assertAlmostEqual(loaded.results[receiver.id].linked_points[0].Z,-2.,places=7)
        # Replacing the perimeter of the same feature with a genuinely
        # different native loop must not move either last reviewed mark.
        graph.edit(target.id,input_id=tri.id,parameters={'profile_key':graph.results[tri.id].profile_keys[0]})
        rows=lost_projections(graph,receiver.id)
        self.assertEqual({row.identifier for row in rows},{a['id'],b['id']})
        self.assertTrue(all(not row.can_relink and not row.can_break for row in rows))
        self.assertAlmostEqual(graph.results[receiver.id].linked_edges[0][1].center().Z,-2.,places=7)
        self.assertAlmostEqual(graph.results[receiver.id].linked_points[0].Z,-2.,places=7)
        graph.edit(target.id,input_id=target.input_id,parameters=deepcopy(target.parameters))
        self.assertFalse(lost_projections(graph,receiver.id))

    def test_actual_mixed_independent_face_signature_preserves_openings_orientation_and_reserved_mode(self):
        surface,mixed=mixed_trim()
        plain=polygonal_face(surface,TRIMMED)
        rotated=mixed.moved(cad.Pos(4.,2.,-3.)*cad.Rot(23.,17.,11.))
        witness=generic_independent_trim_witness(mixed)
        self.assertEqual(witness,generic_independent_trim_witness(-rotated))
        self.assertEqual(len(witness['outer']),5)
        self.assertEqual(len(witness['holes']),2)
        self.assertNotEqual(witness,generic_independent_trim_witness(plain))
        for mutate in (lambda record:record['holes'].append([]),
                       lambda record:record['outer'][0].__setitem__(2,0),
                       lambda record:record['outer'][0].__setitem__(0,'invented'),
                       lambda record:record.update(extra=True)):
            altered=deepcopy(witness)
            mutate(altered)
            with self.assertRaises(ValueError):
                validate_generic_independent_trim_witness(altered)
        graph,_,source=source_line(FeatureGraph(),start=(-2.3,.9),end=(1.2,.9),center=(0.,0.,.6))
        key,=dict(named_surface_projection_curves(graph.results[source.id]))
        args=source.id,graph.results[source.id],key,'authored-surface',SurfaceBody(mixed),0,None
        link,geometry=make_generic_closest_curve_projection(*args)
        self.assertEqual(link[GENERIC_INDEPENDENT_TRIM_WITNESS],witness)
        self.assertTrue(geometry.spatial)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'boundary topology'):
            rebuild_surface_projection(link,graph.results[source.id],SurfaceBody(plain),None)
        altered=deepcopy(link)
        altered.pop(GENERIC_INDEPENDENT_TRIM_WITNESS)
        with self.assertRaises(ValueError):
            validate_surface_projection(altered)
        altered=deepcopy(link)
        altered['direction_mode']='closest_planar'
        with self.assertRaises(ValueError):
            validate_surface_projection(altered)

    def test_closed_hole_parameter_seam_is_one_original_edge_not_a_vertex(self):
        outer=cad.Wire.make_circle(5.)
        inner=cad.Wire.make_circle(1.)
        face=cad.Face(outer,[inner])
        for angle_query in (cad.Vector(.85,0.,3.),cad.Vector(0.,.85,3.)):
            foot=closest_generic_trimmed_point(angle_query,face)
            self.assertEqual(foot.role,'edge')
            self.assertEqual(len(foot.owners),1)
            self.assertTrue(foot.owners[0].is_closed)
            self.assertAlmostEqual(foot.point.length,1.,places=7)

    def test_same_trim_parallel_shell_members_do_not_retarget_to_closer_distractor(self):
        import json
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
        from OCP.TopoDS import TopoDS
        from UI.model.surface_body import SewnSurfaceBody

        faces={
            'lower':cad.Face.make_rect(4.,4.,cad.Plane(origin=(0.,0.,0.))),
            'wall':cad.Face.make_rect(4.,2.,cad.Plane(origin=(0.,2.,1.),x_dir=(1.,0.,0.),z_dir=(0.,1.,0.))),
            'upper':cad.Face.make_rect(4.,4.,cad.Plane(origin=(0.,0.,2.))),
        }

        def sew(order):
            sewing=BRepBuilderAPI_Sewing(1.e-7)
            for identity in order:
                sewing.Add(faces[identity].wrapped)
            sewing.Perform()
            shell=cad.Shell(TopoDS.Shell_s(sewing.SewedShape()))
            self.assertTrue(shell.is_valid)
            original=tuple(next(face for face in shell.faces()
                                if (face.center()-faces[key].center()).length<1.e-7) for key in order)
            return SewnSurfaceBody(shell,(),original,tuple(order))

        original=sew(('lower','wall','upper'))
        lower=original.source_faces[original.source_ids.index('lower')]
        upper=original.source_faces[original.source_ids.index('upper')]
        self.assertEqual(generic_independent_trim_witness(lower),generic_independent_trim_witness(upper))
        index,=(i for i,f in enumerate(projection_support_faces(original)) if f.is_same(lower))
        graph,plane,source=source_line(FeatureGraph(),center=(0.,0.,4.))
        named=Feature.create('Точка над одинаковыми гранями','planar_sketch',
                             {'points':{'source':[0.,0.]},'entities':[]},plane.id)
        graph=graph.inserting(len(graph.features),[named])
        link,point=make_generic_numerical_point_projection(named.id,graph.results[named.id],
                              'authored-shell',original,index,None,point_name='source')
        self.assertEqual(link['target_face']['member'],'lower')
        self.assertAlmostEqual(point.points[0].Z,0.,places=7)
        self.assertAlmostEqual(point.numerical_point_review[1],4.,places=7)
        saved=json.loads(json.dumps(link))
        reordered=sew(('upper','wall','lower'))
        replay=rebuild_surface_projection(saved,graph.results[named.id],reordered,None)
        self.assertAlmostEqual(replay.points[0].Z,0.,places=7)
        self.assertAlmostEqual(replay.numerical_point_review[1],4.,places=7)
        # A closer face with the identical trim still cannot replace the
        # named authored lower member when it disappears.
        missing=sew(('upper','wall'))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'missing or ambiguous'):
            rebuild_surface_projection(saved,graph.results[named.id],missing,None)
        restored=rebuild_surface_projection(saved,graph.results[named.id],original,None)
        self.assertAlmostEqual(restored.points[0].Z,0.,places=7)

    def test_actual_sewn_member_identity_is_not_explorer_order(self):
        graph,_,first=rectangle_panel(FeatureGraph(),'Нижняя грань',width=4.,height=4.)
        graph,_,second=rectangle_panel(graph,'Боковая грань',center=(0.,2.,2.),normal=(0.,1.,0.),width=4.,height=4.)
        shell=Feature.create('Сшитая поверхность',OPEN_SHELL_STITCH_KIND,{'second_surface_id':second.id},first.id)
        graph=graph.inserting(len(graph.features),[shell])
        graph,plane,source=source_line(graph,start=(-1.,0.),end=(1.,0.),center=(0.,0.,3.))
        datum=Feature.create('Исходная точка','datum_point',point_params(0.,0.,3.))
        graph=graph.inserting(len(graph.features),[datum])
        support=graph.results[shell.id]
        index,=(i for i,f in enumerate(projection_support_faces(support)) if f.is_same(support.source_faces[support.source_ids.index(first.id)]))
        a,curve=curve_link(graph,source,shell,index)
        b,point=point_link(graph,datum,shell,index)
        self.assertEqual(a['target_face']['member'],first.id)
        self.assertEqual(b['target_face']['member'],first.id)
        receiver=Feature.create('Оригинальная грань','planar_sketch',{'entities':[],'links':[a,b]},plane.id)
        graph=graph.inserting(len(graph.features),[receiver])
        graph.edit(shell.id,input_id=second.id,parameters={'second_surface_id':first.id})
        self.assertFalse(lost_projections(graph,receiver.id))
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['target_face']['member'],first.id)
        self.assertAlmostEqual(graph.results[receiver.id].linked_edges[0][1].center().Z,0.,places=7)
        self.assertAlmostEqual(graph.results[receiver.id].linked_points[0].Z,0.,places=7)
