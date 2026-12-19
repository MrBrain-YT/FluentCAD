"""Linked component instances about an earlier native datum axis."""
import math

import build123d as cad
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

from UI.model.component_graph import valid_component_identity

COMPONENT_AXIS_PATTERN = 'component_axis_pattern'


def component_axis_settings(spec, *, indexed=True):
    from UI.model.component_pattern import circular_angles

    keys = {'axis', 'count', 'angle', 'mode'} | ({'group', 'index'} if indexed else set())
    if (not isinstance(spec, dict) or set(spec) != keys
            or not isinstance(spec['axis'], str) or not 1 <= len(spec['axis']) <= 128
            or type(spec['angle']) not in (int, float) or not -360. <= spec['angle'] <= 360.
            or indexed and (not valid_component_identity(spec['group']) or type(spec['index']) is not int)):
        raise ValueError('Invalid linked component axis pattern settings.')
    angles = tuple(angle for _, angle in circular_angles('Z', spec['count'], spec['angle'], spec['mode']))
    if indexed and not 1 <= spec['index'] <= len(angles):
        raise ValueError('Invalid linked component axis pattern position.')
    return angles


def component_axis_dependency(spec):
    component_axis_settings(spec)
    return spec['axis']


def component_axis_locations(spec, results, *, indexed=False):
    from UI.model.component_path_pattern import pose_values

    angles = component_axis_settings(spec, indexed=indexed)
    axis = results.get(spec['axis'])
    if not isinstance(axis, cad.Axis):
        raise ValueError('The construction axis is no longer available.')
    if any(not math.isfinite(value) or abs(value) > 1.e6 for value in axis.position):
        raise ValueError('The construction axis is outside the supported range.')
    pivot = gp_Ax1(gp_Pnt(*axis.position), gp_Dir(*axis.direction))
    locations = []
    for angle in (angles[spec['index'] - 1:spec['index']] if indexed else angles):
        transform = gp_Trsf()
        transform.SetRotation(pivot, math.radians(angle))
        location = cad.Location(transform)
        if any(not math.isfinite(value) or abs(value) > 1.e6 for value in pose_values(location)):
            raise ValueError('A circular component placement is outside the supported range.')
        locations.append(location)
    return tuple(locations)
