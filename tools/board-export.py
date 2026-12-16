#!/usr/bin/env python3
"""Freeze the board's task set from archived proof runs.

usage: tools/board-export.py --image <repo@sha256:...> --out <dir> <proof-out dir>@<commit>[:<family>,...] ...

For each proof-out directory (an archived native-proof or gate-proof run), re-export every family's built instances as
tasks with toolchain_image set to the image digest. Only instances the proof both exported and replayed correctly are
kept: the reference replay gave reward 1 and every replayed negative gave reward 0. Each kept task's tests/ and
solution/ must be byte-identical to the proof's own export; only task.toml's image field and environment/Dockerfile's
FROM line may differ. Writes <out>/tasks/<family>/<id>/, <out>/tasks.json (id, family, tier, seed, proof, sha256 of
the task tree) and <out>/SHA256SUMS. Refuses an existing <out>, since a frozen set is never rewritten.
Each proof's tasks are exported by the hwbench code of the commit that proof ran (git archive of <commit>), so every
task carries exactly the grader the proof exercised. Tasks are self-contained, so families may come from different
commits. Run from inside the repository.
"""
import argparse, hashlib, io, json, re, shutil, subprocess, sys, tarfile, tempfile
from pathlib import Path

PKG = {"dcdc": "power"}


def tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(x for x in root.rglob("*") if x.is_file()):
        h.update(str(p.relative_to(root)).encode() + b"\0" + hashlib.sha256(p.read_bytes()).hexdigest().encode() + b"\n")
    return h.hexdigest()


def replay_ok(replay: Path, iid: str) -> bool:
    ref = list(replay.glob(f"{iid}.reference.metrics.json"))
    negs = list(replay.glob(f"{iid}.neg.*.metrics.json"))
    if not ref or not negs:
        return False
    rew = lambda f: json.loads(f.read_text()).get("reward")
    return rew(ref[0]) == 1 and all(rew(n) == 0 for n in negs)


def same_except_image(a: Path, b: Path) -> list[str]:
    diffs = []
    files = {p.relative_to(a) for p in a.rglob("*") if p.is_file()} | {p.relative_to(b) for p in b.rglob("*") if p.is_file()}
    for rel in sorted(files):
        fa, fb = a / rel, b / rel
        if not fa.is_file() or not fb.is_file():
            diffs.append(f"{rel}: only in one"); continue
        ta, tb = fa.read_bytes(), fb.read_bytes()
        if ta == tb:
            continue
        if str(rel) == "task.toml":
            strip = lambda t: re.sub(rb'toolchain_image = "[^"]*"', b"", t)
        elif str(rel) == "environment/Dockerfile":
            strip = lambda t: re.sub(rb"^FROM .*$", b"", t, flags=re.M)
        else:
            diffs.append(str(rel)); continue
        if strip(ta) != strip(tb):
            diffs.append(str(rel))
    return diffs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("proofs", nargs="+")
    a = ap.parse_args()
    if not re.fullmatch(r"[\w.\-/]+@sha256:[0-9a-f]{64}", a.image):
        sys.exit("--image must be <repository>@sha256:<64 hex>")
    if a.out.exists():
        sys.exit(f"{a.out} exists; a frozen task set is never rewritten")
    rows, bad = [], []
    stage = Path(tempfile.mkdtemp(prefix="board-export-"))
    final = stage / "final"  # the whole set is built here; <out> is written once, after every check passed
    for spec in a.proofs:
        spec, _, fams = spec.partition(":")
        proof, _, commit = spec.partition("@")
        if not commit:
            sys.exit(f"{spec}: name the commit the proof ran (<proof-out>@<commit>)")
        commit = subprocess.run(["git", "rev-parse", "--verify", commit + "^{commit}"], capture_output=True, text=True,
                                check=True).stdout.strip()
        code = stage / f"code-{commit[:12]}"
        if not code.exists():
            code.mkdir()
            blob = subprocess.run(["git", "archive", "--format=tar", commit, "hwbench"], capture_output=True, check=True).stdout
            tarfile.open(fileobj=io.BytesIO(blob)).extractall(code, filter="data")
        po = Path(proof)
        families = fams.split(",") if fams else sorted(p.name for p in (po / "build").iterdir() if p.is_dir())
        for fam in families:
            pkg = PKG.get(fam, fam)
            out = stage / fam
            # The archived commit's hwbench, not the checkout's: PYTHONPATH and cwd point only at it.
            subprocess.run([sys.executable, "-m", f"hwbench.{pkg}.harbor_export", "--built", str(po / "build" / fam),
                            "--out", str(out), "--image", a.image], check=True, cwd=code,
                           env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(code)})
            proof_tasks = po / "tasks" / fam if (po / "tasks" / fam).is_dir() else po / "harbor" / fam
            for task in sorted(p for p in out.iterdir() if p.is_dir()):
                iid = task.name
                if not replay_ok(po / "replay", iid):
                    bad.append(f"{fam}/{iid}: replay missing or wrong"); continue
                d = same_except_image(proof_tasks / iid, task)
                if d:
                    bad.append(f"{fam}/{iid}: differs from the proof's export: {d}"); continue
                summ = json.loads((po / "build" / fam / iid / "summary.json").read_text())
                dest = final / "tasks" / fam / iid
                dest.parent.mkdir(parents=True, exist_ok=True)
                task.rename(dest)
                rows.append({"id": iid, "family": fam, "tier": summ.get("tier"), "seed": summ.get("seed"),
                             "proof": str(po.parent.name if po.name == "proof-out" else po), "commit": commit,
                             "sha256": tree_digest(dest)})
    if not rows:
        sys.exit("no task passed: " + "; ".join(bad))
    (final / "tasks.json").write_text(json.dumps({"image": a.image, "tasks": rows, "dropped": bad}, indent=1) + "\n")
    sums = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(final)}"
            for p in sorted(x for x in final.rglob("*") if x.is_file())]
    (final / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    shutil.copytree(final, a.out)  # copy, not rename: staging and <out> may be on different filesystems
    shutil.rmtree(stage)
    by = {}
    for r in rows:
        by[r["family"]] = by.get(r["family"], 0) + 1
    print(f"board tasks: {len(rows)} {by}; dropped {len(bad)}")
    for b in bad:
        print("  dropped", b)
    return 0


if __name__ == "__main__":
    sys.exit(main())
