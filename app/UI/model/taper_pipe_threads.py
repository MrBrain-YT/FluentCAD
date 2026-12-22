"""Nominal NPT tap geometry in millimetres, not manufacturing gauge results."""
from dataclasses import dataclass
import math

import build123d as cad


_DIAMETER_TAPER = 1 / 16
_RADIUS_TAPER = _DIAMETER_TAPER / 2


@dataclass(frozen=True)
class TaperPipeThread:
    designation: str
    per_inch: int
    gage_pitch_in: float
    hand_engagement_in: float

    @property
    def pitch(self):
        return 25.4 / self.per_inch

    @property
    def gage_pitch_diameter(self):
        return self.gage_pitch_in * 25.4

    @property
    def basic_thread_depth(self):
        return .8 * self.pitch

    @property
    def default_length(self):
        # Internal nominal useful engagement: hand-tight plus three turns.
        return (self.hand_engagement_in + 3 / self.per_inch) * 25.4

    def minor_radius(self, distance=0.):
        return (self.gage_pitch_diameter - self.basic_thread_depth) / 2 - distance * _RADIUS_TAPER


# ASME B1.20.1-2013 basic standard values (Table 2, E1 plane).
NPT_THREADS = {size: TaperPipeThread(size, tpi, pitch, engagement)
               for size, tpi, pitch, engagement in (
                   ('1/8', 27, .37360, .1615),
                   ('1/4', 18, .49163, .2278),
                   ('3/8', 18, .62701, .2400),
                   ('1/2', 14, .77843, .3200),
                   ('3/4', 14, .98887, .3390),
               )}


def taper_pipe_thread(selection):
    if (not isinstance(selection, dict) or set(selection) != {'standard', 'size'}
            or selection['standard'] != 'npt'
            or not isinstance(selection['size'], str) or selection['size'] not in NPT_THREADS):
        raise ValueError('Choose a supported NPT taper tap size.')
    return NPT_THREADS[selection['size']]


def tapered_tap_lengths(thread, depth, length):
    if length is None:
        length = thread.default_length
    if not math.isfinite(length) or not thread.pitch * 2 <= length <= thread.pitch * 20:
        raise ValueError('Enter an NPT thread length of 2 to 20 turns.')
    if not math.isfinite(depth) or depth < length - 1e-8:
        raise ValueError('Hole depth must be at least the NPT thread length.')
    if thread.minor_radius(length + thread.pitch) <= 1e-6:
        raise ValueError('The selected NPT length leaves no pilot bore.')
    return max(depth, length), length



def countersink_taper_depth(thread, length, head_diameter, head_angle):
    radius = thread.minor_radius()
    if not math.isfinite(head_angle) or not 0 < head_angle < 180:
        raise ValueError('Countersink angle must be between 0 and 180 degrees.')
    slope = math.tan(math.radians(head_angle / 2)) - _RADIUS_TAPER
    if not math.isfinite(head_diameter) or head_diameter <= 2 * radius or slope <= 0.:
        raise ValueError('Countersink must open wider and steeper than the NPT bore.')
    height = (head_diameter / 2 - radius) / slope
    if height >= length - thread.pitch:
        raise ValueError('Countersink must leave at least one full turn below its head.')
    return height


def taper_thread_tool(thread, plane, depth, length=None, *, head_diameter=0., head_angle=None):
    """Revolve the exact basic minor envelope and coaxial pilot as one tool.

    The thread definition is cosmetic: this tool does not carve helical
    grooves and must not be used as evidence of manufactured thread fit.
    """
    depth, length = tapered_tap_lengths(thread, depth, length)
    radius = thread.minor_radius()
    tail = thread.minor_radius(length)
    flank = [(radius, 0.)]
    if head_angle is not None:
        height = countersink_taper_depth(thread, length, head_diameter, head_angle)
        flank = [(head_diameter / 2, 0.), (thread.minor_radius(height), height)]
    flank.append((tail, length))
    if depth - length > 1e-8:
        flank.append((tail, depth))
    polygon = [(0., 0.), *flank, (0., depth)]
    section = cad.Face(cad.Wire.make_polygon([plane.origin + plane.x_dir * r + plane.z_dir * z
                                             for r, z in polygon]))
    tool = cad.Solid.revolve(section, 360., cad.Axis(plane.origin, plane.z_dir))
    if not tool.is_valid or not math.isfinite(tool.volume) or tool.volume <= 1e-9:
        raise ValueError('The selected NPT tap could not produce a valid bore.')
    return tool
