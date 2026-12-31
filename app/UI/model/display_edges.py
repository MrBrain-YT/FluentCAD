"""Tessellate CAD boundary curves independently of face-triangle interiors."""
from dataclasses import dataclass
import math

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GCPnts import GCPnts_TangentialDeflection
from OCP.Standard import Standard_Failure
import pyvista as pv


DISPLAY_EDGE_ID = 'cad_edge_id'


@dataclass(frozen=True)
class DisplayCurve:
    edge_id: int
    bodies: frozenset
    seam: bool
    points: np.ndarray

    def visible(self, hidden, include_seams=False):
        return (include_seams or not self.seam) and (
            not self.bodies or not self.bodies.issubset(hidden))


def _edge_ownership(bodies):
    result = {}
    for index, body in enumerate(bodies):
        for edge in body.edges():
            result.setdefault(edge, set()).add(index)
    return result


def _seam_edges(part):
    # A periodic face stores the same topological edge on both sides of
    # its parameter domain. This seam is not a visible crease by default.
    incidents = {}
    closed = set()
    for face in part.faces():
        for edge in set(face.edges()):
            incidents[edge] = incidents.get(edge, 0) + 1
            if BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped):
                closed.add(edge)
    return {edge for edge in closed if incidents[edge] == 1}


def sample_display_edge(edge, linear_deflection, angular_deflection):
    """Return curvature-adaptive display points in the underlying curve's direction."""
    if BRep_Tool.Degenerated_s(edge.wrapped):
        return None
    curve = BRepAdaptor_Curve(edge.wrapped)
    sampler = GCPnts_TangentialDeflection(curve, angular_deflection, linear_deflection, 2)
    if sampler.NbPoints() < 2:
        return None
    points = np.asarray([sampler.Value(index).Coord() for index in range(1, sampler.NbPoints() + 1)],
                        dtype=np.float64)
    if not np.all(np.isfinite(points)):
        return None
    return points


def build_display_curves(part, *, linear_deflection=None, angular_deflection=.12):
    """Sample each real BRep edge once, retaining its original topology index.

    Hidden bodies should be masked against the returned samples instead of
    sampling again on every visibility change. The overlay never needs to
    become a pick target: model selection still belongs to the solid actor.
    """
    if linear_deflection is None:
        size = part.bounding_box().size
        linear_deflection = max(1.e-5, math.hypot(*size) * .00035)
    if (not math.isfinite(linear_deflection) or linear_deflection <= 0
            or not math.isfinite(angular_deflection) or not 0 < angular_deflection <= math.pi):
        raise ValueError('Invalid display-curve tolerance.')
    owners = _edge_ownership(part.solids())
    seams = _seam_edges(part)
    curves = []
    for edge_id, edge in enumerate(part.edges()):
        points = sample_display_edge(edge, linear_deflection, angular_deflection)
        if points is not None:
            curves.append(DisplayCurve(edge_id, frozenset(owners.get(edge, [])), edge in seams, points))
    return tuple(curves)


def display_edge_mesh(curves, hidden=(), *, include_seams=False):
    """Pack one VTK line cell per visible CAD edge, not per curve segment."""
    hidden = set(hidden)
    paths = [curve for curve in curves if curve.visible(hidden, include_seams)]
    if not paths:
        return pv.PolyData()
    sizes = np.asarray([len(curve.points) for curve in paths], dtype=np.int64)
    starts = np.concatenate(([0], np.cumsum(sizes[:-1])))
    connectivity = np.zeros(int(sizes.sum()) + len(sizes), dtype=np.int64)
    starts = starts + np.arange(len(sizes), dtype=np.int64)
    connectivity[starts] = sizes
    cells = np.ones(len(connectivity), dtype=bool)
    cells[starts] = False
    connectivity[cells] = np.arange(int(sizes.sum()), dtype=np.int64)
    mesh = pv.PolyData(np.concatenate([curve.points for curve in paths]), lines=connectivity)
    mesh.cell_data[DISPLAY_EDGE_ID] = np.asarray([curve.edge_id for curve in paths], dtype=np.int32)
    return mesh


def posed_display_curves(previous, current, curves):
    """Keep the original samples only for a verified one-to-one rigid pose."""
    if not curves or previous is None or current is None:
        return None
    try:
        old, new = previous.entities('Solid'), current.entities('Solid')
        if not old or len(old) != len(new):
            return None
        poses = []
        for a, b in zip(old, new, strict=True):
            if not a.IsPartner(b) or a.Orientation() != b.Orientation():
                return None
            delta = b.Location().Divided(a.Location())
            tr = delta.Transformation()
            if tr.IsNegative() or abs(tr.ScaleFactor() - 1.) > 1.e-10:
                return None
            matrix = None if delta.IsIdentity() else np.array(
                [[tr.Value(i, j) for j in (1, 2, 3, 4)] for i in (1, 2, 3)])
            poses.append((delta, matrix))
        before, after = previous.entities('Edge'), current.entities('Edge')
        if len(before) != len(after):
            return None
        output = []
        for curve in curves:
            if not curve.bodies:
                return None
            i = curve.edge_id
            # A genuinely shared boundary is safe when all owners carry
            # the same edge to the same location and orientation.
            if not all(before[i].Moved(poses[j][0]).IsEqual(after[i]) for j in curve.bodies):
                return None
            _, matrix = poses[next(iter(curve.bodies))]
            if matrix is None:
                output.append(curve)
            else:
                points = curve.points @ matrix[:, :3].T + matrix[:, 3]
                output.append(DisplayCurve(i, curve.bodies, curve.seam, points))
        return tuple(output)
    except (AttributeError, IndexError, TypeError, ValueError, Standard_Failure):
        return None
