"""Publish an exact ordinary surface from an earlier editable Form Plane."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS

from UI.model.form_plane import FORM_PLANE_KIND

FORM_PLANE_OUTPUT_KIND = 'form_plane_surface_result'
FORM_PLANE_OUTPUT_ARCHIVE = 766


def _exact_spline(face):
    if (not face.is_valid or face.geom_type != cad.GeomType.BSPLINE or len(face.edges()) != 4
            or face.inner_wires() or not math.isfinite(face.area) or face.area <= 0.):
        raise ValueError('The Form Plane must produce one valid, four-sided native spline face.')
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    spline = adaptor.BSpline()
    limits = (adaptor.FirstUParameter(), adaptor.LastUParameter(),
              adaptor.FirstVParameter(), adaptor.LastVParameter())
    if not all(map(math.isfinite, limits)):
        raise ValueError('The Form Plane has nonfinite spline bounds.')
    return spline, limits


def _copy_matches(original, result):
    first, domain = _exact_spline(original)
    second, copied_domain = _exact_spline(result)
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


def build_form_plane_output(source, args):
    """Leave source history intact, with its own face and exact B-rep copy."""
    from UI.model.surface_body import SurfaceBody

    if args:
        raise ValueError('The Form Plane surface result does not take extra settings.')
    if type(source) is not SurfaceBody or source.operation != FORM_PLANE_KIND:
        raise ValueError('Choose an earlier editable Form Plane for the surface result.')
    try:
        _exact_spline(source.face)
        builder = BRepBuilderAPI_Copy(source.face.wrapped, True, False)
        if not builder.IsDone() or builder.Shape().IsNull():
            raise ValueError('Could not copy the exact Form Plane face.')
        face = cad.Face(TopoDS.Face_s(builder.Shape()))
        if source.face.is_same(face) or not _copy_matches(source.face, face):
            raise ValueError('Could not certify that the finished surface matches the Form Plane.')
    except Standard_Failure as error:
        raise ValueError('Could not copy the exact Form Plane face.') from error
    return SurfaceBody(face, FORM_PLANE_OUTPUT_KIND)
