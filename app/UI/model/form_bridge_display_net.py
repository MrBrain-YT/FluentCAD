"""Read-only native control net for exact Form Bridge viewport display."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.Standard import Standard_Failure

from UI.model.form_bridge import FORM_BRIDGE_KIND
from UI.model.surface_body import SurfaceBody


@dataclass(frozen=True, slots=True)
class FormBridgeDisplayNet:
    poles: tuple
    u_rows: tuple
    v_columns: tuple

    @property
    def paths(self):
        return (*self.u_rows,*self.v_columns)


def native_bridge_display_net(body):
    """Read the exact world-space poles, including repeated-knot refinement.

    This is the volume-independent spline control net, not editable donor
    controls or tessellation edges. Every U row and V column is drawn
    individually: a C0 crease does not introduce a connection across rows.
    """
    if (type(body) is not SurfaceBody or body.operation != FORM_BRIDGE_KIND
            or not body.face.is_valid or body.face.geom_type != cad.GeomType.BSPLINE):
        raise ValueError('The bridge has no reviewed native control net to display.')
    try:
        # BRepAdaptor_surface includes the face placement in the returned
        # BSpline; reading an unlocated underlying surface would be wrong.
        chart=BRepAdaptor_Surface(body.face.wrapped,True).BSpline()
        nu,nv=chart.NbUPoles(),chart.NbVPoles()
        if (chart.UDegree()!=3 or chart.VDegree()!=3 or chart.IsUPeriodic() or chart.IsVPeriodic()
                or not 4<=nu<=128 or not 4<=nv<=128):
            raise ValueError('The bridge has no reviewed native control net to display.')
        poles=tuple(tuple(chart.Pole(i,j).Coord()) for j in range(1,nv+1) for i in range(1,nu+1))
        if not all(math.isfinite(value) for pole in poles for value in pole):
            raise ValueError('The bridge control net contains nonfinite coordinates.')
    except Standard_Failure as error:
        raise ValueError('The bridge has no reviewed native control net to display.') from error
    rows=tuple(tuple(range(j*nu,(j+1)*nu)) for j in range(nv))
    return FormBridgeDisplayNet(poles,rows,tuple(zip(*rows,strict=True)))
