"""Orthonormal canvas directions around a named construction axis."""
import numpy as np


def drawing_frame_along_axis(direction, sketch_axes):
    axes = np.asarray(sketch_axes, dtype=float)
    axis = np.asarray(direction, dtype=float)
    if (axes.shape != (3, 3) or axis.shape != (3,) or not np.isfinite(axes).all() or not np.isfinite(axis).all()
            or not np.allclose(axes @ axes.T, np.eye(3), rtol=0., atol=1e-9) or np.linalg.det(axes) <= 0.):
        raise ValueError('The drawing orientation is no longer available. Choose Sketch axes or another frame.')
    length = np.linalg.norm(axis)
    if not np.isfinite(length) or length <= 1e-10:
        raise ValueError('The drawing orientation is no longer available. Choose Sketch axes or another frame.')
    x = axis / length
    # Prefer the original sketch normal as the roll reference. For a nearly
    # parallel axis, choose the most transverse original in-plane direction.
    up = axes[2] - np.dot(axes[2], x) * x
    if np.linalg.norm(up) <= 1e-6:
        first = axes[0] - np.dot(axes[0], x) * x
        second = axes[1] - np.dot(axes[1], x) * x
        up = first if np.dot(first, first) >= np.dot(second, second) - 1e-12 else second
    y = np.cross(up, x)
    y /= np.linalg.norm(y)
    return np.array([x, y, np.cross(x, y)])


def rotate_drawing_frame(frame, hinge, angle_degrees):
    """Rotate a temporary orthonormal frame around one of its directed rows."""
    axes = np.asarray(frame, dtype=float)
    if (axes.shape != (3, 3) or not np.isfinite(axes).all()
            or not np.allclose(axes @ axes.T, np.eye(3), rtol=0., atol=1.e-9)
            or np.linalg.det(axes) <= 0. or type(hinge) is not int or hinge not in (0, 1, 2)):
        raise ValueError('The drawing orientation is no longer available. Choose Sketch axes or another frame.')
    if not np.isfinite(angle_degrees) or abs(angle_degrees) > 360.:
        raise ValueError('Enter an angle from -360 to 360 degrees.')
    radians = np.deg2rad(angle_degrees)
    direction = axes[hinge]
    parallel = np.outer(axes @ direction, direction)
    result = parallel + (axes - parallel) * np.cos(radians) + np.cross(direction, axes) * np.sin(radians)
    result[hinge] = direction  # The hinge must not drift through roundoff.
    return result
