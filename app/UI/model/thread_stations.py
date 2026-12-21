"""Native datum planes limiting the axial span of a local Thread."""
import math

import build123d as cad


THREAD_START_STATION = 'thread_start_station'
THREAD_END_STATION = 'thread_end_station'
THREAD_STATION_ARCHIVE = 274
THREAD_STATION_KEYS = (THREAD_START_STATION, THREAD_END_STATION)


def uses_thread_stations(parameters):
    found = False
    for key in THREAD_STATION_KEYS:
        if key not in parameters:
            continue
        item = parameters[key]
        if (not isinstance(item, dict) or set(item) != {'kind', 'feature_id'} or item['kind'] != 'plane'
                or not isinstance(item['feature_id'], str) or not item['feature_id']):
            raise ValueError('A Thread station must reference a saved construction plane.')
        found = True
    return found


def resolve_thread_stations(parameters, results):
    if not uses_thread_stations(parameters):
        return {}
    stations = {}
    for key, argument in zip(THREAD_STATION_KEYS, ('station_start', 'station_end'), strict=True):
        if key in parameters:
            plane = results.get(parameters[key]['feature_id'])
            if not isinstance(plane, cad.Plane):
                raise ValueError('The selected Thread station plane is unavailable.')
            stations[argument] = plane
    return stations


def clip_thread_stations(axis, low, high, start, end):
    if start is None and end is None:
        return low, high
    tolerance = max(1.e-6, (high - low) * 1.e-9)

    def station(plane, value):
        if plane is None:
            return value
        if not isinstance(plane, cad.Plane) or plane.z_dir.cross(axis.direction).length > 1.e-9:
            raise ValueError('Thread station planes must be perpendicular to the cylinder axis.')
        actual = (plane.origin - axis.position).dot(axis.direction)
        if not math.isfinite(actual) or not low - tolerance <= actual <= high + tolerance:
            raise ValueError('The Thread station lies outside its selected cylindrical face.')
        return min(high, max(low, actual))

    first, last = station(start, low), station(end, high)
    if last - first <= tolerance:
        raise ValueError('The Thread start station must come before the end station.')
    return first, last
