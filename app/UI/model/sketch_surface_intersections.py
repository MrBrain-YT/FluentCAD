"""Finite spatial curves made from named sketch geometry, without polylines."""
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Geom import Geom_Circle, Geom_Ellipse, Geom_TrimmedCurve
from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
from OCP.GeomConvert import GeomConvert
from OCP.gp import gp_Ax2, gp_Dir

from UI.model.curve_spans import make_curve_edge, native_curve


PLANAR_CURVE_KINDS = (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE, cad.GeomType.BEZIER, cad.GeomType.BSPLINE)
SOURCE_KINDS = (cad.GeomType.LINE, *PLANAR_CURVE_KINDS)
FREEFORM_SECTION_KINDS = (cad.GeomType.BEZIER, cad.GeomType.BSPLINE)
FREEFORM_SECTION_ARCHIVE = 322
GENERATED_SECTION_KINDS=(cad.GeomType.EXTRUSION,cad.GeomType.REVOLUTION)
GENERATED_SECTION_ARCHIVE=379
CURTAIN_KINDS = (cad.GeomType.PLANE, cad.GeomType.CYLINDER, cad.GeomType.CONE, cad.GeomType.SPHERE,
                 cad.GeomType.TORUS, *FREEFORM_SECTION_KINDS,*GENERATED_SECTION_KINDS)
_MIN_LENGTH = 1.e-6
_MAX_SPAN = 100_000.
_MAX_TOLERANCE = 2.e-6
_MAX_POLES = 160
_MAX_BOUNDARIES = 96


def _station_range(shape, frame):
    local = frame.to_local_coords(shape)
    box = local.bounding_box(optimal=True)
    lo, hi = box.min.Z, box.max.Z
    if not all(math.isfinite(x) and abs(x) <= _MAX_SPAN for x in (*box.min, *box.max)):
        raise ValueError('The geometry exceeds the bounded sketch surface operation range.')
    return lo, hi


def _native_control_curve(edge):
    curve, first, last = native_curve(edge)
    if edge.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE):
        result = curve.Copy()
    else:
        # Rational conics convert exactly; their new knots are not angles.
        result = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(curve, first, last))
        first, last = result.FirstParameter(), result.LastParameter()
    if result.NbPoles() > _MAX_POLES:
        raise ValueError('Select a curve with no more than 160 control points.')
    return result, first, last


def _source_frame(edge, normal):
    if (edge.geom_type not in SOURCE_KINDS or not edge.is_valid
            or not math.isfinite(edge.length) or not _MIN_LENGTH < edge.length <= _MAX_SPAN):
        raise ValueError('Select one valid named line, conic or spline.')
    frame = cad.Plane(origin=edge.position_at(0.), z_dir=normal)
    lo, hi = _station_range(edge, frame)
    if max(abs(lo), abs(hi)) > _MAX_TOLERANCE:
        raise ValueError('The selected source curve must lie on its sketch plane.')
    if edge.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE):
        if native_curve(edge)[0].NbPoles() > _MAX_POLES:
            raise ValueError('Select a curve with no more than 160 control points.')
    return frame


def _check_face(face):
    if not face.is_valid:
        raise ValueError('Select a valid target face.')
    if len(face.edges()) > _MAX_BOUNDARIES:
        raise ValueError('Select a target face with no more than 96 boundary edges.')
    if face.geom_type in GENERATED_SECTION_KINDS:
        from UI.model.generated_isocurve_support import certify_generated_isocurve_support
        adaptor=BRepAdaptor_Surface(face.wrapped,True)
        bounds=((adaptor.FirstUParameter(),adaptor.LastUParameter()),
                (adaptor.FirstVParameter(),adaptor.LastVParameter()))
        if any(not all(map(math.isfinite,pair)) or pair[1]-pair[0]<=1.e-9 for pair in bounds):
            raise ValueError('Choose a finite native extrusion or revolution face.')
        certify_generated_isocurve_support(face,bounds)
    if face.geom_type in FREEFORM_SECTION_KINDS:
        adaptor = BRepAdaptor_Surface(face.wrapped, True)
        surface = adaptor.Bezier() if face.geom_type == cad.GeomType.BEZIER else adaptor.BSpline()
        # The kernel must intersect complete finite native surfaces. Keep the
        # input degree/poles bounded, with positive finite rational weights.
        nu, nv = surface.NbUPoles(), surface.NbVPoles()
        if (not 2 <= nu <= 64 or not 2 <= nv <= 64 or nu * nv > 1024
                or not 1 <= surface.UDegree() <= 12 or not 1 <= surface.VDegree() <= 12):
            raise ValueError('The freeform intersection support exceeds its native degree or control-net limit.')
        for i in range(1, nu + 1):
            for j in range(1, nv + 1):
                point, weight = surface.Pole(i, j).Coord(), surface.Weight(i, j)
                if (not all(math.isfinite(value) and abs(value) <= _MAX_SPAN * 10 for value in point)
                        or not math.isfinite(weight) or not 1.e-6 <= weight <= 1.e6):
                    raise ValueError('The freeform intersection support has an invalid pole or weight.')


