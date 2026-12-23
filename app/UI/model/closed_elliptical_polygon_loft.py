"""Periodic straight-sided sections on a named affine elliptical centerline."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GeomAbs import GeomAbs_BSplineCurve, GeomAbs_BezierCurve, GeomAbs_Line
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.closed_polygon_ring import (
    CLOSED_POLYGON_RING, CLOSED_POLYGON_BORE, CLOSED_POLYGON_CORNERS,
    CLOSED_POLYGON_RESAMPLE, CLOSED_POLYGON_MULTI_BORE,
    _anchored, _certify_continuous_convexity, _linear_track_inside, _match, _normalized,
    _polygon_track_volume, _reviewed_bore_map, _separate_bore_tracks,
    _straight_side_stations, _track_faces, _track_points, _wire_polygon,
)
from UI.model.closed_rectangular_loft import RECTANGULAR_RING
from UI.model.closed_rotating_ellipse_loft import ROTATING_ELLIPSE_RING
from UI.model.variable_ring_loft import (
    _oriented_spans, hollow_periodic_solid, ring_integrated_volume, sew_periodic_solid,
)


ELLIPTICAL_POLYGON_RING = 'loft_elliptical_polygon_ring'
ELLIPTICAL_POLYGON_RING_ARCHIVE = 514
ELLIPTICAL_POLYGON_CORRESPONDENCE_ARCHIVE = 532
ELLIPTICAL_POLYGON_BORE_ARCHIVE = 533
ELLIPTICAL_POLYGON_COMBINED_ARCHIVE = 535
CORRESPONDENCE_MODES = ('corners', 'resample')
_RADIUS_FIELDS = frozenset({'plane', 'x_radius', 'y_radius'})
_OPTION_FIELDS = (
    _RADIUS_FIELDS, _RADIUS_FIELDS | {'correspondence'}, _RADIUS_FIELDS | {'moving_bores'},
    _RADIUS_FIELDS | {'correspondence', 'moving_bores'},
)


def elliptical_polygon_options(args):
    if ELLIPTICAL_POLYGON_RING not in args:
        return None
    data = args[ELLIPTICAL_POLYGON_RING]
    if (args.get('closed') is not True
            or {CLOSED_POLYGON_RING, CLOSED_POLYGON_BORE, CLOSED_POLYGON_CORNERS,
                CLOSED_POLYGON_RESAMPLE, CLOSED_POLYGON_MULTI_BORE,
                RECTANGULAR_RING, ROTATING_ELLIPSE_RING}.intersection(args)):
        raise ValueError('Choose a separate closed polygon Loft on an elliptical centerline.')
    if (not isinstance(data, dict) or data.keys() not in _OPTION_FIELDS
            or not isinstance(data['plane'], str) or not data['plane']
            or any(type(data[key]) not in (str, int, float) or not data[key]
                   for key in ('x_radius', 'y_radius'))):
        raise ValueError('Select a named construction plane and two positive radius lengths.')
    if 'correspondence' in data:
        refs, sections = args.get('loft_corner_refs'), args.get('sections')
        if data['correspondence'] not in CORRESPONDENCE_MODES:
            raise ValueError('Choose a supported elliptical polygon correspondence.')
        if not isinstance(refs, list) or not isinstance(sections, list) or len(refs) != len(sections):
            raise ValueError('Select one named corner for every elliptical Loft section.')
    elif 'loft_corner_refs' in args:
        raise ValueError('Fixed elliptical polygons do not take named corner references.')
    if 'moving_bores' in data:
        if data['moving_bores'] is not True:
            raise ValueError('Choose an explicit elliptical polygon bore mode.')
        if not isinstance(args.get('hole_matches'), list) or not args['hole_matches']:
            raise ValueError('Match every elliptical polygon bore, including the closing seam.')
    return data


@dataclass(frozen=True)
class EllipticalRingChart:
    plane: cad.Plane
    radius: float
    x_scale: float
    y_scale: float

    @classmethod
    def from_radii(cls, plane, x_radius, y_radius):
        if not isinstance(plane, cad.Plane):
            raise ValueError('Select a named construction plane for the elliptical centerline.')
        if (any(type(n) not in (int, float) or not math.isfinite(n) or not 1.e-4 <= n <= 1.e6
                for n in (x_radius, y_radius)) or max(x_radius,y_radius) > 100. * min(x_radius,y_radius)):
            raise ValueError('Use positive finite ellipse radii within the supported axis ratio.')
        radius = max(x_radius, y_radius)
        return cls(plane, radius, x_radius / radius, y_radius / radius)

    def canonical(self, point):
        relative = point - self.plane.origin
        return cad.Vector(relative.dot(self.plane.x_dir) / self.x_scale,
                          relative.dot(self.plane.y_dir) / self.y_scale,
                          relative.dot(self.plane.z_dir))

    def world(self, point):
        return (self.plane.origin + self.plane.x_dir * (point.X * self.x_scale)
                + self.plane.y_dir * (point.Y * self.y_scale) + self.plane.z_dir * point.Z)

    @property
    def determinant(self):
        return self.x_scale * self.y_scale


def _station(face, chart, tolerance, bore_count):
    if (not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.PLANE
            or not bore_count and face.inner_wires()):
        raise ValueError('An elliptical ring Loft needs one unperforated planar polygon at each station.')
    outer = face.outer_wire()
    vertices = _wire_polygon(outer)
    if len(face.inner_wires()) != bore_count:
        raise ValueError('Every elliptical station needs the same reviewed bore count.')
    exterior = cad.Face(outer) if bore_count else face
    center = chart.canonical(exterior.center(cad.CenterOf.MASS))
    if abs(center.Z) > tolerance or abs(math.hypot(center.X, center.Y) - chart.radius) > tolerance:
        raise ValueError('Each polygon area centroid must lie on the named elliptical centerline.')
    radial = cad.Vector(center.X, center.Y, 0.).normalized()
    axial = cad.Vector(0, 0, 1)
    circumferential = axial.cross(radial)
    relative = tuple(chart.canonical(point) - center for point in vertices)
    # The affine image of a radial plane is still radial about the datum
    # axis, but generally is NOT normal to the tangent of the world ellipse.
    if max(abs(point.dot(circumferential)) for point in relative) > tolerance:
        raise ValueError('Each polygon must lie in an axial plane through the ellipse center.')
    coords = tuple((point.dot(radial), point.Z) for point in relative)
    if min(chart.radius + u for u, _ in coords) <= tolerance:
        raise ValueError('A closed polygon reaches or crosses the elliptical ring axis.')
    return radial, center, coords, _normalized(coords), vertices


def _straight_seam_controls(edge):
    """Use native curve poles, not tessellation or sampled coincidence."""
    curve = BRepAdaptor_Curve(edge.wrapped)
    begin, end = curve.FirstParameter(), curve.LastParameter()
    if curve.GetType() == GeomAbs_Line:
        return tuple(cad.Vector(*curve.Value(t).Coord()) for t in (begin, end))
    if curve.GetType() == GeomAbs_BSplineCurve:
        basis = curve.BSpline()
        basis.Segment(begin, end)
    elif curve.GetType() == GeomAbs_BezierCurve:
        basis = curve.Bezier()
        basis.Segment(begin, end)
    else:
        return ()
    return tuple(cad.Vector(*basis.Pole(i).Coord()) for i in range(1, basis.NbPoles() + 1))


def _side_coverage(controls, start, finish, tolerance):
    segment = finish - start
    length = segment.length
    if length <= tolerance:
        return False
    axis = segment / length
    intervals = []
    for poles in controls:
        offsets = [point - start for point in poles]
        values = [point.dot(axis) for point in offsets]
        if (min(values) < -tolerance or max(values) > length + tolerance
                or any((offset - axis * value).length > tolerance
                       for offset, value in zip(offsets, values, strict=True))):
            continue
        if values[-1] < values[0]:
            values.reverse()
        if (values[-1] - values[0] > tolerance
                and all(b >= a - tolerance for a, b in zip(values, values[1:]))):
            intervals.append((values[0], values[-1]))
    reach = 0.
    for low, high in sorted(intervals):
        if low > reach + tolerance:
            return False
        reach = max(reach, high)
    return reach >= length - tolerance


def _has_station_seam(controls, points, tolerance):
    # Exclude travel seams and edges at other stations before checking every
    # subedge against the authored sides at this station.
    origin = points[0]
    normal = (points[1] - origin).cross(points[2] - origin).normalized()
    candidates = tuple(poles for poles in controls
                       if all(abs((pole - origin).dot(normal)) <= tolerance for pole in poles))
    return all(_side_coverage(candidates, start, finish, tolerance)
               for start, finish in zip(points, (*points[1:], points[0]), strict=True))


@dataclass
class _OpeningTrack:
    outline: tuple
    area: float
    sizes: list
    offsets: list
    rims: list

    @classmethod
    def from_polygon(cls, outline, area):
        return cls(outline, area, [], [], [])

    def record(self, outline, size, offset, vertices):
        _match(self.outline, outline)
        self.sizes.append(size)
        self.offsets.append(offset)
        self.rims.append(vertices)

    def coordinates(self):
        return tuple(_track_points(self.outline, size, offset)
                     for size, offset in zip(self.sizes, self.offsets, strict=True))

    def volume(self, radius, gaps):
        return ring_integrated_volume(radius, self.sizes, gaps, self.area,
                                      radial_offsets=tuple(row[0] for row in self.offsets))


def _opening_polygon(wire, chart, center, radial):
    vertices = _wire_polygon(wire)
    origin = chart.canonical(cad.Face(wire).center(cad.CenterOf.MASS))
    offsets = tuple(chart.canonical(point) - origin for point in vertices)
    outline, size, area = _normalized(tuple((p.dot(radial), p.Z) for p in offsets))
    offset = origin - center
    return outline, size, area, (offset.dot(radial), offset.Z), vertices


def _certify_opening_paths(exterior, openings, tolerance):
    # All sections use the same monotone easing parameter. The helpers prove
    # containment and pairwise separation on the whole interval in that
    # parameter, which also certifies the final-to-first span.
    for index in range(len(exterior)):
        next_index = (index + 1) % len(exterior)
        for k, opening in enumerate(openings):
            try:
                _linear_track_inside(exterior[index], exterior[next_index],
                                     opening[index], opening[next_index], tolerance)
            except ValueError as exc:
                raise ValueError(f'Sections {index + 1} → {next_index + 1}, bore {k + 1}: {exc}') from exc
            for other_index, other in enumerate(openings[:k]):
                try:
                    _separate_bore_tracks(opening[index], opening[next_index],
                                          other[index], other[next_index], tolerance)
                except ValueError as exc:
                    raise ValueError(f'Sections {index + 1} → {next_index + 1}, '
                                     f'bores {other_index + 1} and {k + 1}: {exc}') from exc


def _track_rims_preserved(shell, rims, tolerance):
    controls = tuple(poles for edge in shell.edges() if (poles := _straight_seam_controls(edge)))
    return all(_has_station_seam(controls, points, 8. * tolerance) for points in rims)


def closed_elliptical_polygon_loft(sections, chart, *, corners=None, correspondence=None, bore_map=None):
    if not 3 <= len(sections) <= 24 or not isinstance(chart, EllipticalRingChart):
        raise ValueError('An elliptical ring Loft needs three to 24 authored polygons and a named ellipse.')
    if correspondence is None:
        if corners is not None:
            raise ValueError('Fixed elliptical polygons do not take named corner references.')
    elif correspondence not in CORRESPONDENCE_MODES or corners is None or len(corners) != len(sections):
        raise ValueError('Select one named corner for every elliptical Loft section.')
    bore_count, mapping = _reviewed_bore_map(bore_map, sections, bore_map is not None, allow_single=True)
    opening_tracks = [None] * bore_count
    tolerance = max(1., chart.radius) * 1.e-8
    directions, sizes, witnesses, authored = [], [], [], []
    reference = None
    axis = cad.Vector(0, 0, 1)
    for index, face in enumerate(sections):
        radial, center, coords, (outline, size, area), rim = _station(face, chart, tolerance, bore_count)
        if corners is not None:
            corner = None if corners[index] is None else chart.canonical(cad.Vector(corners[index]))
            authored.append(_anchored(coords, corner, center, radial, axis))
        elif reference is None:
            reference, reference_area = outline, area
        else:
            _match(reference, outline)
        if bore_count:
            holes = face.inner_wires()
            for k, hole_index in enumerate(mapping[index]):
                inner, size_inner, area_inner, offset, inner_rim = _opening_polygon(
                    holes[hole_index], chart, center, radial)
                if opening_tracks[k] is None:
                    opening_tracks[k] = _OpeningTrack.from_polygon(inner, area_inner)
                opening_tracks[k].record(inner, size_inner, offset, inner_rim)
        directions.append(radial)
        sizes.append(size)
        witnesses.append(rim)
    gaps = _oriented_spans([math.atan2(radial.Y, radial.X) for radial in directions])
    if corners is None:
        tracks = tuple(_track_points(reference, size) for size in sizes)
        canonical_volume = ring_integrated_volume(chart.radius, sizes, gaps, reference_area)
    else:
        resample = correspondence == 'resample'
        tracks = _straight_side_stations(authored, tolerance) if resample else tuple(authored)
        _certify_continuous_convexity(tracks, tolerance, collinear=resample)
        canonical_volume = _polygon_track_volume(chart.radius, tracks, gaps)
    def world_ring(path):
        # The exact rational basis and weights survive the affine map.
        faces = _track_faces(cad.Vector(0, 0, 0), chart.radius, axis,
                             directions, path, tolerance, world_point=chart.world)
        return sew_periodic_solid(faces, tolerance)

    openings = tuple(track.coordinates() for track in opening_tracks)
    if openings:
        _certify_opening_paths(tracks, openings, tolerance)
    exterior = world_ring(tracks)
    if not _track_rims_preserved(exterior, witnesses, tolerance):
        raise ValueError('The elliptical Loft did not reproduce an authored station rim.')
    voids = []
    for path, track in zip(openings, opening_tracks, strict=True):
        bore = world_ring(path)
        if not _track_rims_preserved(bore, track.rims, tolerance):
            raise ValueError('The elliptical Loft did not reproduce an authored bore rim.')
        canonical_volume -= track.volume(chart.radius, gaps)
        voids.append(bore)
    solid = hollow_periodic_solid(exterior, *voids) if voids else exterior
    expected = chart.determinant * canonical_volume
    volume = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped, volume, 1.e-10)
    if (not solid.is_valid or len(solid.solids()) != 1 or len(solid.shells()) != 1 + bore_count
            or not math.isclose(volume.Mass(), expected, rel_tol=2.e-6, abs_tol=1.e-7)
            or any(BRep_Tool.Tolerance_s(edge.wrapped) > 50. * tolerance for edge in solid.edges())):
        raise ValueError('The elliptical Loft did not preserve the exact affine ring volume.')
    return solid
