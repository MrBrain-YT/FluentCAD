"""Translate a planar cap without filling its supported prismatic openings."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure
from OCP.TopTools import TopTools_ListOfShape

PRISMATIC_REPLACEMENT = 'prismatic_cap'


def _tools(*shapes):
    native = TopTools_ListOfShape()
    for shape in shapes:
        native.Append(shape.wrapped)
    return native


def _solid_boolean(kind, left, right, *, positive=False):
    algorithm = kind()
    algorithm.SetNonDestructive(True)
    algorithm.SetArguments(_tools(left))
    algorithm.SetTools(_tools(right))
    algorithm.Build()
    if not algorithm.IsDone() or algorithm.Shape().IsNull():
        raise ValueError('The kernel could not verify the exact prismatic edit volume.')
    result = cad.Compound(algorithm.Shape())
    if not positive:
        return result
    solids = tuple(result.clean().solids())
    if len(solids) != 1 or not solids[0].is_valid:
        raise ValueError('The edited cap did not leave exactly one valid solid.')
    return solids[0]


def _proved_side(side, normal):
    if side.geom_type == cad.GeomType.PLANE:
        return abs(side.normal_at().dot(normal)) <= 1.e-9
    if side.geom_type in (cad.GeomType.CYLINDER, cad.GeomType.EXTRUSION):
        support = BRepAdaptor_Surface(side.wrapped, True)
        direction = (support.Cylinder().Axis().Direction() if side.geom_type == cad.GeomType.CYLINDER
                     else support.Direction())
        return cad.Vector(direction.Coord()).cross(normal).length <= 1.e-9
    return False


def _whole_face_area(first, second, tol):
    a = first.bounding_box()
    b = second.bounding_box()
    if any(max(x0, y0) > min(x1, y1) + tol for x0, x1, y0, y1 in zip(a.min,a.max,b.min,b.max)):
        return False
    # Native face-face comparisons can change tolerances on coincident edges
    # even when the answer is only used to validate an existing face.
    f = cad.Face(BRepBuilderAPI_Copy(first.wrapped, True, False).Shape())
    g = cad.Face(BRepBuilderAPI_Copy(second.wrapped, True, False).Shape())
    overlap = _solid_boolean(BRepAlgoAPI_Common, f, g)
    return math.isclose(sum(face.area for face in overlap.faces()), first.area, rel_tol=5.e-8, abs_tol=tol**2)


def _area_and_topology(first, second, tol):
    return (len(first.inner_wires()) == len(second.inner_wires()) and
            math.isclose(first.area, second.area, rel_tol=5.e-8, abs_tol=tol**2)
            and _whole_face_area(first, second, tol))



def _regenerate_uniform_prism(body, cap, normal, distance, untouched, tol):
    # Some kernels keep duplicate cylinder faces at the junction of two
    # coaxial extrusions with differently oriented periodic seams. If the
    # entire stock is proved to be one uniform prism, it can instead be
    # rebuilt from its unchanged bottom profile in one exact extrusion.
    if len(untouched) != 1:
        return None
    bottom, = untouched
    if bottom.geom_type != cad.GeomType.PLANE or bottom.normal_at().dot(normal) > -1.+1.e-9:
        return None
    height = (cap.center()-bottom.center()).dot(normal)
    if height <= tol or height+distance <= tol:
        return None
    footprint = cap.moved(cad.Location(-height*normal))
    if not _area_and_topology(footprint, bottom, tol):
        return None
    witness = cad.Solid.extrude(bottom, height*normal)
    if not witness.is_valid or len(witness.faces()) != len(body.faces()):
        return None
    if not math.isclose(witness.volume, body.volume, rel_tol=5.e-8, abs_tol=1.e-7):
        return None
    shared = _solid_boolean(BRepAlgoAPI_Common, body, witness).volume
    if not math.isclose(shared, body.volume, rel_tol=5.e-8, abs_tol=1.e-7):
        return None
    rebuilt = cad.Solid.extrude(bottom, (height+distance)*normal)
    if not rebuilt.is_valid or len(rebuilt.faces()) != len(body.faces()):
        return None
    return rebuilt

def offset_prismatic_cap(body, face, distance, *, coverage=None):
    """Shift a cap bounded only by supports extruded parallel to its normal.

    Works on nonconvex cap regions and multiple independent apertures. The
    original cap is swept exactly, then every non-incident face is checked
    against the rebuilt body. No taper, cut-through of other features or
    arbitrary patch approximation is allowed.
    """
    if (face.geom_type != cad.GeomType.PLANE or not face.is_valid or not body.is_valid
            or not math.isfinite(distance) or not 1.e-6 < abs(distance) <= 1.e6):
        raise ValueError('Choose a valid planar cap and a finite nonzero translation.')
    if sum(f.is_same(face) for f in body.faces()) != 1:
        raise ValueError('The selected cap must belong to this body.')
    # Make the mutable Boolean/extrusion work set independent of the graph
    # input, including periodic pcurves and shared tolerance bookkeeping.
    copy = BRepBuilderAPI_Copy(body.wrapped, True, False)
    if not copy.IsDone() or copy.ModifiedShape(face.wrapped).IsNull():
        raise ValueError('Could not isolate the selected cap for exact editing.')
    source_normal = face.normal_at().normalized()
    copied_cap = cad.Face(copy.ModifiedShape(face.wrapped))
    body = cad.Solid(copy.Shape())
    original = list(body.faces())
    # ModifiedShape is an identity map and may return FORWARD for a
    # REVERSED source occurrence. The cap's outward normal must come from
    # its actual occurrence in the copied solid, in particular on low ends.
    caps = [item for item in original if item.is_same(copied_cap)]
    if len(caps) != 1 or caps[0].normal_at().normalized().dot(source_normal) < 1. - 1.e-9:
        raise ValueError('Could not retain the selected cap orientation in the exact edit.')
    face, = caps
    normal = face.normal_at().normalized()
    edges = tuple(face.edges())
    if not edges:
        raise ValueError('The selected cap has no supported perimeter.')
    sides = []
    witnesses = []
    for edge in edges:
        matches = [f for f in original if not f.is_same(face) and any(e.is_same(edge) for e in f.edges())]
        if len(matches) != 1 or not _proved_side(matches[0], normal):
            raise ValueError('Each cap edge must have one perpendicular planar or axial side support.')
        if not any(matches[0].is_same(other) for other in sides):
            sides.append(matches[0])
        witnesses.append((edge, matches[0]))
    untouched = [f for f in original if not f.is_same(face) and not any(f.is_same(side) for side in sides)]
    tol = max(1.e-7, 1.e-9 * max(abs(distance), face.bounding_box().size.length))
    shift = normal * distance
    moved = face.moved(cad.Location(shift))
    if coverage is not None and not _whole_face_area(moved, coverage, tol):
        raise ValueError('The trimmed replacement does not cover the translated cap.')
    try:
        if distance < 0:
            # A volume-only cut can leave the blind-hole bottom as a boss
            # projecting above the new face. Prove every swept rim strip is
            # covered by its original side before crossing a blind floor.
            for edge, wall in witnesses:
                strip = cad.Face.extrude(edge, shift)
                if not strip.is_valid or not _whole_face_area(strip, wall, tol):
                    raise ValueError('The cap would cross a blind floor or the finite end of a wall.')
        blade = cad.Solid.extrude(face, shift)
        expected = face.area * abs(distance)
        if not blade.is_valid or not math.isclose(blade.volume, expected, rel_tol=5.e-8, abs_tol=1.e-7):
            raise ValueError('The cap does not sweep into one exact prismatic volume.')
        intersection = _solid_boolean(BRepAlgoAPI_Common, body, blade).volume
        occupied = expected if distance < 0. else 0.
        if not math.isclose(intersection, occupied, rel_tol=5.e-8, abs_tol=max(1.e-7, expected*1.e-8)):
            raise ValueError('Moving the cap would cross an unrelated feature or a non-prismatic wall.')
        operation = BRepAlgoAPI_Cut if distance < 0. else BRepAlgoAPI_Fuse
        output = _solid_boolean(operation, body, blade, positive=True)
        changed = (output.volume-body.volume) * (1. if distance > 0 else -1.)
        if not math.isclose(changed, expected, rel_tol=5.e-8, abs_tol=1.e-7):
            raise ValueError('The cap edit did not move the expected exact volume.')
        if len(output.faces()) != len(original):
            exact = _regenerate_uniform_prism(body, face, normal, distance, untouched, tol)
            if exact is None or not math.isclose(exact.volume, output.volume, rel_tol=5.e-8, abs_tol=1.e-7):
                raise ValueError('The cap movement would change unreviewed face topology.')
            output = exact
        result = list(output.faces())
        caps = [f for f in result if f.geom_type == cad.GeomType.PLANE and
                f.normal_at().dot(normal) > 1.-1.e-9 and _area_and_topology(moved, f, tol)]
        if len(caps) != 1:
            raise ValueError('The new cap did not preserve all original openings and its outline.')
        if any(not any(f.is_same(other) or f.geom_type == other.geom_type and _area_and_topology(f, other, tol)
                       for other in result) for f in untouched):
            raise ValueError('The offset would change a face outside the verified cap and its immediate walls.')
        return output
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not rebuild the exact prismatic cap.') from exc


def replace_prismatic_cap(body, cap, target, *, extend=False):
    """Move a cap to a parallel face or datum without changing its side walls."""
    if type(extend) is not bool:
        raise ValueError('Choose whether to use the whole replacement plane.')
    if isinstance(target, cad.Face):
        if target.geom_type != cad.GeomType.PLANE or not target.is_valid:
            raise ValueError('Preserving prismatic openings requires a planar replacement.')
        plane = cad.Plane(target)
    elif isinstance(target, cad.Plane):
        plane = target
    else:
        raise ValueError('Choose a planar face or work plane for a prismatic cap.')
    direction = cap.normal_at().normalized()
    if plane.z_dir.cross(direction).length > 1.e-9:
        raise ValueError('The replacement plane must be parallel to the prismatic cap.')
    distance = (plane.origin-cap.center()).dot(direction)
    return offset_prismatic_cap(body, cap, distance, coverage=target if isinstance(target, cad.Face) and not extend else None)


def offset_prismatic_caps(body, assignments):
    """Shift both opposed caps of one verified uniform extrusion independently."""
    if len(assignments) != 2 or not body.is_valid or any(face.geom_type != cad.GeomType.PLANE for face, _ in assignments):
        raise ValueError('A prismatic pair needs two opposed planar caps of a uniform extrusion.')
    (top, high_delta), (bottom, low_delta) = assignments
    if top.is_same(bottom) or any(sum(f.is_same(cap) for f in body.faces()) != 1 for cap in (top, bottom)):
        raise ValueError('Both caps must belong uniquely to the input body.')
    normal = top.normal_at().normalized()
    height = (top.center() - bottom.center()).dot(normal)
    tolerance = max(1.e-7, 1.e-9 * max(abs(height), abs(high_delta), abs(low_delta)))
    new_height = height + high_delta + low_delta
    if bottom.normal_at().dot(normal) > -1. + 1.e-9 or height <= tolerance:
        raise ValueError('The selected caps must have opposed normals and enclose a positive volume.')
    if new_height <= tolerance:
        raise ValueError('The two offset cap planes would cross or collapse.')
    if not _area_and_topology(top.moved(cad.Location(-height * normal)), bottom, tolerance):
        raise ValueError('The two caps must have identical translated footprints and through openings.')
    if any(not _proved_side(wall, normal) for wall in body.faces()
           if not wall.is_same(top) and not wall.is_same(bottom)):
        raise ValueError('The two caps must have straight side walls parallel to the extrusion direction.')
    original = cad.Solid.extrude(bottom, height * normal)
    if (not original.is_valid or len(original.faces()) != len(body.faces())
            or not math.isclose(original.volume, body.volume, rel_tol=5.e-8, abs_tol=tolerance**2)
            or not math.isclose(_solid_boolean(BRepAlgoAPI_Common, original, body).volume, body.volume,
                                rel_tol=5.e-8, abs_tol=tolerance**2)):
        raise ValueError('The stock contains blind, internal or nonuniform extrusion geometry.')
    new_bottom = bottom.moved(cad.Location(-low_delta * normal))
    result = cad.Solid.extrude(new_bottom, new_height * normal)
    new_top = top.moved(cad.Location(high_delta * normal))
    if (not result.is_valid or len(result.faces()) != len(body.faces())
            or not math.isclose(result.volume, top.area * new_height, rel_tol=5.e-8, abs_tol=tolerance**2)):
        raise ValueError('The prismatic offset did not preserve the reviewed walls and openings.')
    for moved in (new_bottom, new_top):
        matches = [f for f in result.faces() if f.geom_type == cad.GeomType.PLANE
                   and f.normal_at().dot(moved.normal_at()) >= 1. - 1.e-9
                   and _area_and_topology(moved, f, tolerance)]
        if len(matches) != 1:
            raise ValueError('Could not verify an offset cap and all its through openings.')
    return result
