"""Remove one inner wire from a copy of the exact native support face."""
import math

import build123d as cad
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.TopLoc import TopLoc_Location
from OCP.TopAbs import TopAbs_FORWARD, TopAbs_WIRE
from OCP.TopoDS import TopoDS, TopoDS_Iterator

from UI.model.surface_body import SurfaceBody, UNTRIM_KIND

NATIVE_UNTRIM = 'native_internal_loop'
_SAMPLE = (0., .19, .37, .5, .63, .81, 1.)
_LIMIT = 48
_TOL = 1.e-7


def _wire_signature(wire):
    return [{'kind': edge.geom_type.name, 'length': float(edge.length),
             'samples': [list(edge.position_at(t)) for t in _SAMPLE]} for edge in wire.edges()]


def _signature_valid(signature):
    return (isinstance(signature, list) and 1 <= len(signature) <= _LIMIT
            and all(isinstance(edge, dict) and set(edge) == {'kind', 'length', 'samples'}
                    and isinstance(edge['kind'], str) and edge['kind'] in cad.GeomType.__members__
                    and type(edge['length']) in (int, float) and math.isfinite(edge['length'])
                    and edge['length'] > _TOL
                    and isinstance(edge['samples'], list) and len(edge['samples']) == len(_SAMPLE)
                    and all(isinstance(p, list) and len(p) == 3
                            and all(type(x) in (float, int) and math.isfinite(x) for x in p)
                            for p in edge['samples']) for edge in signature))


def _same_signature(first, second):
    if len(first) != len(second):
        return False

    def same(a, b):
        if a['kind'] != b['kind'] or not math.isclose(a['length'], b['length'], rel_tol=1.e-9, abs_tol=_TOL):
            return False
        return any(all(math.dist(p, q) <= _TOL for p, q in zip(a['samples'], order, strict=True))
                   for order in (b['samples'], b['samples'][::-1]))

    groups = [{i for i, b in enumerate(second) if same(a, b)} for a in first]
    return all(len(g) == 1 for g in groups) and len(set.union(*groups)) == len(first)


def native_untrim_choices(source):
    if not isinstance(source, SurfaceBody):
        raise ValueError('Choose a valid surface with a closed internal boundary.')
    face = source.face
    if not face.is_valid or not face.outer_wire().is_closed:
        raise ValueError('Choose a valid surface with a closed internal boundary.')
    holes = tuple(face.inner_wires())
    if not 1 <= len(holes) <= _LIMIT or any(not wire.is_closed for wire in holes):
        raise ValueError('Choose a valid surface with a closed internal boundary.')
    choices = [(signature, wire) for wire in holes if 1 <= len(wire.edges()) <= _LIMIT
               and _signature_valid(signature := _wire_signature(wire))]
    return [(signature, wire) for signature, wire in choices
            if sum(_same_signature(signature, other) for other, _wire in choices) == 1]


def _wires(face, cumulative):
    iterator = TopoDS_Iterator(face, cumulative, cumulative)
    result = []
    while iterator.More():
        if iterator.Value().ShapeType() != TopAbs_WIRE:
            raise ValueError('The selected trim cannot be removed without changing other boundaries.')
        result.append(TopoDS.Wire_s(iterator.Value()))
        iterator.Next()
    return tuple(result)


NATIVE_MULTI_UNTRIM='native_internal_loops'
NATIVE_MULTI_UNTRIM_ARCHIVE=399


def untrim_native_loops(source,signatures):
    """Remove only reviewed inner wires in one native topology reconstruction."""
    from UI.model.split_face_review import native_face_area

    if (not isinstance(signatures,(tuple,list)) or not 1<=len(signatures)<=16
            or any(not _signature_valid(item) for item in signatures)):
        raise ValueError('Select one to sixteen distinct identifiable internal trim loops.')
    choices=native_untrim_choices(source)
    chosen=[]
    for signature in signatures:
        matches=[wire for key,wire in choices if _same_signature(signature,key)]
        if len(matches)!=1:
            raise ValueError('The selected internal trim loop changed or is ambiguous.')
        if any(matches[0].is_same(old) for old in chosen):
            raise ValueError('A selected internal trim loop is duplicated.')
        chosen.append(matches[0])
    original=source.face
    copier=BRepBuilderAPI_Copy(original.wrapped,True,False)
    if not copier.IsDone() or copier.Shape().IsNull():
        raise ValueError('Could not copy the finite Untrim boundaries.')
    copied=TopoDS.Face_s(copier.Shape())
    children,local=_wires(copied,True),_wires(copied,False)
    indices=set()
    outer=cad.Face(copied).outer_wire().wrapped
    for hole in chosen:
        witness=_wire_signature(hole)
        matches=[i for i,wire in enumerate(children) if _same_signature(witness,_wire_signature(cad.Wire(wire)))]
        if len(matches)!=1 or matches[0] in indices or outer.IsSame(children[matches[0]]):
            raise ValueError('The selected internal trim loop changed or is ambiguous.')
        indices.add(matches[0])
    if len(children)!=len(local):
        raise ValueError('The selected trim cannot be removed without changing other boundaries.')
    built=TopoDS.Face_s(copied.EmptyCopied())
    orientation=copied.Orientation()
    location=copied.Location()
    built.Location(TopLoc_Location())
    built.Orientation(TopAbs_FORWARD)
    builder=BRep_Builder()
    patches=[]
    for i,wire in enumerate(local):
        if i not in indices:
            builder.Add(built,wire)
        else:
            patch=TopoDS.Face_s(copied.EmptyCopied())
            patch.Location(TopLoc_Location())
            patch.Orientation(TopAbs_FORWARD)
            builder.Add(patch,TopoDS.Wire_s(wire.Reversed()))
            patch.Location(location)
            patch.Orientation(orientation)
            patches.append(cad.Face(patch))
    built.Location(location)
    built.Orientation(orientation)
    result=cad.Face(built)
    result_wires=_wires(built,True)
    if (len(result_wires)!=len(children)-len(indices)
            or any(sum(w.IsEqual(other) for other in result_wires)!=(i not in indices) for i,w in enumerate(children))
            or not result.outer_wire().wrapped.IsSame(outer)
            or any(not face.is_valid or face.geom_type!=original.geom_type or not math.isfinite(face.area)
                   or face.area<=1.e-9 for face in (result,*patches))
            or any(patch.inner_wires() for patch in patches)
            or result.wrapped.Orientation()!=original.wrapped.Orientation()):
        raise ValueError('The selected trim cannot be removed without changing other boundaries.')
    gained=native_face_area(result)-native_face_area(original)
    expected=sum(native_face_area(patch) for patch in patches)
    if gained<=1.e-9 or not math.isclose(gained,expected,rel_tol=1.e-7,abs_tol=1.e-7):
        raise ValueError('The selected trim cannot be removed without changing other boundaries.')
    return SurfaceBody(result,UNTRIM_KIND),tuple(patches)


def untrim_native_loop(source,signature):
    result,(patch,)=untrim_native_loops(source,[signature])
    return result,patch