def _require_valid_edge(edge, *, kernel_tolerance=_MAX_TOLERANCE):
    if (edge.geom_type not in SOURCE_KINDS or not edge.is_valid or not math.isfinite(edge.length)
            or edge.length <= _MIN_LENGTH or BRep_Tool.Tolerance_s(edge.wrapped) > kernel_tolerance):
        raise ValueError('Could not construct a nondegenerate native curve within the geometry tolerance.')


def _oriented_piece(piece, reference, projection=None):
    """Match the direction at an interior station, not the order of boolean edges."""
    p = piece.position_at(.43)
    tangent = piece.tangent_at(.43)
    if projection is not None:
        p, tangent = projection(p, tangent)
    curve, low, high = native_curve(reference)
    closest = GeomAPI_ProjectPointOnCurve(p.to_pnt(), curve, low, high)
    if not closest.NbPoints() or closest.LowerDistance() > _MAX_TOLERANCE:
        raise ValueError('Could not match the section to the finite source curve.')
    station = closest.LowerDistanceParameter()
    eps = 1.e-8 * (high - low)
    for i in range(1, closest.NbPoints() + 1):
        separation = abs(closest.Parameter(i) - station)
        if reference.is_closed:
            separation = min(separation, abs(high - low - separation))
        if separation > eps and closest.Distance(i) <= _MAX_TOLERANCE:
            raise ValueError('The section meets more than one station of the source curve.')
    ref = cad.Vector(curve.DN(station, 1).Coord())
    if not reference.is_forward:
        ref = -ref
    if (tangent.length <= 1.e-9 or ref.length <= 1.e-9
            or abs(ref.dot(tangent)) <= tangent.length * ref.length * 1.e-6):
        raise ValueError('The section direction is ambiguous at the source curve.')
    return piece if ref.dot(tangent) > 0 else piece.reversed()


def _bounds_of_cut(face, frame):
    lo, hi = _station_range(face, frame)
    margin = max(1., (hi - lo) * .01)
    return lo - margin, hi + margin


def _affine_ellipse(edge, mapped, *, analytic_conic=False):
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    if edge.geom_type == cad.GeomType.CIRCLE and analytic_conic:
        curve = adaptor.Circle()
        source_major = source_minor = curve.Radius()
    else:
        curve = adaptor.Ellipse()
        source_major, source_minor = curve.MajorRadius(), curve.MinorRadius()
    center = cad.Vector(curve.Location().Coord())
    position = curve.Position()
    a = cad.Vector(position.XDirection().Coord()) * source_major
    b = cad.Vector(position.YDirection().Coord()) * source_minor
    mapped_center = mapped(center)
    matrix = np.column_stack((tuple(mapped(center + a) - mapped_center), tuple(mapped(center + b) - mapped_center)))
    axes, radii, _ = np.linalg.svd(matrix, full_matrices=False)
    major, minor = map(float, radii)
    if not math.isfinite(minor) or not math.isfinite(major) or minor <= _MIN_LENGTH or major > _MAX_SPAN:
        raise ValueError('The projected ellipse is collapsed or exceeds the supported range.')
    x, y = (cad.Vector(tuple(axes[:, i])) for i in range(2))
    p = edge.position_at(0.)
    start_radius = mapped(p) - mapped_center
    velocity = mapped(p + edge.tangent_at(0.)) - mapped(p)
    if start_radius.cross(velocity).dot(x.cross(y)) < 0.:
        y = -y
    normal = x.cross(y).normalized()
    start = math.atan2(start_radius.dot(y)/minor, start_radius.dot(x)/major) % math.tau
    length = math.tau if edge.is_closed else adaptor.LastParameter() - adaptor.FirstParameter()
    frame = gp_Ax2(mapped_center.to_pnt(), gp_Dir(*normal), gp_Dir(*x))
    if analytic_conic and major-minor <= max(32.*math.ulp(major), 1.e-12*major):
        native = Geom_Circle(frame, (major+minor)*.5)
    else:
        native = Geom_Ellipse(frame, major, minor)
    if analytic_conic:
        sign = 1. if edge.is_forward else -1.
        parameter = adaptor.FirstParameter() if edge.is_forward else adaptor.LastParameter()
        # Verify the authored station and two interior angular fractions
        # on the kernel support, not equal normalized arc lengths.
        for fraction in (0., .23, .62, 1.):
            old = cad.Vector(adaptor.Value(parameter+sign*fraction*length).Coord())
            new = cad.Vector(native.Value(start+fraction*length).Coord())
            if (new-mapped(old)).length > _MAX_TOLERANCE:
                raise ValueError('The projected conic did not preserve its directed native trim.')
    return make_curve_edge(native, start, start+length)


