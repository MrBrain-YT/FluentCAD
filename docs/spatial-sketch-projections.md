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

### Closest Point on trimmed round faces

The following modes keep **exact circles or circular arcs** and work in
body-local face coordinates. Open **Project to Surface → Closest Point**
while editing the destination sketch and select an earlier named curve
and the exact target face. On a toroidal solid, Closest Point is selected
initially. **Show closest endpoint guides** displays the correspondence of
the endpoints without adding lines to the sketch. The panel reports the
length of the verified preview in the active document units.

- **Ring torus:** a coaxial circle/arc produces a parallel. A straight
  segment contained in one radial half-plane produces a meridian arc.
  A straight line in the equatorial plane works when the whole span stays
  outside the torus core, or when it stays inside it without reaching the
  rotation axis. The outside and inside cases land on the distinct outer
  and inner equatorial rims. Native sectors can cross the U/V seams.
- **Spherical band, cap, or sector:** a straight segment produces a
  great-circle arc. A circle/arc with its axis through the sphere center
  produces a small circle, including an oblique one. A line or coaxial
  circle entirely outside a latitude rim can project onto that rim if
  all of its azimuths stay on the face. A source crossing a latitude
  rim or a pole direction is not split automatically.
- **Cylindrical or conical sector:** a coaxial circular arc keeps its
  signed span and maps to an exact parallel. The nearest axial or
  generator position is clamped to the native rim as needed.

A curve that crosses an angular edge, projects to a single point, touches
the torus core or its rotation axis, or needs a general curved trim is
refused instead of silently jumping to another branch. Boundary checks
cover entire curve intervals, not just the visible endpoints. The new
links use .fcad v266; legacy full sphere, cylinder and cone links
retain their existing recipe and format. The result is a spatial
reference, not a profile boundary. Change an earlier source to rebuild it,
or Break Link to keep its exact last shape independently.

**Along Vector** also accepts a named straight segment and a regular
trimmed spherical band, cap or sector. Where the front root never enters
the selected face, the preview may use the farther root if it is
forward and usable across the entire source. If the front root is valid
for only part of the source, the tool refuses to mix roots. Longitude,
latitude and positive ray length are checked at all analytic boundary
events. The exact chosen root is stored; later edits cannot silently
switch to the other one. This new trimmed-sphere vector recipe uses the
same archive version 266.
