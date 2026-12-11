"""Exact frame capture and replay in the stationary component's own basis."""

import math

import build123d as cad


AS_BUILT_RELATIVE_POSE = 'relative_pose'
_RELATIVE_LIMIT = 1.e6


def _vector(raw, maximum):
    if (not isinstance(raw, (tuple, list)) or len(raw) != 3
            or any(type(value) not in (int, float) or not -maximum <= value <= maximum for value in raw)):
        raise ValueError('Invalid As-Built stationary-frame pose')
    return cad.Vector(*(float(value) for value in raw))


def validate_relative_pose(spec):
    if not isinstance(spec, dict) or set(spec) != {'origin', 'x_dir', 'z_dir'}:
        raise ValueError('Invalid As-Built stationary-frame pose.')
    origin = _vector(spec['origin'], _RELATIVE_LIMIT)
    x_axis = _vector(spec['x_dir'], 1. + 1.e-10)
    z_axis = _vector(spec['z_dir'], 1. + 1.e-10)
    if (abs(x_axis.length - 1.) > 1.e-9 or abs(z_axis.length - 1.) > 1.e-9
            or abs(x_axis.dot(z_axis)) > 1.e-9):
        raise ValueError('As-Built relative X and Z axes must be unit and orthogonal.')
    return origin, x_axis, z_axis


def capture_relative_pose(moving, stationary):
    def coordinates(vector):
        return [vector.dot(axis) for axis in (stationary.x_dir, stationary.y_dir, stationary.z_dir)]

    captured = {'origin': coordinates(moving.origin - stationary.origin),
                'x_dir': coordinates(moving.x_dir), 'z_dir': coordinates(moving.z_dir)}
    validate_relative_pose(captured)
    return captured


def replay_relative_pose(stationary, spec):
    local_p, local_x, local_z = validate_relative_pose(spec)

    def world(local):
        return stationary.x_dir * local.X + stationary.y_dir * local.Y + stationary.z_dir * local.Z

    origin = stationary.origin + world(local_p)
    if not all(math.isfinite(value) for value in origin):
        raise ValueError('The reconstructed As-Built position is not finite.')
    return cad.Plane(origin, x_dir=world(local_x), z_dir=world(local_z))
