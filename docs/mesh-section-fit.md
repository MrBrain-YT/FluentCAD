# Fit a curve to a mesh section

In **Mesh → Create Mesh Section Sketch**, set the section plane and
choose **Preview**. Choose **Fit Line** or **Fit Arc**, a contour and
its start and end vertex numbers. Vertices follow the contour order;
closed contours can wrap past the last vertex. The highlighted portion is
the chosen interval. The blue curve is the fit. Set a fit tolerance in
document units and check the reported maximum deviation before saving.

The section stays as construction linework. The fitted curve is a
separate editable sketch entity with named points. A line uses the
chosen endpoints, while an arc also passes through the middle sample.
Excessive deviation, reversed travel, and unsupported intervals do not
generate a curve. This covers one line or circular arc per command; it
does not auto-segment a whole contour or maintain a live mesh link.
