"""Native tolerant sewing on one explicitly selected rectangular hinge."""

import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_Sewing
from OCP.GeomAbs import GeomAbs_BSplineCurve, GeomAbs_Line
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.surface_body import (SewnSurfaceBody, TOLERANT_OPEN_SHELL_KIND, _SEAM_EPSILON,
                                   resolve_planar_extend_edge)



def tolerant_stitch_source(parameters):
    identity = parameters.get('second_surface_id')
    if (set(parameters) != {'first_edge', 'second_edge', 'second_surface_id', 'max_gap'}
            or not isinstance(identity, str) or not identity):
        raise ValueError('Choose two rectangular surfaces, one edge on each, and a maximum gap.')
    return identity


def _endpoints(edge):
    return tuple(edge.position_at(i) for i in (0, 1))


def _paired_deviation(a, b):
    return min(max((p - q).length for p, q in zip(a, order)) for order in (b, b[::-1]))


def _full_parallel_gap(a, b):
    a0, a1 = _endpoints(a)
    b0, b1 = _endpoints(b)
    if (a1 - a0).dot(b1 - b0) < 0.:
        b0, b1 = b1, b0
    offset = b0 - a0
    if ((b1 - a1 - offset).length > _SEAM_EPSILON
            or abs(offset.dot((a1 - a0).normalized())) > _SEAM_EPSILON):
        return math.inf
    # For two verified straight segments with aligned endpoints, the
    # maximum Euclidean segment separation is their normal offset.
    return offset.length


def _on_hinge(base, fixed, lifted, lifted_edges):
    normal = base.normal_at()
    initial = base.center()
    p, q = _endpoints(fixed)
    a, b = _endpoints(lifted)
    difference = (p + q) * .5 - (a + b) * .5
    fixed_on_hinge = difference.cross(normal).length <= _SEAM_EPSILON
    if not fixed_on_hinge:
        return False
    signed = (a - initial).dot(normal)
    if abs(signed) <= _SEAM_EPSILON:
        return False
    direction = 1. if signed > 0. else -1.
    return all(direction * (point - initial).dot(normal) >= abs(signed) - _SEAM_EPSILON
               for edge in lifted_edges for point in _endpoints(edge))


def _surface_curve_endpoints(edge, face, surface):
    curve = BRepAdaptor_Curve2d(edge.wrapped, face.wrapped)
    kind = curve.GetType()
    if kind == GeomAbs_BSplineCurve:
        spline = curve.BSpline()
        if spline.Degree() != 1 or spline.NbPoles() != 2 or spline.IsRational():
            raise ValueError('The fitted shared edge no longer has a verified straight trim on both faces.')
    elif kind != GeomAbs_Line:
        raise ValueError('Sewing changed a rectangular trim into an unsupported curve.')
    ends = (curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter()))
    return tuple(cad.Vector(surface.Value(uv.X(), uv.Y()).Coord()) for uv in ends)


def exact_face_after_tolerant_unstitch(source):
    """Recover its own planar trim, not the shared approximate 3D seam."""
    from UI.model.surface_body import SurfaceBody, rectangular_surface_edges

    error = 'Could not extract the independent rectangle from its tolerant seam.'
    if source.geom_type != cad.GeomType.PLANE or len(source.edges()) != 4 or source.inner_wires():
        raise ValueError(error)
    adaptor = BRepAdaptor_Surface(source.wrapped, True)
    boundary = [_surface_curve_endpoints(edge, source, adaptor) for edge in source.edges()]
    remaining = list(boundary)
    start, end = remaining.pop(0)
    corners = [start, end]
    while remaining:
        matches = [(index, order) for index, edge in enumerate(remaining) for order in (edge, edge[::-1])
                   if (order[0] - corners[-1]).length <= _SEAM_EPSILON]
        if len(matches) != 1:
            raise ValueError(error)
        index, pair = matches[0]
        remaining.pop(index)
        corners.append(pair[1])
    if (corners.pop() - corners[0]).length > _SEAM_EPSILON:
        raise ValueError(error)
    polygon = cad.Face(cad.Wire.make_polygon(corners, close=True))
    segments = rectangular_surface_edges(SurfaceBody(polygon))
    trim = [_endpoints(edge) for edge in segments]
    matches = [{i for i, current in enumerate(trim) if _paired_deviation(reference, current) <= _SEAM_EPSILON}
               for reference in boundary]
    normal = source.normal_at()
    if (not polygon.is_valid or any(len(indices) != 1 for indices in matches) or len(set.union(*matches)) != 4
            or not math.isclose(polygon.area, source.area, rel_tol=1.e-9, abs_tol=1.e-9)
            or abs(polygon.normal_at().dot(normal)) < 1. - 1.e-9):
        raise ValueError(error)
    return -polygon if polygon.normal_at().dot(normal) < 0. else polygon


