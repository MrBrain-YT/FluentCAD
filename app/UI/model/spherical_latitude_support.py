"""Native latitude boundary witnesses shared by finite spherical commands."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve


def certified_latitude_edges(face, model, stations, tolerance, *, poles=()):
    """Match every nonseam boundary to one expected full latitude circle."""
    result = {}
    for edge in face.edges():
        # A true seam is not a latitude boundary, even if circular.
        if BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped):
            continue
        if BRep_Tool.Degenerated_s(edge.wrapped) and poles:
            vertices = tuple(vertex.center() for vertex in edge.vertices())
            if not vertices or not any(all((point - pole).length <= tolerance for point in vertices)
                                       for pole in poles):
                raise ValueError('A degenerate spherical edge is not at the expected native pole.')
            continue
        if BRep_Tool.Degenerated_s(edge.wrapped) or edge.geom_type != cad.GeomType.CIRCLE or not edge.is_closed:
            raise ValueError('Choose complete native latitude circles, not partial or noncircular edges.')
        curve = BRepAdaptor_Curve(edge.wrapped).Circle()
        center = cad.Vector(curve.Location().Coord())
        normal = cad.Vector(curve.Axis().Direction().Coord())
        if abs(normal.dot(model.axis)) < 1.-1.e-9:
            raise ValueError('A latitude boundary is not normal to the native spherical axis.')
        candidates = []
        for key,z in stations.items():
            expected_radius = math.sqrt((model.base_radius-z)*(model.base_radius+z))
            expected_center = model.center + model.axis*z
            if ((center-expected_center).length <= tolerance
                    and abs(curve.Radius()-expected_radius) <= tolerance
                    and abs(edge.length-math.tau*expected_radius) <= 4.*tolerance):
                candidates.append(key)
        if len(candidates) != 1 or candidates[0] in result:
            raise ValueError('The spherical face must have distinct native latitude boundaries.')
        result[candidates[0]] = edge
    if set(result) != set(stations):
        raise ValueError('The spherical face is missing an expected native latitude boundary.')
    return result
