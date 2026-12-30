"""Native spline wall with certified nonintersecting normal segments.

A regularity certificate is shared with the offset operation. The stronger
tube-distance certificate proves that different points of the source cannot
reach the same point along their bounded normal segments. Two native offset
supports bound the wall; OCC's approximation of the connecting faces
must additionally pass topology, tolerance, independent side samples,
solid classification and volume integration checks.
"""
from collections import Counter
from math import isfinite

import build123d as cad
import numpy as np
from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeThickSolid
from OCP.Geom import Geom_BSplineSurface
from OCP.GProp import GProp_GProps
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT, TopAbs_REVERSED
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.freeform_surface_offset import (MAX_BREP_ERROR, certified_offset_source, freeform_offset,
                                              _verified_boundaries, _verify_normal_offset)
from UI.model.geometry_references import resolve_reference


FREEFORM_THICKEN_KIND = 'thicken_freeform_surface'
FREEFORM_THICKEN_ARCHIVE = 328
_SIDE_ERROR = 'The native spline wall could not preserve the four ruled boundary strips within tolerance.'
_VOLUME_ERROR = 'The native spline wall did not pass the independent normal-volume check.'
_TUBE_ERROR = 'The thickness exceeds the certified nonintersecting normal-segment distance.'
# Kernel edge approximations are checked separately at a tighter limit.
_SIDE_TOL = 1.e-5


