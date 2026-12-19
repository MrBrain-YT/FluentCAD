"""Associative linked component poses on one earlier native sketch path."""
from math import isfinite

from UI.model.component_graph import valid_component_identity

COMPONENT_PATH = 'component_path'
MAX_PATH_INSTANCES = 24


def component_path_settings(spec, *, indexed=True):
    fields = {'path', 'count', 'distribution', 'distance', 'start', 'reverse', 'follow'}
    if (not isinstance(spec, dict) or set(spec) != fields | ({'index', 'group'} if indexed else set())
            or type(spec['count']) is not int or not 2 <= spec['count'] <= MAX_PATH_INSTANCES
            or indexed and (type(spec['index']) is not int or not 1 <= spec['index'] < spec['count']
                            or not valid_component_identity(spec['group']))
            or spec['distribution'] not in ('full_path', 'extent', 'spacing')
            or type(spec['distance']) not in (int, float) or not 0. <= spec['distance'] <= 1.e6
            or type(spec['start']) not in (int, float) or not 0. <= spec['start'] <= 1.
            or type(spec['reverse']) is not bool or type(spec['follow']) is not bool
            or not isinstance(spec['path'], list) or not 1 <= len(spec['path']) <= 128
            or any(not isinstance(item, list) or len(item) != 2
                   or any(not isinstance(value, str) or not 1 <= len(value) <= 4096 for value in item)
                   for item in spec['path'])
            or len({item[0] for item in spec['path']}) != 1):
        raise ValueError('Invalid linked component path settings.')
    return spec


def component_path_dependency(spec):
    return component_path_settings(spec)['path'][0][0]


def pose_values(location):
    transform = location.wrapped.Transformation()
    return tuple(transform.Value(i, j) for i in (1, 2, 3) for j in (1, 2, 3, 4))


def component_path_locations(spec, results, *, indexed=False):
    args = component_path_settings(spec, indexed=indexed)
    from UI.model.path_pattern import open_path, path_instance_locations

    wire = open_path(args['path'], results, args['reverse'])
    locations = path_instance_locations(wire, args['count'], args['distribution'], args['distance'],
                                        follow=args['follow'], start_fraction=args['start'])
    for item in locations:
        values = pose_values(item)
        if any(not isfinite(value) or abs(value) > 1.e6 for value in values):
            raise ValueError('A path component placement is outside the supported range.')
    return locations


def component_path_location(spec, results):
    return component_path_locations(spec, results, indexed=True)[spec['index'] - 1]
