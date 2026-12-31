"""Remove a bulge or depression from a bounded free-form panel.

Keep the actual rim curves. For a non-planar natural four-sided patch,
interpolate the four sides by a Coons surface in the original tensor-product
basis. Intersect independent drill walls with the recovered panel.
"""
from collections import Counter
from math import isclose, isfinite

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools_ReShape
from OCP.Geom import Geom_BSplineSurface, Geom_BezierSurface
from OCP.GeomAbs import GeomAbs_Line, GeomAbs_BSplineCurve, GeomAbs_BezierCurve
from OCP.gp import gp_Pnt
from OCP.Standard import Standard_Failure
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from UI.model.heal_native_through import _isolated_review
from UI.model.heal_worker import encode
from UI.model.offset_face_chain import _tangent
from UI.model.repair_review import remember_repair
from UI.model.skin_openings import retrim_drills
from UI.model.solid_topology import has_closed_edges


SKINS = frozenset((cad.GeomType.BSPLINE, cad.GeomType.BEZIER))
_ERRORS = (ValueError, RuntimeError, Standard_Failure)


def _coordinates(surface, axis):
    """Coefficients reproducing a linear ramp in this clamped basis."""
    count = getattr(surface, 'Nb' + axis + 'Poles')()
    if isinstance(surface, Geom_BezierSurface):
        return np.linspace(0., 1., count)
    degree = getattr(surface, axis + 'Degree')()
    knots = np.array(list(getattr(surface, axis + 'KnotSequence')()))
    if (len(knots) != count + degree + 1 or knots[0] != knots[degree]
            or knots[-1] != knots[count] or knots[0] >= knots[-1]):
        raise ValueError('A natural boundary requires clamped knots.')
    knots = (knots - knots[0]) / (knots[-1] - knots[0])
    return np.array([knots[i + 1:i + degree + 1].mean() for i in range(count)])


def _natural_boundary(face, surface):
    """Prove that every trim lies on a fixed outer row or column."""
    bounds = surface.Bounds()
    sides = set()
    for edge in face.outer_wire().edges():
        curve = BRepAdaptor_Curve2d(edge.wrapped, face.wrapped)
        kind = curve.GetType()
        if kind == GeomAbs_Line:
            points = [curve.Value(t) for t in (curve.FirstParameter(), curve.LastParameter())]
        elif kind in (GeomAbs_BSplineCurve, GeomAbs_BezierCurve):
            basis = curve.BSpline() if kind == GeomAbs_BSplineCurve else curve.Bezier()
            points = [basis.Pole(i) for i in range(1, basis.NbPoles() + 1)]
        else:
            return False
        matching = [i for i, t in enumerate(bounds)
                    if all(abs((p.X() if i < 2 else p.Y()) - t)
                           <= 1.e-9 * abs(bounds[i ^ 1] - t) for p in points)]
        if len(matching) != 1:
            return False
        sides.add(matching[0])
    return len(sides) == 4


def _coons(face, others, tolerance):
    # _isolated_review made a deep copy. The edge p-curves remain exact
    # because no control point or weight on any of the four rims is edited.
    surface = BRep_Tool.Surface_s(face.wrapped, TopLoc_Location())
    if (not isinstance(surface, (Geom_BSplineSurface, Geom_BezierSurface))
            or surface.IsUPeriodic() or surface.IsVPeriodic()
            or surface.NbUPoles() * surface.NbVPoles() > 16384
            or not _natural_boundary(face, surface)
            or any(BRep_Tool.Surface_s(f.wrapped, TopLoc_Location()) is surface for f in others)):
        return False
    u, v = (_coordinates(surface, axis) for axis in ('U', 'V'))
    if min(len(u), len(v)) < 3:
        return False

    def row(i, j):
        weight = surface.Weight(i, j)
        return np.array((*surface.Pole(i, j).Coord(), 1.)) * weight

    # Homogeneous coordinates preserve the weights of rational boundaries.
    left = np.array([row(1, j + 1) for j in range(len(v))])
    right = np.array([row(len(u), j + 1) for j in range(len(v))])
    changed = False
    for i, s in enumerate(u[1:-1], 2):
        strip = (1. - s) * left + s * right
        lower = row(i, 1) - strip[0]
        upper = row(i, len(v)) - strip[-1]
        for j, t in enumerate(v[1:-1], 2):
            p = strip[j - 1] + (1. - t) * lower + t * upper
            if not np.isfinite(p).all() or p[3] < 1.e-10:
                return False
            point = gp_Pnt(*(p[:3] / p[3]))
            changed |= surface.Pole(i, j).Distance(point) > tolerance
            surface.SetPole(i, j, point, float(p[3]))
    return changed


def _skin(stock, faces, indices, tolerance):
    rewrite = BRepTools_ReShape()
    for i in indices:
        face = faces[i]
        holes = face.inner_wires()
        if holes and len(indices) != 1:
            return None
        wire = face.outer_wire()
        edges = set(wire.edges())
        boundary = set(face.edges()) if holes else edges
        neighbors = {f: boundary.intersection(f.edges()) for k, f in enumerate(faces) if k != i}
        touching = {f for f, common in neighbors.items() if not edges.isdisjoint(common)}
        if (len(touching) < 3 or any(faces[j] in touching for j in indices)
                or any(_tangent(e, face, f) for f in touching for e in edges & neighbors[f])):
            return None
        # OnlyPlane checks the complete wire, including curved sides.
        builder = BRepBuilderAPI_MakeFace(wire.wrapped, True)
        if builder.IsDone():
            cap = cad.Face(builder.Face())
            first = wire.edges()[0]
            use, = [e for e in cap.edges() if e == first]
            if use.wrapped.Orientation() != first.wrapped.Orientation():
                cap = -cap
        else:
            # The old mouth curves belong to the deformed surface only.
            cap = face
            if holes:
                strip = BRepTools_ReShape()
                for hole in holes:
                    strip.Remove(hole.wrapped)
                cap = cad.Face(TopoDS.Face_s(strip.Apply(face.wrapped)))
            if not _coons(cap, neighbors, tolerance):
                return None
            if not holes:
                continue
        if not cap.is_valid or set(cap.edges()) != edges:
            return None
        if holes:
            cap = retrim_drills(rewrite, cap, holes, neighbors, tolerance)
        rewrite.Replace(face.wrapped, cap.wrapped)
    result = cad.Solid(TopoDS.Solid_s(rewrite.Apply(stock.wrapped)))
    if (len(result.faces()) != len(faces) or not has_closed_edges(result) or not result.is_valid
            or not isfinite(result.volume) or result.volume <= 1.e-8
            or not BRepAlgoAPI_Check(result.wrapped, False, True).IsValid()):
        return None
    return result


def try_remove_skin(body, selected):
    if not selected or any(f.geom_type not in SKINS for f in selected):
        return None
    try:
        result = _skin(*_isolated_review(body, selected))
        if result is not None and not isclose(result.volume, body.volume, rel_tol=1.e-12, abs_tol=1.e-9):
            return remember_repair(body, selected, result)
    except _ERRORS:
        pass
    return None


def verify_skin(before, selected, after):
    expected = try_remove_skin(before, selected)
    return (expected is not None and after.is_valid and has_closed_edges(after)
            and Counter(encode(f.wrapped) for f in expected.faces())
            == Counter(encode(f.wrapped) for f in after.faces()))
