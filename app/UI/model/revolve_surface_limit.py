"""Finite associative surface stop for a revolution; native solid partition."""
from collections import defaultdict
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BOPAlgo import BOPAlgo_Splitter
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS

REVOLVE_SURFACE_LIMIT_ARCHIVE=358
REVOLVE_SHELL_LIMIT_ARCHIVE=392
REVOLVE_SHELL_LIMIT='surface_shell'
REVOLVE_PAIRED_LIMIT_ARCHIVE = 523


def surface_limit_id(selection):
    if (not isinstance(selection,dict) or set(selection)!={'kind','feature_id'}
            or selection['kind'] not in ('surface',REVOLVE_SHELL_LIMIT) or not isinstance(selection['feature_id'],str)
            or not 1<=len(selection['feature_id'])<=128):
        raise ValueError('Choose a single earlier named stopping surface.')
    return selection['feature_id']


def revolve_surface_limit_used(args):
    selection=args.get('target')
    if isinstance(selection,dict) and selection.get('kind')=='surface':
        surface_limit_id(selection)
        return True
    return False


def revolve_shell_limit_used(args):
    selection=args.get('target')
    if isinstance(selection,dict) and selection.get('kind')==REVOLVE_SHELL_LIMIT:
        surface_limit_id(selection)
        return True
    return False


def paired_revolve_limit_ids(args):
    if 'opposite_target' not in args:
        return None
    if ('second_angle' in args or 'component_revolve_scope' in args
            or args.get('full_revolution', False) is not False
            or type(args.get('reverse', False)) is not bool):
        raise ValueError('Two finite Revolve stops require an unscoped partial revolution without numeric angles.')
    first = surface_limit_id(args.get('target'))
    opposite = surface_limit_id(args['opposite_target'])
    if first == opposite:
        raise ValueError('Choose two different finite stopping surfaces for the two Revolve sides.')
    return first, opposite


def paired_revolve_limits_used(args):
    return paired_revolve_limit_ids(args) is not None


def exact_revolve_shell(surface):
    """Certify one connected finite, exact manifold open shell."""
    from UI.model.surface_body import SewnSurfaceBody
    if not isinstance(surface,SewnSurfaceBody):
        raise ValueError('Choose an exact named stitched stopping shell.')
    shell=surface.shell
    if (not isinstance(shell,cad.Shell) or not shell.is_valid or shell.wrapped.Closed()
            or surface.seam_gap_mm not in (0.,None) or surface.geometric_bound_mm not in (0.,None)
            or surface.kernel_tolerance_mm not in (None,0.,1.e-7)):
        raise ValueError('The stopping shell must be exact and open, without tolerant gaps.')
    faces=tuple(shell.faces())
    if not 2<=len(faces)<=16:
        raise ValueError('Use one connected stopping shell with two to sixteen finite faces.')
    owners=defaultdict(list)
    for i,face in enumerate(faces):
        if not face.is_valid or not math.isfinite(face.area) or face.area<=1.e-7:
            raise ValueError('The stopping shell has a degenerate member face.')
        for edge in face.edges():
            owners[edge].append(i)
            if BRep_Tool.IsClosed_s(edge.wrapped,face.wrapped):
                owners[edge].append(i)
    free={edge for edge,visits in owners.items() if len(visits)==1}
    if not free or free!=set(surface.free_edges) or any(len(visits)>2 for visits in owners.values()):
        raise ValueError('The stopping shell has an unreviewed free edge or nonmanifold seam.')
    neighbors=[set() for _ in faces]
    for visits in owners.values():
        if len(visits)==2:
            a,b=visits
            neighbors[a].add(b)
            neighbors[b].add(a)
    reached,queue={0},[0]
    while queue:
        for i in neighbors[queue.pop()]-reached:
            reached.add(i)
            queue.append(i)
    if len(reached)!=len(faces):
        raise ValueError('The stopping faces are not one connected native shell.')
    return shell


def same_visible_revolve_frontier(stock, native, in_front, behind):
    """Only an exact shared boundary can override a near stock mesh hit.

    Extracted faces and solid display actors may have different triangulations
    on the same support. Reconcile only a small ray interval around those hits;
    a distinct solid face remains an occluder even within that interval.
    """
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
    from UI.model.surface_body import SewnSurfaceBody, SurfaceBody

    if (stock is None or not isinstance(native, (SurfaceBody, SewnSurfaceBody))
            or not all(math.isfinite(value) for value in (*in_front, *behind))):
        return False
    a, b = cad.Vector(in_front), cad.Vector(behind)
    span = (b - a).length
    if not 1.e-7 < span <= .025:
        return False
    ray = gp_Lin(gp_Pnt(*a), gp_Dir(*(b - a)))
    target = native.face if isinstance(native, SurfaceBody) else native.shell

    def first(shape, estimate):
        intersector = IntCurvesFace_ShapeIntersector()
        intersector.Load(shape.wrapped, 1.e-7)
        intersector.Perform(ray, -.025, span + .025)
        if not intersector.IsDone() or not intersector.NbPnt():
            return None
        hit = min(intersector.WParameter(i) for i in range(1, intersector.NbPnt() + 1))
        return hit if abs(hit - estimate) <= .025 else None

    try:
        solid_hit = first(stock, 0.)
        native_hit = first(target, span)
    except Standard_Failure:
        return False
    return solid_hit is not None and native_hit is not None and abs(solid_hit - native_hit) <= 2.e-7


