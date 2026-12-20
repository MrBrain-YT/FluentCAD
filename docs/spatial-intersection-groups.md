# Spatial intersection groups

**Sketch → Create → Project / Include** has three related workflows:

| Starting geometry | Workflow |
| --- | --- |
| One named sketch curve and one supported solid face | **Intersection Curve** → **Keep all intersection curves** |
| One named curve in each of two earlier, nonparallel sketches | **Intersection Curve from Sketches** → **Keep all intersection curves** |
| One face on each of two earlier solid features | **Intersection Curve from Faces** |

The tool uses the *trimmed* faces. For example, a circular guide crossing a slot in
a plate leaves two curves; it does not draw across the slot. A plane cutting the
side of a cylinder can yield two separate lines. Two intersecting spherical
faces can yield one closed curve made out of two native arcs. Kernel seam pieces
are not replaced with a polyline or refitted to a freehand curve.

In the panel below the ViewCube, the review shows each connected curve, whether
it is open or closed, its length in model millimeters, and its number of native
edges. Select a row to highlight that curve, or use **Show All Curves** to clear
the highlight. Highlighting does **not** choose what gets stored. **Apply**
keeps all reviewed pieces and records one undoable edit. **Done** without
applying leaves the sketch unchanged.

The actual model-space edges stay linked to their earlier sketches or to
body-local identities of the two faces. Renaming a source does not change its
identity. A group can also serve as a reference for **Include 3D Geometry** or
a named **Sweep** path. In **Pipe**, choose the sketch followed by one complete
**Intersection curve**: straight, circular, or elliptical segments are
supported, including a smooth chain split at a seam. The Pipe saves that
curve's actual named members, not a screen position or its dropdown index.
For a path without a usable placement plane the numeric distance is still
available; the in-view drag handle is not displayed.

Spatial group curves are references, even if some or all lie on the receiving
sketch plane. They do not fill a profile on their own. Use a separate **Project**
when a planar profile is needed. A lost group remains visible as its last
known geometry, but is not offered as live input. Operations referring to an
unresolved group edge are blocked until the source resolves again or the user
deliberately breaks the link. **Manage Lost Projections** can relink the whole
group to replacement supports of the same kind and ordered native topology,
keep the last curves as independent references, or remove the link.

## Boundaries

- The native mode accepts supported named lines, conics and splines. Supported
  solid faces are planes, cylinders, cones, spheres and tori. For two-face
  sections the faces must have distinct body owners and two distinct earlier
  features; this command does not create independent surface bodies.
- Each result is bounded to 16 native edges. Branching curves, overlaps,
  isolated tangencies, disconnected contacts, and arrangements that cannot be
  ordered unambiguously in the local source frame are refused. Open chains
  must have distinct endpoints. Touching a hole rim or moving through a seam
  may change the result topology; there is no silent reassignment.
- For disjoint curves, numbering follows separate bounding intervals in the
  source-local depth/X/Y coordinates. Whole connected groups are linked, not
  selected individually at creation. Replaying a group requires the same
  ordered open/closed and native curve-type record. The exact BREP is stored
  as fallback, not as a substitute for live geometry.
- Existing single-result and analytic modes are unchanged; group mode is
  opt-in except for the two-face command. Projects with linked or detached
  groups use archive format 261; files containing only older modes retain their
  existing format.
