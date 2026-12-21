# Meshes in components

When an independent component at the root of the design is active, Insert Mesh
imports files in that component's coordinate system. Center and Ground act on the
same axes. Find the mesh in the component's Mesh Bodies folder. The component eye
hides its meshes without changing their individual eye settings.

To change ownership, right-click one or more mesh bodies and choose **Move Mesh
to Component**. Select **Root** to detach them. The geometry stays in the same
world position when you apply the change; it follows the new owner thereafter.
Automatic ownership through mirrored, linked or nested occurrences is not
supported. If the owner cannot be resolved, its mesh is kept in the document but
not rendered from stale coordinates.

Use **Mesh → Modify** for undo and redo of mesh edits. This is separate from the
solid-feature timeline, lasts only while the project tab is open, and never
alters the original mesh file. If you preview an earlier position in the main
timeline, the canvas shows the corresponding supported owner position.

**Select by Name**, **Select by Size** and **Select by Boundary** can target one
or more visible mesh bodies. Dimensions use referenced mesh triangles projected
onto world axes or a saved coordinate system. Boundary selection with **Touching**
requires actual triangle contact; a box lying wholly inside a closed mesh does
not touch it. Save the selected meshes as a Selection Set to find them again.
Hidden meshes stay hidden when the set is reopened.

In this workflow, world-space plane cuts and section queries use the current
component position. Exporting a mesh to OBJ also uses its current world
position. Converting a mesh to a solid creates a separate root solid, not a
second copy linked to the source occurrence.

**Save Component Copy As…** includes the selected root component’s owned meshes,
even if it has no solid bodies. Root and sibling meshes are not included. Saved
mesh points keep their current world placement and are bound to a new component
identity in the independent project. The source assembly file is not changed.

Use **Mesh → Export → Export Mesh Bodies as STL** to write one or more original
mesh bodies without remodeling or retessellating them. You can export in world
coordinates, or in native component coordinates if all chosen meshes share one
owner. The preview reports the triangle count and largest coordinate rounding.
Binary STL refuses to write triangles that would collapse or flip at its numeric
precision; use ASCII STL or component coordinates for those models.

**Convert Mesh: Prismatic → Closed sphere** accepts one watertight convex-like
shell with vertices on a common sphere, within a bounded 20–1200 triangles. The
review considers deviation in triangle interiors, not just at vertices. An open
scan, ellipsoid, or sphere whose tessellation exceeds the chosen error limit will
not create a solid. The source mesh is kept.

For an independent root component that contains meshes but no solid bodies,
choose **Position Mesh Component…** in the Browser. The panel previews translation
and rotation about the component origin or the world origin. Capture adds one
Timeline entry, changing the occurrence frame without rewriting mesh bytes.
The last captured pose can be edited. Undo, redo and Timeline scrub restore the
corresponding positions. Once a component also owns a solid, use the standard
component positioning commands to move both its solids and attached meshes.

**Export Mesh Bodies as 3MF** writes separate printable model objects at their
reviewed world or common-owner placement. It does not choose a printer, set a
bed offset or save any toolpath. Face groups may be written as flat colors.
3MF import can turn supported flat colors or base materials into mesh face
groups. Gradients, textures and print settings are not loaded.

**Repair Mesh Bodies in Batch** reviews exact cleanup, adjacent-face winding,
limited single planar end caps and optional removal of small disconnected
shells. Review each body individually, including why a repair was refused,
then create only checked copies. Mesh Undo removes the entire new group in one
step. The original measurements, placement and geometry remain available.

**Boolean Mesh Bodies** checks closed manifold inputs and result volumes before
creating Union, Subtract or Intersect copies. Up to 800 triangles per input are
supported. Disjoint union bodies and a split difference may create separate
outputs. A nested cavity or invalid result is refused. Mixed owners produce
root outputs; a shared owner is kept.

The prismatic fit panel can also recover a pointed cone, a regularly sampled
closed torus and a concave straight polygonal prism with polygonal through
openings. Each is a separate verified fit with its own geometry requirements;
none is a general reconstruction of arbitrary scan data.

**Compare Mesh Surfaces** reports conservative distance intervals in both
directions. The colored overlay shows sampled values, not certified maxima
per face. If an interval crosses the tolerance, the result stays unresolved.
**Inspect Mesh Thickness** measures center-normal chords through one verified
closed mesh and can show only thin or unresolved samples. Measurements and
distance witnesses can be exported to CSV; neither command edits geometry.

**Create Mesh Section Stack** reviews up to 24 parallel cuts, with editable
sketches or a DXF layer per station. Requested circle fits remain analytic in
sketches and DXF only when they pass the chosen tolerance and preserve separation
from nearby profiles. **Project Mesh Footprint** combines projected occupied
areas before producing editable profiles, including through holes and separate
islands, or a local 2D DXF. It is not a point projection or a cut-along-plane
operation.

**Reconstruct Meshes in Batch** recognizes supported analytic shapes and
lets you choose which results to convert. Faceted conversion is a deliberate
option, never an automatic fallback for a shape outside its tolerance. The CAD
solids are independent snapshots, and the original meshes are retained.
