"""Finite associative surface stop for a revolution; native solid partition."""
import math

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_Splitter
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS

REVOLVE_SURFACE_LIMIT_ARCHIVE=358


def surface_limit_id(selection):
    if (not isinstance(selection,dict) or set(selection)!={'kind','feature_id'}
            or selection['kind']!='surface' or not isinstance(selection['feature_id'],str)
            or not 1<=len(selection['feature_id'])<=128):
        raise ValueError('Choose a single earlier named stopping surface.')
    return selection['feature_id']


def revolve_surface_limit_used(args):
    selection=args.get('target')
    if isinstance(selection,dict) and selection.get('kind')=='surface':
        surface_limit_id(selection)
        return True
    return False


def revolve_to_finite_surface(profile,axis,surface,reverse):
    """Keep the uniquely connected first sector of a finite split revolution.

    A finite surface must actually separate the whole profile sweep: an
    intersecting fragment, tangent contact or incomplete coverage is not a
    stop. The original source surface and profile remain unchanged.
    """
    from UI.model.solid_operations import _intersection_area,_revolution_profile_radial
    from UI.model.surface_body import SurfaceBody

    if not isinstance(surface,SurfaceBody):
        raise ValueError('Choose a single earlier named stopping surface.')
    profile_copy=BRepBuilderAPI_Copy(profile.wrapped,True,False)
    target_copy=BRepBuilderAPI_Copy(surface.face.wrapped,True,False)
    if not profile_copy.IsDone() or not target_copy.IsDone():
        raise ValueError('Could not copy the finite stopping surface or starting profile.')
    profile=cad.Face(TopoDS.Face_s(profile_copy.Shape()))
    face=cad.Face(TopoDS.Face_s(target_copy.Shape()))
    if not face.is_valid or not math.isfinite(face.area) or face.area<=1.e-7:
        raise ValueError('The selected stopping surface is unavailable or invalid.')
    normal=profile.normal_at()
    if (abs(normal.dot(axis.direction))>1.e-8
            or abs((profile.center()-axis.position).dot(normal))>1.e-6):
        raise ValueError('The profile plane must contain the rotation axis. Try Project Axis.')
    _revolution_profile_radial(profile,axis)
    tolerance=max(1.e-7,profile.area*1.e-6)
    if profile.distance_to(face)<=1.e-7:
        raise ValueError('The stopping surface must start clear of the entire profile.')
    # The small open gap provides distinct starting and trailing caps;
    # reject a stop in the gap rather than guess a wraparound sector.
    angle=-359.99 if reverse else 359.99
    wedge=cad.revolve(profile,axis=axis,revolution_arc=angle)
    if not wedge.is_valid or len(wedge.solids())!=1:
        raise ValueError('The full profile sweep is not one valid solid.')
    trailing=profile.rotate(axis,angle)
    if trailing.distance_to(face)<=1.e-7:
        raise ValueError('The stopping surface touches the trailing sweep cap.')
    try:
        stock_copy=BRepBuilderAPI_Copy(wedge.wrapped,True,False)
        face_copy=BRepBuilderAPI_Copy(face.wrapped,True,False)
        if not stock_copy.IsDone() or not face_copy.IsDone():
            raise ValueError('Could not copy the finite stopping surface.')
        splitter=BOPAlgo_Splitter()
        splitter.SetNonDestructive(True)
        splitter.AddArgument(stock_copy.Shape())
        splitter.AddTool(face_copy.Shape())
        splitter.Perform()
        if splitter.HasErrors() or splitter.Shape().IsNull():
            raise ValueError('Could not partition the revolution with the finite surface.')
        pieces=list(cad.Compound(splitter.Shape()).solids())
        if not 2<=len(pieces)<=16 or any(not item.is_valid or item.volume<=1.e-8 for item in pieces):
            raise ValueError('The finite stopping surface must fully separate the revolved profile.')
        if not math.isclose(sum(piece.volume for piece in pieces),wedge.volume,rel_tol=2.e-7,abs_tol=1.e-7):
            raise ValueError('The finite surface split did not conserve the original sweep volume.')
        starting=[piece for piece in pieces if _intersection_area(profile,piece)>=profile.area-tolerance]
        if len(starting)!=1:
            raise ValueError('The stopping surface must leave one connected revolution at the profile.')
        tool=starting[0]
        if _intersection_area(trailing,tool)>tolerance:
            raise ValueError('The stopping surface must fully stop the profile in the sweep direction.')
        # Only interfaces shared with another partition cell can be cut
        # caps. Verify the complete interface on the actual trimmed tool,
        # not its infinite mathematical support.
        caps=[]
        for item in tool.faces():
            mates=[other for piece in pieces if not piece.is_same(tool) for other in piece.faces()
                   if item.is_same(other)]
            if mates:
                overlap=_intersection_area(item,face)
                if abs(item.area-overlap)>max(1.e-7,item.area*1.e-6):
                    raise ValueError('The stopping surface must cover the entire revolved end.')
                caps.append(item)
        if not caps:
            raise ValueError('The finite stopping surface did not produce a verified cut interface.')
        return tool
    except Standard_Failure as error:
        raise ValueError('OpenCascade could not resolve the finite revolution stop.') from error
