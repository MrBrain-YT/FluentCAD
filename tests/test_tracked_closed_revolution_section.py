"""A genuine noncircular closed kernel section with a physical seam anchor."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection,validate_surface_projection
from UI.model.sketch_links import LinkedSketchGeometry
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_surface_intersections import intersect_trimmed_faces
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_ENDPOINTS,SectionOperand
from UI.model.tracked_closed_revolution_section import (TRACKED_CLOSED_REVOLUTION_SECTION,
    TRACKED_CLOSED_REVOLUTION_ARCHIVE,CLOSED_REVOLUTION_ANCHOR,tracked_closed_revolution_geometry,
    resolve_closed_revolution_preview)
from test_tracked_generic_trim_sections import frozen
from test_tracked_physical_seam_sections import revolved_body
from test_elliptic_spline_projection_links import rewrite_manifest
from test_planar_patch_surface import _brep


def plate(slope=.12,z=2.8,width=23.,x0=-10.):
    p=cad.Plane(origin=(x0,-10.,z+x0*slope),x_dir=(1.,0.,slope),z_dir=(-slope,0.,1.))
    return cad.Solid.make_box(width,23.,.4,p)


def fixture(*,moved=False):
    source=frozen('Rational native revolution',revolved_body());target=frozen('Oblique finite plate',plate())
    support=Feature.create('Sketch datum','datum_plane',{})
    receiving=Feature.create('Different sketch datum','datum_plane',{'origin':[1.,2.,.7],'normal':[0.,.6,.8],'x_dir':[1.,0.,0.]})
    sketch=Feature.create('Closed spatial reference','planar_sketch',{'entities':[]},support.id)
    graph=FeatureGraph([source,target,support,receiving,sketch])
    if moved:
        move=Feature.create('Earlier plate position','move',{'translation':[0.,0.,.1],'body_targets':[graph.body_names[target.id][0]]},target.id)
        graph=graph.inserting(2,[move]);return graph,source,target,sketch,move,receiving
    return graph,source,target,sketch,None,receiving


def select(graph,source,target,slope=.12,z=2.8):
    a,b=graph.results[source.id],graph.results[target.id]
    first,=(i for i,f in enumerate(a.faces()) if f.geom_type==cad.GeomType.REVOLUTION)
    normal=cad.Vector(-slope,0.,1.).normalized();point=cad.Vector(0.,0.,z)
    second=min((i for i,f in enumerate(b.faces()) if f.geom_type==cad.GeomType.PLANE and abs(f.normal_at().dot(normal))>.99),
               key=lambda i:abs((b.faces()[i].center()-point).dot(normal)))
    return source.id,a,graph.body_names[source.id],first,target.id,b,graph.body_names[target.id],second


def operands(graph,source,target,link,slope=.12,z=2.8):
    a=select(graph,source,target,slope,z)
    return (SectionOperand(link['source_face'],a[1],a[2],a[1].faces()[a[3]]),
            SectionOperand(link['target_face'],a[5],a[6],a[5].faces()[a[7]]))


class TrackedClosedRevolutionTest(TestCase):
    def test_exact_native_seam_identity_on_one_closed_bspline_and_direction(self):
        graph,source,target,sketch,_,_=fixture();original=tuple(_brep(graph.results[key.id]) for key in (source,target))
        link,geometry=make_face_pair_intersection(*select(graph,source,target))
        self.assertEqual(link['direction_mode'],TRACKED_CLOSED_REVOLUTION_SECTION)
        self.assertEqual(link['section_topology'],[{'closed':True,'types':['BSPLINE']}])
        self.assertNotIn(GENERIC_TRIM_ENDPOINTS,link)
        anchor=link[CLOSED_REVOLUTION_ANCHOR];self.assertEqual(anchor['operand'],0)
        self.assertEqual(anchor['edge']['feature_id'],source.id);self.assertFalse(anchor['edge']['track_survivors'])
        (identity,edge),=geometry.edges;self.assertEqual(identity,f"{link['id']}:section:1:1")
        self.assertTrue(edge.is_closed);self.assertAlmostEqual(edge.length,27.7848033722,places=5)
        op=operands(graph,source,target,link)
        seam,=(e for e in op[0].face.edges() if BRep_Tool.IsClosed_s(e.wrapped,op[0].face.wrapped))
        self.assertLess(seam.distance_to(cad.Vertex(*edge.position_at(0.))),2.e-6)
        self.assertLess((edge.position_at(0.)-edge.position_at(1.)).length,2.e-6)
        for t in (0.,.13,.37,.61,.92,1.):
            p=edge.position_at(t);self.assertLess(abs(p.Z-(2.8+.12*p.X)),5.e-6)
            self.assertGreater(op[0].face.normal_at(p).cross(op[1].face.normal_at(p)).normalized().dot(edge.tangent_at(t)),.9999)
        replay=tracked_closed_revolution_geometry(link,intersect_trimmed_faces(*(item.face for item in op)),op,creating=False)
        self.assertLess((replay.edges[0][1].position_at(0.)-edge.position_at(0.)).length,2.e-6)
        self.assertEqual(original,tuple(_brep(graph.results[key.id]) for key in (source,target)))
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        endpoint,donor=resolve_closed_revolution_preview(graph,link,geometry)
        self.assertTrue(donor.is_same(seam));self.assertLess((endpoint-edge.position_at(0.)).length,2.e-6)
        with self.assertRaises(ValueError):
            tracked_closed_revolution_geometry(link,(edge.reversed(),),op,creating=False)

    def test_actual_plate_move_keeps_closed_branch_and_archive_loss_restoration(self):
        graph,source,target,sketch,move,_=fixture(moved=True)
        link,geometry=make_face_pair_intersection(*select(graph,source,move,z=2.9))
        self.assertEqual(link['direction_mode'],TRACKED_CLOSED_REVOLUTION_SECTION)
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        graph.edit(move.id,parameters={**move.parameters,'translation':[0.,0.,.4]})
        self.assertFalse(lost_projections(graph,sketch.id))
        name,live=graph.results[sketch.id].linked_edges[0];self.assertEqual(name,geometry.edges[0][0])
        self.assertGreater((live.position_at(0.)-geometry.edges[0][1].position_at(0.)).length,.2)
        self.assertTrue(live.is_closed)
        self.assertEqual(graph.feature_step(sketch.id).parameters['links'][0][CLOSED_REVOLUTION_ANCHOR],link[CLOSED_REVOLUTION_ANCHOR])
        with TemporaryDirectory() as work:
            path,older=Path(work,'closed.fcad'),Path(work,'older.fcad')
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            with ZipFile(path) as archive:self.assertEqual(json.loads(archive.read('manifest.json'))['version'],TRACKED_CLOSED_REVOLUTION_ARCHIVE)
            rewrite_manifest(path,older,lambda m:m.update(version=892))
            with self.assertRaisesRegex(ValueError,'projection archive data'):
                load_snapshot(older,include_feature_graph=True)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertFalse(lost_projections(loaded,sketch.id));self.assertTrue(loaded.results[sketch.id].linked_edges[0][1].is_closed)
            loaded.edit(move.id,parameters={**move.parameters,'translation':[12.,0.,.4]})
            row,=lost_projections(loaded,sketch.id)
            self.assertFalse(row.can_relink);self.assertEqual(row.identifier,link['id'])
            self.assertTrue(loaded.results[sketch.id].linked_edges[0][1].is_closed)
            loaded.edit(move.id,parameters={**move.parameters,'translation':[0.,0.,.4]})
            self.assertFalse(lost_projections(loaded,sketch.id))

    def test_invalid_recipe_or_wrong_donor_refuses_without_generic_substitution(self):
        graph,source,target,sketch,_,_=fixture()
        link,geometry=make_face_pair_intersection(*select(graph,source,target))
        self.assertEqual(link['direction_mode'],TRACKED_CLOSED_REVOLUTION_SECTION)
        for corrupt in (lambda recipe:recipe.pop(CLOSED_REVOLUTION_ANCHOR),
                        lambda recipe:recipe[CLOSED_REVOLUTION_ANCHOR].update(operand=1),
                        lambda recipe:recipe[CLOSED_REVOLUTION_ANCHOR]['edge'].update(track_survivors=True),
                        lambda recipe:recipe.update(section_topology=[{'closed':False,'types':['BSPLINE']}]),
                        lambda recipe:recipe.update(direction_mode='section_face_pair')):
            bad=deepcopy(link);corrupt(bad)
            with self.assertRaises(ValueError):validate_surface_projection(bad)
        op=operands(graph,source,target,link)
        with self.assertRaises(ValueError):
            tracked_closed_revolution_geometry(link,(geometry.edges[0][1].moved(cad.Pos(.2,0.,0.)),),op,creating=False)

    def test_reverse_operand_order_pins_same_revolution_seam_with_opposite_direction(self):
        graph,source,target,_,_,_=fixture()
        sides=select(graph,source,target)
        link,geometry=make_face_pair_intersection(*sides)
        reversed_link,reversed_geometry=make_face_pair_intersection(*sides[4:],*sides[:4])
        self.assertEqual(reversed_link['direction_mode'],TRACKED_CLOSED_REVOLUTION_SECTION)
        self.assertEqual(reversed_link[CLOSED_REVOLUTION_ANCHOR]['operand'],1)
        self.assertEqual(reversed_link[CLOSED_REVOLUTION_ANCHOR]['edge'],link[CLOSED_REVOLUTION_ANCHOR]['edge'])
        first=geometry.edges[0][1];other=reversed_geometry.edges[0][1]
        self.assertLess((first.position_at(0.)-other.position_at(0.)).length,2.e-6)
        self.assertLess(first.tangent_at(0.).dot(other.tangent_at(0.)),-.9999)

    def test_redefine_earlier_independent_plane_keeps_live_closed_spline_stationary(self):
        from UI.model.sketch_redefine_plane import compatible_redefine_planes,redefine_sketch_plane
        graph,source,target,sketch,_,receiving=fixture()
        link,geometry=make_face_pair_intersection(*select(graph,source,target))
        self.assertEqual(link['direction_mode'],TRACKED_CLOSED_REVOLUTION_SECTION)
        graph.edit(sketch.id,parameters={'entities': [],'links':[link]})
        self.assertIn(receiving.id,[item.identifier for item in compatible_redefine_planes(graph,sketch.id,allow_reorient=True)])
        plan=redefine_sketch_plane(graph,sketch.id,receiving.id,allow_reorient=True)
        self.assertFalse(lost_projections(plan.graph,sketch.id));self.assertEqual(plan.graph.feature_step(sketch.id).parameters['links'],graph.feature_step(sketch.id).parameters['links'])
        before=graph.results[sketch.id].linked_edges[0][1];after=plan.graph.results[sketch.id].linked_edges[0][1]
        for t in (0.,.21,.47,.81,1.):
            self.assertLess((before.position_at(t)-after.position_at(t)).length,2.e-7)
