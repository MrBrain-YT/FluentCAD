"""Thicken one complete exact cylindrical side without consuming the source."""

import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.cylindrical_surface_offset import cylindrical_offset, cylindrical_rectangle, _exact_edge_set, _TOLERANCE
from UI.model.surface_body import SurfaceBody

CYLINDRICAL_THICKEN_KIND = 'thicken_cylindrical_surface'
SYMMETRIC_CYLINDRICAL_THICKEN_KIND = 'thicken_cylindrical_surface_symmetric'
CYLINDRICAL_THICKEN_CUT_KIND = 'thicken_cylindrical_surface_cut'
CYLINDRICAL_SECTOR_THICKEN = 'sector_thicken'
CYLINDRICAL_THICKEN_KINDS = (
    CYLINDRICAL_THICKEN_KIND, SYMMETRIC_CYLINDRICAL_THICKEN_KIND, CYLINDRICAL_THICKEN_CUT_KIND,
)


def cylindrical_thicken_cut_target(parameters, *, sector=False):
    target = parameters.get('target_body')
    if (set(parameters) != ({'base_id', 'thickness', 'target_body', CYLINDRICAL_SECTOR_THICKEN} if sector
                            else {'base_id', 'thickness', 'target_body'})
            or not isinstance(target, str) or not 1 <= len(target) <= 4096
            or not target.strip() or not target.isprintable()):
        raise ValueError('Cylindrical Thicken Cut requires exactly one identified solid target.')
    return target


def cylindrical_thicken_source(surface, *, sector=False):
    if not isinstance(surface, SurfaceBody):
        raise ValueError('Cylindrical Thicken requires one exact cylindrical surface body.')
    data = cylindrical_rectangle(surface.face)
    if not sector and not data[2]:
        raise ValueError('Cylindrical Thicken requires a complete 360° side, not a sector.')
    if sector and data[2]:
        raise ValueError('Cylindrical Sector Thicken requires two distinct angular ends.')
    return data


def _copy_face(face):
    copy = BRepBuilderAPI_Copy(face.wrapped, True, False)
    if not copy.IsDone():
        raise ValueError('Could not copy the cylindrical source surface.')
    return cad.Face(TopoDS.Face_s(copy.Shape()))


