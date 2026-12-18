# Sheet Metal: Edge Flange up to a construction plane

For an ordinary rectangular Edge Flange, choose **Up to Plane** instead of
a distance and select an earlier construction plane. This version supports a
plane perpendicular to the straight flange direction, ahead of the bend, so
the entire square end face terminates on it. Oblique cuts, hems and bend-end
reliefs use other modes and are not part of this extent.

The plane identity is stored, not a one-time length. Moving or suppressing the
plane therefore changes or blocks the flange and its dependent sheet steps.
Flat Pattern and Unfold use the same computed straight length as the folded
bend. Existing supported round and rectangular holes in the base are retained.

## Height measured from a stock face

For a single 90° bend you can also enter the final height from either the
inside or outside face of the stationary leg. The developed straight portion
is height minus the inner radius, or height minus (radius + stock thickness)
for the outside datum. This is recomputed on edits and used by both Flat
Pattern and Unfold. A nonpositive straight portion is rejected.
