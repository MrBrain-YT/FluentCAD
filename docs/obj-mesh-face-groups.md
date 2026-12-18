# Face groups in indexed OBJ files (#0921, #0927)

Insert Mesh retains groups from OBJ `g` declarations. Every triangle from a
convex polygon receives the same group. Multiple simultaneous names make one
logical face group; the default group covers unlabelled faces if other groups
are present. Groups with no surviving triangles are omitted. The archive keeps
indexed group membership rather than original text names.

Export Mesh Body as OBJ writes standard group records when the mesh has face
groups. It preserves face order, winding and precise coordinates. The generated
names are stable and reimport restores the original group numbering.
Ungrouped files and meshes are unchanged. OBJ material libraries, image
textures and other references are still not opened or imported.
