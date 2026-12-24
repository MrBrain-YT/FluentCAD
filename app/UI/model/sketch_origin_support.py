"""Shared native origin-plane definitions for history sketch creation and rebind."""

ORIGIN_NORMALS = {'XY': (0, 0, 1), 'XZ': (0, 1, 0), 'YZ': (1, 0, 0)}


def origin_support_parameters(name):
    if not isinstance(name, str) or name not in ORIGIN_NORMALS:
        raise ValueError('Choose an origin plane: XY, XZ or YZ.')
    return {'normal': list(ORIGIN_NORMALS[name])}
