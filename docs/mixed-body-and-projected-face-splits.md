# Mixed Split Body and projected Split Face

## Split Body with Multiple Tools

Open **Solid → Modify → Split Body with Multiple Tools**. Choose the target,
then add two to six tools from the list or pick a face of a different solid
in the canvas. A tool can be an earlier work plane, a single analytic
surface, or a planar, cylindrical, conical, spherical or regular toroidal face. The tools
are applied together, not as separate Boolean operations in list order.

- **Extend Splitting Tool** uses the analytic support past the original
  trim. It is always on for a work plane. For a face or surface, turn it
  off to make the visible trim matter. A finite face that cannot separate
  the target into closed pieces is rejected. A cone is extended on its
  original nappe only.
- Each planar tool can have a separate signed offset or a length
  expression. Curved tools do not use that offset. Coincident tools
  are refused after evaluating their offsets.
- Review the color-coded pieces and clear the boxes for pieces to
  discard. The complete split is checked before removing anything.
  Apply saves one operation and one Undo. The other solids, including
  any solid whose face supplied a tool, are left in the model.

Each retained piece has a stable key recording a side for every tool.
For a plane, the positive direction follows its normal; for a native
round support, negative means inside and positive means outside.
Side membership is checked on the actual resulting solid, not inferred
from its bounding-box center. A tool must produce a real internal
boundary, and all pieces together must account for the original volume.
A disconnected pair with the same side key, a tangent or ambiguous
intersection, a reversed saved tool, or a changed set of pieces must
be reviewed rather than silently changing the selection.

The current scope is one target, up to 24 nondegenerate pieces and
the analytic supports above. A folded shell, an arbitrary freeform
surface, or tricky seam arrangements can be outside this scope.
The all-plane command is unchanged. The mixed record uses archive capability 253,
or 265 when it includes a toroidal tool. The single-tool command also supports
regular toroidal faces; see [toroidal surface tools](toroidal-surface-tools.md).

## Split Face with projected edges

In **Split Face** choose an earlier sketch and one or more faces, then
choose **Closest Point** or **Along Vector** and enable **Split with
projected edges**. The mode projects the whole selected sketch geometry
onto each target face, uses the native edges as cuts and verifies that
each complete cut remains as an internal seam. It does not divide the
target solid, and it does not substitute a reverse ray.

For **Along Vector**, select a world axis, earlier datum axis or straight
edge. Turn on **Reverse projection vector** if the face is in the opposite
direction. The planar variant supports named straight edges, conics and
splines; regular cylinders and complete spheres support straight
source edges with one usable first forward branch. A set of projected
lines may form a closed outline of circular arcs on a sphere.

**Closest Point** uses an exact planar projection, and bounded ring,
generator or oblique-line cases on round analytic faces. A projected
curve that is clipped by a trim, falls on a rim instead of cutting the
face, collapses, duplicates another seam or fails to form separate
regions is rejected. Leave the new option off if the older
bidirectional sketch-normal/Along Vector curtain is the intended tool.
The projected-edge record uses archive capability 254.
