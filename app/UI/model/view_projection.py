"""Transform a saved camera between projections without jumping in screen scale."""
import math

from UI.model.document_view import validate_camera


def project_camera(record, parallel, *, aspect=1., horizontal_angle=False):
    """Match the view's half-height at the focal plane, leaving its orientation alone."""
    camera = validate_camera(record)
    if type(parallel) is not bool:
        raise ValueError('Choose an orthographic or perspective projection.')
    if camera['parallel'] == parallel:
        return camera
    factor = math.tan(math.radians(camera['angle']) / 2)
    if horizontal_angle:
        if not math.isfinite(aspect) or aspect <= 0:
            raise ValueError('The viewport has no usable aspect ratio.')
        factor /= aspect

    center = camera['focal']
    delta = [p - c for p, c in zip(camera['position'], center)]
    distance = math.hypot(*delta)
    if parallel:
        camera['scale'] = distance * factor
    else:
        new_distance = camera['scale'] / factor
        camera['position'] = [c + d * (new_distance / distance) for c, d in zip(center, delta)]
    camera['parallel'] = parallel
    return validate_camera(camera)