def cylindrical_thicken(surface, thickness, *, symmetric=False, sector=False):
    original, _, _, source_area, _ = cylindrical_thicken_source(surface, sector=sector)
    if symmetric:
        if type(thickness) not in (int, float) or not math.isfinite(thickness) or thickness <= 10 * _TOLERANCE:
            raise ValueError('Symmetric Cylindrical Thicken needs a positive total thickness greater than 0.000001 mm.')
    elif type(thickness) not in (int, float) or not math.isfinite(thickness) or abs(thickness) <= 10 * _TOLERANCE:
        raise ValueError('Cylindrical Thicken requires a finite non-zero signed thickness greater than 0.000001 mm.')

    radius = original.Radius()
    center = cad.Vector(original.Location().Coord())
    axis = cad.Vector(original.Axis().Direction().Coord())
    if symmetric:
        half = thickness / 2.
        if radius - half <= 10 * _TOLERANCE:
            raise ValueError('The total thickness would collapse the inner cylindrical radius.')
        # Independently offset the original face in both directions. Each call
        # copies source topology and verifies its own exact analytic trim.
        pair = (cylindrical_offset(surface.face, -half).face,
                cylindrical_offset(surface.face, half).face)
    else:
        pair = (_copy_face(surface.face), cylindrical_offset(surface.face, thickness).face)
    ordered = sorted(((cylindrical_rectangle(face), face) for face in pair),
                     key=lambda item: item[0][0].Radius())
    reference_walls, (inner, outer) = zip(*ordered)
    inner_radius, outer_radius = (description[0].Radius() for description in reference_walls)
    if inner_radius <= 10 * _TOLERANCE or outer_radius - inner_radius <= 10 * _TOLERANCE:
        raise ValueError('The signed thickness would collapse the cylindrical radius or the tube wall.')
    if symmetric and not all(math.isclose(actual, expected, rel_tol=0., abs_tol=_TOLERANCE)
                             for actual, expected in ((inner_radius, radius - half), (outer_radius, radius + half))):
        raise ValueError('The two exact offsets did not preserve symmetric half thicknesses.')

    def rims(face):
        return sorted((edge for edge in face.edges() if edge.geom_type == cad.GeomType.CIRCLE),
                      key=lambda edge: (edge.arc_center - center).dot(axis))

    if sector:
        low_inner, high_inner = rims(inner)
        low_outer, _ = rims(outer)
        height = (high_inner.arc_center - low_inner.arc_center).dot(axis)
        return _thicken_sector(low_outer, low_inner, axis, height, reference_walls, radius, source_area)

    # Build end annuli from the genuine, unchanged native trim curves, not
    # from a cylinder primitive or a synthesized bounding box.
    caps = [cad.Face(cad.Wire(outside), [cad.Wire(inside)])
            for outside, inside in zip(rims(outer), rims(inner))]
    if len(caps) != 2 or any(not cap.is_valid or cap.geom_type != cad.GeomType.PLANE
                             or len(cap.inner_wires()) != 1 for cap in caps):
        raise ValueError('Could not close both exact circular trim boundaries.')
    reference_ends = [(cap.area, (cap.center() - center).dot(axis)) for cap in caps]
    sewing = BRepBuilderAPI_Sewing(_TOLERANCE, True, True, False, False)
    sewing.SetLocalTolerancesMode(False)
    for face in (inner, outer, *caps):
        sewing.Add(face.wrapped)
    sewing.Perform()
    shape = sewing.SewedShape()
    if (shape.IsNull() or shape.ShapeType() != TopAbs_SHELL or not shape.Closed()
            or sewing.NbFreeEdges() or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()):
        raise ValueError('The cylindrical walls and end annuli did not sew into a watertight shell.')
    shell = cad.Shell(TopoDS.Shell_s(shape))
    faces = list(shell.faces())
    edges = list(shell.edges())
    walls = [face for face in faces if face.geom_type == cad.GeomType.CYLINDER]
    ends = [face for face in faces if face.geom_type == cad.GeomType.PLANE]
    if (not shell.is_valid or len(faces) != 4 or len(edges) != 6 or len(walls) != 2 or len(ends) != 2
            or any(len(end.inner_wires()) != 1 for end in ends)):
        raise ValueError('The sewn tube does not have the expected two exact walls and two annular ends.')
    for edge in edges:
        adjacent = [face for face in faces if any(edge.is_same(item) for item in face.edges())]
        if edge.geom_type == cad.GeomType.CIRCLE:
            valid = len(adjacent) == 2 and {f.geom_type for f in adjacent} == {cad.GeomType.CYLINDER, cad.GeomType.PLANE}
        else:
            valid = (edge.geom_type == cad.GeomType.LINE and len(adjacent) == 1
                     and adjacent[0].geom_type == cad.GeomType.CYLINDER
                     and BRep_Tool.IsClosed_s(edge.wrapped, adjacent[0].wrapped))
        if not valid:
            raise ValueError('The shell contains an unexpected free or multiply shared edge.')
    wall_geometry = sorted(((cylindrical_rectangle(wall), wall) for wall in walls),
                           key=lambda item: item[0][0].Radius())
    for (geometry, wall), reference in zip(wall_geometry, reference_walls):
        support, _, full, area, _ = geometry
        reference_cylinder, reference_trims, _, _, _ = reference
        expected = reference_cylinder.Radius()
        if (not full or not _exact_edge_set(wall, reference_trims, True)
                or not math.isclose(support.Radius(), expected, rel_tol=1.e-10, abs_tol=1.e-8)
                or (cad.Vector(support.Location().Coord()) - center).cross(axis).length > _TOLERANCE
                or cad.Vector(support.Axis().Direction().Coord()).cross(axis).length > 1.e-10
                or not math.isclose(area, source_area * expected / radius, rel_tol=1.e-9, abs_tol=1.e-9)):
            raise ValueError('The sewn wall changed the original axis, radius, or axial trims.')
    for end, (area, height) in zip(sorted(ends, key=lambda f: (f.center() - center).dot(axis)), reference_ends):
        if (not math.isclose(end.area, area, rel_tol=1.e-9, abs_tol=1.e-9)
                or abs((end.center() - center).dot(axis) - height) > _TOLERANCE):
            raise ValueError('A sewn annular end moved from the original axial trim.')

    builder = BRepBuilderAPI_MakeSolid(shell.wrapped)
    if not builder.IsDone():
        raise ValueError('Could not make a solid from the exact closed tubular shell.')
    native = builder.Solid()
    if not BRepLib.OrientClosedSolid_s(native):
        raise ValueError('Could not orient the closed tube outward.')
    solid = cad.Solid(native)
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(native, properties, True, False, False)
    volume = properties.Mass()
    expected_volume = source_area * (outer_radius - inner_radius) * (outer_radius + inner_radius) / (2 * radius)
    if (not solid.is_valid or len(solid.solids()) != 1 or len(solid.shells()) != 1
            or not math.isfinite(volume) or volume <= 0.
            or not math.isclose(volume, expected_volume, rel_tol=1.e-9, abs_tol=1.e-9)):
        raise ValueError('The closed tube did not enclose the expected positive analytic volume.')
    return solid

