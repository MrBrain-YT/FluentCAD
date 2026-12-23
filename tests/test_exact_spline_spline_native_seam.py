"""One exact intersection owns a shared interior spline tile seam, never the outer trim."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface, Geom_BSplineSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
from OCP.gp import gp_Pnt

from UI.model.exact_spline_spline_section import (
    EXACT_SPLINE_SPLINE_SEAM_ARCHIVE, EXACT_SPLINE_SPLINE_U_SEAM, EXACT_SPLINE_SPLINE_V_SEAM,
    SplineSectionSeamError, exact_spline_spline_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.snapshot import load_snapshot,save_snapshot
from test_exact_spline_spline_tiles import tiled
from test_planar_patch_surface import _brep
from test_spline_projection_openings import with_openings


SEAM = .45


def height(u, v):
    return .2 * u*u + .3 * v*v + u*v


def pair(transpose=False, reverse_second=False, trim=(0.,1.,0.,1.)):
    def face(second):
        poles = TColgp_Array2OfPnt(1,3,1,3)
        for i in range(3):
            for j in range(3):
                u,v = i/2., j/2.
                u2,v2 = float(i==2), float(j==2)
                z = .2*u2 + .3*v2 + u*v
                if second:
                    z += (u-SEAM)*(1.+.3*v+.2*v2)
                poles.SetValue(i+1,j+1,gp_Pnt(8.*u,6.*v,z))
        native = Geom_BezierSurface(poles)
        if transpose:
            native.ExchangeUV()
        if second and reverse_second:
            native.VReverse() if transpose else native.UReverse()
        return cad.Face(BRepBuilderAPI_MakeFace(native,0.,1.,0.,1.,1.e-7).Face())
    if transpose:
        return (tiled(face(False),(.17,.61),(SEAM,.79),trim=trim),
                tiled(face(True),(.28,.77),(.23,)))
    return (tiled(face(False),(SEAM,.79),(.17,.61),trim=trim),
            tiled(face(True),(.23,),(.28,.77)))


def spans(curves):
    return sorted(tuple(sorted((edge.position_at(0.).Y/6.,edge.position_at(1.).Y/6.))) for edge in curves)


def crease_pair():
    def array(cls, data):
        values = cls(1,len(data))
        for i,value in enumerate(data,1):
            values.SetValue(i,value)
        return values

    def face(second):
        poles=TColgp_Array2OfPnt(1,3,1,3)
        for i,u in enumerate((0.,SEAM,1.)):
            for j in range(3):
                v=j/2.
                z=.3*float(j==2)
                if second:
                    z+=abs(u-SEAM)
                poles.SetValue(i+1,j+1,gp_Pnt(8.*u,6.*v,z))
        native=Geom_BSplineSurface(
            poles,array(TColStd_Array1OfReal,(0.,SEAM,1.)),array(TColStd_Array1OfReal,(0.,1.)),
            array(TColStd_Array1OfInteger,(2,1,2)),array(TColStd_Array1OfInteger,(3,3)),1,2)
        return cad.Face(BRepBuilderAPI_MakeFace(native,0.,1.,0.,1.,1.e-7).Face())
    return face(False),face(True)


class NativeSplineSeamGeometryTest(unittest.TestCase):
    def assert_spans(self, parts, expected):
        self.assertEqual(len(parts),len(expected))
        for actual,bounds in zip(spans(parts),expected,strict=True):
            for x,y in zip(actual,bounds,strict=True):
                self.assertAlmostEqual(x,y,places=7)

    def test_exact_transverse_shared_seam_is_emitted_once_on_either_axis(self):
        for transpose,axis in ((False,'u'),(True,'v')):
            a,b = pair(transpose,reverse_second=True)
            original = _brep(a),_brep(b)
            with self.assertRaisesRegex(SplineSectionSeamError,'tile boundary'):
                exact_spline_spline_sections(a,b,transverse_axis=axis)
            curves = exact_spline_spline_sections(a,b,transverse_axis=axis,allow_internal_seams=True)
            self.assert_spans(curves,((0.,1.),))
            edge, = curves
            self.assertEqual(edge.geom_type,cad.GeomType.BSPLINE)
            for v in (0.,.07,.17,.28,.61,.77,.94,1.):
                self.assertLess(edge.distance_to(cad.Vertex(8.*SEAM,6.*v,height(SEAM,v))),2.e-7)
            self.assertEqual((_brep(a),_brep(b)),original)

    def test_seam_uses_actual_opening_ranges_in_both_bounded_input_faces(self):
        first,second = pair(reverse_second=True)
        a = with_openings(first,((.35,.55,.31,.39),))
        b = with_openings(second,((.49,.62,.68,.73),))
        parts = exact_spline_spline_sections(a,b,allow_internal_seams=True)
        self.assert_spans(parts,((0.,.31),(.39,.68),(.73,1.)))
        for v in (.35,.71):
            point = cad.Vertex(8.*SEAM,6.*v,height(SEAM,v))
            self.assertGreater(min(edge.distance_to(point) for edge in parts),.09)

    def test_outer_boundary_and_fold_are_not_claimed_as_transverse_seams(self):
        a,b = pair(trim=(SEAM,1.,0.,1.))
        with self.assertRaisesRegex(ValueError,'two adjacent tiles'):
            exact_spline_spline_sections(a,b,allow_internal_seams=True)
        with self.assertRaisesRegex(ValueError,'touch or fold'):
            exact_spline_spline_sections(*crease_pair(),allow_internal_seams=True)


def workflow(transpose=False):
    bodies=tuple(Feature.create(f'Native tiled stock {i+1}','frozen_body',{
        'brep':encode_body(cad.Part([cad.Solid.extrude(cap,(0.,0.,-3.))])),
    }) for i,cap in enumerate(pair(transpose)))
    plane=Feature.create('Target sketch plane','datum_plane',{})
    sketch=Feature.create('Shared seam','planar_sketch',{'entities':[]},plane.id)
    graph=FeatureGraph([*bodies,plane,sketch])
    parts=[graph.results[b.id] for b in bodies]
    indices=[max((i for i,f in enumerate(part.faces()) if f.geom_type==cad.GeomType.BSPLINE),
                 key=lambda i:part.faces()[i].center().Z) for part in parts]
    args=(bodies[0].id,parts[0],graph.body_names[bodies[0].id],indices[0],
          bodies[1].id,parts[1],graph.body_names[bodies[1].id],indices[1])
    return graph,sketch,args


class NativeSplineSeamHistoryTest(unittest.TestCase):
    def test_default_exact_tool_selects_the_proven_seam_mode_and_round_trips(self):
        for transpose, mode in ((False,EXACT_SPLINE_SPLINE_U_SEAM),(True,EXACT_SPLINE_SPLINE_V_SEAM)):
            with self.subTest(transpose=transpose):
                graph,sketch,args=workflow(transpose)
                link, direct=make_face_pair_intersection(*args,exact_spline_spline=True)
                self.assertEqual(link['direction_mode'],mode)
                self.assertEqual(len(direct.edges),1)
                rebound,_=make_face_pair_intersection(*args,exact_spline_spline=True,preserve_spline_spline=mode)
                self.assertEqual(rebound['section_topology'],link['section_topology'])
                graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
                with TemporaryDirectory() as loc:
                    file=Path(loc,'tile-boundary.fcad')
                    save_snapshot(file,graph.latest_solid,[],[],feature_graph=graph)
                    loaded=load_snapshot(file,include_feature_graph=True)[-1]
                    self.assertEqual(loaded.feature_step(sketch.id),graph.feature_step(sketch.id))
                    self.assertEqual([name for name,_ in loaded.results[sketch.id].linked_edges],
                                     [name for name,_ in direct.edges])
                    with ZipFile(file) as old:
                        files={name:old.read(name) for name in old.namelist()}
                    manifest=json.loads(files['manifest.json'])
                    self.assertEqual(manifest['version'],EXACT_SPLINE_SPLINE_SEAM_ARCHIVE)
                    manifest['version'] -= 1
                    files['manifest.json']=json.dumps(manifest)
                    with ZipFile(file,'w') as archive:
                        for name,data in files.items():
                            archive.writestr(name,data)
                    with self.assertRaisesRegex(ValueError,'native seam exact spline-pair archive'):
                        load_snapshot(file)
