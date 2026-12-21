"""Persistent, face-oriented chamfers built against the unmodified input."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer

from UI.model.circular_chamfer import circular_rim
from UI.model.surface_operations import _body, _positive, _validate

CHAMFER_TYPES = (('Equal Distance', 'equal'), ('Two Distance', 'two'), ('Distance And Angle', 'angle'))


@dataclass(frozen=True)
class ChamferSpec:
    # One source edge index and optional distance-reference face index per pick.
    picks: tuple[tuple[int, int | None], ...]
    mode: str
    distance: float
    second: float = 1.
    angle: float = 45.
    flip: bool = False
    reviewed: bool = False
    circular: bool = False


def _valid_index(index, values):
    return type(index) is int and 0 <= index < len(values)


def chamfer_reference_faces(shape, *, circular=False):
    """Index native plane/plane edges and optionally certified full circular rims."""
    faces, edges = list(shape.faces()), list(shape.edges())
    allowed = (cad.GeomType.LINE, cad.GeomType.CIRCLE) if circular else (cad.GeomType.LINE,)
    indexed = {edge: index for index, edge in enumerate(edges) if edge.geom_type in allowed}
    touching, valid = {}, {}
    for i, face in enumerate(faces):
        for edge in face.edges():
            if edge in indexed:
                touching.setdefault(indexed[edge], []).append(i)
    for index, sides in touching.items():
        if len(sides) != 2:
            continue
        pick = edges[index]
        if pick.geom_type == cad.GeomType.LINE:
            if any(faces[i].geom_type != cad.GeomType.PLANE for i in sides):
                continue
        elif circular_rim(pick, [(i, faces[i]) for i in sides]) is None:
            continue
        valid[index] = tuple(sorted(sides, key=lambda i: tuple(round(x, 8) for x in faces[i].center())))
    return valid


def chamfer_reference_face(shape, edge_index, preferred=None, *, candidates=None):
    sides = (chamfer_reference_faces(shape) if candidates is None else candidates).get(edge_index, ())
    if preferred in sides:
        return preferred
    return sides[0] if sides else None


def chamfer_groups(shape, groups, *, corner='default', setback=None):
    body = _body(shape)
    edges, faces = list(shape.edges()), list(shape.faces())
    groups = tuple(groups)
    used = set()
    if corner not in ('default', 'miter', 'blend'):
        raise ValueError('Unknown chamfer corner type.')
    if setback is not None and corner != 'blend':
        raise ValueError('A custom setback distance needs the Blend corner option.')
    sides = chamfer_reference_faces(shape) if corner == 'miter' or any(spec.mode != 'equal' for spec in groups) else {}
    curved_sides = chamfer_reference_faces(shape, circular=True) if corner == 'default' and any(
        spec.circular for spec in groups) else {}
    rims = {}
    if not groups:
        raise ValueError('Add at least one chamfer selection set.')
    if corner == 'blend' and any(spec.mode != 'equal' for spec in groups):
        raise ValueError('Blend corner currently requires equal-distance chamfers.')
    for spec in groups:
        _positive(spec.distance, 'Distance')
        if not spec.picks:
            raise ValueError('Select one or more edges in each selection set.')
        if spec.mode == 'two':
            _positive(spec.second, 'Distance 2')
        elif spec.mode == 'angle':
            if not math.isfinite(spec.angle) or not 0 < spec.angle < 90:
                raise ValueError('Enter an angle greater than 0° and less than 90°.')
        elif spec.mode != 'equal':
            raise ValueError('Unknown chamfer type.')
        for edge, side in spec.picks:
            if not _valid_index(edge, edges):
                raise ValueError('A selected chamfer edge is no longer in the model.')
            if edge in used:
                raise ValueError('An edge can belong to only one chamfer selection set.')
            used.add(edge)
            if spec.mode != 'equal' and side not in sides.get(edge, ()):
                round_sides = curved_sides.get(edge, ()) if spec.circular else ()
                if side not in round_sides:
                    raise ValueError('Select a straight edge between two planar faces or a supported full cylindrical rim.')
                rims[edge] = circular_rim(edges[edge], [(i, faces[i]) for i in round_sides])

    if corner == 'miter':
        from UI.model.miter_chamfer import miter_chamfer

        return miter_chamfer(shape, groups, sides)
    if corner == 'blend':
        from UI.model.trihedral_corner import chamfer_blend_groups

        return chamfer_blend_groups(shape, groups, setback)

    remaining = {edges[i]: i for i in used}
    output = []
    for solid in body.solids():
        local = {}
        for edge in solid.edges():
            if (index := remaining.pop(edge, None)) is not None:
                local[index] = edge
        if not local:
            output.append(solid)
            continue
        output.append(_chamfer_solid(solid, local, faces, groups, rims))
    if remaining:
        raise ValueError('A selected edge does not belong to a solid.')
    return _validate(cad.Part(output))


def _chamfer_solid(solid, local_edges, faces, groups, rims):
    builder = BRepFilletAPI_MakeChamfer(solid.wrapped)
    contours, checks = {}, []
    try:
        for group, spec in enumerate(groups):
            for index, side in spec.picks:
                if index not in local_edges:
                    continue
                edge = local_edges[index].wrapped
                contour = builder.Contour(edge)
                if contour:
                    if spec.mode != 'equal' or contours[contour] != group:
                        raise ValueError('Use one setting per tangent contour.')
                    continue
                if spec.mode == 'equal':
                    builder.Add(spec.distance, edge)
                elif spec.mode == 'two':
                    first, second = spec.distance, spec.second
                    if spec.flip:
                        first, second = second, first
                    builder.Add(first, second, edge, faces[side].wrapped)
                else:
                    builder.AddDA(spec.distance, math.radians(spec.angle), edge, faces[side].wrapped)
                contour = builder.Contour(edge)
                if not contour:
                    raise ValueError('The selected edge does not support a chamfer.')
                if spec.mode != 'equal' and builder.NbEdges(contour) != 1:
                    raise ValueError('Unequal chamfers require isolated edges without tangent propagation.')
                if spec.reviewed:
                    selected = [local_edges[k].wrapped for k, _ in spec.picks if k in local_edges]
                    if any(not any(e.IsSame(builder.Edge(contour, member)) for e in selected)
                           for member in range(1, builder.NbEdges(contour) + 1)):
                        raise ValueError('This edge needs its complete tangent chain. Turn on Tangent Chain or select the remaining edges.')
                contours[contour] = group
                if index in rims:
                    checks.append((rims[index], side, spec))
        builder.Build()
        if builder.IsDone():
            solids = cad.Compound(builder.Shape()).solids()
            if len(solids) == 1:
                result = _validate(solids[0])
                for rim, side, spec in checks:
                    rim.verify(result, side, spec)
                return result
    except RuntimeError as exc:
        raise ValueError('These edges cannot be chamfered with the selected sizes.') from exc
    raise ValueError('These edges cannot be chamfered with the selected sizes.')
