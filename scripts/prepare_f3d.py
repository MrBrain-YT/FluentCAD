"""Stage the pinned, unmodified cadmpeg CLI and its Apache-2.0 license at build time."""

import argparse
from hashlib import file_digest
from pathlib import Path
import platform
import shutil
import sys
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen
import zipfile


VERSION = '0.7.19'
RELEASE = f'https://github.com/cadmpeg/cadmpeg/releases/download/v{VERSION}/'
# https://github.com/cadmpeg/cadmpeg/releases/download/v0.7.19/sha256.sum
PACKAGES = {
    'win32': ('cadmpeg-x86_64-pc-windows-msvc.zip',
              'dca7e72eba347d8811254d971482a96752f6013729ab6923e57982c45f7aa7c6'),
    'linux': ('cadmpeg-x86_64-unknown-linux-gnu.tar.xz',
              '6d0c80c8c6f3b41cd8b7d9f2942237053f76d8d7e3d483d46125b26b8345bded'),
}


def prepare(destination, archive=None):
    if sys.platform not in PACKAGES or platform.machine().lower() not in ('amd64', 'x86_64'):
        raise RuntimeError('The FluentCAD F3D build supports Windows and Linux x86-64.')
    name, expected = PACKAGES[sys.platform]
    exe = 'cadmpeg.exe' if sys.platform == 'win32' else 'cadmpeg'
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination) as folder:
        root = Path(folder)
        if archive is None:
            archive = root / name
            with urlopen(RELEASE + name, timeout=120) as source, archive.open('wb') as out:
                shutil.copyfileobj(source, out)
        with archive.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != expected:
                raise ValueError(f'Unexpected SHA-256 for {name}')
            stream.seek(0)
            if name.endswith('.zip'):
                with zipfile.ZipFile(stream) as package:
                    for member in (exe, 'LICENSE'):
                        with package.open(member) as src, (root / member).open('wb') as out:
                            shutil.copyfileobj(src, out)
            else:
                with tarfile.open(fileobj=stream, mode='r|xz') as package:
                    for info in package:
                        member = Path(info.name).name
                        if info.isfile() and member in (exe, 'LICENSE'):
                            with package.extractfile(info) as src, (root / member).open('wb') as out:
                                shutil.copyfileobj(src, out)
        (root / exe).chmod(0o755)
        (root / 'LICENSE').replace(destination / 'LICENSE')
        (root / exe).replace(destination / exe)
    print(f'cadmpeg {VERSION} ready in {destination}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path, default=Path(__file__).resolve().parents[1] / 'build/cadmpeg')
    parser.add_argument('--archive', type=Path, help='Use a previously downloaded release archive offline.')
    options = parser.parse_args()
    prepare(options.destination, options.archive)
