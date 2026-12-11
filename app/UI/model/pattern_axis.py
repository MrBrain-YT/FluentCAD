"""Resolve a Circular Pattern axis in the operation's input geometry."""
import build123d as cad

from UI.model.operation_geometry import revolution_axis


def pattern_axis(selection, shape, feature_id=None, names=None, results=None):
    if not isinstance(selection, dict):
        raise ValueError('Select a straight edge or construction axis.')
    if selection.get('kind') == 'datum_axis':
        axis = (results or {}).get(selection.get('feature_id'))
        if isinstance(axis, cad.Axis):
            return axis
        raise ValueError('The construction axis is unavailable.')
    if selection.get('kind') != 'edge':
        raise ValueError('Select a straight edge or construction axis.')
    start, direction = revolution_axis(selection, shape=shape, feature_id=feature_id, body_names=names)
    return cad.Axis(start, direction)
