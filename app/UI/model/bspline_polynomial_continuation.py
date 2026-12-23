"""Continue finite clamped B-spline end spans without refitting interior knots."""

import math

import build123d as cad
import numpy as np
from scipy.interpolate import BSpline
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BSplineSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.gp import gp_Pnt,gp_Vec

from UI.model.form_shared_box import _knot_arrays
from UI.model.polynomial_surface_chart import finite_polynomial_chart

_TOL=1.e-7
_MAX_GROWTH=.2


def _extended_axis(knots,degree,low,high):
    if not (-_MAX_GROWTH<=low<=0. and 1.<=high<=1.+_MAX_GROWTH):
        raise ValueError('B-spline continuation is limited to 20% of the original support span.')
    count=len(knots)-degree-1
    interior=tuple(knot for knot in knots if 0.<knot<1.)
    expanded=(low,)*(degree+1)+interior+(high,)*(degree+1)
    new_knots=tuple((value-low)/(high-low) for value in expanded)
    greville=np.asarray([math.fsum(new_knots[i+1:i+degree+1])/degree for i in range(count)])
    if any(b-a<1.e-7 for a,b in zip(greville,greville[1:])):
        raise ValueError('The B-spline continuation has an ill-conditioned native knot basis.')
    # The old basis extrapolates ONLY its existing first/last polynomial.
    # In the new open basis, these same spans end later; neither interior
    # knot position nor multiplicity changes. Collocation is a basis change
    # inside the same finite-dimensional piecewise polynomial space.
    eye=np.eye(count)
    old=BSpline(knots,eye,degree,extrapolate=True)
    new=BSpline(new_knots,eye,degree,extrapolate=False)
    system=new(greville)
    if np.linalg.cond(system)>1.e6:
        raise ValueError('The B-spline continuation has an ill-conditioned native knot basis.')
    required=old(low+(high-low)*greville)
    mapping=np.linalg.solve(system,required)
    if not np.all(np.isfinite(mapping)) or np.max(np.abs(system@mapping-required))>1.e-10:
        raise ValueError('Could not change basis for the original native B-spline end spans.')
    nodes=tuple(sorted(set(new_knots)))
    # Certify coefficient reproduction on every polynomial span, not only
    # at the collocation stations. Degree-plus-one distinct samples determine
    # each polynomial; second check of the derivative detects knot mistakes.
    stations=np.concatenate([a+(b-a)*((np.arange(degree+2)+.5)/(degree+2))
                             for a,b in zip(nodes,nodes[1:])])
    old_stations=low+(high-low)*stations
    if (np.max(np.abs(new(stations)@mapping-old(old_stations)))>2.e-10
            or np.max(np.abs(new(stations,nu=1)@mapping-(high-low)*old(old_stations,nu=1)))>1.e-8
            or np.max(np.abs(mapping.sum(axis=1)-1.))>1.e-10):
        raise ValueError('The new B-spline basis did not preserve each original and continued knot span.')
    return new_knots,mapping


def extended_bspline_chart(chart,bounds):
    if not isinstance(chart.support,Geom_BSplineSurface):
        raise ValueError('Choose a finite nonrational B-spline support.')
    if len(bounds)!=4 or not all(math.isfinite(q) for q in bounds) or tuple(bounds)==(0.,1.,0.,1.):
        raise ValueError('The selected side is still within the original finite spline support.')
    a,b,c,d=bounds
    du,dv=chart.degrees
    ku,u_map=_extended_axis(chart.knots[0],du,a,b)
    kv,v_map=_extended_axis(chart.knots[1],dv,c,d)
    origin=chart.origin
    points=np.einsum('ai,bj,ijc->abc',u_map,v_map,chart.poles-origin)+origin
    if not np.all(np.isfinite(points)):
        raise ValueError('Could not change basis for the original native B-spline end spans.')
    native=TColgp_Array2OfPnt(1,points.shape[0],1,points.shape[1])
    for i in range(points.shape[0]):
        for j in range(points.shape[1]):
            native.SetValue(i+1,j+1,gp_Pnt(*points[i,j]))
    uk,um=_knot_arrays(ku)
    vk,vm=_knot_arrays(kv)
    support=Geom_BSplineSurface(native,uk,vk,um,vm,du,dv,False,False)
    maker=BRepBuilderAPI_MakeFace(support,0.,1.,0.,1.,_TOL)
    if not maker.IsDone():
        raise ValueError('Could not build the continued native B-spline support.')
    grown=finite_polynomial_chart(cad.Face(maker.Face()))
    # Compare against OCC's original full-domain values and first
    # derivatives as an independent check of the native chart metadata.
    u0,u1,v0,v1=chart.domain
    for u in (.01,.11,.29,.48,.61,.85,.99):
        for v in (.02,.22,.39,.56,.71,.89,.98):
            nu,nv=(u-a)/(b-a),(v-c)/(d-c)
            old,ou,ov,p,pu,pv=gp_Pnt(),gp_Vec(),gp_Vec(),gp_Pnt(),gp_Vec(),gp_Vec()
            chart.support.D1(*chart.native_uv(u,v),old,ou,ov)
            grown.support.D1(nu,nv,p,pu,pv)
            if (old.Distance(p)>_TOL or (ou.Multiplied((u1-u0)*(b-a))-pu).Magnitude()>_TOL
                    or (ov.Multiplied((v1-v0)*(d-c))-pv).Magnitude()>_TOL):
                raise ValueError('The continued B-spline changed the original native surface.')
    return grown
