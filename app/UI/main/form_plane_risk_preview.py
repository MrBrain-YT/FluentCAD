"""Reusable native Form Plane projection witnesses for editing and Repair Body."""
import numpy as np
from pyvista import PolyData


def _joint_projection_message(proof, tr):
    x, y = proof.diagonal_lows
    return tr('Joint XY lower bounds: diagonal {x:.3f}, {y:.3f}; determinant {det:.3f}.').format(
        x=x, y=y, det=proof.determinant_lower)


def _projection_diagnostic(error, plane, tr):
    # The two maximizing derivative edges are certificate witnesses, not
    # a claim of self-intersection. For a locally refined row the indices
    # refer to the common native tensor chart, not editable handles.
    points, cells, seen, descriptions = [], [], set(), []
    for witness in error.witnesses:
        names = []
        for edge in (witness.u, witness.v):
            if not edge.derivative:
                continue
            first, second = edge.poles
            names.append(f'{edge.direction} ({first[0]+1},{first[1]+1})–({second[0]+1},{second[1]+1})')
            if edge.poles in seen:
                continue
            seen.add(edge.poles)
            start = len(points)
            points.extend(edge.points if plane is None else
                          (tuple(plane.from_local_coords(point)) for point in edge.points))
            cells.extend((2, start, start + 1))
        if error.joint is None:
            descriptions.append(tr('Projection {coordinate}: bound {bound:.3f}. Native cage edges: {edges}.').format(
                coordinate=witness.coordinate, bound=witness.bound, edges=', '.join(names)))
        else:
            descriptions.append(tr('Projection {coordinate}: native cage edges {edges}.').format(
                coordinate=witness.coordinate, edges=', '.join(names)))
    reason = tr('The draft did not pass the no-fold check. These edges show where to reduce the shift.')
    if error.inserted_refinement:
        reason += '\n' + tr('Highlighted edges belong to the exact refined net, not the editable cage.')
    if error.directional:
        reason += '\n' + tr('The directional lower bound is below the required margin.')
    if error.joint is not None:
        reason += '\n' + _joint_projection_message(error.joint, tr)
    markers = np.asarray([(1, index) for index in range(len(points))], dtype=np.int64).ravel()
    mesh = PolyData(np.asarray(points, dtype=float).reshape((-1,3)), lines=np.asarray(cells, dtype=np.int64), verts=markers)
    return '\n'.join((reason, *descriptions)), mesh



class FormPlaneRiskPreview:
    name='form-body-plane-projection-risk'

    def __init__(self,plotter):
        self.plotter=plotter

    def clear(self):
        self.plotter.remove_actor(self.name,render=False)

    def show(self,error,support,tr):
        self.clear()
        text,mesh=_projection_diagnostic(error,support,tr)
        if mesh.n_points:
            actor=self.plotter.add_mesh(mesh,name=self.name,color='#ff4978',line_width=5.,point_size=8.,
                                        lighting=False,pickable=False,reset_camera=False,render=False)
            actor.UseBoundsOff()
        return text+'\n'+tr('The highlighted edges indicate a failed bound, not a confirmed fold.')
