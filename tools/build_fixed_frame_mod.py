"""Build the standalone fixed-clock Mod for Java 8 using the pinned ModTheSpire API."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

from .oracle_smoke import sha256_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modthespire", required=True, type=Path)
    parser.add_argument("--desktop-jar", required=True, type=Path)
    parser.add_argument("--toolkit", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--javac", default="javac", help="JDK 9+ compiler with --release 8 support")
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"output already exists: {args.out}")
    target = json.loads((args.toolkit / "TARGET.json").read_text(encoding="utf-8"))["files"]
    for key, artifact in (("ModTheSpire", args.modthespire), ("desktop-1.0.jar", args.desktop_jar)):
        if sha256_file(artifact) != target[key]["sha256"]:
            parser.error(f"{key} SHA-256 differs from TARGET.json")
    classpath = os.pathsep.join(map(str, (args.modthespire, args.desktop_jar)))
    source = Path(__file__).with_name("fixed_frame_mod")
    with tempfile.TemporaryDirectory(prefix="sts-fixed-frame-") as temporary:
        classes = Path(temporary)
        subprocess.run([args.javac, "--release", "8", "-proc:none", "-encoding", "UTF-8", "-classpath",
                        classpath, "-d", temporary, str(source / "FixedFrameClock.java")], check=True)
        entries = {"ModTheSpire.json": source / "ModTheSpire.json"}
        entries.update({path.relative_to(classes).as_posix(): path for path in classes.rglob("*.class")})
        with zipfile.ZipFile(args.out, "x") as jar:
            for name, path in sorted(entries.items()):
                jar.writestr(zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0)), path.read_bytes())
    print(f"{sha256_file(args.out)}  {args.out}")


if __name__ == "__main__":
    main()
