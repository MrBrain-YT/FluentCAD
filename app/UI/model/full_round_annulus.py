"""Full Round on certified coaxial cylindrical lips of an existing solid."""
from dataclasses import dataclass
from math import isclose, pi, tau

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

from UI.model.surface_operations import _validate


@dataclass(frozen=True)
class Cut:
    band: cad.Solid
    chips: tuple
    volume: float
    isolate_input: bool = False


def _part(value):
    return _validate(cad.Part(list(value)) if isinstance(value, cad.ShapeList) else value)


def _point(value):
    return cad.Vector(value.X(), value.Y(), value.Z())


def _cylinder_surface(face):
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    return adaptor, adaptor.Cylinder()


def _covered(shape, part, expected, *, area=False):
    common = BRepAlgoAPI_Common(shape.wrapped, part.wrapped)
    if not common.IsDone() or common.Shape().IsNull():
        return False
    overlap = cad.Compound(common.Shape())
    measure = sum(f.area for f in overlap.faces()) if area else overlap.volume
    return isclose(measure, expected, rel_tol=5.e-8, abs_tol=1.e-8)


def _tube(origin, normal, inner, outer, height):
    plane = cad.Plane(origin, z_dir=normal)
    outside = cad.Solid.make_cylinder(outer, height, plane)
    return _part(outside.cut(cad.Solid.make_cylinder(inner, height, plane)))


def _ring_wall(solid, cap, edge, walls):
    rim = BRepAdaptor_Curve(edge.wrapped)
    if not isclose(rim.LastParameter() - rim.FirstParameter(), tau, abs_tol=1.e-8):
        raise ValueError('Annular Full Round requires complete circular edges.')
    circle = rim.Circle()
    center, axis = _point(circle.Location()), _point(circle.Axis().Direction())
    touching = [f for f in solid.faces() if any(e.is_same(edge) for e in f.edges())]
    designated = [f for f in walls if any(f.is_same(member) for member in touching)]
    if len(touching) != 2 or len(designated) != 1 or not any(f.is_same(cap) for f in touching):
        raise ValueError('Select the inner and outer walls that touch the planar ring.')
    face, = designated
    adaptor, cylinder = _cylinder_surface(face)
    normal = cap.normal_at().normalized()
    outward = _point(cylinder.Axis().Direction())
    radius = circle.Radius()
    tol = max(1.e-6, radius * 1.e-8)
    if (abs(axis.dot(outward)) < 1.-1.e-8 or abs(outward.dot(normal)) < 1.-1.e-8
            or abs(radius - cylinder.Radius()) > tol
            or (center - _point(cylinder.Location())).cross(outward).length > tol
            or abs(adaptor.LastUParameter() - adaptor.FirstUParameter() - tau) > 1.e-8):
        raise ValueError('Annular Full Round requires coaxial complete cylinder walls.')
    radial = (edge.position_at(.43) - center).normalized()
    orientation = face.normal_at(edge.position_at(.43)).dot(radial)
    if abs(orientation) < 1.-1.e-8:
        raise ValueError('Could not verify the material side of the cylinder wall.')
    return radius, center, orientation, face


def prepare_annular_round(solid, cap, walls):
    if (cap.geom_type != cad.GeomType.PLANE or len(cap.wires()) != 2 or len(cap.edges()) != 2
            or any(edge.geom_type != cad.GeomType.CIRCLE for edge in cap.edges())
            or any(face.geom_type != cad.GeomType.CYLINDER for face in walls)):
        raise ValueError('Annular Full Round requires a planar ring between two cylindrical walls.')
    low, high = sorted((_ring_wall(solid, cap, edge, walls) for edge in cap.edges()), key=lambda row: row[0])
    inner, center, inside_sign, inside = low
    outer, outer_center, outside_sign, outside = high
    tol = max(1.e-6, outer * 1.e-8)
    area = pi * (outer**2 - inner**2)
    if ((center - outer_center).length > tol or inside.is_same(outside) or inner <= tol
            or outer - inner <= 12.*tol or inside_sign > 0 or outside_sign < 0
            or not isclose(cap.area, area, rel_tol=5.e-8)):
        raise ValueError('Annular Full Round needs an intact concentric ring.')
    normal = cap.normal_at().normalized()
    radius, major = (outer - inner) / 2., (outer + inner) / 2.
    height = radius + max(12. * tol, radius * 1.e-6)
    tangent_land = _tube(center - normal * height, normal, inner, outer, height)
    for stock, expected in ((inside, inner), (outside, outer)):
        patch, = [f for f in tangent_land.faces() if f.geom_type == cad.GeomType.CYLINDER
                  and abs(_cylinder_surface(f)[1].Radius() - expected) <= tol]
        if not _covered(stock, patch, tau * expected * height, area=True):
            raise ValueError('Both Full Round walls must extend below the tangent circle.')
    if not _covered(solid, tangent_land, area * height):
        raise ValueError('Annular Full Round requires solid material throughout the rounding band.')
    foot = center - normal * radius
    band = _tube(foot, normal, inner, outer, radius)
    radial = cad.Plane(foot, z_dir=normal).x_dir
    a, b = foot + radial * inner, foot + radial * outer
    crest = foot + radial * major + normal * radius
    profile = cad.Face(cad.Wire([cad.Edge.make_line(a, b), cad.Edge.make_three_point_arc(b, crest, a)]))
    crown = _validate(cad.Solid.revolve(profile, 360., cad.Axis(foot, normal)))
    faces = [BRepAdaptor_Surface(f.wrapped, True) for f in crown.faces() if f.geom_type == cad.GeomType.TORUS]
    if len(faces) != 1:
        raise ValueError('Full Round did not produce one exact toroidal face.')
    surface, = faces
    torus = surface.Torus()
    if (abs(torus.MajorRadius() - major) > tol or abs(torus.MinorRadius() - radius) > tol
            or abs(surface.LastUParameter() - surface.FirstUParameter() - tau) > 1.e-8
            or abs(surface.LastVParameter() - surface.FirstVParameter() - pi) > 1.e-8):
        raise ValueError('Full Round did not produce an exact half torus.')
    chips = tuple(_part(band.cut(crown)).solids())
    loss = area * radius - .5 * pi * radius**2 * tau * major
    if len(chips) != 2 or not isclose(sum(c.volume for c in chips), loss, rel_tol=5.e-8, abs_tol=1.e-8):
        raise ValueError('Full Round could not form its circular cuts.')
    return Cut(band, chips, loss)


def cut_independent_bands(solid, cuts):
    if any(cut.isolate_input for cut in cuts):
        copy = BRepBuilderAPI_Copy(solid.wrapped,True,False)
        if not copy.IsDone() or copy.Shape().IsNull():
            raise ValueError('Could not isolate the original Full Round solid.')
        solid = cad.Solid(copy.Shape())
    chips, bands = [], []
    for cut in cuts:
        for previous in bands:
            gap = BRepExtrema_DistShapeShape(previous.wrapped, cut.band.wrapped)
            if not gap.IsDone() or gap.Value() <= 1.e-6:
                raise ValueError('Full Round sets on one body require separated rounding bands.')
        bands.append(cut.band)
        chips.extend(cut.chips)
    result = _part(solid.cut(*chips))
    if len(result.solids()) != 1 or not isclose(
            solid.volume - result.volume, sum(cut.volume for cut in cuts), rel_tol=5.e-8, abs_tol=1.e-8):
        raise ValueError('Full Round did not retain one valid solid with the exact removed volume.')
    return result.solids()[0]
