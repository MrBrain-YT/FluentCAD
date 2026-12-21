# Native spline boundaries and manifold stitch

**Surface → Modify → Trim Spline Range** retains a rectangular UV range from a supported native Bézier or B-spline face. The four percentages are relative to the selected face's current bounds, not to world X/Y. The result uses the original spline, rather than a fitted replacement.

**Extend Spline Trim Edge** extends one complete trim edge into the original spline's unused domain. The distance is measured along the perpendicular isocurve through that edge's midpoint; the rest of the curve can travel a different distance. The preview shows the added strip. Arbitrary loops, periodic surfaces, and extrapolation beyond the original spline's support are not supported. The trim and its extension remain editable history steps.

**Stitch Closed Manifold Solid** accepts 2–24 surface bodies or shells, up to 48 faces total, and builds one connected solid from their exact native faces. It preserves concave faces and holes such as the bore in a capped tube. It rejects open edges, self-intersections, duplicate or nonmanifold faces, and disconnected shells instead of filling gaps or producing a bounding shape. The inputs are retained; the new solid depends on them.

## Selection on open shells

**Select → Select by Boundary → Surface bodies** works even in a design without solid geometry. When crossing is on, any native face that touches the box selects its surface body or shell. With crossing off, every face must fit inside the box. A bounding-box overlap through a hole or inside an empty fold is not a hit. The result is a Browser selection, not a solid face selection.

For a supported two-face sewn shell, select its Browser row and use **Seed and Boundary**, or open **Select Shell Region** from the row's context menu. Pick the seed face and the shared edge in the viewport, or use the controls in the panel. Free rims already bound the region. Confirming highlights the seed side and preselects the same face when you open **Unstitch Faces as Copies**; it does not immediately create or move geometry.

You can save the region as a selection set. The file records the shell and original face identities, not screen coordinates or generated triangle indices. Recalling a set checks that those faces still form the same bounded region of an available visible shell. A missing or changed source does not select a replacement or turn its visibility on. Old archives without these sets keep their existing versions.
