"""Build a local marketplace ZIP. Nothing is registered or uploaded."""
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]


def build(destination):
    manifest = json.loads((ROOT / "plugin.json").read_text("utf-8"))
    name = manifest["name"]
    prefix = "plugins/" + name
    marketplace = {
        "name": "agent-council-local",
        "plugins": [{
            "name": name,
            "source": {"source": "local", "path": "./" + prefix},
            "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
            "category": "Productivity",
        }],
    }
    inputs = ["plugin.json", "LICENSE", "scripts/*.py", "scripts/*.ps1", "skills/*/SKILL.md",
              "tools/package.py", "README.md", "PLAN.md", "tests/test_*.py", "tests/fixtures/phase0.json"]
    contents = {".agents/plugins/marketplace.json": (json.dumps(marketplace, indent=2) + "\n").encode()}
    for pattern in inputs:
        for path in ROOT.glob(pattern):
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                raise ValueError("Refusing linked package content")
            contents[prefix + "/" + path.relative_to(ROOT).as_posix()] = path.read_bytes()
    contents["LICENSE"] = contents[prefix + "/LICENSE"]
    destination.mkdir(parents=True, exist_ok=True)
    output = destination / f"{name}-{manifest['version']}.zip"
    with ZipFile(output, "w") as archive:
        for key in sorted(contents):
            archive.writestr(ZipInfo(key), contents[key], compress_type=ZIP_DEFLATED)
    with ZipFile(output) as archive:
        if archive.testzip() is not None:
            raise RuntimeError("Invalid package CRC")
    return output


if __name__ == "__main__":
    print(build(ROOT / "dist"))
