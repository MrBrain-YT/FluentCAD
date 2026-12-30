"""One directed closed freeform section pinned to its original periodic seam.

The native revolution/plane crossing is a kernel-verified spatial spline,
not an analytic ellipse/circle. A complete monotone meridian law for all
angles proves a single transverse loop. An exact native seam certificate
pins its one physical periodic anchor and excludes unrelated trim contacts.
"""
from copy import deepcopy
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.exact_revolution_plane_section import _surface,_unique_meridian
from UI.model.generated_isocurve_support import _generator_spans
from UI.model.geometry_references import GeometryReferenceBatch
from UI.model.native_section_owner_references import reference_kind,pin_edge,donor_index
from UI.model.parallel_sweep_native import _convert_edge,certify_monotone_projection

TRACKED_CLOSED_REVOLUTION_SECTION='section_face_pair_tracked_closed_revolution'
TRACKED_CLOSED_REVOLUTION_ARCHIVE=895
CLOSED_REVOLUTION_ANCHOR='closed_revolution_seam_anchor'
CLOSED_REVOLUTION_LOST='Restore the original closed revolution crossing and its single periodic seam.'
_MARGIN=8.e-6
_TOL=2.e-6
_TOPOLOGY=[{'closed':True,'types':['BSPLINE']}]


def _finite_faces(first,second):
    if {first.geom_type,second.geom_type}!={cad.GeomType.REVOLUTION,cad.GeomType.PLANE}:
        return False
    wall,plate=(first,second) if first.geom_type==cad.GeomType.REVOLUTION else (second,first)
    return (not wall.inner_wires() and not plate.inner_wires() and len(wall.edges())==3 and len(plate.edges())==4
            and all(edge.geom_type==cad.GeomType.LINE for edge in plate.edges()))


def closed_revolution_scope(first,second,pieces):
    return (_finite_faces(first,second) and len(pieces)==1 and pieces[0].is_closed
            and pieces[0].geom_type==cad.GeomType.BSPLINE)


def validate_closed_revolution_link(link):
    refs=link.get('source_face'),link.get('target_face')
    if (any(not isinstance(ref,dict) or ref.get('kind')!='face' or ref.get('version')!=3
            or ref.get('body_frame') is not True or ref.get('track_survivors') is not False
            or not isinstance(ref.get('feature_id'),str) or not isinstance(ref.get('body_id'),str) for ref in refs)
            or {reference_kind(ref) for ref in refs}!={'REVOLUTION','PLANE'}
            or link.get('section_topology')!=_TOPOLOGY):
        raise ValueError(CLOSED_REVOLUTION_LOST)
    anchor=link.get(CLOSED_REVOLUTION_ANCHOR)
    if type(anchor) is not dict or set(anchor)!={'operand','edge'} or type(anchor['operand']) is not int:
        raise ValueError(CLOSED_REVOLUTION_LOST)
    operand,edge=anchor['operand'],anchor['edge']
    if (operand not in (0,1) or reference_kind(refs[operand])!='REVOLUTION'
            or not isinstance(edge,dict) or edge.get('kind')!='edge' or edge.get('track_survivors') is not False
            or edge.get('version')!=3 or edge.get('body_frame') is not True or not isinstance(edge.get('local'),dict)
            or edge.get('body_id')!=refs[operand]['body_id'] or edge.get('feature_id')!=refs[operand]['feature_id']
            or reference_kind(edge) not in ('LINE','BEZIER','BSPLINE')):
        raise ValueError(CLOSED_REVOLUTION_LOST)


def _whole_revolution_proof(wall,plate):
    support,bounds=_surface(wall)
    if abs(bounds[0][1]-bounds[0][0]-math.tau)>1.e-8:
        raise ValueError(CLOSED_REVOLUTION_LOST)
    frame,increasing=_unique_meridian(support,bounds)
    spans=_generator_spans(support,bounds,1)
    native_plane=BRepAdaptor_Surface(plate.wrapped,True).Plane()
    origin=cad.Vector(native_plane.Location().Coord())
    normal=cad.Vector(native_plane.Axis().Direction().Coord())
    axial=normal.dot(frame.axis)
    if axial<0.:normal=-normal;axial=-axial
    transverse=(normal-frame.axis*axial).length
    if not 1.e-8<transverse<1.-1.e-8 or not axial>1.e-8:
        # Axis-normal circles remain their independent existing analytic mode.
        raise ValueError(CLOSED_REVOLUTION_LOST)
    # For every angle theta, signed plane height derivative is a convex
    # combination of the two extremal meridian projections. Proving both
    # strictly advance establishes one unique root at every angle.
    sign=1. if increasing else -1.
    for radial_sign in (-1.,1.):
        certify_monotone_projection(spans,frame.origin,sign*(frame.axis*axial+frame.radial*(radial_sign*transverse)))
    first,last=spans[0].poles[0],spans[-1].poles[-1]
    low,high=(first,last) if increasing else (last,first)
    def band(point):
        axial_point=frame.origin+frame.axis*frame.station(point)
        center=(axial_point-origin).dot(normal)
        radius=(point-axial_point).length
        return center-transverse*radius,center+transverse*radius
    if not band(low)[1] < -_MARGIN or not band(high)[0] > _MARGIN:
        raise ValueError(CLOSED_REVOLUTION_LOST)
    return origin,normal


