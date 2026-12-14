"""Build the port 8808 installer from committed application files."""

import io
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile

from setup.install import COMMIT, snapshot

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def build() -> Path:
    source = subprocess.check_output(
        [
            "git", "archive", "--format=zip", f"--prefix=abogen-{COMMIT}/",
            "HEAD", "--", "abogen", "plugins", "LICENSE", "README.md", "pyproject.toml",
        ],
        cwd=ROOT,
    )
    # Use the same content check as installation, before replacing a prior build.
    files = snapshot(source)
    package = io.BytesIO()
    with ZipFile(package, "w", compression=ZIP_DEFLATED) as archive:
        for name in ("Install.cmd", "README.txt", "setup/install.py", "setup/launcher.py"):
            text = (HERE / name).read_text(encoding="utf-8")
            archive.writestr(name, text.replace("\n", "\r\n").encode("utf-8"))
        archive.writestr("setup/source.zip", source)
        archive.writestr("LICENSE.txt", files["LICENSE"])

    output = ROOT / "dist" / "Abogen-EPUB3-Setup-8808.zip"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(package.getvalue())
    return output


if __name__ == "__main__":
    print(build())
