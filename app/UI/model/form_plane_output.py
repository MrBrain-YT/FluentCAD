"""Publish an exact ordinary surface from an earlier editable Form Plane."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS

from UI.model.form_plane import FORM_PLANE_KIND

FORM_PLANE_OUTPUT_KIND = 'form_plane_surface_result'
FORM_PLANE_OUTPUT_ARCHIVE = 766


def _exact_spline(face, *, trimmed=False):
    if (not face.is_valid or face.geom_type != cad.GeomType.BSPLINE
            or len(face.outer_wire().edges()) != 4 or (not trimmed and face.inner_wires())
            or not math.isfinite(face.area) or face.area <= 0.):
        raise ValueError('The Form Plane must produce one valid, four-sided native spline face.')
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    spline = adaptor.BSpline()
    limits = (adaptor.FirstUParameter(), adaptor.LastUParameter(),
              adaptor.FirstVParameter(), adaptor.LastVParameter())
    if not all(map(math.isfinite, limits)):
        raise ValueError('The Form Plane has nonfinite spline bounds.')
    return spline, limits


def _copy_matches(original, result, *, trimmed=False):
    first, domain = _exact_spline(original, trimmed=trimmed)
    second, copied_domain = _exact_spline(result, trimmed=trimmed)
    if domain != copied_domain or original.wrapped.Orientation() != result.wrapped.Orientation():
        return False

    def axis_signature(spline, axis):
        degree, count, knots, knot, multiplicity, periodic = (
            getattr(spline, name) for name in (axis+'Degree', 'Nb'+axis+'Poles', 'Nb'+axis+'Knots',
                                              axis+'Knot', axis+'Multiplicity', 'Is'+axis+'Periodic'))
        return degree(), count(), periodic(), tuple((knot(i), multiplicity(i)) for i in range(1, knots()+1))

    for axis in 'UV':
        if axis_signature(first, axis) != axis_signature(second, axis):
            return False
    for i in range(1, first.NbUPoles()+1):
        for j in range(1, first.NbVPoles()+1):
            if (first.Pole(i, j).Distance(second.Pole(i, j)) > 1.e-10
                    or first.Weight(i, j) != second.Weight(i, j)):
                return False
    return True


def _certify_copied_chart_topology(original, copied, builder):
    """Use OCCT's copy map to certify the actual four sides and vertices."""
    from UI.model.form_bridge_quilt import _chart_boundary_edges

    old, new = _chart_boundary_edges(original), _chart_boundary_edges(copied)
    if (original.wrapped.IsPartner(copied.wrapped)
            or BRep_Tool.Surface_s(original.wrapped) == BRep_Tool.Surface_s(copied.wrapped)):
        return False

    def mapped(source, target):
        return (not source.wrapped.IsPartner(target.wrapped)
                and builder.ModifiedShape(source.wrapped).IsSame(target.wrapped)
                and source.wrapped.Orientation() == target.wrapped.Orientation()
                and BRep_Tool.Tolerance_s(source.wrapped) == BRep_Tool.Tolerance_s(target.wrapped))

    if not all(mapped(old[side], new[side]) and old[side].geom_type == new[side].geom_type
               and abs(old[side].length - new[side].length) <= 1.e-9 for side in old):
        return False
    old_vertices, new_vertices = tuple(original.vertices()), tuple(copied.vertices())
    if len(old_vertices) != 4 or len(new_vertices) != 4:
        return False
    matched = set()
    for vertex in old_vertices:
        candidates = tuple(index for index, target in enumerate(new_vertices)
                           if mapped(vertex, target) and (vertex.center() - target.center()).length <= 1.e-10)
        if len(candidates) != 1 or candidates[0] in matched:
            return False
        matched.add(candidates[0])
    return len(matched) == 4


def copy_exact_form_face(original, *, copy_error, match_error):
    """Copy and certify the exact complete native spline chart and topology."""
    from UI.model.form_bridge_quilt import _chart_boundary_edges, _SEAM_TOL
    from UI.model.form_tolerance_findings import measured_face_tolerance

    try:
        _exact_spline(original)
        if measured_face_tolerance(original, 'source', _SEAM_TOL) is not None:
            raise ValueError('The original Form face exceeds the reviewed tolerance.')
        _chart_boundary_edges(original)
        builder = BRepBuilderAPI_Copy(original.wrapped, True, False)
        if not builder.IsDone() or builder.Shape().IsNull():
            raise ValueError(copy_error)
        face = cad.Face(TopoDS.Face_s(builder.Shape()))
        if (measured_face_tolerance(face, 'copy', _SEAM_TOL) is not None
                or BRep_Tool.Tolerance_s(original.wrapped) != BRep_Tool.Tolerance_s(face.wrapped)
                or not (_copy_matches(original, face) and _certify_copied_chart_topology(original, face, builder))):
            raise ValueError(match_error)
    except Standard_Failure as error:
        raise ValueError(copy_error) from error
    return face


def build_form_plane_output(source, args):
    """Leave source history intact, with its own face and exact B-rep copy."""
    from UI.model.surface_body import SurfaceBody

    if args:
        raise ValueError('The Form Plane surface result does not take extra settings.')
    if type(source) is not SurfaceBody or source.operation != FORM_PLANE_KIND:
        raise ValueError('Choose an earlier editable Form Plane for the surface result.')
    if source.face.inner_wires():
        from UI.model.form_t_trim import copy_trimmed_face
        return SurfaceBody(copy_trimmed_face(source.face), FORM_PLANE_OUTPUT_KIND)
    face = copy_exact_form_face(source.face,copy_error='Could not copy the exact Form Plane face.',
                                match_error='Could not certify that the finished surface matches the Form Plane.')
    return SurfaceBody(face, FORM_PLANE_OUTPUT_KIND)
