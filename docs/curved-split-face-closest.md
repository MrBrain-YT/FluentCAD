# Split Face: Closest Point on analytic faces (#0612–0614)

Select a complete cylindrical side and a sketch containing a closed circle
with the same axis. The circle can be inside or outside the cylinder radius.
Its projected ring must be strictly between the two rims. Several circles at
different heights can partition a selected band in one operation.

A complete conical band with two circular rims also accepts a coaxial circle.
The nearest ring lies at the perpendicular foot on the sloping side, not
ordinarily at the input height. The apex and rim contact are excluded.

On a complete spherical face, the axis through the source circle center must
pass through the sphere center. Radial projection makes a circle at the actual
projected latitude, which is not ordinarily at the source sketch plane.

Both methods split only the selected native face. They keep the original solid
closed and preserve its volume. Planar Closest Point and Along Vector keep
their existing behavior. Open arcs, general curves, noncoaxial circles,
cylindrical sectors, and trimmed spheres are not covered.
