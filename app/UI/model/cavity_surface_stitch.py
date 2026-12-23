"""Sew one closed exterior with strictly separated, enclosed cavity shells."""

from itertools import combinations,product
import math

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.BRep import BRep_Builder,BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid,BRepBuilderAPI_Sewing
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.GProp import GProp_GProps
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_COMPOUND,TopAbs_FACE,TopAbs_IN,TopAbs_OUT,TopAbs_SHELL
from OCP.TopoDS import TopoDS,TopoDS_Iterator,TopoDS_Shell
from OCP.gp import gp_Pnt

from UI.model.manifold_surface_stitch import (
    MAX_MANIFOLD_FACES,MAX_MANIFOLD_SOURCES,MIN_MANIFOLD_SOURCES,
    _MAX_EDGE_USES,_SEW_TOLERANCE,_copy_sources,_verify_face_map,_verify_oriented_edges,_verify_solid,
    _wire_cardinalities,manifold_source_faces,
)

CAVITY_STITCH_MODE = 'native_cavity_shells'
CAVITY_STITCH_ARCHIVE = 496
_MAX_SHELLS = 7
_CLEARANCE = 2.e-5
_ERROR = 'Cavity Stitch needs one closed exterior and strictly separated closed cavity shells.'


def _shell_items(shape):
    kind=shape.ShapeType()
    if kind==TopAbs_SHELL:
        yield TopoDS.Shell_s(shape)
    elif kind==TopAbs_FACE:
        # A closed periodic face can form the whole shell by itself.
        builder=BRep_Builder()
        shell=TopoDS_Shell()
        builder.MakeShell(shell)
        builder.Add(shell,TopoDS.Face_s(shape))
        yield shell
    elif kind==TopAbs_COMPOUND:
        iterator=TopoDS_Iterator(shape)
        while iterator.More():
            child=iterator.Value()
            if child.ShapeType() not in (TopAbs_SHELL,TopAbs_FACE):
                raise ValueError(_ERROR)
            yield from _shell_items(child)
            iterator.Next()
    else:
        raise ValueError(_ERROR)


def _individual_solid(shell):
    wrapped=cad.Shell(shell)
    faces=tuple(wrapped.faces())
    _verify_oriented_edges(faces)
    if not BRep_Tool.IsClosed_s(shell):
        raise ValueError(_ERROR)
    shell.Closed(True)
    maker=BRepBuilderAPI_MakeSolid(shell)
    if not maker.IsDone():
        raise ValueError(_ERROR)
    result=maker.Solid()
    if not BRepLib.OrientClosedSolid_s(result):
        raise ValueError(_ERROR)
    solid=cad.Solid(result)
    _verify_solid(solid)
    return solid


def _classify(solid,point):
    return BRepClass3d_SolidClassifier(solid.wrapped,gp_Pnt(*tuple(point)),_SEW_TOLERANCE).State()


def _boundary_point(solid):
    vertices=solid.vertices()
    if not vertices:
        raise ValueError(_ERROR)
    return vertices[0].center()


def _volume(solid):
    props=GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped,props,True,False,False)
    volume=props.Mass()
    if not math.isfinite(volume) or volume<=1.e-9:
        raise ValueError('The selected cavity shells do not leave one positive material volume.')
    return volume


def _choose_exterior(solids):
    for first,second in combinations(solids,2):
        gap=first.shells()[0].distance_to(second.shells()[0])
        if not math.isfinite(gap) or gap<=_CLEARANCE:
            raise ValueError('Cavity shells touch, cross or have insufficient clearance.')
    # Every shell has one connected boundary and all boundaries are mutually
    # disjoint. A boundary point therefore determines whole-shell inclusion.
    points=tuple(_boundary_point(solid) for solid in solids)
    contains=[]
    for i,container in enumerate(solids):
        group=set()
        for j,point in enumerate(points):
            if i==j:
                continue
            state=_classify(container,point)
            if state not in (TopAbs_IN,TopAbs_OUT):
                raise ValueError('Cavity shell containment is ambiguous.')
            if state==TopAbs_IN:
                group.add(j)
        contains.append(group)
    candidates=[i for i,children in enumerate(contains) if len(children)==len(solids)-1]
    if len(candidates)!=1:
        raise ValueError('Select one exterior shell containing every cavity shell.')
    exterior,=candidates
    if any(children for i,children in enumerate(contains) if i!=exterior):
        raise ValueError('A cavity cannot contain another selected cavity or disconnected material island.')
    return solids[exterior],tuple(solid for i,solid in enumerate(solids) if i!=exterior)