def _patch_state(adaptor, u, v, sign, *, second=False):
    p, du, dv, duu, dvv, duv = gp_Pnt(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec()
    if second:
        adaptor.D2(float(u), float(v), p, du, dv, duu, dvv, duv)
    else:
        adaptor.D1(float(u), float(v), p, du, dv)
    a, b = np.asarray(du.Coord()), np.asarray(dv.Coord())
    cross = np.cross(a, b)
    length = np.linalg.norm(cross)
    if not isfinite(length) or length <= 1.e-12:
        raise ValueError(_TUBE_ERROR)
    n = cross/length
    if not second:
        return np.asarray(p.Coord()), n*sign
    aa, bb, ab = (np.asarray(value.Coord()) for value in (duu, dvv, duv))
    cu, cv = np.cross(aa, b)+np.cross(a, ab), np.cross(ab, b)+np.cross(a, bb)
    nu, nv = ((value-n*np.dot(n, value))*sign/length for value in (cu, cv))
    return a, b, n*sign, nu, nv


def _span_partition(support, axis):
    start, end = support.trim[0:2] if axis == 'U' else support.trim[2:4]
    geometry = support.geometry
    internal = []
    if isinstance(geometry, Geom_BSplineSurface):
        internal = [getattr(geometry, axis+'Knot')(i)
                    for i in range(1, getattr(geometry, 'Nb'+axis+'Knots')()+1)]
    values = (start, *(k for k in internal if start+1.e-10 < k < end-1.e-10), end)
    full_form = (isinstance(geometry, Geom_BSplineSurface)
                 and geometry.UDegree() == geometry.VDegree() == 3
                 and tuple(support.trim) == geometry.Bounds() == (0., 1., 0., 1.))
    if len(values) > (33 if full_form else 9):
        raise ValueError('This spline wall has too many knot spans for the bounded thickness review.')
    return tuple(zip(values, values[1:]))


def independent_normal_volume(certificate, low, high, order):
    """Integrate the normal-tube Jacobian: exact quadratic in distance.

    Nonrational base support and normalized normals are evaluated directly
    from native D2 derivatives. Gauss quadrature is independently converged
    over original knot spans, rather than relying on a meshed wall volume.
    """
    source = certificate.support.face
    u_spans, v_spans = (_span_partition(certificate.support, axis) for axis in 'UV')
    if max(len(u_spans), len(v_spans)) > 8:
        # Use the same oriented normal Jacobian as trimmed Forms, without
        # constructing multiple NumPy arrays for every Gauss point.
        from UI.model.form_t_trim_thicken import _normal_volume
        cells = ((1., ((a + b) * .5, (b - a) * .5, (left, 0.), (right, 0.)))
                 for a, b in v_spans for left, right in u_spans)
        return _normal_volume(source, cells, low, high, order)
    sign = -1. if source.wrapped.Orientation() == TopAbs_REVERSED else 1.
    adaptor = BRepAdaptor_Surface(source.wrapped, True)
    nodes, weights = np.polynomial.legendre.leggauss(order)
    total = 0.
    for u0, u1 in u_spans:
        for v0, v1 in v_spans:
            scale_u, scale_v = .5*(u1-u0), .5*(v1-v0)
            for i, u in enumerate((u1+u0)*.5+scale_u*nodes):
                for j, v in enumerate((v1+v0)*.5+scale_v*nodes):
                    a, b, n, nu, nv = _patch_state(adaptor, u, v, sign, second=True)
                    coefficients = sign*np.asarray([np.dot(np.cross(a, b), n),
                                                   np.dot(np.cross(nu, b)+np.cross(a, nv), n),
                                                   np.dot(np.cross(nu, nv), n)])
                    integral = np.dot(coefficients, [high-low, .5*(high*high-low*low), (high**3-low**3)/3.])
                    if not isfinite(integral) or integral <= 0.:
                        raise ValueError(_VOLUME_ERROR)
                    total += weights[i]*weights[j]*scale_u*scale_v*integral
    if not isfinite(total) or total <= 1.e-9:
        raise ValueError(_VOLUME_ERROR)
    return float(total)


def _oriented_like(face, source):
    return cad.Face(TopoDS.Face_s(face.wrapped.Oriented(source.wrapped.Orientation())))


def _caps(solid, face, certificate, low, high):
    cap_matches = {}
    support = certificate.support
    for target in (low, high):
        matches = []
        for candidate in solid.faces():
            preferred_type = cad.GeomType.OFFSET if target != 0. else face.geom_type
            if candidate.geom_type != preferred_type:
                continue
            aligned = _oriented_like(candidate, face)
            try:
                boundaries = _verified_boundaries(aligned, support)
                _verify_normal_offset(face, aligned, target, support)
            except (ValueError, RuntimeError, Standard_Failure):
                continue
            # Lower cap outward points away from the interval; upper cap
            # outward points toward increasing signed source-normal distance.
            same_orientation = candidate.wrapped.Orientation() == face.wrapped.Orientation()
            if same_orientation != (target == high):
                continue
            matches.append((candidate, boundaries))
        if len(matches) != 1:
            raise ValueError(_SIDE_ERROR)
        cap_matches[target] = matches[0]
    if cap_matches[low][0].is_same(cap_matches[high][0]):
        raise ValueError(_SIDE_ERROR)
    return cap_matches[low], cap_matches[high]


def _verify_strips(solid, face, certificate, low, high, caps):
    (bottom, bottom_edges), (top, top_edges) = caps
    sides = tuple(candidate for candidate in solid.faces()
                  if not candidate.is_same(bottom) and not candidate.is_same(top))
    if len(sides) != 4:
        raise ValueError(_SIDE_ERROR)
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    sign = -1. if face.wrapped.Orientation() == TopAbs_REVERSED else 1.
    trim = certificate.support.trim
    seen = set()
    for key, bottom_edge in bottom_edges.items():
        top_edge = top_edges[key]
        matching = [i for i, side in enumerate(sides)
                    if any(edge.is_same(bottom_edge) for edge in side.edges())
                    and any(edge.is_same(top_edge) for edge in side.edges())]
        if len(matching) != 1 or matching[0] in seen:
            raise ValueError(_SIDE_ERROR)
        seen.add(matching[0])
        side = sides[matching[0]]
        if (len(side.edges()) != 4 or side.inner_wires() or not side.outer_wire().is_closed):
            raise ValueError(_SIDE_ERROR)
        connectors = tuple(edge for edge in side.edges()
                           if not edge.is_same(bottom_edge) and not edge.is_same(top_edge))
        axis, end = key
        var = 1-axis
        ends = trim[2*var:2*var+2]
        pairs = []
        for other in ends:
            uv = [0., 0.]
            uv[axis], uv[var] = trim[2*axis+end], other
            p, normal = _patch_state(adaptor, *uv, sign)
            first, last = p+low*normal, p+high*normal
            matched = []
            for index, edge in enumerate(connectors):
                p0, p1 = tuple(edge.position_at(0.)), tuple(edge.position_at(1.))
                expected = (first, last) if np.linalg.norm(p0-first) <= _SIDE_TOL else (last, first)
                if (np.linalg.norm(p0-expected[0]) <= _SIDE_TOL and np.linalg.norm(p1-expected[1]) <= _SIDE_TOL
                        and abs(edge.length-(high-low)) <= _SIDE_TOL
                        and all(np.linalg.norm(np.asarray(tuple(edge.position_at(f)))-(
                            expected[0]+f*(expected[1]-expected[0]))) <= _SIDE_TOL for f in (.2, .5, .8))):
                    matched.append(index)
            if len(matched) != 1:
                raise ValueError(_SIDE_ERROR)
            pairs.extend(matched)
        if len(set(pairs)) != 2:
            raise ValueError(_SIDE_ERROR)
        # Native wall interiors are verified independently against the
        # corresponding ruled normal segment, not against the constructed cap.
        for other in np.linspace(*ends, 9)[1:-1]:
            uv = [0., 0.]
            uv[axis], uv[var] = trim[2*axis+end], float(other)
            p, normal = _patch_state(adaptor, *uv, sign)
            for fraction in (.15, .5, .85):
                expected = p+(low+fraction*(high-low))*normal
                if side.distance_to(cad.Vertex(*expected)) > _SIDE_TOL:
                    raise ValueError(_SIDE_ERROR)
    if len(seen) != 4:
        raise ValueError(_SIDE_ERROR)


def _classifier_margin(certificate, low, high):
    margin = min((high-low)*.1, (certificate.tube_distance-max(abs(low), abs(high)))*.5)
    if margin <= _SIDE_TOL*4.:
        raise ValueError(_TUBE_ERROR)
    return margin


def _verify_classifier(solid, certificate, low, high):
    support = certificate.support
    adaptor = BRepAdaptor_Surface(support.face.wrapped, True)
    sign = -1. if support.face.wrapped.Orientation() == TopAbs_REVERSED else 1.
    classifier = BRepClass3d_SolidClassifier(solid.wrapped)
    margin = _classifier_margin(certificate, low, high)
    u0, u1, v0, v1 = support.trim
    for fu, fv in ((.25, .25), (.25, .75), (.5, .5), (.75, .25), (.75, .75)):
        p, normal = _patch_state(adaptor, u0+fu*(u1-u0), v0+fv*(v1-v0), sign)
        for d, expected in ((low-margin, TopAbs_OUT), ((low+high)*.5, TopAbs_IN), (high+margin, TopAbs_OUT)):
            point = p+d*normal
            classifier.Perform(gp_Pnt(*point), MAX_BREP_ERROR)
            if classifier.State() != expected:
                raise ValueError(_SIDE_ERROR)


def freeform_thicken(face, thickness, *, symmetric=False):
    trimmed = None
    if isinstance(face, cad.Face) and face.geom_type == cad.GeomType.BSPLINE and face.inner_wires():
        from UI.model.form_t_trim_thicken import certified_trimmed_wall

        trimmed = certified_trimmed_wall(face)
        cert = trimmed.regular
        side_error = 'The native spline wall could not preserve all outer and inner boundary strips.'
    else:
        cert = certified_offset_source(face)
        side_error = _SIDE_ERROR
    if (type(symmetric) is not bool or type(thickness) not in (int, float)
            or (type(thickness) is float and not isfinite(thickness)) or abs(thickness) < 1.e-4
            or symmetric and thickness <= 0.):
        raise ValueError('Enter a nonzero signed thickness, or a positive symmetric total thickness.')
    if abs(thickness) >= cert.tube_distance*(2. if symmetric else 1.):
        raise ValueError(_TUBE_ERROR)
    low, high = (-thickness*.5, thickness*.5) if symmetric else sorted((0., thickness))
    _classifier_margin(cert, low, high)
    # For one-sided negative thickness build directly from the zero cap;
    # an offset of an offset back to zero need not recover the underlying
    # native support type. Symmetric starts on the verified lower cap.
    start_distance = high if high == 0. else low
    end_distance = low if high == 0. else high

    def cap(distance):
        return trimmed.cap(distance) if trimmed else freeform_offset(face, distance)

    try:
        start = cap(start_distance)
        # Validate the opposite cap as its own exact offset before constructing
        # the closed shell; the native builder must agree with this support.
        cap(end_distance)
        builder = BRepOffsetAPI_MakeThickSolid()
        builder.MakeThickSolidBySimple(start.wrapped, end_distance-start_distance)
        if not builder.IsDone():
            raise ValueError(side_error)
        pieces = cad.Compound(builder.Shape()).solids()
        if len(pieces) != 1:
            raise ValueError(side_error)
        native = pieces[0].wrapped
        if not BRepLib.OrientClosedSolid_s(native):
            raise ValueError(side_error)
        solid = cad.Solid(native)
        count = len(face.edges()) if trimmed else 4
        faces, edges = solid.faces(), solid.edges()
        if (not solid.is_valid or not solid.volume > 1.e-9 or len(solid.shells()) != 1 or len(faces) != count+2
                or len(edges) != 3*count or len(solid.vertices()) != 2*count
                or any(not 0. <= BRep_Tool.Tolerance_s(edge.wrapped) <= MAX_BREP_ERROR for edge in edges)
                or not BRepCheck_Analyzer(native, True, False, True).IsValid()):
            raise ValueError(side_error)
        # build123d hashes and compares by native shape and location, ignoring orientation.
        owners = Counter(edge for part in faces for edge in set(part.edges()))
        if any(owners[edge] != 2 for edge in edges):
            raise ValueError(side_error)
        analyzer = BOPAlgo_ArgumentAnalyzer()
        analyzer.SetShape1(native)
        analyzer.SelfInterMode = True
        analyzer.StopOnFirstFaulty = True
        analyzer.SetUseOBB(True)
        analyzer.SetRunParallel(False)
        analyzer.Perform()
        if analyzer.HasFaulty():
            raise ValueError(side_error)
        if trimmed:
            coarse, fine = trimmed.verify(solid, face, low, high)
        else:
            caps = _caps(solid, face, cert, low, high)
            _verify_strips(solid, face, cert, low, high, caps)
            _verify_classifier(solid, cert, low, high)
            coarse = independent_normal_volume(cert, low, high, 8)
            fine = independent_normal_volume(cert, low, high, 12)
        props = GProp_GProps()
        plane = trimmed.integration_plane() if trimmed else None
        if plane is None:
            error = BRepGProp.VolumePropertiesGK_s(native, props, 1.e-8, True, True)
        else:
            error = BRepGProp.VolumePropertiesGK_s(native, props, plane, 1.e-8, True, True)
        if (not isfinite(props.Mass()) or not 0. <= error <= 1.e-5 or abs(coarse-fine) > max(1.e-7, 1.e-6*fine)
                or abs(props.Mass()-fine) > max(1.e-6, 2.e-5*fine)):
            raise ValueError(_VOLUME_ERROR)
        return solid
    except (Standard_Failure, RuntimeError) as error:
        raise ValueError(side_error) from error


def freeform_thicken_source(source, identity, names, args):
    from UI.model.surface_body import SurfaceBody

    required = {'base_id', 'thickness', 'symmetric'}
    if isinstance(source, SurfaceBody) and set(args) == required:
        return source.face
    if hasattr(source, 'solids') and source.solids() and set(args) == required | {'face'}:
        reference = args['face']
        if (not isinstance(reference, dict) or reference.get('version') != 3 or reference.get('kind') != 'face'
                or reference.get('body_frame') is not True or reference.get('track_survivors') is not False):
            raise ValueError('Spline Thicken needs a persistent body-local face selection.')
        index = resolve_reference(reference, source, identity, tolerance=1.e-6, body_names=names)
        return source.faces()[index]
    raise ValueError('Spline Thicken supports one certified surface and New Body.')
