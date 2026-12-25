"""Install pinned, ordinary model files without creating or following cache links."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import tempfile
import time


def verified(path, digest):
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def fetch(url, path, digest):
    import requests

    if verified(path, digest):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {path.name}", flush=True)
    # Create the staging file beside the destination so it inherits the
    # machine folder's read permissions, including after atomic replacement.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
    try:
        for attempt in range(3):
            try:
                with requests.get(url, stream=True, timeout=(15, 180)) as response:
                    response.raise_for_status()
                    with staged.open("wb") as stream:
                        for block in response.iter_content(1024 * 1024):
                            stream.write(block)
                break
            except requests.RequestException as exc:
                if attempt == 2:
                    raise RuntimeError(f"Download of {path.name} failed. {exc}") from exc
                time.sleep(2 ** attempt)
        if not verified(staged, digest):
            raise RuntimeError(f"SHA-256 verification failed for {path.name}.")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def install(folder):
    assets = json.loads(Path(__file__).with_name("kokoro-assets.json").read_text(encoding="utf-8"))
    url = f"https://huggingface.co/hexgrad/Kokoro-82M/resolve/{assets['revision']}/"
    for directory in (folder.parent, folder, folder / "voices"):
        if directory.is_symlink() or (hasattr(directory, "is_junction") and directory.is_junction()):
            raise ValueError(f"Shared models require regular directories. Check {directory}.")

    def ensure(name):
        fetch(url + name, folder / name, assets["sha256"][name])

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(ensure, assets["sha256"]))
    print(f"Verified {len(assets['sha256'])} Kokoro files.", flush=True)
    return assets["revision"]
