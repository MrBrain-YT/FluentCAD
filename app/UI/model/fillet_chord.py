"""Exact chord/radius relation for supported planar solid edge sections."""
from math import isfinite, pi, sqrt, tau

from build123d import GeomType, Vector
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape


CIRCULAR_CHORD = 'circular_chord'
CIRCULAR_CHORD_ARCHIVE = 278


def circular_chord_used(args):
    used = False
    for group in args.get('edge_groups') or ():
        if isinstance(group, dict) and CIRCULAR_CHORD in group:
            if group[CIRCULAR_CHORD] is not True or 'chord_length' not in group or group.get('end_radius') is not None:
                raise ValueError('Invalid circular chord Fillet selection.')
            used = True
    return used


def planar_chord_radii(shape, indices, chord, *, rims=None,native_rims=None):
    """Return one circular radius per straight edge, in the supplied order.

    In a section normal to the edge, the chord joins the tangent points.
    Their unit radii are parallel to the adjacent outward face normals, up
    to a common sign. Thus chord / radius equals |normal1 - normal2|.
    Optionally certify a complete right-angle circular rim; seams are excluded.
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
        native_curve=native_rims is not None and edge.geom_type in (GeomType.ELLIPSE,GeomType.BEZIER,GeomType.BSPLINE,GeomType.CIRCLE)
        if (edge.geom_type != GeomType.LINE and (rims is None or edge.geom_type != GeomType.CIRCLE) and not native_curve
                or BRep_Tool.Degenerated_s(native) or not adjacent.Contains(native)):
            raise ValueError('Chord length needs straight edges between two planar faces.')
        ancestors = tuple(adjacent.FindFromKey(native))
        supports = [face for face in faces if any(face.wrapped.IsSame(a) for a in ancestors)]
        if native_curve and len(ancestors)==2:
            from UI.model.native_chord_fillet import native_chord_rim

            rim=native_chord_rim(shape,edge,supports,chord)
            native_rims[index]=rim
            radii.append(rim.radius)
            continue
        if edge.geom_type == GeomType.CIRCLE and len(ancestors) == 2:
            from UI.model.circular_chamfer import circular_rim

            rim = circular_rim(edge, list(enumerate(supports)))
            if rim is None:
                raise ValueError('Circular chord length requires a full coaxial cylinder rim meeting a plane.')
            radius = chord / sqrt(2.)
            rims[index] = rim, radius
            radii.append(radius)
            continue
        if len(ancestors) != 2 or len(supports) != 2 or any(f.geom_type != GeomType.PLANE for f in supports):
            raise ValueError('Chord length needs straight edges between two planar faces.')
        first, second = (face.normal_at().normalized() for face in supports)
        cosine = min(1., max(-1., first.dot(second)))
        if not -1. + 1e-10 < cosine < 1. - 1e-10:
            raise ValueError('Chord length needs two distinct face planes meeting at a sharp edge.')
        radii.append(chord / sqrt(2. * (1. - cosine)))
    return tuple(radii)



def verify_rim_fillet(result, rim, radius):
    rim.verify_boundaries(result, radius, radius)
    major = rim.radius - radius if rim.external else rim.radius + radius
    center = rim.center - rim.normal * radius
    tol = max(1.e-6, rim.radius * 1.e-7)
    count = 0
    for face in result.faces():
        if face.geom_type != GeomType.TORUS:
            continue
        surface = BRepAdaptor_Surface(face.wrapped, True)
        torus = surface.Torus()
        point, axis = torus.Location(), torus.Axis().Direction()
        if ((Vector(point.X(), point.Y(), point.Z()) - center).length <= tol
                and abs(Vector(axis.X(), axis.Y(), axis.Z()).dot(rim.normal)) > 1.-1.e-8
                and abs(torus.MajorRadius() - major) <= tol and abs(torus.MinorRadius() - radius) <= tol
                and abs(surface.LastUParameter() - surface.FirstUParameter() - tau) <= 1.e-8
                and abs(surface.LastVParameter() - surface.FirstVParameter() - pi/2) <= 1.e-8):
            count += 1
    if count != 1:
        raise ValueError('Circular chord Fillet did not form one exact quarter-section torus.')