def _unique_seam(wall,origin,normal):
    seams=tuple(edge for edge in wall.edges() if BRep_Tool.IsClosed_s(edge.wrapped,wall.wrapped)
                and not BRep_Tool.Degenerated_s(edge.wrapped))
    if len(seams)!=1:
        raise ValueError(CLOSED_REVOLUTION_LOST)
    seam=seams[0]
    if not seam.is_valid or seam.is_closed or len(seam.vertices())!=2:
        raise ValueError(CLOSED_REVOLUTION_LOST)
    physical=tuple(edge for edge in wall.edges() if not edge.is_same(seam))
    if len(physical)!=2 or any(edge.geom_type!=cad.GeomType.CIRCLE or not edge.is_closed for edge in physical):
        raise ValueError(CLOSED_REVOLUTION_LOST)
    spans=_convert_edge(seam)
    a,b=((point-origin).dot(normal) for point in (spans[0].poles[0],spans[-1].poles[-1]))
    if not min(a,b)<-_MARGIN or not max(a,b)>_MARGIN:
        raise ValueError(CLOSED_REVOLUTION_LOST)
    certify_monotone_projection(spans,origin,normal if b>a else -normal)
    return seam,physical


def _verify_edge(edge,first,second,seam,physical,origin,normal):
    if (not edge.is_valid or not edge.is_closed or len(edge.vertices())!=1
            or not math.isfinite(edge.length) or edge.length<=_MARGIN
            or not math.isfinite(tol:=BRep_Tool.Tolerance_s(edge.wrapped)) or not 0.<=tol<=5.1e-6):
        raise ValueError(CLOSED_REVOLUTION_LOST)
    a,b=edge.position_at(0.),edge.position_at(1.)
    if ((a-b).length>_TOL or abs((a-origin).dot(normal))>_TOL
            or any(cad.Vertex(*tuple(point)).distance_to(seam)>_TOL for point in (a,b))
            or any((a-vertex.center()).length<=_MARGIN for vertex in seam.vertices())
            or edge.tangent_at(0.).dot(edge.tangent_at(1.))<1.-1.e-6):
        raise ValueError(CLOSED_REVOLUTION_LOST)
    # Every physical trim stays separated from the actual native crossing.
    # Ends are a single seam anchor, not two physical endpoints.
    for boundary in physical:
        distance=edge.distance_to(boundary)
        if not math.isfinite(distance) or distance<=_MARGIN:
            raise ValueError(CLOSED_REVOLUTION_LOST)
    # Respect the exact operand order at the anchor as well as interior
    # stations. A reversed but geometrically coincident loop is not accepted.
    for station in (0.,.17,.43,.69,.93,1.):
        point=edge.position_at(station)
        crossing=first.normal_at(point).cross(second.normal_at(point))
        if crossing.length<=1.e-6 or crossing.normalized().dot(edge.tangent_at(station))<1.-5.e-5:
            raise ValueError(CLOSED_REVOLUTION_LOST)
    return a


def _anchor(link,pieces,operands,*,creating):
    if len(operands)!=2 or not closed_revolution_scope(*(item.face for item in operands),pieces):
        raise ValueError(CLOSED_REVOLUTION_LOST)
    first,second=(item.face for item in operands)
    index=0 if first.geom_type==cad.GeomType.REVOLUTION else 1
    wall,plate=(operands[index].face,operands[1-index].face)
    origin,normal=_whole_revolution_proof(wall,plate)
    seam,physical=_unique_seam(wall,origin,normal)
    edge=pieces[0]
    point=_verify_edge(edge,first,second,seam,(*physical,*tuple(plate.edges())),origin,normal)
    source=operands[index];lookup=GeometryReferenceBatch(source.body)
    if creating:
        anchor={'operand':index,'edge':pin_edge(seam,source.reference,source.body,source.body_names,lookup=lookup)}
        draft={**link,'direction_mode':TRACKED_CLOSED_REVOLUTION_SECTION,'section_topology':deepcopy(_TOPOLOGY),CLOSED_REVOLUTION_ANCHOR:anchor}
        validate_closed_revolution_link(draft)
        link.update(direction_mode=TRACKED_CLOSED_REVOLUTION_SECTION,section_topology=draft['section_topology'],closed_revolution_seam_anchor=anchor)
    else:
        validate_closed_revolution_link(link)
        anchor=link[CLOSED_REVOLUTION_ANCHOR]
        if anchor['operand']!=index:
            raise ValueError(CLOSED_REVOLUTION_LOST)
        resolved=lookup.entities('edge')[donor_index(anchor['edge'],source.body,source.body_names,lookup=lookup)]
        if not resolved.is_same(seam):
            raise ValueError(CLOSED_REVOLUTION_LOST)
    return edge,point,seam


def tracked_closed_revolution_geometry(link,pieces,operands,*,creating):
    from UI.model.sketch_links import LinkedSketchGeometry
    edge,_,_=_anchor(link,pieces,operands,creating=creating)
    return LinkedSketchGeometry(((f"{link['id']}:section:1:1",edge),),(),spatial=True,closed_revolution_section=True)


def resolve_closed_revolution_preview(graph,link,geometry):
    """One actual seam witness, never fake start/end rows for a closed curve."""
    from UI.model.project_to_surface import _resolve_section_face
    from UI.model.tracked_generic_trim_sections import SectionOperand
    validate_closed_revolution_link(link)
    operands=[]
    for name in ('source_face','target_face'):
        ref=link[name];feature=ref['feature_id']
        shape,names=graph.results.get(feature),graph.body_names.get(feature)
        if shape is None or names is None or graph.link_issues.get(feature):
            raise ValueError(CLOSED_REVOLUTION_LOST)
        face,_=_resolve_section_face(ref,shape,names)
        operands.append(SectionOperand(ref,shape,names,face))
    pieces=tuple(edge for _,edge in geometry.edges)
    if len(pieces)!=1 or geometry.edges[0][0]!=f"{link['id']}:section:1:1":
        raise ValueError(CLOSED_REVOLUTION_LOST)
    _,point,seam=_anchor(link,pieces,operands,creating=False)
    return point,seam
