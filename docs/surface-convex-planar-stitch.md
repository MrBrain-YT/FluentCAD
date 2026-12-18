# Stitch Convex Planar Solid (#0890, #0893)

Select a planar surface in the Browser and use Surface → Modify → Stitch
Convex Planar Solid. Choose the remaining surfaces: 4 to 12 total, each with
a convex straight-edged boundary. The exact original surface faces are copied
and sewn into a separate native solid. The original surface bodies and earlier
solids remain in the project.

Every edge must coincide with one complete neighboring edge. Gaps, overlapping
or coplanar subdivisions, holes, curved boundaries, and nonconvex assemblies
are rejected. The kernel's closed manifold and positive volume are checked
against the selected polygon shell, not inferred from its bounding box.
A tetrahedron, a convex wedge with complete faces, and a skew-sided convex
box are within scope. The previous six-rectangle and tolerant open-shell
commands remain separate. Snapshots for this mode use version 141.
