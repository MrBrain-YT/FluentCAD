"""Show certified chart sides named by a Form finding."""
import numpy as np
import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.TopoDS import TopoDS
from OCP.Standard import Standard_Failure
from pyvista import PolyData

from UI.model.form_bridge_quilt import _chart_boundary_edges
from UI.model.ModelConverter import b123d_to_pro_mesh


def _display_points(edge):
    points = np.asarray([tuple(edge.position_at(parameter)) for parameter in np.linspace(0., 1., 65)])
    if points.shape != (65, 3) or not np.isfinite(points).all():
        return None
    return points


def _side_text(side):
    return ('+' if side.endswith('+') else '−') + side[0].upper()


def tolerance_row(finding, operands, translate):
    names = {identity: name for identity, (name, _face) in operands.items()}
    sides = [f'{names.get(item.feature_id, item.feature_id)} ({_side_text(item.side)})'
             for item in finding.boundaries]
    sides.extend(names.get(key, key) for key in finding.features)
    label = translate({'seam': 'Seam tolerance', 'corner': 'Corner tolerance',
                       'boundary': 'Boundary tolerance', 'face': 'Face tolerance'}[finding.kind])
    return f'{label}: {", ".join(sides)}'


def tolerance_caption(finding, translate):
    def millimetres(value):
        return f'{value:.9f}'.rstrip('0').rstrip('.')

    return translate('Native tolerance: {measured} mm. Reviewed limit: {limit} mm.').format(
        measured=millimetres(finding.measured_mm), limit=millimetres(finding.limit_mm))


class FormBridgeQuiltRejectionPreview:
    name = 'form-bridge-quilt-diagnostic'
    face_name = 'form-body-preflight-face'

    def __init__(self, plotter):
        self.plotter = plotter

    def clear(self):
        self.plotter.remove_actor(self.name, render=False)
        # One actor per actual owner, never a merged coincident mesh.
        for name in tuple(self.plotter.actors):
            if name.startswith(self.face_name + ':'):
                self.plotter.remove_actor(name, render=False)

    def show(self, issue, operands, translate, *, saved_result=False, face_owners=()):
        """Map a finding only to the independently verified faces provided."""
        self.clear()
        features = tuple(operands[key][0] for key in issue.features if key in operands)
        label = [translate(issue.message)]
        if features:
            label.append(translate('Faces to check: {faces}.').format(faces=', '.join(features)))

        curves, labels = [], []
        charts = {}
        for witness in issue.boundaries:
            if witness.feature_id not in operands:
                continue
            name, face = operands[witness.feature_id]
            try:
                if witness.feature_id not in charts:
                    charts[witness.feature_id] = _chart_boundary_edges(face)
                edge = charts[witness.feature_id].get(witness.side)
                points = None if edge is None else _display_points(edge)
            except (ValueError, RuntimeError, Standard_Failure):
                continue
            if points is None:
                continue
            labels.append(f'{name} ({_side_text(witness.side)})')
            if not any(np.allclose(points, old, atol=2.e-7, rtol=0.)
                       or np.allclose(points, old[::-1], atol=2.e-7, rtol=0.) for old in curves):
                curves.append(points)
        if curves:
            n = len(curves[0])
            cells = np.concatenate([np.r_[n, np.arange(i*n, (i+1)*n)] for i in range(len(curves))])
            mesh = PolyData(np.vstack(curves), lines=cells)
            actor = self.plotter.add_mesh(mesh, name=self.name, color='#ff4978', line_width=5.,
                                          lighting=False, pickable=False, reset_camera=False, render=False)
            actor.UseBoundsOff()
            caption = 'Highlighted saved result sides: {sides}.' if saved_result else 'Highlighted original sides: {sides}.'
            label.append(translate(caption).format(sides=', '.join(labels)))
        highlighted = []
        for key in dict.fromkeys(face_owners):
            if key not in operands:
                continue
            name, face = operands[key]
            if face is None:
                continue
            try:
                # Triangulating a native face may change its cached mesh.
                # Use an independent display-only copy of this exact owner.
                display = BRepBuilderAPI_Copy(face.wrapped, True, False)
                if not display.IsDone() or display.Shape().IsNull():
                    continue
                mesh = b123d_to_pro_mesh(cad.Face(TopoDS.Face_s(display.Shape())))
                if mesh.n_points == 0 or mesh.n_cells == 0:
                    continue
                actor = self.plotter.add_mesh(mesh, name=f'{self.face_name}:{key}', color='#ff4978',
                                              opacity=.65, lighting=False, pickable=False,
                                              reset_camera=False, render=False)
                actor.UseBoundsOff()
            except (ValueError, RuntimeError, Standard_Failure):
                # Failure to visualize the actual chart is not a measured
                # geometric defect; report the confirmed tolerance in text.
                continue
            highlighted.append(name)
        if highlighted:
            caption = ('Highlighted saved result faces: {faces}.' if saved_result else
                       'Highlighted original faces: {faces}.')
            label.append(translate(caption).format(faces=', '.join(highlighted)))
        return '\n'.join(label)
