"""Independent arc-length and first moment integration on native Bézier spans."""
import math

import build123d as cad
from scipy.integrate import quad

from UI.model.parallel_sweep_native import _spans
from UI.model.sweep_curved_rail import _casteljau, _homogeneous


def native_spline_moments(edge, measure=None):
    lengths, moments = [], []
    for span in _spans((edge,)):
        controls = _homogeneous(span)
        derivative = (len(controls)-1)*(controls[1:]-controls[:-1])

        def evaluate(t):
            point = _casteljau(controls,t)
            direction = _casteljau(derivative,t)
            xyz = point[:3]/point[3]
            speed = cad.Vector(*((direction[:3]-xyz*direction[3])/point[3])).length
            return cad.Vector(*xyz),speed

        def integrate(fn):
            value,error=quad(fn,0.,1.,epsabs=1.e-10,epsrel=2.e-11,limit=96)
            if not math.isfinite(value) or not math.isfinite(error) or value<=0. or error>2.e-8*max(1.,value):
                raise ValueError('Could not verify the exact native spline arc-length integral.')
            return value

        lengths.append(integrate(lambda t:evaluate(t)[1]))
        if measure is not None:
            def moment(t):
                point,speed=evaluate(t)
                return measure(point)*speed
            moments.append(integrate(moment))
    return math.fsum(lengths), math.fsum(moments) if measure is not None else None
