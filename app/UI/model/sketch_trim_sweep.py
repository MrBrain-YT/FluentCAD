"""Intersections of one pointer movement with finite, editable sketch curves."""

from OCP.BRep import BRep_Tool
from OCP.GCE2d import GCE2d_MakeSegment
from OCP.Geom2dAdaptor import Geom2dAdaptor_Curve
from OCP.Geom2dInt import Geom2dInt_GInter
from OCP.GeomAPI import GeomAPI
from OCP.Standard import Standard_Failure
from OCP.gp import gp_Pnt2d

from UI.model.sketch_modify import TOLERANCE


def _intersections(path, plane, edge):
    first, last = BRep_Tool.Range_s(edge.wrapped)
    curve = BRep_Tool.Curve_s(edge.wrapped, first, last)
    local = GeomAPI.To2d_s(curve, plane.wrapped)
    bounded = Geom2dAdaptor_Curve(local, first, last)
    hits = Geom2dInt_GInter(path, bounded, 1.e-8, 1.e-8)
    if not hits.IsDone():
        raise ValueError('Could not intersect this curve with the trim stroke.')
    distances = [hits.Point(i).ParamOnFirst() for i in range(1, hits.NbPoints() + 1)]
    for i in range(1, hits.NbSegments() + 1):
        # When tracing a straight line, enter its first remaining interval
        # just inside the overlap, away from the shared endpoint.
        overlap = hits.Segment(i)
        lo = overlap.FirstPoint().ParamOnFirst()
        hi = overlap.LastPoint().ParamOnFirst()
        distances.append(lo + min(2 * TOLERANCE, (hi - lo) / 2))
    return distances


def sweep_trim(session, start, end):
    """Apply crossings in travel order and return the last cut in display pixels."""
    manager = session.manager
    renderer = manager.plotter.renderer
    plane = manager.history_edit_graph.results[manager.history_edit_id].plane

    def local(cursor):
        world = manager._screen_to_drawing_plane(manager.active_center, manager.active_normal, cursor=cursor)
        point = plane.to_local_coords(tuple(world))
        return gp_Pnt2d(point.X, point.Y)

    try:
        a, b = local(start), local(end)
    except ValueError:  # Edge-on view or an unprojectable pointer.
        return None
    if a.Distance(b) <= TOLERANCE:
        return None
    path = Geom2dAdaptor_Curve(GCE2d_MakeSegment(a, b).Value())
    distance, last_cut = 0., None
    while session.stroke_base is not None:
        actors = manager.history_segment_actors
        crossings = []
        for actor in session.targets or actors:
            _, _, edge, editable = actors[actor]
            if not editable or not actor.GetVisibility() or not actor.GetPickable():
                continue
            try:
                distances = _intersections(path, plane, edge)
            except (Standard_Failure, RuntimeError, ValueError):
                session.stroke_blocked = True
                continue
            for along in distances:
                # The start belongs to the previous event. A shared vertex
                # likewise gets only one successful trim, even after a split.
                if along > distance + TOLERANCE:
                    crossings.append((along, actor))
        for along, actor in sorted(crossings, key=lambda hit: hit[0]):
            point = path.Value(along)
            world = plane.from_local_coords((point.X(), point.Y(), 0.))
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            if not renderer.IsInViewport(round(x), round(y)):
                continue
            if session.apply(trim_hit=(actor, world)):
                # The redraw replaced segment actors and may have changed
                # the remaining intersections. Only carry progress forward.
                distance, last_cut = along, (x, y)
                break
        else:
            break
    return last_cut
