"""Finite spherical bands bounded by two native latitude circles."""
import math
import re

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_OUT

from UI.model.exact_sphere_plane_section import _native_section_circle, _section_faces
from UI.model.exact_sphere_sector_arcs import bounded_spherical_arcs, valid_owned_sphere_arc_roles
from UI.model.round_surface_support import support_of


SPHERE_BAND_ARCS_SECTION = 'intersection_exact_sphere_band_arcs'
SPHERE_BAND_ARCS_ARCHIVE = 716
_OWNERS = re.compile(r'sphere-band-trim-([plh]{2})-sector-([1-8]):1')


def valid_sphere_band_arc_roles(roles, topology):
    return valid_owned_sphere_arc_roles(roles, topology, _OWNERS)


def _latitude_boundaries(sphere, tolerance):
    chart = BRepAdaptor_Surface(sphere.wrapped, True)
    low, high = chart.FirstVParameter(), chart.LastVParameter()
    if (abs(chart.LastUParameter() - chart.FirstUParameter() - math.tau) > 1.e-9
            or low <= -math.pi/2. + .01 or high >= math.pi/2. - .01
            or high-low < .01 or sphere.inner_wires()):
        raise ValueError('Choose a periodic spherical band bounded by two complete latitude circles.')
    model = support_of(sphere)
    stations = {key: model.base_radius*math.sin(v) for key,v in (('l',low),('h',high))}
    result = {}
    for edge in sphere.edges():
        # A true seam is not a latitude boundary, even if circular.
        if BRep_Tool.IsClosed_s(edge.wrapped, sphere.wrapped):
            continue
        if (BRep_Tool.Degenerated_s(edge.wrapped) or edge.geom_type != cad.GeomType.CIRCLE
                or not edge.is_closed):
            raise ValueError('Choose a periodic spherical band bounded by two complete latitude circles.')
        curve = BRepAdaptor_Curve(edge.wrapped).Circle()
        center = cad.Vector(curve.Location().Coord())
        normal = cad.Vector(curve.Axis().Direction().Coord())
        if abs(normal.dot(model.axis)) < 1.-1.e-9:
            raise ValueError('A latitude boundary is not normal to the native spherical axis.')
        candidates = []
        for key,z in stations.items():
            expected_radius = math.sqrt((model.base_radius-z)*(model.base_radius+z))
            expected_center = model.center + model.axis*z
            if ((center-expected_center).length <= tolerance
                    and abs(curve.Radius()-expected_radius) <= tolerance
                    and abs(edge.length-math.tau*expected_radius) <= 4.*tolerance):
                candidates.append(key)
        if len(candidates) != 1 or candidates[0] in result:
            raise ValueError('The spherical band must have two distinct latitude boundaries.')
        result[candidates[0]] = edge
    if set(result) != {'l','h'}:
        raise ValueError('The spherical band must have two distinct latitude boundaries.')

    def band_state(point):
        delta = point-model.center
        if abs(delta.length-model.base_radius) > tolerance:
            return TopAbs_OUT
        station = delta.dot(model.axis)
        if min(abs(station-z) for z in stations.values()) <= tolerance:
            return TopAbs_ON
        return TopAbs_IN if stations['l'] < station < stations['h'] else TopAbs_OUT

    return result, band_state


def exact_sphere_band_arcs(first, second):
    sphere, plate = _section_faces(first, second)
    seed, radius, tolerance = _native_section_circle(sphere, plate)
    bounds, state = _latitude_boundaries(sphere, tolerance)
    return bounded_spherical_arcs(sphere, plate, seed, radius, tolerance, bounds, state, 'sphere-band-trim')