def _candidate_interior_points(solid):
    bounds=solid.bounding_box(optimal=True)
    lo,hi=bounds.min,bounds.max
    yield solid.center()
    for fractions in product((.25,.5,.75),repeat=3):
        yield cad.Vector(*(a+(b-a)*f for a,b,f in zip(lo,hi,fractions,strict=True)))
    # A narrow region can miss the grid. Probe the material side of
    # several actual finite faces; the solid classifier decides membership.
    span=min(bounds.size)
    offset=min(.02*span,.02)
    if offset<=8.*_SEW_TOLERANCE:
        return
    for face in solid.faces():
        for u,v in ((.25,.45),(.5,.5),(.7,.65)):
            try:
                point=face.position_at(u,v)
                normal=face.normal_at(u,v)
            except (ValueError,RuntimeError,Standard_Failure):
                continue
            if face.distance_to(cad.Vertex(*point))<=_CLEARANCE:
                for scale in (1.,.2,.04):
                    yield point-normal*(offset*scale)


def _verify_cavity_result(result, exterior,cavities,copied,sewing):
    if (not BRepCheck_Analyzer(result.wrapped,True,False,True).IsValid()
            or len(result.shells())!=len(cavities)+1 or any(not shell.wrapped.Closed() for shell in result.shells())):
        raise ValueError(_ERROR)
    _verify_face_map(sewing,copied,tuple(result.faces()))
    for shell in result.shells():
        _verify_oriented_edges(tuple(shell.faces()))
    expected=_volume(exterior)-math.fsum(_volume(cavity) for cavity in cavities)
    if expected<=1.e-9 or not math.isclose(_volume(result),expected,rel_tol=3.e-8,abs_tol=1.e-8):
        raise ValueError('The selected cavity shells do not leave one positive material volume.')
    analyzer=BOPAlgo_ArgumentAnalyzer()
    analyzer.SetShape1(result.wrapped)
    analyzer.SelfInterMode=True
    analyzer.StopOnFirstFaulty=True
    analyzer.SetUseOBB(True)
    analyzer.SetRunParallel(False)
    analyzer.Perform()
    if analyzer.HasFaulty():
        raise ValueError(_ERROR)
    for cavity in cavities:
        witness=next((point for point in _candidate_interior_points(cavity)
                      if _classify(cavity,point)==TopAbs_IN),None)
        if witness is None or _classify(result,witness)!=TopAbs_OUT:
            raise ValueError('A stitched cavity could not be verified as empty.')
    material=next((point for point in _candidate_interior_points(exterior)
                   if _classify(exterior,point)==TopAbs_IN and all(_classify(cavity,point)==TopAbs_OUT for cavity in cavities)),None)
    if material is None or _classify(result,material)!=TopAbs_IN:
        raise ValueError('A stitched material region could not be verified.')


def _sew_verified_shell_collection(surfaces):
    if not MIN_MANIFOLD_SOURCES<=len(surfaces)<=MAX_MANIFOLD_SOURCES:
        raise ValueError('Closed shell collection needs 2 to 24 distinct native surface bodies.')
    collections=tuple(manifold_source_faces(surface) for surface in surfaces)
    faces=tuple(face for group in collections for face in group)
    if (len(faces)>MAX_MANIFOLD_FACES or len(set(faces))!=len(faces)
            or sum(count for face in faces for count,_ in _wire_cardinalities(face.wrapped))>_MAX_EDGE_USES):
        raise ValueError('Select distinct surfaces within the closed Stitch topology limits.')
    sewing=BRepBuilderAPI_Sewing(_SEW_TOLERANCE,True,True,False,False)
    sewing.SetLocalTolerancesMode(False)
    sewing.SetMinTolerance(_SEW_TOLERANCE)
    sewing.SetMaxTolerance(_SEW_TOLERANCE)
    copied=_copy_sources(faces,sewing)
    sewing.Perform()
    sewn=sewing.SewedShape()
    if sewn.IsNull() or sewing.NbFreeEdges() or sewing.NbMultipleEdges() or sewing.NbDeletedFaces():
        raise ValueError(_ERROR)
    shells=tuple(_shell_items(sewn))
    return sewing,copied,shells,tuple(len(group) for group in collections)


def stitch_native_cavity_solid(surfaces):
    if not MIN_MANIFOLD_SOURCES<=len(surfaces)<=MAX_MANIFOLD_SOURCES:
        raise ValueError('Cavity Stitch requires 2 to 24 distinct native surface bodies.')
    try:
        sewing,copied,shells,_=_sew_verified_shell_collection(surfaces)
        if not 2<=len(shells)<=_MAX_SHELLS:
            raise ValueError('Cavity Stitch needs an exterior shell and one to six enclosed cavities.')
        solids=tuple(_individual_solid(shell) for shell in shells)
        exterior,cavities=_choose_exterior(solids)
        builder=BRepBuilderAPI_MakeSolid(exterior.shells()[0].wrapped)
        for cavity in cavities:
            builder.Add(TopoDS.Shell_s(cavity.shells()[0].wrapped.Reversed()))
        if not builder.IsDone():
            raise ValueError(_ERROR)
        result=cad.Solid(builder.Solid())
        _verify_cavity_result(result,exterior,cavities,copied,sewing)
        return result
    except Standard_Failure as error:
        raise ValueError(_ERROR) from error
