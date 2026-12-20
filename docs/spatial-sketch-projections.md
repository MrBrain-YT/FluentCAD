# Spatial sketch projections and intersections

These choices are under **Sketch → Create → Project/Include**. The resulting
native edges are references in the edited sketch, not new profile boundaries,
even when the active sketch happens to be coplanar. The original source
sketches and solids are not modified.

## Project to Surface

1. Edit the destination sketch. Open **Project to Surface**, choose the earlier
   source sketch and solid, and click a named source curve.
2. Choose **Face Normal**, **Along Vector** or **Closest Point**. In vector
   mode, XYZ is a world direction, not a displacement or a point.
3. Preview the result on a face and click **Apply Projection**. The multi-face
   option reviews and applies all chosen faces on the same solid together.

On a planar face, an inclined circle, ellipse or spline can be mapped without
fitting points. A skew conic can become a rational B-spline, while a parallel
one retains its analytic type. A forward vector must reach the plane over the
entire source curve. Normal and Closest Point keep the whole projected curve;
they do not pin any segment to a hole or to the outer boundary.

**Along Vector** also works on a straight source segment and a regular
cylindrical side (a band or sector without holes) or a complete sphere. The
first forward branch must be usable across the whole source interval. A
generator, circular arc or elliptical arc is retained as a native curve.
A ray that grazes the support, a branch change, a gap at a rim or an ambiguous
partial near branch is rejected. The original near/far branch is kept on
regeneration; a new root cannot silently replace it. The ray parallel to a
cylinder axis does not give a unique projection. Arbitrary curves on rounded
faces, capped spheres and irregular cylindrical trimming are not covered by
this vector mode.

**Closest Point** also supports an oblique straight line on a regular
cylindrical band or sector. It preserves the exact rational relationship
between azimuth and height. The whole source may be beyond one rim, in which
case the corresponding rim arc is used. If a mixed interior/exterior line
crosses a rim or leaves the angular sector, split the source at the boundary
before projecting. Branches through or almost through the cylinder axis are
refused instead of flipped. Older exact cylinder, cone and sphere cases
continue to use their existing recipes.

## Intersection Curve

- **Intersection Curve** uses one earlier named curve and one trimmed solid
  face. **Automatic** keeps the analytic straight-segment recipes on planes,
  cylinders, spheres and cones. For a curved source, a toroidal face, or an
  explicit **Intersect the trimmed face** selection, it intersects the finite
  normal extrusion of the source with the chosen face. On planes the result
  is an affine curve trimmed by the face; on curved faces the result is an
  Open CASCADE section edge and may be a tolerance-controlled spline.
- **Intersection Curve from Sketches** uses two earlier sketches on
  nonparallel planes. Choose the sketches in order, then click one named
  curve in blue and another in violet. Their finite sweeps in the two sketch
  normals define a spatial curve. The preview does not edit either sketch.
  **Apply Intersection** adds the reviewed result in one undoable change.
  Reversing the roles does not permit a duplicate link.

A single nondegenerate native output edge is required. Coincident or nearly
parallel sketch supports, unresolved tangent conditions, separate branches,
isolated tangent points, and results cut into several seam pieces do not pick
an arbitrary branch. The supported named source types are straight segments,
circular/elliptical arcs and rings, and bounded Bézier/B-spline edges.
Curves with more than 160 poles and faces with more than 96 boundary edges
are outside the general trimmed-intersection scope.

## Linked geometry

Moving or editing a source normally recomputes the named edge. A missing
source keeps the last saved model-space geometry visibly unresolved.
**Manage Lost Projections** can remove the reference, relink when replacement
geometry of the same type and topology is available, or keep the last
supported geometry as an independent edge. In two-sketch mode either source
can be replaced while the result keeps its original identity. If the sources
still exist but no longer define an unambiguous supported curve, the edit is
rejected rather than saving a fake result. New live recipes use archive
version 251; older recipes retain their previous archive versions.
