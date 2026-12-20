# Prismatic Mesh and editable section curves

FluentCAD keeps mesh bodies separate from analytic CAD bodies. Use **Mesh →
Modify → Convert Mesh: Prismatic** to reconstruct supported shapes from a
single reviewed mesh. **Convert Mesh** still produces the faceted result
(one planar CAD face per source triangle); **Fit Hollow Tube** keeps its
existing one-span workflow. None of the three commands changes or deletes
the source mesh.

## Reconstruct an axial body or a polygonal prism

1. Activate the root component, select a mesh in the Browser, and open
   **Convert Mesh: Prismatic**. Select **Axial solid or tube** or **Straight
   prism with optional round bores**.
2. Enter the greatest acceptable surface deviation in the document units.
3. Compare the cyan non-pickable preview with the original. The panel under
   the ViewCube shows the certified bound and the fitted stations or bore
   diameters. It opens with Cancel as the default decision.
4. Choose **Create solid**. This creates one independent BREP body; where a
   parametric graph already exists, it adds one frozen-body Timeline step.
   Use Undo to remove the CAD result without removing the mesh. The result
   and the original can both be saved and reopened.

| Mode | Supported input | Exact reconstructed faces |
| --- | --- | --- |
| Axial | Two flat end caps; 2–12 coaxial stations with matching angular rim vertices; solid or one through-bore. Consecutive sections can have different taper angles. | Flat ends and native cylindrical or conical outer/inner walls. Redundant stations on one support do not introduce new faces. |
| Straight prism | Matching parallel convex polygon outlines (3–64 corners after removing collinear subdivisions); up to eight parallel circular through-bores with matching tessellated rims. | Flat caps and walls, and native cylinders for accepted bores. |

Minimum circular rim size is eight vertices. A rim must go around the entire
circle, with no angular gaps larger than 60°. Nonuniform angular spacing and
either triangle diagonal in verified wall quads are supported. Exact repeated
triangle-soup vertices can be welded for classification, without rewriting
the source. Input must be a single watertight, consistently oriented shell,
4–1200 triangles. Arbitrary surfaces, off-axis bores, internal blind holes,
twisted walls, misaligned ring stations and abrupt radial steps are not
inferred. The source must have flat end caps; the axial mode does not fit
spheres or cone tips. The prism mode **keeps** a polygonal outside wall
polygonal, even if its corners happen to be cyclic.

The bound combines measured vertex registration/planarity error with the
worst circle-to-chord sagitta over each verified wall strip. A second check
verifies the input topology before constructing the native solid; fitted
bores must remain strictly inside the outline and disjoint. A fit that
cannot meet the tolerance fails, rather than producing a faceted fallback.
The deviation is against this specific mesh, not a reconstruction of unknown
manufacturing design dimensions.

## Build a native sketch from several curves

1. Run **Mesh → Create Mesh Section Sketch**, choose a plane and offset,
   and press **Preview**. The orange trace comes from the source mesh. The
   2D preview and 3D section overlay both show the current fit in cyan and
   queued fits in green.
2. Choose Line, Arc, Circle or Spline. For a curve occupying only part of a
   contour, enter the endpoint vertex numbers or click **Pick start** /
   **Pick end**, then click the corresponding highlighted vertex on the
   2D section preview.
3. Use **Add Fit** to queue the reviewed curve. Fits on the same contour may
   share endpoints but cannot reuse any source edge; a circle consumes its
   entire closed contour. Remove an entry to revise that choice. With a
   nonempty list, **OK** saves only the queued curves in one sketch.
4. A joined set uses a single sketch point for each shared source endpoint,
   including across a closed contour's seam. The source linework stays as
   construction geometry. A fully fitted valid loop can form a normal sketch
   profile, including holes, for Extrude or another native operation. When
   the list remains empty, the existing single-fit workflow still works.

Changing the plane or offset clears the list; it doesn't reuse vertex numbers
from another section. Up to 24 queued fits are supported. A spline is a
native editable degree-three NURBS with at most 12 cubic spans, fitted to an
open interval containing 3–512 vertices. Initially adjacent spans follow
the same tangent. The interval must progress along its endpoint chord
without doubling back. A conservative Bézier control-hull bound checks
deviation over each original source chord, not just at its vertices.
If the requested tolerance is not attainable, the spline is not added.
This is not a general fit for a closed or self-intersecting spline.

Checklist: bounded improvements to #0939 (Prismatic), #0940 (section preview)
and #0941–0943 (editable fitted curves). Not a blanket Fusion parity claim.
