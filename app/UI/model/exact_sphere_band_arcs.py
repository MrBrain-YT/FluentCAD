"""Finite spherical bands bounded by two native latitude circles."""
import math
import re

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_OUT

from UI.model.exact_sphere_plane_section import _native_section_circle, _section_faces
from UI.model.exact_sphere_sector_arcs import bounded_spherical_arcs, valid_owned_sphere_arc_roles
from UI.model.round_surface_support import support_of
from UI.model.spherical_latitude_support import certified_latitude_edges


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
    result = certified_latitude_edges(sphere, model, stations, tolerance)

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
