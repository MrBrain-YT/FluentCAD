"""Exact chord/radius relation for supported planar solid edge sections."""
from math import isfinite, sqrt

from build123d import GeomType
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape


def planar_chord_radii(shape, indices, chord):
    """Return one circular radius per straight edge, in the supplied order.

    In a section normal to the edge, the chord joins the tangent points.
    Their unit radii are parallel to the adjacent outward face normals, up
    to a common sign. Thus chord / radius equals |normal1 - normal2|.
    This deliberately excludes curved supports, seams and smooth edges.
    """
    if not isfinite(chord) or chord <= 1e-6:
        raise ValueError('Chord length must be positive and finite.')
    edges, faces = list(shape.edges()), list(shape.faces())
    if not indices or any(type(i) is not int or not 0 <= i < len(edges) for i in indices):
        raise ValueError('Select one or more valid chord fillet edges.')
    adjacent = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndUniqueAncestors_s(shape.wrapped, TopAbs_EDGE, TopAbs_FACE, adjacent)
    radii = []
    for index in indices:
        edge = edges[index]
        native = edge.wrapped
        if edge.geom_type != GeomType.LINE or BRep_Tool.Degenerated_s(native) or not adjacent.Contains(native):
            raise ValueError('Chord length needs straight edges between two planar faces.')
        ancestors = tuple(adjacent.FindFromKey(native))
        supports = [face for face in faces if any(face.wrapped.IsSame(a) for a in ancestors)]
        if len(ancestors) != 2 or len(supports) != 2 or any(f.geom_type != GeomType.PLANE for f in supports):
            raise ValueError('Chord length needs straight edges between two planar faces.')
        first, second = (face.normal_at().normalized() for face in supports)
        cosine = min(1., max(-1., first.dot(second)))
        if not -1. + 1e-10 < cosine < 1. - 1e-10:
            raise ValueError('Chord length needs two distinct face planes meeting at a sharp edge.')
        radii.append(chord / sqrt(2. * (1. - cosine)))
    return tuple(radii)