def sew_open_shell_with_tolerance(first, second, first_id, parameters, number):
    second_id = tolerant_stitch_source(parameters)
    first_edges, ai = resolve_planar_extend_edge(first, first_id, parameters['first_edge'])
    second_edges, bi = resolve_planar_extend_edge(second, second_id, parameters['second_edge'])
    max_gap = number(parameters['max_gap'])
    if not math.isfinite(max_gap) or not .0001 <= max_gap <= .1:
        raise ValueError('The maximum gap must be between 0.0001 and 0.1 mm.')
    source = (first.face, second.face)
    if abs(source[0].normal_at().dot(source[1].normal_at())) > 1.e-10:
        raise ValueError('Tolerant Stitch currently needs two perpendicular rectangular surfaces.')
    a, b = first_edges[ai], second_edges[bi]
    gap = _full_parallel_gap(a, b)
    if not _SEAM_EPSILON < gap <= max_gap + _SEAM_EPSILON:
        raise ValueError('The full selected edges must be parallel, aligned at their ends, and within the maximum gap.')
    if not (_on_hinge(source[0], a, b, second_edges) or _on_hinge(source[1], b, a, first_edges)):
        raise ValueError('One edge must lie at the planes’ hinge, with the other rectangle lifted away from it.')
    if sum(_full_parallel_gap(u, v) <= max_gap + _SEAM_EPSILON for u in first_edges for v in second_edges) != 1:
        raise ValueError('Other edges are also within the maximum gap. Choose a smaller unambiguous tolerance.')
    # No realignment or gap fill. OCC uses a shared tolerant topological edge
    # with two original support-plane trims. A small numerical allowance
    # prevents an exactly-on-limit distance from failing a strict comparison.
    sewing = BRepBuilderAPI_Sewing(max_gap + _SEAM_EPSILON, True, True, False, False)
    sewing.SetLocalTolerancesMode(False)
    for face in source:
        copy = BRepBuilderAPI_Copy(face.wrapped, True, False)
        if not copy.IsDone():
            raise ValueError('Could not copy the exact source faces.')
        sewing.Add(copy.Shape())
    sewing.Perform()
    output = sewing.SewedShape()
    if (output.IsNull() or output.ShapeType() != TopAbs_SHELL or output.Closed()
            or sewing.NbContigousEdges() != 1 or sewing.NbFreeEdges() != 6
            or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()):
        raise ValueError('OCC could not create one open shell with a single shared tolerant edge.')
    shell = cad.Shell(TopoDS.Shell_s(output))
    faces = tuple(shell.faces())
    if len(faces) != 2 or not shell.is_valid or shell.solids() or len(shell.edges()) != 7:
        raise ValueError('The tolerant seam did not produce a valid two-face shell.')
    ordered = tuple(next((face for face in faces if face.normal_at().cross(original.normal_at()).length <= 1.e-10),
                         None) for original in source)
    if any(face is None for face in ordered):
        raise ValueError('OCC changed the original support planes.')
    if ordered[0].normal_at().dot(source[0].normal_at()) < 0.:
        shell = cad.Shell(TopoDS.Shell_s(shell.wrapped.Reversed()))
        oriented = list(shell.faces())
        ordered = tuple(next(face for face in oriented if face.is_same(item)) for item in ordered)
    paired = [[edge for edge in face.edges()] for face in ordered]
    shared = [edge for edge in paired[0] if any(edge.is_same(other) for other in paired[1])]
    if len(shared) != 1 or shared[0].geom_type != cad.GeomType.LINE:
        raise ValueError('The selected edges were not made into a true shared straight B-rep edge.')
    seam, = shared
    max_deviation = 0.
    kernel_tolerance = 0.
    for face, original, original_edges, surface_edges, intended in zip(
            ordered, source, (first_edges, second_edges), paired, (a, b)):
        if (face.geom_type != cad.GeomType.PLANE or not face.is_valid or face.inner_wires()
                or not face.outer_wire().is_closed or len(surface_edges) != 4
                or not math.isclose(original.area, face.area, rel_tol=1.e-9, abs_tol=1.e-9)):
            raise ValueError('OCC changed a selected rectangular surface or its boundary.')
        support = BRepAdaptor_Surface(face.wrapped, True)
        used = set()
        for edge in surface_edges:
            if edge.geom_type != cad.GeomType.LINE:
                raise ValueError('OCC changed one of the straight rectangular edges.')
            trim = _surface_curve_endpoints(edge, face, support)
            matches = [i for i, old in enumerate(original_edges) if _paired_deviation(trim, _endpoints(old)) <= _SEAM_EPSILON]
            if (len(matches) != 1 or matches[0] in used
                    or edge.is_same(seam) != original_edges[matches[0]].is_same(intended)):
                raise ValueError('OCC moved a source trim or selected a different edge as the seam.')
            used.add(matches[0])
            # All curves were proved linear. Endpoint pairing therefore bounds
            # separation over the entire edge, not just the measured samples.
            max_deviation = max(max_deviation, _paired_deviation(trim, _endpoints(edge)))
            kernel_tolerance = max(kernel_tolerance, BRep_Tool.Tolerance_s(edge.wrapped),
                                   *(BRep_Tool.Tolerance_s(v.wrapped) for v in edge.vertices()))
    if (not math.isfinite(kernel_tolerance) or kernel_tolerance > 1.1 * max_gap + _SEAM_EPSILON
            or max_deviation > gap + _SEAM_EPSILON):
        raise ValueError('The native seam could not be kept within the declared geometric allowance.')
    free = tuple(edge for edge in shell.edges() if not edge.is_same(seam))
    return SewnSurfaceBody(shell, free, ordered, (first_id, second_id), operation=TOLERANT_OPEN_SHELL_KIND,
                           seam_gap_mm=gap, geometric_bound_mm=max_deviation, kernel_tolerance_mm=kernel_tolerance)
