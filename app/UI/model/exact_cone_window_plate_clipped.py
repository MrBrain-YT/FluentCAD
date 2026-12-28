"""Finite planar cuts of a windowed cone's native directed ellipse."""
from dataclasses import replace
import math

import build123d as cad

from UI.model.exact_cone_window_section import (
    ConeWindowSectionArc, directed_ellipse_range, prepare_cone_window_sections, prove_cone_window_trims,
)
from UI.model.exact_cylinder_sector_plate_clipped import _elliptic_plate_sides, _trim_outer_ellipse


def _cut_endpoint(plate, wall, owner, point, tolerance):
    vertex = cad.Vertex(*point)
    nearby = tuple(edge for edge in plate.edges() if edge.distance_to(vertex) <= tolerance)
    if (len(nearby) != 1 or not nearby[0].is_same(owner)
            or any(edge.distance_to(vertex) <= tolerance for edge in wall.edges())):
        raise ValueError('A conical ellipse must end on just one original plate edge clear of the cone boundaries.')


def _retained_outer_arc(part, sides, wall, plate, frame, major, minor, tolerance, *, start):
    points = tuple(part.edge.position_at(t) for t in (0.,.5,1.))
    lo,hi,forward = directed_ellipse_range(*points,frame,major,minor,tolerance)

    def point_at(angle):
        return (frame.origin + frame.x_dir*(major*math.cos(angle))
                + frame.y_dir*(minor*math.sin(angle)))

    # "Start" describes the original directed section, not the native
    # ellipse's positive angular direction.
    trim_left = start == forward
    a,b,owner = _trim_outer_ellipse(sides,point_at,lo,hi,start=trim_left,
                                    tolerance=tolerance,eps_u=4.*tolerance/minor)
    if owner is None:
        return part
    point = point_at(a if trim_left else b)
    _cut_endpoint(plate,wall,owner,point,tolerance)
    new = cad.Edge.make_ellipse(major,minor,plane=frame,start_angle=math.degrees(a),end_angle=math.degrees(b))
    if not forward:
        new = new.reversed()
    expected = (point,points[-1]) if start else (points[0],point)
    if (not new.is_valid or new.is_closed or new.length <= tolerance
            or any((new.position_at(t)-p).length > tolerance for t,p in enumerate(expected))):
        raise ValueError('Could not retain the original direction and window endpoint of the clipped conical arc.')
    return (replace(part,edge=new,start='plate-edge',start_edge=owner) if start else
            replace(part,edge=new,end='plate-edge',end_edge=owner))


def exact_plate_clipped_cone_windows(first, second, *, count):
    """Clip one or both outer ends without changing any window contact."""
    if type(count) is not int or count not in (1,2):
        raise ValueError('Choose one or two reviewed native conical openings.')
    wall,plate,frame,major,minor,tolerance,arcs = prepare_cone_window_sections(first,second,count=count)
    sides = tuple(_elliptic_plate_sides(plate,frame,frame.origin,frame.x_dir*major,frame.y_dir*minor))
    first = _retained_outer_arc(arcs[0],sides,wall,plate,frame,major,minor,tolerance,start=True)
    last = _retained_outer_arc(arcs[-1],sides,wall,plate,frame,major,minor,tolerance,start=False)
    if first is arcs[0] and last is arcs[-1]:
        raise ValueError('The finite plate must shorten at least one original conical sector arc.')
    for middle in arcs[1:-1]:
        points = tuple(middle.edge.position_at(t) for t in (0.,.5,1.))
        lo,hi,_ = directed_ellipse_range(*points,frame,major,minor,tolerance)
        if any(side.clearance.bounds_on(lo,hi)[0] <= tolerance for side in sides):
            raise ValueError('The plate must leave all four conical window crossings and the central arc intact.')
    result: tuple[ConeWindowSectionArc,...] = (first,*arcs[1:-1],last)
    prove_cone_window_trims(result,wall,plate,frame,major,minor,tolerance,uncut=False)
    return result
