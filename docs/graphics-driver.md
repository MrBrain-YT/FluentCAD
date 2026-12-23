# Graphics driver

In Preferences → Graphics, **System OpenGL** keeps the operating system's normal
OpenGL selection. **Mesa software OpenGL** is offered only on a Linux X11/XCB
session where a separate process has rendered with a verified software OpenGL
context. FluentCAD does not install or replace graphics drivers. A slicer
launched by FluentCAD keeps its own normal environment.

Apply the preference, then restart FluentCAD. The active renderer is not
recreated in the running document. If an alternate renderer cannot start after
restart, FluentCAD falls back to System OpenGL without erasing the preference.
An explicit driver override supplied by a launcher is left alone.

For a one-time return to the system choice, pass `--system-opengl` to the
FluentCAD executable, or run `python app/main.py --system-opengl` from source.
The saved choice is not changed.

Implementation references: [Mesa OpenGL environment variables](https://docs.mesa3d.org/envvars.html#libgl-always-software)
and [GLX vendor dispatch in libglvnd](https://github.com/NVIDIA/libglvnd/blob/master/src/GLX/libglxmapping.c).
