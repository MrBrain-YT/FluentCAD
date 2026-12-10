"""Generate the multi-resolution Windows icon from the shared SVG mark."""
import argparse
from pathlib import Path
import sys

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.app_icon import ICON_SIZES, render_app_icon


def build_app_icon(output):
    frames = []
    for size in reversed(ICON_SIZES):
        image = render_app_icon(size)
        frames.append(Image.frombytes('RGBA', (size, size), bytes(image.constBits()), 'raw',
                                      'RGBA', image.bytesPerLine()))
    output.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(output, format='ICO', sizes=[frame.size for frame in frames], append_images=frames[1:])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    build_app_icon(parser.parse_args().output)
