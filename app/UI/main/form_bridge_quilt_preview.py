"""Show only certified original chart sides named by a quilt rejection."""
import numpy as np
from OCP.Standard import Standard_Failure
from pyvista import PolyData

from UI.model.form_bridge_quilt import _chart_boundary_edges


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
                       'boundary': 'Boundary tolerance'}[finding.kind])
    return f'{label}: {", ".join(sides)}'


def tolerance_caption(finding, translate):
    def millimetres(value):
        return f'{value:.9f}'.rstrip('0').rstrip('.')

    return translate('Native tolerance: {measured} mm. Reviewed limit: {limit} mm.').format(
        measured=millimetres(finding.measured_mm), limit=millimetres(finding.limit_mm))


class FormBridgeQuiltRejectionPreview:
    name = 'form-bridge-quilt-diagnostic'

    def __init__(self, plotter):
        self.plotter = plotter

    def clear(self):
        self.plotter.remove_actor(self.name, render=False)

    def show(self, issue, operands, translate):
        """Map a build finding to the current verified faces, not rejected output."""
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
            label.append(translate('Highlighted original sides: {sides}.').format(sides=', '.join(labels)))
        return '\n'.join(label)