def project_curve_to_plane(edge, source_normal, face, direction, *, forward=False, clip=False, all_pieces=False,
                           preserve_ellipse=False, analytic_conic=False):
    """Apply one affine map to an entire edge, preserving its rational geometry."""
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Choose a planar target face.')
    _check_face(face)
    if analytic_conic and edge.geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
        raise ValueError('Exact planar conic cuts require a line, circle or ellipse.')
    source = _source_frame(edge, source_normal)
    normal = face.normal_at().normalized()
    target = cad.Plane(origin=face.center(), z_dir=normal)
    lo, hi = _station_range(edge, target)
    _station_range(face, target)
    ray = cad.Vector(direction).normalized()
    denominator = ray.dot(normal)
    if abs(denominator) < 1.e-6:
        raise ValueError('The projection direction is parallel or nearly parallel to the target face.')
    if edge.geom_type != cad.GeomType.LINE and abs(ray.dot(source.z_dir)) < 1.e-6:
        raise ValueError('The projection direction collapses the source plane.')
    if forward and ((denominator > 0. and hi > _MAX_TOLERANCE)
                    or (denominator < 0. and lo < -_MAX_TOLERANCE)):
        raise ValueError('Part of the source curve is behind the allowed projection direction.')

    def mapped(point):
        return point - ray * ((point - target.origin).dot(normal) / denominator)

    if edge.geom_type == cad.GeomType.LINE:
        a, b = [mapped(edge.position_at(t)) for t in (0., 1.)]
        if (b - a).length <= _MIN_LENGTH:
            raise ValueError('The projected line collapses to a point.')
        result = cad.Edge.make_line(a, b)
    elif abs(abs(source.z_dir.dot(normal)) - 1.) <= 1.e-14 and source.z_dir.cross(normal).length <= 1.e-10:
        start = edge.position_at(0.)
        result = edge.moved(cad.Pos(*tuple(mapped(start) - start)))
    elif analytic_conic or preserve_ellipse and edge.geom_type == cad.GeomType.ELLIPSE:
        result = _affine_ellipse(edge, mapped, analytic_conic=analytic_conic)
    else:
        curve, first, last = _native_control_curve(edge)
        # Affine images of a rational curve use the mapped poles with
        # unchanged weights, knot vector, multiplicities and trim interval.
        for i in range(1, curve.NbPoles() + 1):
            pole = mapped(cad.Vector(curve.Pole(i).Coord()))
            if any(not math.isfinite(v) or abs(v) > _MAX_SPAN for v in target.to_local_coords(pole)):
                raise ValueError('The projected curve exceeds the bounded planar range.')
            curve.SetPole(i, pole.to_pnt())
        result = make_curve_edge(curve, first, last)
        if not edge.is_forward:
            result = result.reversed()
    _require_valid_edge(result)
    if (result.is_closed != edge.is_closed
            or any((result.position_at(t) - mapped(edge.position_at(t))).length > _MAX_TOLERANCE
                   for t in (0., 1.))):
        raise ValueError('The projection did not preserve the source endpoints and closure.')
    common = BRepAlgoAPI_Common(result.wrapped, face.wrapped)
    if not common.IsDone() or common.Shape().IsNull():
        raise ValueError('Could not verify the projection on the trimmed planar face.')
    pieces = cad.Compound(common.Shape()).edges()
    if analytic_conic and any(piece.geom_type != result.geom_type for piece in pieces):
        raise ValueError('Clipping did not preserve the analytic planar cut type.')
    if all_pieces:
        if not clip:
            raise ValueError('Collecting intersection pieces requires clipping to a trimmed face.')
        # A completely retained analytic edge should not acquire a seam merely
        # because OCCT chose different boundaries for the Boolean result.
        if (len(pieces) == 1 and pieces[0].is_closed == result.is_closed
                and math.isclose(pieces[0].length, result.length, rel_tol=1.e-9, abs_tol=_MAX_TOLERANCE)):
            return (result,)
        if not 1 <= len(pieces) <= 16:
            raise ValueError('The intersection needs between 1 and 16 native edges.')
        for piece in pieces:
            _require_valid_edge(piece)
        if any(all(vertex.distance_to(piece) > _MAX_TOLERANCE for piece in pieces)
               for vertex in cad.Compound(common.Shape()).vertices()):
            raise ValueError('The section includes disconnected tangent points.')
        return tuple(_oriented_piece(piece, result) for piece in pieces)
    if clip:
        if len(pieces) != 1:
            raise ValueError('Intersection Curve requires exactly one connected curve on the trimmed face.')
        piece = pieces[0]
        _require_valid_edge(piece)
        if piece.is_closed != result.is_closed or not math.isclose(piece.length, result.length, rel_tol=1.e-9,
                                                                   abs_tol=_MAX_TOLERANCE):
            return _oriented_piece(piece, result)
        return result
    if (len(pieces) != 1 or pieces[0].is_closed != result.is_closed
            or not math.isclose(pieces[0].length, result.length, rel_tol=1.e-9, abs_tol=_MAX_TOLERANCE)):
        raise ValueError('The projection must stay entirely on the trimmed face, outside holes.')
    return result


