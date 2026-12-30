"""True split long-edge topology, exact native BREP seam, replay and repair."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Surface
from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.form_plane import FORM_PLANE_KIND,insert_global_form_edge
from UI.model.form_t_junction import (FORM_T_JUNCTION_KIND,FORM_T_JUNCTION_ARCHIVE,review_t_sources,build_form_t_junction,
    review_saved_t_junction,t_finding_path)
from UI.model.form_body_preflight import inspect_form_body
from UI.model.form_bridge_quilt import FormQuiltBoundary
from UI.model.snapshot import save_snapshot,load_snapshot
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sheet_base_flange import archive_version
from test_planar_patch_surface import _brep


def chart(x,y,w,h):
    # Exact coefficients of one nonplanar global polynomial in cubic Bernstein
    # bases over each independently authored physical rectangle.
    return {'origin':[x,y,0.],'span':[w,h],'spans':[1,1],
            'heights':[.04*(x+w*i/3)*(y+h*j/3)+.01*(y*y+2*y*h*j/3+h*h*j*(j-1)/6)
                       +.006*(x*x+2*x*w*i/3+w*w*i*(i-1)/6) for j in range(4) for i in range(4)]}


def fixture(direction='u+',tilted=True):
    boxes={'u+':((0,0,9,10),(9,0,6,4),(9,4,6,6)), 'u-':((6,0,9,10),(0,0,6,4),(0,4,6,6)),
           'v+':((0,0,10,9),(0,9,4,6),(4,9,6,6)), 'v-':((0,6,10,9),(0,0,4,6),(4,0,6,6))}[direction]
    cross='v' if direction.startswith('u') else 'u'
    recipes=[chart(*box) for box in boxes];recipes[0]=insert_global_form_edge(recipes[0],cross,.25);recipes[1]=insert_global_form_edge(recipes[1],cross,.6)
    support=Feature.create('Общая опора','datum_plane',{'origin':[1.,2.,3.],'normal':[0.,.6,.8],'x_dir':[1.,0.,0.]} if tilted else {})
    sources=tuple(Feature.create(name,FORM_PLANE_KIND,args,support.id) for name,args in zip(('Длинная','Нижняя','Верхняя'),recipes,strict=True))
    graph=FeatureGraph([support,*sources]);junction=Feature.create('Точное Т-соединение',FORM_T_JUNCTION_KIND,
                                  {'owners':[step.id for step in sources],'direction':direction})
    return graph,support,sources,junction


def shared_edge(body,index):
    long,short=body.source_faces[0],body.source_faces[index]
    edge,=(edge for edge in long.edges() if any(edge.is_same(other) for other in short.edges()))
    return edge


class FormTJunctionTest(TestCase):
    def test_exact_native_long_side_is_split_one_to_two_in_all_directions(self):
        for direction in ('u+','u-','v+','v-'):
            with self.subTest(direction=direction):
                graph,support,sources,step=fixture(direction);before=tuple(_brep(graph.results[x.id].face) for x in sources)
                review=review_t_sources(step.parameters,graph.features,graph.results);self.assertAlmostEqual(review.split,.4)
                self.assertEqual(len(review.groups),10);self.assertEqual(sum(len(group)==2 for group in review.groups),3)
                state=graph.inserting(len(graph.features),[step]);self.assertIn(step.id,state.results,state.blocked)
                body=state.results[step.id];self.assertEqual(body.source_ids,tuple(x.id for x in sources));self.assertTrue(body.shell.is_valid)
                self.assertEqual((len(body.shell.faces()),len(body.shell.edges()),len(body.shell.vertices()),len(body.free_edges)),(3,10,8,7))
                self.assertEqual(tuple(len(face.edges()) for face in body.source_faces),(5,4,4))
                low,high=shared_edge(body,1),shared_edge(body,2);self.assertFalse(low.is_same(high))
                vertex,=(v for v in low.vertices() if any(v.is_same(other) for other in high.vertices()))
                self.assertTrue(all(any(v.is_same(vertex) for v in face.vertices()) for face in body.source_faces))
                self.assertEqual(len([v for v in body.shell.vertices() if all(any(v.is_same(w) for w in face.vertices()) for face in body.source_faces)]),1)
                self.assertAlmostEqual(body.shell.area,sum(graph.results[x.id].face.area for x in sources),places=7)
                for source,copied in zip(sources,body.source_faces,strict=True):
                    a,b=BRepAdaptor_Surface(graph.results[source.id].face.wrapped),BRepAdaptor_Surface(copied.wrapped)
                    for u,v in ((.17,.23),(.39,.62),(.83,.71),(1.,.4)):
                        self.assertLess(a.Value(u,v).Distance(b.Value(u,v)),1.e-10)
                self.assertEqual(tuple(_brep(graph.results[x.id].face) for x in sources),before)
                self.assertEqual(set(feature_dependencies(step)),{x.id for x in sources});self.assertTrue(inspect_form_body(state,step.id).passed)

    def test_interior_source_edit_seam_loss_restore_and_exact_archive(self):
        graph,support,sources,step=fixture();state=graph.inserting(len(graph.features),[step]);self.assertIn(step.id,state.results,state.blocked)
        long=sources[0];edited=deepcopy(long.parameters);edited['heights'][5]+=.48
        state.edit(long.id,parameters=edited);self.assertIn(step.id,state.results,state.blocked)
        area=state.results[step.id].shell.area;bad=deepcopy(edited);bad['heights'][3]+=.03
        state.edit(long.id,parameters=bad);self.assertNotIn(step.id,state.results);self.assertIn(step.id,state.blocked)
        state.edit(long.id,parameters=edited);self.assertAlmostEqual(state.results[step.id].shell.area,area,places=7)
        state.edit(support.id,parameters={**support.parameters,'origin':[7.,-4.,9.]});self.assertIn(step.id,state.results,state.blocked)
        with TemporaryDirectory() as work:
            path,old=Path(work,'t-junction.fcad'),Path(work,'old.fcad');save_snapshot(path,None,[],[],feature_graph=state)
            self.assertEqual(archive_version(path),FORM_T_JUNCTION_ARCHIVE)
            rewrite_manifest(path,old,lambda m:m.update(version=898))
            with self.assertRaisesRegex(ValueError,'Form archive'):load_snapshot(old,include_feature_graph=True)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertIn(step.id,reopened.results,reopened.blocked);self.assertEqual(reopened.to_data(),state.to_data())
        self.assertTrue(inspect_form_body(reopened,step.id).passed)

    def test_repair_measures_actual_split_side_owners_not_original_faces(self):
        graph,support,sources,step=fixture();state=graph.inserting(len(graph.features),[step]);body=state.results[step.id]
        low,high=shared_edge(body,1),shared_edge(body,2)
        BRep_Builder().UpdateEdge(low.wrapped,1.e-4);BRep_Builder().UpdateEdge(high.wrapped,7.e-5)
        report=inspect_form_body(state,step.id);self.assertFalse(report.passed);self.assertTrue(report.saved_geometry)
        findings={tuple((a.feature_id,a.side) for a in f.boundaries):f.measured_mm for f in report.findings}
        self.assertAlmostEqual(findings[((sources[0].id,'u+'),(sources[1].id,'u-'))],1.e-4)
        self.assertAlmostEqual(findings[((sources[0].id,'u+'),(sources[2].id,'u-'))],7.e-5)
        self.assertTrue(all(inspect_form_body(state,x.id).passed for x in sources))
        self.assertEqual(len(report.paths),2)
        for finding in report.findings:
            edge=low if finding.boundaries[1].feature_id==sources[1].id else high
            path=t_finding_path(body,finding);self.assertEqual(len(path),33)
            self.assertLess((cad.Vector(path[16])-edge.position_at(.5)).length,1.e-10)
            self.assertLess((cad.Vector(path[0])-edge.position_at(0.)).length,1.e-10)


    def test_refuse_gap_overlap_wrong_order_and_duplicate_finished_ownership(self):
        graph,support,sources,step=fixture()
        for axis,delta in ((0,.005),(1,-.005),(1,.005)):
            changed=deepcopy(sources[2].parameters);changed['origin'][axis]+=delta
            copy=FeatureGraph(graph.features);copy.edit(sources[2].id,parameters=changed)
            with self.subTest(axis=axis,delta=delta),self.assertRaises(ValueError):
                build_form_t_junction(step.parameters,copy.features,copy.results)
        args={**step.parameters,'owners':[sources[0].id,sources[2].id,sources[1].id]}
        with self.assertRaises(ValueError):build_form_t_junction(args,graph.features,graph.results)
        state=graph.inserting(len(graph.features),[step]);repeat=Feature.create('Дубликат',FORM_T_JUNCTION_KIND,step.parameters)
        with self.assertRaises(ValueError):state.inserting(len(state.features),[repeat])
