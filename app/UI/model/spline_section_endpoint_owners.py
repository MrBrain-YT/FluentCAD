"""Finite directed endpoint witnesses for bounded exact spline intersections."""
import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Line

from UI.model.spline_section_boundary_identity import SPLINE_SECTION_BOUNDARY_IDENTITY,_uv_record
from UI.model.spline_section_outer_chamfer import (
    SPLINE_SECTION_OUTER_CHAMFER,spline_pair_outer_chamfers,
)


SPLINE_SECTION_ENDPOINT_OWNERS = 'spline_section_endpoint_owners'
SPLINE_SECTION_ENDPOINT_ARCHIVE = 839
SPLINE_SECTION_ENDPOINT_LOST = 'The linked spline section changed a directed endpoint boundary.'
_WITNESS_DISTANCE = 2.e-6
_AMBIGUITY_DISTANCE = 8.e-6


def _outer_slot(edge,face,trim,*,chamfer=False):
    adapt=BRepAdaptor_Curve2d(edge.wrapped,face.wrapped)
    if adapt.GetType()!=GeomAbs_Line:
        raise ValueError('The exact spline intersection needs identifiable native outer sides.')
    a,b=(adapt.Value(t).Coord() for t in (adapt.FirstParameter(),adapt.LastParameter()))
    slots=[index for index,bound in enumerate(trim) if max(abs(p[index//2]-bound) for p in (a,b))<=1.e-7]
    if not slots and chamfer and min(abs(x-y) for x,y in zip(a,b,strict=True))>1.e-7:
        return 4
    if len(slots)!=1:
        raise ValueError('The exact spline intersection needs identifiable native outer sides.')
    return slots[0]


def _edge_catalog(face,expected,*,chamfer=False):
    from UI.model.exact_spline_spline_section import _native_surface

    trim=tuple(BRepTools.UVBounds_s(face.wrapped))
    domain=tuple(_native_surface(face).Bounds())
    outer=[(_outer_slot(edge,face,trim,chamfer=chamfer),edge) for edge in face.outer_wire().edges()]
    if sorted(slot for slot,_ in outer)!=list(range(5 if chamfer else 4)):
        raise ValueError('The exact spline intersection needs four distinct native outer sides.')
    holes=[]
    for wire in face.inner_wires():
        members=[(_uv_record(domain,BRepAdaptor_Curve2d(edge.wrapped,face.wrapped)),edge)
                 for edge in wire.edges()]
        holes.append(sorted(members,key=lambda item:item[0]))
    holes.sort(key=lambda entries:[record for record,_ in entries])
    if [[record for record,_ in entries] for entries in holes]!=expected:
        raise ValueError('The native opening owners no longer match their saved UV catalog.')
    return outer+[([loop,index],edge) for loop,members in enumerate(holes)
                  for index,(_,edge) in enumerate(members)]


def _owner(witness,catalog):
    possible=[(slot,distance) for slot,edge in catalog
              if (distance:=edge.distance_to(witness))<=_AMBIGUITY_DISTANCE]
    if not possible:
        return None
    if len(possible)!=1 or possible[0][1]>_WITNESS_DISTANCE:
        raise ValueError('The exact spline section endpoint has no unique finite boundary owner.')
    return possible[0][0]


def _pair_edge_catalog(faces,link):
    expected=link.get(SPLINE_SECTION_BOUNDARY_IDENTITY,[[],[]])
    chamfers=link.get(SPLINE_SECTION_OUTER_CHAMFER)
    if chamfers is not None and spline_pair_outer_chamfers(*faces)!=chamfers:
        raise ValueError('The physical outer chamfer no longer matches the reviewed edge.')
    return [_edge_catalog(face,record,chamfer=kind is not None) for face,record,kind in
            zip(faces,expected,chamfers if chamfers is not None else (None,None),strict=True)]


def directed_spline_endpoint_owners(faces,link,geometry):
    """Match the start/end of each final directed chain to actual trimmed edges."""
    catalogs=_pair_edge_catalog(faces,link)
    branches=[]
    cursor=0
    for branch in link['section_topology']:
        if branch['closed']:
            raise ValueError('The bounded spline section must keep open directed curves.')
        stop=cursor+len(branch['types'])
        edges=geometry.edges[cursor:stop]
        if len(edges)!=stop-cursor:
            raise ValueError('The directed spline section lost a branch before review.')
        ends=[]
        for edge,t in ((edges[0][1],0.),(edges[-1][1],1.)):
            witness=cad.Vertex(*edge.position_at(t))
            owners=[_owner(witness,catalog) for catalog in catalogs]
            if owners==[None,None]:
                raise ValueError('The exact spline section endpoint has no native boundary owner.')
            ends.append(owners)
        branches.append(ends)
        cursor=stop
    if cursor!=len(geometry.edges):
        raise ValueError('The directed spline section has unrecorded branches.')
    return branches


def validate_spline_section_endpoint_owners(link):
    error='The exact spline section needs ordered finite endpoint owners.'
    expected=link.get(SPLINE_SECTION_BOUNDARY_IDENTITY)
    chamfers=link.get(SPLINE_SECTION_OUTER_CHAMFER)
    owners=link.get(SPLINE_SECTION_ENDPOINT_OWNERS)
    if ((expected is None and chamfers is None) or type(owners) is not list
            or len(owners)!=len(link['section_topology'])):
        raise ValueError(error)
    if expected is None:
        expected=[[],[]]
    sizes=tuple(5 if face is not None else 4 for face in chamfers) if chamfers is not None else (4,4)
    for branch in owners:
        if type(branch) is not list or len(branch)!=2:
            raise ValueError(error)
        for end in branch:
            if type(end) is not list or len(end)!=2 or end==[None,None]:
                raise ValueError(error)
            for record,slot,size in zip(expected,end,sizes,strict=True):
                if slot is None or type(slot) is int and 0<=slot<size:
                    continue
                if (type(slot) is not list or len(slot)!=2 or any(type(n) is not int or n<0 for n in slot)
                        or slot[0]>=len(record) or slot[1]>=len(record[slot[0]])):
                    raise ValueError(error)


def spline_endpoint_descriptions(link,branch):
    """Describe the stored physical start/end slots without locating new edges."""
    result=[]
    for owners in link[SPLINE_SECTION_ENDPOINT_OWNERS][branch-1]:
        labels=[]
        for operand,slot in enumerate(owners):
            if slot is None:
                continue
            if type(slot) is int:
                labels.append((operand,'outer',slot,0))
            else:
                loop,edge=slot
                kind=link[SPLINE_SECTION_BOUNDARY_IDENTITY][operand][loop][edge][0]
                labels.append((operand,kind,loop,edge))
        result.append(tuple(labels))
    return tuple(result)


def resolve_spline_endpoint_preview(graph,link,branch,geometry):
    """Resolve the same stored finite edge slots for the current review only."""
    from UI.model.project_to_surface import _resolve_section_face

    if not 1<=branch<=len(link['section_topology']):
        raise ValueError('Choose an active exact spline section branch.')
    faces=[]
    for name in ('source_face','target_face'):
        ref=link[name]
        feature=ref['feature_id']
        face,_=_resolve_section_face(ref,graph.results.get(feature),graph.body_names.get(feature))
        faces.append(face)
    catalogs=_pair_edge_catalog(faces,link)
    first=sum(len(row['types']) for row in link['section_topology'][:branch-1])
    last=first+len(link['section_topology'][branch-1]['types'])-1
    ends=(geometry.edges[first][1].position_at(0.),geometry.edges[last][1].position_at(1.))
    preview=[]
    for position,owners in zip(ends,link[SPLINE_SECTION_ENDPOINT_OWNERS][branch-1],strict=True):
        witness=cad.Vertex(*position)
        if [_owner(witness,catalog) for catalog in catalogs]!=owners:
            raise ValueError(SPLINE_SECTION_ENDPOINT_LOST)
        edges=[]
        for slot,catalog in zip(owners,catalogs,strict=True):
            if slot is not None:
                edge,=(edge for key,edge in catalog if key==slot)
                edges.append(edge)
        preview.append((position,tuple(edges)))
    return tuple(preview)