def intersect_sketch_curtain(edge, source_normal, target):
    """Intersect the source's bounded normal extrusion with one trimmed face."""
    if target.geom_type not in CURTAIN_KINDS:
        raise ValueError('Choose a trimmed analytic, Bézier or B-spline face.')
    if target.geom_type == cad.GeomType.PLANE:
        return project_curve_to_plane(edge, source_normal, target, source_normal, clip=True)
    _check_face(target)
    frame = _source_frame(edge, source_normal)
    curtain = _curtain(edge, frame, *_bounds_of_cut(target, frame))
    return _orient_section(_section_edge(curtain,target,generated=target.geom_type in GENERATED_SECTION_KINDS),edge,frame)


def _curtain(edge, frame, lo, hi):
    if max(abs(lo), abs(hi)) > _MAX_SPAN or hi - lo <= _MIN_LENGTH:
        raise ValueError('The sketch curtain exceeds the bounded operation range.')
    shift = frame.z_dir * lo
    curtain = cad.Face.extrude(edge.moved(cad.Pos(*tuple(shift))), frame.z_dir * (hi - lo))
    if not curtain.is_valid:
        raise ValueError('The source curve does not form a valid finite extrusion.')
    return curtain


def _section_edge(first, second, *, all_pieces=False,generated=False):
    if (first.is_planar and second.is_planar
            and first.normal_at().cross(second.normal_at()).length <= 1.e-9):
        raise ValueError('Coincident or parallel curtain planes do not define a unique crossing curve.')
    # The section builder may enlarge trim-vertex tolerances even when
    # a Boolean is nominally read-only. Work on detached native topology;
    # all geometric witnesses below still use the original trimmed faces.
    first_copy=BRepBuilderAPI_Copy(first.wrapped,True,False)
    second_copy=BRepBuilderAPI_Copy(second.wrapped,True,False)
    if not first_copy.IsDone() or not second_copy.IsDone():
        raise ValueError('Could not isolate the two native section supports.')
    section = BRepAlgoAPI_Section(first_copy.Shape(), second_copy.Shape(), False)
    section.Approximation(True)
    section.ComputePCurveOn1(True)
    section.ComputePCurveOn2(True)
    section.Build()
    if not section.IsDone() or section.Shape().IsNull():
        raise ValueError('Could not intersect the two finite trimmed surfaces.')
    shape = cad.Compound(section.Shape())
    pieces = shape.edges()
    if not all_pieces and len(pieces) != 1:
        raise ValueError('Intersection Curve requires exactly one native edge; split branches and seams are not supported.')
    if not 1 <= len(pieces) <= 16:
        raise ValueError('The intersection needs between 1 and 16 native edges.')
    freeform = generated or any(face.geom_type in FREEFORM_SECTION_KINDS for face in (first, second))
    for piece in pieces:
        # OCCT's native freeform section defaults to a 0.000005 mm edge
        # tolerance. Never edit that tolerance downward
        # to pass validation: check the tighter witness distance separately.
        _require_valid_edge(piece, kernel_tolerance=5.1e-6 if freeform else _MAX_TOLERANCE)
    if any(all(vertex.distance_to(piece) > _MAX_TOLERANCE for piece in pieces) for vertex in shape.vertices()):
        raise ValueError('The section includes disconnected tangent points.')
    for result in pieces:
        if freeform:
            if not BRep_Tool.SameParameter_s(result.wrapped):
                raise ValueError('The freeform section has no consistent native surface parameterization.')
            if result.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE):
                control = native_curve(result)[0]
                if control.NbPoles() > 256 or control.Degree() > 12:
                    raise ValueError('The freeform section exceeds its native curve complexity limit.')
        stations = tuple(i / 32. for i in range(33)) if freeform else (0., .125, .25, .375, .5, .625, .75, .875, 1.)
        for station in stations:
            point = result.position_at(station)
            witness = cad.Vertex(*tuple(point))
            if max(witness.distance_to(first), witness.distance_to(second)) > _MAX_TOLERANCE:
                raise ValueError('The section failed verification on both trimmed surfaces.')
            if 0. < station < 1. and first.normal_at(point).cross(second.normal_at(point)).length <= 1.e-6:
                raise ValueError('Tangent surfaces do not define a unique crossing curve.')
    return tuple(pieces) if all_pieces else pieces[0]


