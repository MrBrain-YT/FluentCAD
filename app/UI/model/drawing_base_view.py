"""Persistent settings and exact hidden-line geometry for one drawing view."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepLib import BRepLib
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

DRAWING_BASE_VIEW_KIND = 'drawing_base_view'
VIEWS = {
    'front': ((0, -1, 0), (1, 0, 0)), 'back': ((0, 1, 0), (-1, 0, 0)),
    'right': ((1, 0, 0), (0, 1, 0)), 'left': ((-1, 0, 0), (0, -1, 0)),
    'top': ((0, 0, 1), (1, 0, 0)), 'bottom': ((0, 0, -1), (1, 0, 0)),
}
SCALES = {'1:5': .2, '1:2': .5, '1:1': 1., '2:1': 2., '5:1': 5.}
PAPER_WIDTH, PAPER_HEIGHT = 297., 210.
PAPER_MARGIN = 10.
MAX_VIEW_EDGES = 4096


@dataclass(frozen=True)
class DrawingBaseView:
    body_id: str
    orientation: str
    scale: str
    visible: tuple
    hidden: tuple
    frame: tuple
    bounds: tuple
    show_hidden: bool = False


def base_view_settings(params):
    if (not isinstance(params, dict) or set(params) - {'show_hidden'} != {'body_id', 'orientation', 'scale'}
            or not isinstance(params['body_id'], str) or not params['body_id']
            or not isinstance(params['orientation'], str) or params['orientation'] not in VIEWS
            or not isinstance(params['scale'], str) or params['scale'] not in SCALES
            or type(params.get('show_hidden', False)) is not bool):
        raise ValueError('Choose a body, orthographic direction and drawing scale.')
    return params


def drawing_body(source, names, identity):
    solids = tuple(source.solids()) if source is not None and hasattr(source, 'solids') else ()
    if len(solids) != len(names) or names.count(identity) != 1:
        raise ValueError('The selected drawing body cannot be identified uniquely.')
    body = solids[names.index(identity)]
    if not body.is_valid or len(body.faces()) > MAX_VIEW_EDGES:
        raise ValueError('The selected body is invalid or too complex for a drawing.')
    return body


def project_drawing_face(body, body_id, orientation, scale, *, show_hidden=False, custom_frame=None):
    z, x = custom_frame if custom_frame is not None else VIEWS[orientation]
    algorithm = HLRBRep_Algo()
    algorithm.Add(body.wrapped)
    algorithm.Projector(HLRAlgo_Projector(gp_Ax2(gp_Pnt(), gp_Dir(*z), gp_Dir(*x))))
    algorithm.Update()
    algorithm.Hide()
    result = HLRBRep_HLRToShape(algorithm)

    def collect(shapes):
        edges = []
        for shape in shapes:
            if shape.IsNull():
                continue
            if not BRepLib.BuildCurves3d_s(shape, 1.e-7):
                raise ValueError('Could not recover the exact drawing edges.')
            for edge in cad.Compound.cast(shape).edges():
                if edge.length > 1.e-6 and not any(edge.is_same(other) for other in edges):
                    edges.append(edge)
                    if len(edges) > MAX_VIEW_EDGES:
                        raise ValueError('The drawing view has too many edges.')
        return tuple(edges)

    visible = collect((result.VCompound(), result.OutLineVCompound()))
    hidden = collect((result.HCompound(), result.OutLineHCompound())) if show_hidden else ()
    if not visible:
        raise ValueError('There are no visible edges in this drawing view.')
    boxes = [edge.bounding_box() for edge in visible]
    bounds = (min(box.min.X for box in boxes), max(box.max.X for box in boxes),
              min(box.min.Y for box in boxes), max(box.max.Y for box in boxes))
    if not all(math.isfinite(pos) for pos in bounds):
        raise ValueError('The drawing geometry is not finite.')
    factor = SCALES[scale]
    # Both preview and drawing output use the real paper scale, not fit-to-view.
    if ((bounds[1] - bounds[0]) * factor > PAPER_WIDTH - 2 * PAPER_MARGIN
            or (bounds[3] - bounds[2]) * factor > PAPER_HEIGHT - 2 * PAPER_MARGIN):
        raise ValueError('The view does not fit on the A4 sheet at this scale.')
    return DrawingBaseView(body_id, orientation, scale, visible, hidden, (tuple(z), tuple(x)),
                           bounds, show_hidden)


def rebuild_drawing_base_view(source, names, parameters):
    args = base_view_settings(parameters)
    body = drawing_body(source, names, args['body_id'])
    return project_drawing_face(body, args['body_id'], args['orientation'], args['scale'],
                                show_hidden=args.get('show_hidden', False))


def view_bounds(view):
    """Drawing-space bounding box centered on the view's placement origin."""
    lo, hi, bottom, top = view.bounds
    factor = SCALES[view.scale] / 2.
    return ((lo - hi) * factor, (hi - lo) * factor, (bottom - top) * factor, (top - bottom) * factor)


def paper_curve_points(edge, view, *, count=33):
    """Display samples only. The B-rep drawing result retains the exact edges."""
    lo, hi, bottom, top = view.bounds
    x0, y0 = (lo + hi) / 2., (bottom + top) / 2.
    factor = SCALES[view.scale]
    count = 2 if edge.geom_type == cad.GeomType.LINE else count
    return tuple(((p.X - x0) * factor, (p.Y - y0) * factor)
                 for p in (edge.position_at(i / (count - 1)) for i in range(count)))
