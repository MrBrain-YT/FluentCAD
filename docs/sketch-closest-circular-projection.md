# Circular Closest Point in Project to Surface (#0331)

A named sketch circle or circular arc can be projected to a complete
cylindrical side when its axis coincides with the cylinder axis. The axial
station is preserved, while the radius changes to the target radius.
On a complete sphere, the source circle axis must pass through the sphere
center. The result is projected radially to its exact spherical latitude.

Full circles remain closed. Open arcs retain the swept angle and direction.
The linked spatial curve rebuilds from the source sketch and the resolved
target face. Sector faces, eccentric circles, clipping, and general spline
closest-point projection are not supported by this mode. Straight-segment
Closest Point and Intersection Curve retain their original behavior.
This circular projection mode uses snapshot version 143.
