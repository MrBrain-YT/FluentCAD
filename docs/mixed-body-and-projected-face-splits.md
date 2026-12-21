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

The single-target mode allows up to 24 nondegenerate pieces from
the analytic supports above. A folded shell, an arbitrary freeform
surface, or tricky seam arrangements can be outside this scope.
The all-plane command is unchanged. The mixed record uses archive capability 253,
or 265 when it includes a toroidal tool. The single-tool command also supports
regular toroidal faces; see [toroidal surface tools](toroidal-surface-tools.md).

### Use the same tools on several bodies

Turn on **Split several bodies** and check 2–8 target solids. A batch
can use one to six shared tools. The same ordered tools and settings are evaluated independently against each
target in the original model. Every tool must really partition every
selected target, and a face used as a tool may not come from one of
the targets. The review allows up to 64 pieces total and at least one
piece must be kept from each body. Other solids remain unchanged.

Pieces are listed by body and maintain independent side keys. Applying
or undoing this operation affects the entire batch. On a history
rebuild, missing or reversed tools and changed sets of pieces stop the
whole operation rather than changing the choices on one of the bodies.
Multi-body records use archive capability 283.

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

Regular trimmed spherical bands and caps also accept straight source
edges when the same forward branch stays on the selected face. On a
regular cone, sphere or ring torus, a coaxial sketch circle or arc can
be projected along the support axis. The first forward section inside
the selected trim wins across the whole curve. A grazing section, an
off-axis direction or a source crossing a radial boundary is rejected.

**Closest Point** uses an exact planar projection, and bounded ring,
generator or oblique-line cases on round analytic faces. A projected
curve that is clipped by a trim, falls on a rim instead of cutting the
face, collapses, duplicates another seam or fails to form separate
regions is rejected. Leave the new option off if the older
bidirectional sketch-normal/Along Vector curtain is the intended tool.
Regular tori also accept bounded closest-point parallels and meridians;
the preview highlights the new split edges, not the original periodic
seam. Legacy projected-edge records use archive capability 254. New
round projection records use capability 280.

When two or more solids are present, choose **Solid edge** as the tool
and click a line, circular or elliptical edge, or a planar spline on a different body. The command
automatically selects exact projection and highlights the referenced
source in green. Conics and certified planar splines work on planar
targets; curved target supports still require their matching analytic
line or circle mode. It changes only the target faces; the source body
continues to exist unchanged. These edge tools use a body-local saved
reference and use archive capability 281.

For planar targets only, **Clip curves to face boundaries** trims each
projected curve at the outer perimeter and all holes. For example, a
line across a circular opening can keep one exact cut on each side of
the opening. The command still rejects tangency-only contact, duplicate
fragments, cuts along an existing boundary and sets that do not divide
the face. Leave clipping off to require the entire source on the face.
Clipping uses archive capability 282.

In **Along Vector**, the same checkbox can clip coaxial circles and arcs
to the radial sides of a regular cone, sphere or ring-torus sector.
It preserves the circle radius and direction, including across a periodic
seam; it does not extend an arc, switch to a backward ray or fill in a
missing section. This axial clipping uses archive capability 285.

### Give different faces different splitting settings

Use **Add split group** after reviewing the selected faces and tools
for one group. Pick another set of faces for the next group. Each group
has its own direction, projection options and tools, so an upper face
can project downward while a lower face projects upward in the same
operation. The dialog displays all reviewed cuts. **Edit group** lets
you change one row without discarding the other reviews; unfinished
changes must be added or discarded before applying.

A face can appear only once. The combined result is assembled and checked
against the original solids once; a failed group or incompatible joined
boundary leaves the source model unchanged. Apply and Undo both act on
the whole operation. Up to 12 groups, 32 faces and 64 tools can be reviewed
together. Multiple groups use archive capability 284.