@dataclass(frozen=True)
class _FiniteRevolveSpan:
    solid: cad.Solid
    caps: tuple[cad.Face, ...]


def revolve_to_finite_surface(profile, axis, surface, reverse):
    return _finite_revolve_span(profile, axis, surface, reverse).solid


def _finite_revolve_span(profile, axis, surface, reverse):
    """Keep the uniquely connected first sector of a finite split revolution.

    A finite surface must actually separate the whole profile sweep: an
    intersecting fragment, tangent contact or incomplete coverage is not a
    stop. The original source surface and profile remain unchanged.
    """
    from UI.model.solid_operations import _intersection_area,_revolution_profile_radial
    from UI.model.surface_body import SurfaceBody

    is_shell=not isinstance(surface,SurfaceBody)
    target=exact_revolve_shell(surface) if is_shell else surface.face
    profile_copy=BRepBuilderAPI_Copy(profile.wrapped,True,False)
    target_copy=BRepBuilderAPI_Copy(target.wrapped,True,False)
    if not profile_copy.IsDone() or not target_copy.IsDone():
        raise ValueError('Could not copy the finite stopping surface or starting profile.')
    profile=cad.Face(TopoDS.Face_s(profile_copy.Shape()))
    face=cad.Shell(TopoDS.Shell_s(target_copy.Shape())) if is_shell else cad.Face(TopoDS.Face_s(target_copy.Shape()))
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
        return _FiniteRevolveSpan(tool, tuple(caps))
    except Standard_Failure as error:
        raise ValueError('OpenCascade could not resolve the finite revolution stop.') from error


def revolve_between_finite_surfaces(profile, axis, forward, backward, reverse=False):
    """Certify two independently stopped spans meeting only at the start."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Fuse
    from UI.model.solid_sweep_translation import _native_boolean
    from UI.model.surface_body import SewnSurfaceBody, SurfaceBody

    valid = (SurfaceBody, SewnSurfaceBody)
    if type(reverse) is not bool or not isinstance(forward, valid) or not isinstance(backward, valid):
        raise ValueError('Choose two different finite stopping surfaces for the two Revolve sides.')
    a = forward.face if isinstance(forward, SurfaceBody) else forward.shell
    b = backward.face if isinstance(backward, SurfaceBody) else backward.shell
    if a.is_same(b):
        raise ValueError('Choose two different finite stopping surfaces for the two Revolve sides.')
    left = _finite_revolve_span(profile, axis, forward, reverse)
    right = _finite_revolve_span(profile, axis, backward, not reverse)
    try:
        # Distinct stop entries may still produce the same or crossing cut
        # frontier. Do not silently form a closed or overlapping revolution.
        if any(f.distance_to(g) <= 1.e-7 for f in left.caps for g in right.caps):
            raise ValueError('The two finite Revolve end caps meet or cross.')
        expected_volume = left.solid.volume+right.solid.volume
        shared = _native_boolean(left.solid, (right.solid,), BRepAlgoAPI_Common)
        if any(solid.volume > 1.e-8 for solid in shared.solids()):
            raise ValueError('The two finite Revolve sides overlap.')
        total = _native_boolean(left.solid, (right.solid,), BRepAlgoAPI_Fuse)
    except Standard_Failure as error:
        raise ValueError('Could not verify the two exact finite Revolve sides.') from error
    solids = tuple(total.solids())
    if (len(solids) != 1 or not solids[0].is_valid
            or not math.isclose(solids[0].volume, expected_volume, rel_tol=2.e-7, abs_tol=1.e-7)):
        raise ValueError('The two finite Revolve sides must join through the complete starting profile.')
    exterior = tuple(solids[0].faces())
    for original_cap in (*left.caps, *right.caps):
        # Both authored stops, including every member of a shell cap, must
        # survive in the exterior; a successful fuse alone is insufficient.
        area = sum(member.area for face in exterior
                   for member in _native_boolean(original_cap, (face,), BRepAlgoAPI_Common).faces())
        if not math.isclose(area, original_cap.area, rel_tol=2.e-7, abs_tol=1.e-7):
            raise ValueError('The combined Revolve lost part of an exact finite stop.')
    return solids[0]
