"""Native cage segments explaining why a bridge could not be certified."""
import numpy as np
from pyvista import PolyData

from UI.model.form_bridge_repair import bridge_risk_segments


class FormBridgeRiskPreview:
    name='form-bridge-projection-risk'

    def __init__(self,plotter):
        self.plotter=plotter

    def clear(self):
        self.plotter.remove_actor(self.name,render=False)

    def show(self,failure,support,translate):
        self.clear()
        segments=bridge_risk_segments(failure,support)
        if not segments:
            return ''
        points=np.asarray([point for segment in segments for point in segment.points],dtype=float)
        cells=np.asarray([(2,i,i+1) for i in range(0,len(points),2)],dtype=np.int64).ravel()
        mesh=PolyData(points,lines=cells)
        actor=self.plotter.add_mesh(mesh,name=self.name,color='#ff4978',line_width=5.,
                                    lighting=False,pickable=False,reset_camera=False,render=False)
        actor.UseBoundsOff()
        domain=translate('combined support' if failure.global_domain else 'local support')
        bounds=', '.join(f'{row.coordinate}: {row.bound:.3f}' for row in failure.witnesses)
        return translate(
            'Highlighted cage edges contribute to the {domain} bound ({bounds}; limit 0.85). '
            'The check did not certify this draft; the highlights do not mark actual folds.'
        ).format(domain=domain,bounds=bounds)
