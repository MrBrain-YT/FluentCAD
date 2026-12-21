# Exact round surface walls

In **Surface → Modify → Thicken Surface**, select one spherical or conical
solid face, or select a surface body in the Browser. The same operation is
available on the surface body's context menu. The result remains editable
from the Timeline; the saved source and target are not chosen by row order.

- **One Side** uses a signed thickness. Positive follows the face normal,
  negative goes against it. An inside face therefore behaves differently
  from an outside face with the same radius.
- **Symmetric** uses the positive **total** thickness. For 2 mm the two
  skins lie 1 mm on either side of the source.
- **New Body** appends a separate solid even if it overlaps stock. **Cut**
  requires an explicitly selected solid. It previews that solid after the
  cut and refuses an empty, unchanged or split result. Cancel keeps the source
  and all existing solids unchanged.

The exact supported conical forms have two circular rims away from the apex
and straight generators. Spherical forms include complete spheres, caps,
bands and regular longitude sectors bounded by latitude circles and
meridians. Extra holes and arbitrary trim boundaries are not supported for
thickening. The two skins, side walls and rims are built as native
geometry. For a full spherical wall there are two closed concentric shells,
not one tessellated approximation.

**Offset Spherical Surface** can also copy or offset a spherical face with
additional trim loops. It scales the exact face and its existing trim
topology about the sphere center. Zero makes a separate coincident surface;
positive follows the selected face normal. Hide the original to inspect
a coincident copy. The offset is not a scaling of the rest of the model.

Example: reduce the radius of a 10 mm outside sphere to 9 mm with a −1 mm
offset, then thicken that surface symmetrically by 2 mm. The resulting hollow
body has radii 8 mm and 10 mm. The original source surface and all unaffected
solids stay in place.

New recipes request snapshot version 259 in active history or Undo/Redo.
Projects not using these recipes retain their previous version requirements.
For ring torus support and its separate versioning, see
[toroidal surface tools](toroidal-surface-tools.md).

## Several separate offsets in one review

Choose **Offset Multiple Surfaces** to review up to 12 sources together.
Preselect solid faces in the viewport, or select individual surface bodies
in the Browser. Planes, regular cylindrical and conical sides, and exact
spherical faces can be mixed. Enter a shared signed distance or switch to
one distance per source. Uncheck rows you don't want. Selecting a row
highlights its source; the previews are non-pickable.

One OK creates all checked results as separate, editable Timeline steps
in a single undo action. The review does not weld edges, attempt to heal
gaps, or update the source geometry. If a checked source cannot be offset,
nothing is committed. A distance of zero extracts a separate copy.

## Several separate walls in one review

Select individual surface bodies in the Browser, then choose **Thicken
Multiple Surfaces**. Mix planar, cylindrical, conical and spherical bodies
within their individual support limits. Apply a shared thickness or supply
each enabled row with its own value. Choose One Side for signed values or
Symmetric for positive total thickness. Each preview color corresponds to
one checked row. OK inserts all walls as separate editable solids, with one
undo for the complete review. For Cut, use the individual Thicken command
instead; the multi-surface review never selects stock automatically.
