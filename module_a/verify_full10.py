"""Check the vendored Full10 files against the teammate's original delivery."""

import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import BadZipFile, ZipFile

MODULE = Path(__file__).resolve().parent
BUNDLE = MODULE / "corpus10_full_v1"
ARCHIVE_SHA256 = "86cbb3f622dfe0cc0547127a9c0e6e0d96f3d2b0438f512a264a75ca94e85058"


def digest(stream):
    hash_ = sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        hash_.update(block)
    return hash_.hexdigest()


def verify(archive=None):
    manifest = {}
    for line in (MODULE / "full10.sha256").read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        manifest[name] = expected
    installed = {p.relative_to(BUNDLE).as_posix() for p in BUNDLE.rglob("*")
                 if p.is_file() and "__pycache__" not in p.parts}
    if installed != set(manifest):
        raise ValueError(f"Full10 file list differs: missing {sorted(manifest.keys()-installed)}, "
                         f"unexpected {sorted(installed-manifest.keys())}")
    for name, expected in manifest.items():
        with (BUNDLE / name).open("rb") as stream:
            if digest(stream) != expected:
                raise ValueError(f"Full10 file content differs: {name}")
    if archive is not None:
        with Path(archive).open("rb") as stream:
            if digest(stream) != ARCHIVE_SHA256:
                raise ValueError("Archive SHA-256 differs from the original delivery")
        with ZipFile(archive) as original:
            names = [BUNDLE.name + "/" + name for name in manifest]
            if sorted(original.namelist()) != sorted(names):
                raise ValueError("Archive member list differs from the installed snapshot")
            for name, expected in manifest.items():
                with original.open(BUNDLE.name + "/" + name) as stream:
                    if digest(stream) != expected:
                        raise ValueError(f"Archive member differs: {name}")
    return len(manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Optional original ZIP for an independent byte check")
    args = parser.parse_args()
    try:
        count = verify(args.archive)
    except (ValueError, OSError, BadZipFile) as error:
        parser.exit(1, f"{error}\n")
    print(f"Verified {count} Full10 files" + (" against the original ZIP." if args.archive else "."))
