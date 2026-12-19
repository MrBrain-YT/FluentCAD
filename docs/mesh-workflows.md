# Mesh tools and reverse engineering

The **Mesh** workspace operates on indexed triangle bodies. Import accepts
STL, OBJ and 3MF, with explicit units where applicable. Keep source placement,
center the XY footprint, or center the retained geometry on XYZ; choosing
**Move to Ground** puts the lowest point on document Z = 0. OBJ export keeps
the indexed face-group partition. Unsupported material and texture references
are ignored, not loaded from disk or a network location.

## Clean, reduce or change tessellation

- **Repair Mesh as Copy** reports defects before and after cleanup. It removes
  exact coincident vertices, duplicate or degenerate triangles, and unused
  vertices while retaining group labels of the surviving source faces.
  It does not weld points that are merely close or repair general intersections.
- **Reduce Mesh as Copy** tries a triangle-count target without deleting
  open-boundary vertices or breaking topology. The optional checked
  surface-deviation limit is conservative in both directions. If the result
  cannot be certified, it is not added.
- **Adaptive Remesh** can refine long edges in the selected face group and
  stitch neighboring triangles along shared edges. **Subdivide** produces
  uniform midpoint splits; neither is a general-purpose freeform retopology tool.
- Planar face groups can be refined, reduced or optimized without moving their
  boundary. Other commands can split or combine groups, extract them to
  copies, replace a bounded region by a planar patch, or fill a supported
  planar opening. Smoothing limits displacement and pins group boundaries
  and sharp edges. Compare results with the unmodified source.

## Convert or export

**Fit Hollow Tube** accepts bounded, coaxial cylindrical or tapered tubes with
matched ring topology. It preserves the open bore and creates a separate
native solid only if the verified bound fits the chosen tolerance. An
eccentric bore, arbitrary scanned geometry or ambiguous rings are rejected.
Faceted conversion remains available for supported closed triangle meshes.

**Create Mesh Section Sketch** can also fit a line, arc, or closed circle to the
reviewed section. Pick a contour and tolerance, and an interval for a line or
an arc. The result is editable sketch geometry; it does not depend on the
mesh continuing to exist. Moving the section plane clears the fit.

When exporting solids, a selected component occurrence limits the bodies
offered for STL/3MF export to that occurrence. The preview does not edit the
model. Check the reviewed file/folder and mesh units before export. Copies
remain separate from the source; a failed viewport or Browser publication
does not leave half of an operation applied. A common CAD/Mesh Undo history is
not included in this update.
