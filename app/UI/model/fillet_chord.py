"""Exact chord/radius relation for supported planar solid edge sections."""
from math import isfinite, sqrt

from build123d import GeomType, Vector
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape


CLOSED_RIM_CHORD = 'closed_rim_chord'


def _closed_cylinder_rim(edge, faces, chord):
    if (edge.geom_type != GeomType.CIRCLE or not edge.is_closed or len(faces) != 2
            or {face.geom_type for face in faces} != {GeomType.CYLINDER, GeomType.PLANE}):
        raise ValueError('Circular chord length needs a closed rim between a cylinder and its transverse plane.')
    plane = next(face for face in faces if face.geom_type == GeomType.PLANE)
    wall = next(face for face in faces if face.geom_type == GeomType.CYLINDER)
    cylinder = BRepAdaptor_Surface(wall.wrapped).Cylinder()
    circle = BRepAdaptor_Curve(edge.wrapped).Circle()
    axis = Vector(cylinder.Axis().Direction().Coord())
    normal = Vector(circle.Axis().Direction().Coord())
    plane_normal = plane.normal_at().normalized()
    center = Vector(circle.Location().Coord())
    base = Vector(cylinder.Location().Coord())
    radial_offset = (center - base).cross(axis).length
    plane_offset = abs((center - plane.center()).dot(plane_normal))
    meridional_radius = chord / sqrt(2.)
    if (axis.cross(normal).length > 1.e-9 or axis.cross(plane_normal).length > 1.e-9
            or radial_offset > 1.e-7 or plane_offset > 1.e-7
            or abs(circle.Radius() - cylinder.Radius()) > 1.e-7
            or meridional_radius >= circle.Radius() - 1.e-7):
        raise ValueError('Circular chord length needs a matching coaxial cylinder and a radius smaller than the rim.')
    # Every radial/axial section has perpendicular supports. The native
    # rolling-ball fillet uses the same meridional radius through 360°.
    return meridional_radius


def planar_chord_radii(shape, indices, chord, *, allow_closed_rim=False):
    """Return one circular radius per straight edge, in the supplied order.

    In a section normal to the edge, the chord joins the tangent points.
    Their unit radii are parallel to the adjacent outward face normals, up
    to a common sign. Thus chord / radius equals |normal1 - normal2|.
    The explicit closed-rim mode also accepts certified cylinder rims.
    Other curved supports, seams and smooth edges remain out of scope.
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
        circular = allow_closed_rim and edge.geom_type == GeomType.CIRCLE
        if (not circular and edge.geom_type != GeomType.LINE
                or BRep_Tool.Degenerated_s(native) or not adjacent.Contains(native)):
            raise ValueError('Chord length needs straight edges between two planar faces.')
        ancestors = tuple(adjacent.FindFromKey(native))
        supports = [face for face in faces if any(face.wrapped.IsSame(a) for a in ancestors)]
        if circular:
            radii.append(_closed_cylinder_rim(edge, supports, chord))
            continue
        if len(ancestors) != 2 or len(supports) != 2 or any(f.geom_type != GeomType.PLANE for f in supports):
            raise ValueError('Chord length needs straight edges between two planar faces.')
        first, second = (face.normal_at().normalized() for face in supports)
        cosine = min(1., max(-1., first.dot(second)))
        if not -1. + 1e-10 < cosine < 1. - 1e-10:
            raise ValueError('Chord length needs two distinct face planes meeting at a sharp edge.')
        radii.append(chord / sqrt(2. * (1. - cosine)))
    return tuple(radii)
