"""Copy the installed runtime dependency tree, using each wheel's file manifest."""

import shutil
import sys
from importlib.metadata import distribution
from pathlib import Path

# The build venv already includes pip and its PEP 508 requirement parser.
from pip._vendor.packaging.requirements import Requirement


def bundle(requirement, destination, seen):
    key = (requirement.name.lower(), frozenset(requirement.extras))
    package = distribution(requirement.name)
    if package.version not in requirement.specifier:
        raise ValueError(f"Installed {requirement.name} {package.version} does not satisfy {requirement}")
    if key in seen:
        return
    seen.add(key)
    if not package.files:
        raise ValueError(f"Missing wheel file manifest for {requirement.name}")
    for entry in package.files:
        # Scripts, local build records and bytecode can contain developer paths.
        if entry.is_absolute() or ".." in entry.parts or "__pycache__" in entry.parts:
            continue
        if entry.suffix == ".pyc" or (entry.parent.suffix == ".dist-info" and
                                      entry.name in {"RECORD", "direct_url.json"}):
            continue
        target = destination / entry
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(package.locate_file(entry), target)

    for dep in map(Requirement, package.requires or []):
        if dep.marker is None or any(dep.marker.evaluate({"extra": extra})
                                     for extra in {""} | requirement.extras):
            bundle(dep, destination, seen)


if __name__ == "__main__":
    seen = set()
    for line in Path(sys.argv[1]).read_text().splitlines():
        line = line.partition("#")[0].strip()
        if line:
            req = Requirement(line)
            if req.marker is None or req.marker.evaluate():
                bundle(req, Path(sys.argv[2]), seen)
