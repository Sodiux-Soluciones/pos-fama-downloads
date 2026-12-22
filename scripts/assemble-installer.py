"""Assemble the approved compiled POS and verify every runtime file before packaging."""
from pathlib import Path
import base64
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import urllib.request
import zipfile

def sha(data):
    return hashlib.sha256(data).hexdigest()

def fetch(url, authenticated=False):
    headers = {"User-Agent": "FAMA-POS-release"}
    if authenticated:
        headers.update({"Authorization": "Bearer " + os.environ["GH_TOKEN"], "Accept": "application/vnd.github.raw+json"})
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=180) as response:
        return response.read()

def version(path):
    match = re.fullmatch(r"v([0-9]+)\.([0-9]+)\.([0-9]+)-staging", path.stem)
    if not match:
        raise ValueError("Invalid release manifest")
    return tuple(map(int, match.groups()))

manifest_path = max(Path("releases").glob("*.json"), key=version)
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
assert manifest["tag"] == manifest_path.stem
assert {asset["name"] for asset in manifest["assets"]} == {"compiled-installer-bundle.zip", "Manual-FAMA-POS-Cajero.pdf"}
repository = os.environ["RELEASE_REPOSITORY"]
assert repository == "Sodiux-Soluciones/pos-fama-downloads"
prepared = Path("verified-inputs")
prepared.mkdir(exist_ok=True)

def blob(digest):
    assert re.fullmatch(r"[a-f0-9]{40}", digest)
    return fetch(f"https://api.github.com/repos/{repository}/git/blobs/{digest}", True)

for asset in manifest["assets"]:
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        data = b"".join(pool.map(blob, asset["blobs"]))
    assert len(data) == asset["size"] and sha(data) == asset["sha256"], asset["name"]
    (prepared / asset["name"]).write_bytes(data)

with zipfile.ZipFile(prepared / "compiled-installer-bundle.zip") as bundle:
    metadata = json.loads(bundle.read("metadata.json"))
    assert metadata["runtime_url"] == "https://github.com/electron/electron/releases/download/v45.3.2/electron-v45.3.2-win32-x64.zip"
    runtime = fetch(metadata["runtime_url"])
    assert sha(runtime) == metadata["runtime_sha256"]
    runtime_path = prepared / "electron.zip"
    runtime_path.write_bytes(runtime)
    app = Path("prepackaged")
    app.mkdir(exist_ok=True)
    def safe(name):
        target = (app / name).resolve()
        assert target.is_relative_to(app.resolve())
        return target
    with zipfile.ZipFile(runtime_path) as archive:
        for name in archive.namelist():
            safe(name)
        archive.extractall(app)
    for name in metadata["remove"]:
        safe(name).unlink(missing_ok=True)
    executable = bytearray((app / "electron.exe").read_bytes())
    for offset, encoded in metadata["patch"]:
        changed = base64.b64decode(encoded, validate=True)
        assert 0 <= offset <= len(executable) - len(changed)
        executable[offset:offset + len(changed)] = changed
    (app / "electron.exe").unlink()
    safe(metadata["executable"]).write_bytes(executable)
    for name in metadata["overlay"]:
        target = safe(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(bundle.read("overlay/" + name))
    actual = {file.relative_to(app).as_posix(): sha(file.read_bytes()) for file in app.rglob("*") if file.is_file()}
    assert actual == metadata["expected_files"], "Compiled application differs from the approved Windows package"
    assert metadata["package"]["version"] == manifest["version"]
    Path("package.json").write_text(json.dumps({**metadata["package"], "private": True, "main": "electron/main.cjs"}), encoding="utf-8")
    Path("installer-builder.json").write_text(json.dumps(metadata["builder"]), encoding="utf-8")

Path("release-notes.md").write_text(manifest["notes"], encoding="utf-8")
Path("release-assets").mkdir(exist_ok=True)
shutil.copy2(prepared / "Manual-FAMA-POS-Cajero.pdf", "release-assets/Manual-FAMA-POS-Cajero.pdf")
with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as output:
    output.write("RELEASE_TAG=" + manifest["tag"] + "\n")
print("Approved compiled files, executable and official Electron runtime verified.")
