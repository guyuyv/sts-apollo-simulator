"""Rebuild pinned CommunicationMod with Apollo observations and same-screen readiness."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

from .oracle_smoke import COMMUNICATION_MOD_VERSION, mod_manifest, sha256_file


UPSTREAM_SOURCE_SHA256 = "bb86d41da492c4db53c2bfda062dd72dc9ae713c2d343baedeb627675f6424f7"
LISTENER_SHA256 = "d3a07d06f04148752436bd05c2e0df001559a6ea8e0fa85e701704058f1711a4"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("toolkit", "source", "listener", "desktop-jar", "basemod", "communication-mod", "out"):
        parser.add_argument(f"--{name}", required=True, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    target = json.loads((args.toolkit / "TARGET.json").read_text(encoding="utf-8"))["files"]
    artifacts = {"desktop-1.0.jar": args.desktop_jar, "BaseMod": args.basemod, "CommunicationMod": args.communication_mod}
    for name, path in artifacts.items():
        if sha256_file(path) != target[name]["sha256"]:
            parser.error(f"{name} SHA-256 differs from TARGET.json")
    if sha256_file(args.source) != UPSTREAM_SOURCE_SHA256:
        parser.error("source SHA-256 differs from pinned CommunicationMod v1.2.1")
    if sha256_file(args.listener) != LISTENER_SHA256:
        parser.error("listener SHA-256 differs from pinned CommunicationMod v1.2.1")
    if args.out.exists():
        parser.error(f"output already exists: {args.out}")
    support = Path(__file__).with_name("communication_mod")
    with tempfile.TemporaryDirectory(prefix="sts-communication-") as temp:
        work = Path(temp)
        source = work / "GameStateConverter.java"
        listener = work / "GameStateListener.java"
        source.write_bytes(args.source.read_bytes())
        listener.write_bytes(args.listener.read_bytes())
        for patch in ("observation.patch", "readiness.patch"):
            subprocess.run(["patch", "--batch", "--fuzz=0", "-p0", "-i", str(support / patch)],
                           cwd=work, check=True)
        classpath = os.pathsep.join(map(str, artifacts.values()))
        subprocess.run(["javac", "--release", "8", "-proc:none", "-encoding", "UTF-8", "-classpath", classpath,
                        "-d", temp, str(source), str(listener)], check=True)
        classes = {path.relative_to(work).as_posix(): path.read_bytes() for path in work.rglob("*.class")}
        manifest = mod_manifest(args.communication_mod)
        manifest["version"] = COMMUNICATION_MOD_VERSION
        with zipfile.ZipFile(args.communication_mod) as upstream:
            old_classes = {name for name in upstream.namelist()
                           if name in ("communicationmod/GameStateConverter.class", "communicationmod/GameStateListener.class")
                           or name.startswith("communicationmod/GameStateConverter$") and name.endswith(".class")}
            if set(classes) != old_classes:
                raise ValueError("compiled classes do not match the upstream JAR entries")
            with zipfile.ZipFile(args.out, "x", compression=zipfile.ZIP_DEFLATED) as jar:
                for name in sorted(set(upstream.namelist()) | {"LICENSE"}):
                    data = classes.get(name)
                    if name == "ModTheSpire.json":
                        data = json.dumps(manifest, sort_keys=True).encode("utf-8")
                    elif name == "LICENSE":
                        data = (support / name).read_bytes()
                    jar.writestr(zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0)),
                                 upstream.read(name) if data is None else data, compress_type=zipfile.ZIP_DEFLATED)
    print(f"{sha256_file(args.out)}  {args.out}")


if __name__ == "__main__":
    main()