def _thicken_sector(outer, inner, axis, height, reference_walls, radius, source_area):
    """Extrude the exact annular sector between both native rim trims."""
    if not math.isfinite(height) or height <= _TOLERANCE:
        raise ValueError('Cylindrical Sector Thicken needs distinct axial rims.')
    a, b = [outer.position_at(t) for t in (0., 1.)]
    u, v = [inner.position_at(t) for t in (0., 1.)]
    if (a - v).length + (b - u).length < (a - u).length + (b - v).length:
        inner = inner.reversed()
        u, v = v, u
    face = cad.Face(cad.Wire([outer, cad.Edge.make_line(b, v), inner.reversed(), cad.Edge.make_line(u, a)]))
    if (not face.is_valid or face.geom_type != cad.GeomType.PLANE or face.inner_wires()
            or len(face.edges()) != 4):
        raise ValueError('Could not close the exact annular sector boundary.')
    solid = cad.Solid.extrude(face, axis * height)
    walls = [wall for wall in solid.faces() if wall.geom_type == cad.GeomType.CYLINDER]
    if (not solid.is_valid or len(solid.solids()) != 1 or len(solid.shells()) != 1
            or len(solid.faces()) != 6 or len(walls) != 2 or len(solid.edges()) != 12):
        raise ValueError('Cylindrical Sector Thicken did not enclose one valid sector solid.')
    geometry = sorted(((cylindrical_rectangle(wall), wall) for wall in walls), key=lambda item: item[0][0].Radius())
    for (actual, wall), expected in zip(geometry, reference_walls, strict=True):
        if (actual[2] or not _exact_edge_set(wall, expected[1], False)
                or not math.isclose(actual[3], expected[3], rel_tol=1.e-9, abs_tol=1.e-9)):
            raise ValueError('The sector solid changed an original cylindrical trim.')
    inner_radius, outer_radius = (record[0].Radius() for record in reference_walls)
    expected_volume = source_area * (outer_radius - inner_radius) * (outer_radius + inner_radius) / (2 * radius)
    if not math.isclose(solid.volume, expected_volume, rel_tol=1.e-9, abs_tol=1.e-9):
        raise ValueError('The sector solid did not enclose the expected analytic volume.')
    return solid
