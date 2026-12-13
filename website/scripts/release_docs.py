#!/usr/bin/env python3
"""Cut a new documentation version: freeze the old one, promote the new one.

The website serves the *latest* version live from ``docs/`` and every older
version from a frozen snapshot in ``website/content/docs/<version>/``. When a
new version ships, the previous latest must be frozen *as it was released*, not
as ``docs/`` looks now (``docs/`` already contains the next version's edits).
So the snapshot is taken from the git tag of the old release.

Usage (from anywhere inside the repository):

    python3 website/scripts/release_docs.py 1.1.0 --title "Streaming API"
    python3 website/scripts/release_docs.py 1.1.0 --title "..." --from-ref v1.0.0
    python3 website/scripts/release_docs.py 1.1.0 --title "..." --from-worktree
    python3 website/scripts/release_docs.py 1.1.0 --title "..." --dry-run

Steps, in order:
  1. read ``website/versions.json`` (newest first); the first entry is the old latest;
  2. extract ``docs/`` at ``--from-ref`` (default ``v<old>``, then ``<old>``) into
     ``website/content/docs/<old>/``; ``--from-worktree`` copies the working tree instead;
  3. mark the old entry ``archived`` and insert the new one as ``latest``.

It never touches ``docs/``: writing the new version's pages is the author's job.
The change is plain files; review ``git diff`` and commit.
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile

VERSION_RE = re.compile(r"^\d+(\.\d+)*([-+.][0-9A-Za-z.]+)?$")


def repo_root(start: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode != 0:
        raise SystemExit("not inside a git repository; use --from-worktree or run in the repo")
    return pathlib.Path(out.stdout.strip())


def extract_ref(root: pathlib.Path, ref: str, dest: pathlib.Path) -> None:
    proc = subprocess.run(
        ["git", "-C", str(root), "archive", "--format=tar", ref, "docs"],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise SystemExit(f"git archive {ref} docs failed: {proc.stderr.decode().strip()}")
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(proc.stdout)) as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            rel = pathlib.PurePosixPath(member.name).relative_to("docs")
            if ".." in rel.parts:
                raise SystemExit(f"refusing unsafe path in archive: {member.name}")
            target = dest / pathlib.Path(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            extracted = tar.extractfile(member)
            assert extracted is not None
            target.write_bytes(extracted.read())


def ref_exists(root: pathlib.Path, ref: str) -> bool:
    return (
        subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--verify", "--quiet", ref + "^{commit}"],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("version", help="the NEW version, e.g. 1.1.0")
    parser.add_argument("--title", required=True, help="release title shown in the version switcher")
    parser.add_argument("--date", default=dt.date.today().isoformat(), help="release date (YYYY-MM-DD)")
    parser.add_argument("--from-ref", help="git ref holding the OLD release's docs (default: v<old> or <old>)")
    parser.add_argument("--from-worktree", action="store_true", help="snapshot the current docs/ instead of a ref")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if not VERSION_RE.match(args.version):
        raise SystemExit(f"invalid version {args.version!r}")
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", args.date):
        raise SystemExit(f"invalid date {args.date!r}; use YYYY-MM-DD")

    here = pathlib.Path(__file__).resolve().parent
    website = here.parent
    versions_file = website / "versions.json"
    versions = json.loads(versions_file.read_text(encoding="utf-8"))
    if any(v["version"] == args.version for v in versions):
        raise SystemExit(f"version {args.version} already exists in versions.json")
    old = versions[0]["version"]
    dest = website / "content" / "docs" / old

    if dest.exists():
        raise SystemExit(f"{dest} already exists; refusing to overwrite a frozen snapshot")

    root = website.parent
    if args.from_worktree:
        source = f"working tree {root / 'docs'}"
    else:
        ref = args.from_ref
        if ref is None:
            root = repo_root(website)
            ref = next((r for r in (f"v{old}", old) if ref_exists(root, r)), None)
            if ref is None:
                raise SystemExit(
                    f"no git tag v{old} or {old}; pass --from-ref <ref> or --from-worktree"
                )
        source = f"git ref {ref}"

    print(f"freeze  {old} <- {source}  ->  {dest.relative_to(website.parent)}")
    print(f"promote {args.version} ({args.date}) as latest; {old} becomes archived")
    if args.dry_run:
        return 0

    if args.from_worktree:
        shutil.copytree(root / "docs", dest)
    else:
        extract_ref(repo_root(website), ref, dest)
    if not (dest / "index.md").exists():
        shutil.rmtree(dest)
        raise SystemExit("the snapshot has no index.md; refusing to publish an unreachable version")

    versions[0]["status"] = "archived"
    versions.insert(
        0,
        {"version": args.version, "status": "latest", "released": args.date, "title": args.title},
    )
    versions_file.write_text(json.dumps(versions, indent=2) + "\n", encoding="utf-8")
    print("done. Review `git diff` and commit; docs/ now describes", args.version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
