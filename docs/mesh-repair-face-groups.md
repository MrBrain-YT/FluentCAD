# Mesh Repair as Copy: face groups and topology (#0929)

Exact cleanup now carries each retained triangle's original face group into
the cleaned copy. Groups with no retained triangles are removed from the copy
and the remaining labels are made consecutive. When coincident triangles
disagree about their group, the first source triangle still wins (including its
original winding); the dialog counts such discarded duplicates explicitly.

The review shows open, non-manifold, and same-direction shared edge counts
before and after. If exact welding introduces more edge conflicts, it warns and
defaults to Cancel. Original geometry and groups are not edited. This operation
does not fill holes, fix normals, or resolve self-intersections. The cleaned
copy is saved using the existing face-group format.
