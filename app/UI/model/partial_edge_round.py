"""Restore one straight quarter-round between two tangent toroidal corners."""
from math import isclose, pi

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
from OCP.Standard import Standard_Failure

from UI.model.solid_topology import has_closed_edges
from UI.model.heal_face_partitions import _area_covered
from UI.model.offset_face_chain import TangentFaceGraph, _tangent
from UI.model.prismatic_face_offset import _solid_boolean
from UI.model.split_face_review import native_face_area


def _same_patch(left, right):
    # Equal areas and full overlap prove coincidence. _area_covered performs
    # the intersection on isolated copies, preserving the stock's display mesh.
    return (left.geom_type == right.geom_type and len(left.edges()) == len(right.edges())
            and len(left.inner_wires()) == len(right.inner_wires())
            and isclose(native_face_area(left), native_face_area(right), rel_tol=5.e-8)
            and _area_covered(left, right, 1.e-7, advanced=True))


def _filler(body, selected):
    if len(selected) != 1:
        return None
    pick, = selected
    if pick.geom_type != cad.GeomType.CYLINDER or len(pick.edges()) != 4:
        return None

    graph = TangentFaceGraph(body)
    if pick not in graph.faces:
        return None
    index = graph.faces.index(pick)
    face = graph.faces[index]
    neighbors = graph._edges_of_body(0)[index]
    if len(neighbors) != 4 or len({j for j, _, _ in neighbors}) != 4:
        return None

    # Only the two straight rails may border planar supports. In particular,
    # leave ordinary through rounds and spherical corner junctions alone.
    arcs = []
    for j, _, edge in neighbors:
        other = graph.faces[j]
        if edge.geom_type == cad.GeomType.LINE and other.geom_type == cad.GeomType.PLANE:
            p = edge.position_at(.5)
            if (face.normal_at(p) - other.normal_at()).length > 1.e-8:
                return None
        elif edge.geom_type == cad.GeomType.CIRCLE and other.geom_type == cad.GeomType.TORUS:
            torus = BRepAdaptor_Surface(other.wrapped).Torus()
            # A rim meets the torus along a meridian. A vertical corner
            # between two rounded rims meets each torus at its outer equator.
            radii = (torus.MinorRadius(), torus.MajorRadius() + torus.MinorRadius())
            if (not any(isclose(r, face.radius, abs_tol=1.e-7) for r in radii)
                    or not isclose(edge.radius, face.radius, abs_tol=1.e-7)
                    or not isclose(edge.length / edge.radius, pi / 2, abs_tol=1.e-8)
                    or not _tangent(edge, face, other)):
                return None
            arcs.append(edge)
        else:
            return None
    if len(arcs) != 2:
        return None

    # The tangent lines at the ends of a quarter circle meet at the fourth
    # vertex of a square. Extrude that missing section only between the arcs.
    first, last = arcs
    a, b = first.start_point(), first.end_point()
    corner = a + b - first.arc_center
    direction = last.arc_center - first.arc_center
    profile = cad.Wire([cad.Edge.make_three_point_arc(a, first.position_at(.5), b),
                        cad.Edge.make_line(b, corner), cad.Edge.make_line(corner, a)])
    filler = cad.Solid.extrude(cad.Face(profile), direction)
    contact, = filler.faces().filter_by(cad.GeomType.CYLINDER)
    point = face.position_at(.5, .5)
    if (not _same_patch(face, contact) or face.normal_at(point).dot(contact.normal_at(point)) > -.999999
            or not isclose(filler.volume, direction.length * face.radius ** 2 * (1 - pi / 4), rel_tol=1.e-7)):
        return None
    return filler


def _matches(before, selected, after, filler):
    gain = after.volume - before.volume
    if (not after.is_valid or not has_closed_edges(after) or len(after.shells()) != len(before.shells())
            or gain <= 0 or not isclose(gain, filler.volume, rel_tol=1.e-7, abs_tol=1.e-8)):
        return False

    # Keep both support extensions and both end caps distinct. A global
    # same-domain cleanup could erase unrelated subdivisions in the stock.
    expected = set(before.faces()).difference(selected)
    expected.update(filler.faces().filter_by(cad.GeomType.PLANE))
    actual = set(after.faces())
    if len(actual) != len(expected):
        return False
    unmatched = actual - expected
    for old in expected - actual:
        # A non-destructive fuse may copy faces incident to a rail vertex.
        match = next((f for f in unmatched if _same_patch(old, f)), None)
        if match is None:
            return False
        point = old.position_at(.5, .5)
        if old.normal_at(point).dot(match.normal_at(point)) < .999999:
            return False
        unmatched.remove(match)
    return not unmatched


def try_partial_round(body: cad.Solid, selected: tuple[cad.Face, ...]) -> cad.Solid | None:
    """Return a checked, bounded extension of one external fillet, if applicable."""
    try:
        filler = _filler(body, selected)
        if filler is None:
            return None
        # A bounded union also exposes any interference with distant stock.
        # Leave automatic cleanup off so only the contact face disappears.
        after, = _solid_boolean(BRepAlgoAPI_Fuse, body, filler).solids()
        return after if _matches(body, selected, after, filler) else None
    except (ValueError, RuntimeError, Standard_Failure):
        return None


def verify_partial_round(before: cad.Solid, selected: tuple[cad.Face, ...], after: cad.Solid) -> bool:
    """Independently verify the restored corner and every surviving patch."""
    if not isinstance(after, cad.Solid):
        return False
    try:
        filler = _filler(before, selected)
        return filler is not None and _matches(before, selected, after, filler)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