def _orient_section(result, edge, frame):
    def source_projection(p, tangent):
        n = frame.z_dir
        return p - n * (p - frame.origin).dot(n), tangent - n * tangent.dot(n)

    return _oriented_piece(result, edge, source_projection)


def intersect_two_sketch_curves(edge, source_normal, other, other_normal, *, all_pieces=False):
    """Intersection of the two finite normal sweeps of curves on different sketches."""
    a, b = _source_frame(edge, source_normal), _source_frame(other, other_normal)
    cosine = a.z_dir.dot(b.z_dir)
    determinant = 1. - cosine ** 2
    if determinant < 1.e-4:
        raise ValueError('The two source sketch planes must be nonparallel.')

    def limited_curtain(source, frame, target, other_frame):
        # If p = source + t*n = target + s*m, the unit dual direction
        # removes s. Bound the exact station difference with bounding boxes
        # in that direction, not a fixed arbitrary extrusion length.
        dual = (frame.z_dir - cosine * other_frame.z_dir) / determinant
        common = cad.Plane(origin=frame.origin, z_dir=dual)
        x0, x1 = _station_range(source, common)
        y0, y1 = _station_range(target, common)
        scale = dual.length
        return _curtain(source, frame, scale * (y0 - x1) - 1., scale * (y1 - x0) + 1.)

    first = limited_curtain(edge, a, other, b)
    second = limited_curtain(other, b, edge, a)
    # Spline sweeps are native extrusion surfaces rather than spline
    # faces; still require the freeform parameter and dense witnesses.
    generated = any(curve.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE) for curve in (edge, other))
    section = _section_edge(first, second, all_pieces=all_pieces, generated=generated)
    if all_pieces:
        return tuple(_orient_section(piece, edge, a) for piece in section)
    return _orient_section(section, edge, a)


def intersect_sketch_curtain_pieces(edge, source_normal, target):
    """Preserve every finite crossing edge, including native seam pieces."""
    if target.geom_type not in CURTAIN_KINDS:
        raise ValueError('Choose a trimmed analytic, Bézier or B-spline face.')
    _check_face(target)
    frame = _source_frame(edge, source_normal)
    if target.geom_type == cad.GeomType.PLANE:
        return project_curve_to_plane(edge, source_normal, target, source_normal, clip=True, all_pieces=True)
    curtain = _curtain(edge, frame, *_bounds_of_cut(target, frame))
    return tuple(_orient_section(piece, edge, frame)
                 for piece in _section_edge(curtain,target,all_pieces=True,generated=target.geom_type in GENERATED_SECTION_KINDS))


def intersect_trimmed_faces(first, second):
    """Section of two finite model faces with a native transverse orientation."""
    for face in (first, second):
        if face.geom_type not in CURTAIN_KINDS:
            raise ValueError('Choose two trimmed analytic, Bézier or B-spline faces.')
        _check_face(face)
        _station_range(face, cad.Plane(origin=face.center()))
    if first.is_same(second):
        raise ValueError('Select two distinct support faces.')
    oriented = []
    for edge in _section_edge(first,second,all_pieces=True,
                              generated=any(face.geom_type in GENERATED_SECTION_KINDS for face in (first,second))):
        signs = []
        for station in (.23, .47, .77):
            point = edge.position_at(station)
            direction = first.normal_at(point).cross(second.normal_at(point))
            projection = direction.dot(edge.tangent_at(station))
            if abs(projection) <= 1.e-6:
                raise ValueError('Cannot establish a transverse direction for this face section.')
            signs.append(projection > 0.)
        if len(set(signs)) != 1:
            raise ValueError('The face section reverses direction across a tangency.')
        oriented.append(edge if signs[0] else edge.reversed())
    return tuple(oriented)
