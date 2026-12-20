"""Simultaneous exact replacements of cylindrical bores in uniform stock."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN
from OCP.gp import gp_Pnt

from UI.model.heal_prismatic_openings import _same_volume, verified_uniform_prism
from UI.model.offset_round_stock import _radial_sense
from UI.model.prismatic_face_offset import _area_and_topology
from UI.model.replace_round_support import _mapped_replacement
from UI.model.round_surface_support import support_of


@dataclass(frozen=True)
class _Bore:
    center: cad.Vector
    radius: float
    old_radius: float


def _map_job_indices(proof, body, jobs, selected):
    """The isolated proof retains the ordering of the source solid faces."""
    original = tuple(body.faces())
    known = {}
    for face, tool, extend in jobs:
        hits = [i for i in selected if original[i].is_same(face)]
        if len(hits) != 1 or hits[0] in known:
            raise ValueError('Each replacement must use one distinct support on the same solid.')
        known[hits[0]] = tool, extend
    return known


def _review_bore(proof, group, tool, extend, start, end):
    selected, = group.walls
    wall = proof.faces[selected]
    if (wall.geom_type != cad.GeomType.CYLINDER or not isinstance(tool, cad.Face)
            or tool.geom_type != cad.GeomType.CYLINDER or type(extend) is not bool):
        raise ValueError('A cylindrical through opening needs a coaxial cylindrical replacement.')
    rim = group.wire.edges()
    if len(rim) != 1 or rim[0].geom_type != cad.GeomType.CIRCLE or not rim[0].is_closed:
        raise ValueError('The entire cylindrical hole must have one exact circular rim.')
    wall_support = support_of(wall)
    if (not wall_support.full_wrap(wall) or _radial_sense(wall, wall_support) != -1.
            or wall_support.axis.cross(proof.normal).length > 1.e-9
            or abs(rim[0].radius - wall_support.base_radius) > proof.tolerance):
        raise ValueError('Select a complete cylindrical through-bore wall, not a sector or an outside wall.')
    center = rim[0].arc_center
    interval = sorted(wall_support.station(center + proof.normal*z) for z in (start, end))
    requested = _mapped_replacement(wall_support, support_of(tool), *interval, tool, extend)
    return _Bore(center, requested.base_radius, wall_support.base_radius)


def _circle_wire(center, normal, radius):
    return cad.Wire.make_circle(radius, cad.Plane(origin=center, z_dir=normal))


def _prove_clearance(profile, bores, tol):
    # The final bores are constant cylinders. Strict disk containment and
    # disjointness on one cap therefore hold for the entire solid, including
    # when both original bores are replaced with a different set of radii.
    perimeter = tuple(profile.edges())
    for i, bore in enumerate(bores):
        if not math.isfinite(bore.radius) or not tol < bore.radius <= 1.e6:
            raise ValueError('A replacement bore would close or exceed the supported radius.')
        rim_clearance = max(1.e-6, 8.*tol, bore.radius * 1.e-6)
        for previous in bores[:i]:
            if (previous.center - bore.center).length <= previous.radius + bore.radius + 2.*rim_clearance:
                raise ValueError('The replacement bores would intersect or touch.')
        if BRepClass_FaceClassifier(profile.wrapped, gp_Pnt(*bore.center), tol).State() != TopAbs_IN:
            raise ValueError('The replacement bore is outside the material or inside another opening.')
        center = cad.Vertex(*bore.center)
        distances = [center.distance_to(edge) for edge in perimeter]
        if (not distances or not all(math.isfinite(d) for d in distances)
                or min(distances) <= bore.radius + rim_clearance):
            raise ValueError('A replacement bore would reach an unselected opening or the outside boundary.')


def _prove_new_walls(result, bores, normal, start, end, tolerance):
    walls = [f for f in result.faces() if f.geom_type == cad.GeomType.CYLINDER]
    for bore in bores:
        found = []
        for wall in walls:
            current = support_of(wall)
            if (abs(current.base_radius-bore.radius) > tolerance
                    or current.axis.cross(normal).length > 1.e-9
                    or (current.center-bore.center).cross(normal).length > tolerance):
                continue
            ends = sorted((current.point(z)-bore.center).dot(normal) for z in (current.start, current.end))
            if (current.full_wrap(wall) and _radial_sense(wall, current) == -1.
                    and all(abs(a-b) <= tolerance for a,b in zip(ends, (start, end), strict=True))):
                found.append(wall)
        if len(found) != 1:
            raise ValueError('The rebuilt solid does not contain every reviewed cylindrical through bore.')


def replace_prismatic_bores(body, jobs, cap_loader):
    """Replace cylindrical openings and optionally parallel caps together."""
    proof, selected = verified_uniform_prism(body, [face for face, _, _ in jobs])
    assignments = _map_job_indices(proof, body, jobs, selected)
    normal, tol = proof.normal, proof.tolerance
    start, end = 0., proof.height
    coverage = []
    for i, side in zip(proof.cap_indices, (-1, 1), strict=True):
        if i not in assignments:
            continue
        plane, delta, patch = cap_loader(proof.faces[i], *assignments.pop(i))
        coverage.append((plane, patch))
        if side < 0:
            start = -delta
        else:
            end += delta
    if end - start <= tol:
        raise ValueError('The replacement cap planes would cross or collapse.')
    if not assignments or proof.outer.walls.intersection(assignments):
        raise ValueError('Select one or more complete cylindrical through bores, not the outside walls.')
    retained, bores, consumed = [], [], set()
    for opening in proof.openings:
        hits = opening.walls.intersection(assignments)
        if not hits:
            retained.append(opening.wire)
        elif len(opening.walls) == 1 and opening.walls == hits:
            index, = hits
            bores.append(_review_bore(proof, opening, *assignments[index], start, end))
            consumed.add(index)
        else:
            raise ValueError('Choose a complete cylindrical opening with one axial wall.')
    if consumed != set(assignments):
        raise ValueError('An assigned through-bore wall does not belong to one reviewed opening.')
    available = cad.Face(proof.outer.wire, retained)
    if not available.is_valid:
        raise ValueError('Could not isolate the original footprint and the unselected openings.')
    _prove_clearance(available, bores, tol)
    openings = retained + [_circle_wire(bore.center, normal, bore.radius) for bore in bores]
    profile = cad.Face(proof.outer.wire, openings)
    expected_area = proof.caps[0].area + math.pi * sum(x.old_radius**2-x.radius**2 for x in bores)
    if (not profile.is_valid or not _same_volume(profile.area, expected_area, tol)
            or len(profile.inner_wires()) != len(proof.openings)):
        raise ValueError('The new circular openings did not preserve the reviewed footprint.')
    low = profile.moved(cad.Location(normal * start))
    high = profile.moved(cad.Location(normal * end))
    result = cad.Solid.extrude(low, normal * (end-start))
    if (not result.is_valid or len(result.shells()) != 1 or len(result.faces()) != len(proof.faces)
            or not _same_volume(result.volume, expected_area*(end-start), tol)):
        raise ValueError('Could not rebuild one valid solid with the exact replacement bores.')
    for expected in (low, high):
        checked = [face for face in result.faces() if face.geom_type == cad.GeomType.PLANE
                   and _area_and_topology(expected, face, tol)]
        if len(checked) != 1:
            raise ValueError('Could not verify the new end profile and every unselected opening.')
    _prove_new_walls(result, bores, normal, start, end, tol)
    return result, coverage, tol
