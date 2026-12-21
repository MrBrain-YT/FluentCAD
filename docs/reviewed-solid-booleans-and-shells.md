# Reviewed solid Booleans and shells

These tools work on exact OpenCascade solids. Preview selection, reference
validation, and the final body edits happen against the same Timeline input.
Cancel leaves the source solids and undo stack untouched.

## Combine

- **Shared tools on several targets** applies one common Cut or Intersect to
  the reviewed bodies. A target must remain one changed solid and a tool must
  participate; disconnected results and no-op targets are rejected.
- **Add Combine group** records one target, its own tools, operation and
  Keep Tools choice. Add at least two groups to keep them in one Timeline
  step. Finish or discard the current draft group before applying. Review a
  separate before/after volume for each target.
- Join requires independent tools. A tool used in several groups can be
  shared only by Cut or Intersect groups that all retain it. No group can
  consume another group's target. Untouched bodies remain separate.
- Shared-tool and independent-group records require archive versions 288
  and 290 respectively when neither a more recent feature nor an archive
  attachment already requires a later version.

## Boundary Fill

- **Track analytic surface sides** labels regions using their full enclosed
  native volume, not their viewport pick centroid. Use the reviewed sheet and
  side selector to choose all cells on that side. The recipe stops if a tool
  reverses or the reviewed key distribution changes.
- Select a tool row to set a signed offset, an extension, or both. Construction
  planes extend automatically. Individual supported sheets may be extended
  beyond their original trims. The signed offset follows the selected face
  normal, and a typed length formula is evaluated again when the model changes.
  Offsetting happens before extension, and the exact offset must support the
  selected trim. Sewn shells can be used as ordinary bounded tools but cannot
  be offset or extended through this option.
- **Set tool options** stages a change; **Find Cells** reruns the partition.
  Changing options invalidates the old preview and selection before any
  Timeline change. Cylindrical/conical extensions require bounded model
  evidence. The analytic-side review requires individual native sheets.
- Side classifications require archive version 289; stored per-tool settings
  require version 291.

## Shell

- **Independent Wall Thickness** lets a retained wall of a certified convex
  planar body override the body/default inside and outside values. Choose an
  original face in the list and confirm the two values. Either may be zero;
  the combined wall thickness must be positive. Length formulas are retained.
- Uses Sharp Offset only. The original source supports are independently
  offset and intersected; a closed cavity or reviewed face openings use the
  same exact planes. If a wall disappears, a thickness collapses the cavity,
  or an opening would remove unrelated material, the whole edit is rejected.
- Each body and each wall retains its own reviewed recipe. This mode does not
  claim support for curved, holed, concave or excessively complex stock.
  Standard Shell remains unchanged on those bodies. Independent wall recipes
  require archive version 292.

## Move Faces

Use the selection-set controls to give multiple planar face groups independent
XYZ translations, rotations and pivots. The original convex solid supports
are transformed together, then intersected once. Editing one group does not
rewrite the other groups' numbers or picks. Grouped Move Faces requires all
coplanar patches of a moved support in one group and fails closed on collapsed
or reversed supports. Complete Through Openings remains a separate mode.
Grouped recipes require archive version 293.

## Additional exact solid edits

- Split Body with Multiple Tools accepts finite curved or sewn sheets in
  **Finite native sheets** mode. A single native sheet is allowed. The
  splitter traces each actual interior interface back to its originating
  sheet; a gap, duplicate source patch, or ambiguous piece label stops replay.
  Keep separate pieces per target in one transaction. See archive version 296.
- Two opposite caps of a uniform pierced extrusion may be replaced together,
  even by differently inclined planes. Both tools must leave positive depth
  across the full native cross-section; unextended finite replacements must
  cover their entire new caps. See archive version 294.
- Complete through-opening move groups allow independent motions, including
  swapping different openings when the final layout is valid even though an
  intermediate edit would overlap. Partial walls, touching openings, and a
  total no-op layout are rejected. See archive version 295.
- **Edit prismatic side walls** in Replace Face and Move Faces preserves the
  original extrusion height and the loop topology, including concave
  polygonal regions. Selected rings need straight native edges; unchanged
  circular openings remain exact. Each new wall must stay parallel to the
  extrusion direction. See archive version 297.
- Full Round recognizes opposite tapered side walls with parallel cap
  edges. The rounding strip is swept with an exact circular arc tangent to
  the two side planes and trimmed at its original planar ends. Both ends
  may be oblique. See archive version 298.
- **Independent Draft Angles** applies separate angle expressions to selected
  walls on the same body, including both sides of a parting plane. The angle
  is checked against the actual rebuilt face and original neutral line.
  A full concentric annular tube can also draft its inner and outer walls
  together, from independent angles. See archive versions 299 and 301.
- Round stock also accepts **Independent Wall Thickness** for a complete
  cylinder or conical frustum. The lateral offset is measured normal to the
  wall; the two end offsets are axial. Opening one or both disk caps yields
  exact annular rims. Existing holes, interrupted outer walls and apex cuts
  are not accepted by this particular mode. See archive version 300.

## Reviewed native cutting tools and repair

- Boundary Fill groups let one partition drive several independent actions.
  Pin a disjoint cell selection and one target (or New Body) per group.
  No cell or target is shared between groups, and a group must leave or
  create one valid connected body. To change the original cutting tools,
  remove the groups first. See archive version 302.
- Blind pockets with one complete supported curved mouth can be healed
  explicitly. Healing uses the original native surface and its existing
  parameter-space opening loop, preserving unchecked neighboring openings.
  A partial wall/floor selection, through hole, or crossed periodic seam is
  rejected. See archive version 303.
- Individual native Split Face cutters can use a signed length formula or
  extended analytic support. Every adjusted cutter must leave a real new
  seam; a cutter that only touches an existing boundary is not accepted.
  The panel lists exact area and seam length and can highlight one region
  without changing the model. See archive version 304.
- Offset Face Sets handles one complete exterior solid torus and offers
  **Preserve pierced prismatic profile** for signed side/cap offsets of
  a proven uniform extrusion. The ring's major radius and orientation
  remain fixed; independent planar wall sets retain unselected openings.
  See archive version 305.
- A straight source can project Along Vector onto a regular trimmed conical
  side. Split Face uses **Exact cone line projection** and Sketch Project to
  Surface keeps an associative oriented branch. The kernel result is an
  exact conic or generator; grazing, generator-parallel rays and partly
  eligible branches fail closed. An exact constant-station circle can cross
  the native parameter seam. See archive versions 306 and 307.
- **Include toroidal and exact spline seams** in Delete Face allows selected
  adjacent patches to coalesce only after native support, orientation, area
  and volume checks. Coincident-looking but different spline definitions
  are not treated as identical. See archive version 308.
