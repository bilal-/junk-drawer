#!/usr/bin/env python3
"""Tests strongbox's scripts end to end, on throwaway workspaces.

Each case builds a small workspace, runs the scripts as a person would, and
checks what they leave behind.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "strongbox" / "scripts"
BACKUP = SCRIPTS / "strongbox.py"
failures = []

# The scripts' own git calls must not see a commit in progress, when the
# pre-commit hook runs this.
GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
GIT_ENV.update(GIT_AUTHOR_NAME="test", GIT_AUTHOR_EMAIL="test@example.com",
               GIT_COMMITTER_NAME="test", GIT_COMMITTER_EMAIL="test@example.com",
               PYTHONDONTWRITEBYTECODE="1")


def check(name, ok, detail=""):
    if not ok:
        failures.append(f"{name}{': ' + detail if detail else ''}")


def run(*args, cwd=None):
    return subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True, cwd=cwd, env=GIT_ENV)


def git_project(path, files, ignored=()):
    """A git repository at path holding files, with ignored ones left untracked."""
    path.mkdir(parents=True)
    for name, text in files.items():
        (path / name).write_text(text)
    (path / ".gitignore").write_text("".join(f"{name}\n" for name in ignored))
    subprocess.run(["git", "init", "-q", str(path)], check=True, env=GIT_ENV)
    subprocess.run(["git", "-C", str(path), "add", "-A"], check=True, env=GIT_ENV)
    subprocess.run(["git", "-C", str(path), "commit", "-qm", "init"], check=True, env=GIT_ENV)


def profile(work, **fields):
    data = {"schema_version": 1, "roots": [str(work / "ws")], **fields}
    path = work / "profile.json"
    path.write_text(json.dumps(data))
    return path


def case():
    """A fresh workspace for one case: an app with an ignored .env, and a key outside it."""
    work = Path(tempfile.mkdtemp(prefix="junk-drawer-backup."))
    git_project(work / "ws" / "app", {"package.json": "{}", ".env": "API_KEY=dummy\n", ".env.production": "TRACKED=1\n"},
                ignored=[".env"])
    (work / "keys").mkdir()
    (work / "keys" / "upload.p12").write_bytes(b"dummy key bytes")
    return work


def shared_key(work):
    """A profile entry for the key outside the app."""
    return {
        "source": str(work / "keys" / "upload.p12"),
        "destination": "Credentials/Signing/upload.p12",
        "description": "Test signing key.",
        "restore": "Put it back.",
    }

# What a build makes: the private copies, the records, and a verifier that runs on its own.
work = case()
try:
    inventory = work / "inventory.json"
    result = run(BACKUP, "inventory", "--root", work / "ws", "--output", inventory)
    check("inventory runs", result.returncode == 0, result.stderr)
    found = json.loads(inventory.read_text())["projects"]
    check("inventory finds the app and its ignored .env",
          [p["id"] for p in found] == ["app"] and ".env" in [c["path"] for c in found[0]["local_recovery_candidates"]], str(found))
    out = work / "out" / "backup"
    result = run(BACKUP, "build", "--profile", profile(work, shared_files=[shared_key(work)]), "--destination", out)
    check("build runs", result.returncode == 0, result.stderr)
    check("build copies the ignored .env", (out / "Projects/app/Private Configuration/dot-env").read_text() == "API_KEY=dummy\n")
    check("build copies the shared key", (out / "Credentials/Signing/upload.p12").read_bytes() == b"dummy key bytes")
    check("build leaves tracked files out, even ones named like secrets",
          not (out / "Projects/app/Private Configuration/dot-env.production").exists())
    for record in ["MANIFEST.json", "SHA256SUMS.txt", "PROJECTS-INDEX.md", "MISSING-ASSETS.md", "README.txt",
                   "Tools/verify-backup.py", "Projects/app/FILES.json", "Projects/app/PROJECT-RECORD.json"]:
        check(f"build writes {record}", (out / record).is_file())
    modes = {stat.S_IMODE(p.stat().st_mode) for p in [out, *out.rglob("*")]}
    check("everything in the backup is owner-only", all(m & 0o077 == 0 for m in modes), oct(max(modes)))
    check("every folder has a README", all((d / "README.txt").is_file() for d in [out, *out.rglob("*")] if d.is_dir()))
    result = run(out / "Tools/verify-backup.py", cwd=work)
    check("the packaged verifier passes from another folder", result.returncode == 0, result.stdout + result.stderr)
    result = run(BACKUP, "verify", "--destination", out)
    check("verify passes", result.returncode == 0, result.stderr)
    result = run(BACKUP, "build", "--profile", work / "profile.json", "--destination", out)
    check("build refuses an existing backup without --extend", result.returncode != 0 and "--extend" in result.stderr,
          result.stderr.strip())
    linked = work / "linked-backup"
    linked.symlink_to(out)
    result = run(BACKUP, "verify", "--destination", linked)
    check("verify refuses a backup reached through a link", result.returncode != 0, result.stdout.strip())
    (out / "Credentials/Signing/upload.p12").write_bytes(b"changed")
    result = run(out / "Tools/verify-backup.py", cwd=work)
    check("the packaged verifier catches a changed file", result.returncode != 0 and "upload.p12" in result.stdout)
    result = run(BACKUP, "verify", "--destination", out)
    check("verify catches a changed file", result.returncode != 0 and "upload.p12" in result.stderr)
finally:
    shutil.rmtree(work)

# A verified backup can be extended with another project.
work = case()
try:
    out = work / "out" / "backup"
    run(BACKUP, "build", "--profile", profile(work), "--destination", out)
    git_project(work / "ws" / "second", {"package.json": "{}", ".env": "B=1\n"}, ignored=[".env"])
    result = run(BACKUP, "build", "--profile", profile(work, projects={"app": {"exclude": True}}), "--destination", out, "--extend")
    check("--extend adds a project to a verified backup", result.returncode == 0, result.stderr.strip())
    check("--extend leaves a backup that verifies", run(BACKUP, "verify", "--destination", out).returncode == 0)
finally:
    shutil.rmtree(work)

# A backup of credentials alone, with every project excluded.
work = case()
try:
    out = work / "out" / "backup"
    result = run(BACKUP, "build", "--profile", profile(work, projects={"app": {"exclude": True}}, shared_files=[shared_key(work)]),
                 "--destination", out)
    check("build works with no projects in scope", result.returncode == 0, result.stderr.strip())
finally:
    shutil.rmtree(work)

# Two roots, one inside the other, both holding the same non-Git project.
work = case()
try:
    (work / "ws" / "tool").mkdir()
    (work / "ws" / "tool" / "package.json").write_text("{}")
    inventory = work / "inventory.json"
    run(BACKUP, "inventory", "--root", work / "ws", "--root", work / "ws" / "tool", "--output", inventory)
    ids = [p["id"] for p in json.loads(inventory.read_text())["projects"]]
    check("overlapping roots list a non-Git project once", ids.count("tool") + sum(i.startswith("tool-") for i in ids) == 1, str(ids))
finally:
    shutil.rmtree(work)

# A folder to copy that contains the backup's own destination.
work = case()
try:
    (work / "state").mkdir()
    (work / "state" / "settings.ini").write_text("x=1\n")
    out = work / "state" / "backup"
    area = {"source": str(work / "state"), "destination": "Tools/state", "description": "Tool state.", "restore": "Copy back."}
    result = run(BACKUP, "build", "--profile", profile(work, loose_areas=[area]), "--destination", out)
    check("build refuses a destination inside a folder it copies", result.returncode != 0 and not out.exists(),
          result.stderr.strip())
    # The same destination named another way, as macOS names /tmp and /var through /private.
    alias = Path(os.path.realpath(out))
    if alias != out:
        result = run(BACKUP, "build", "--profile", profile(work, loose_areas=[area]), "--destination", alias)
        check("build refuses it when the destination is named through a link", result.returncode != 0 and not out.exists(),
              result.stderr.strip())
finally:
    shutil.rmtree(work)

# A key beside a project, inside a folder that holds that project.
work = case()
try:
    git_project(work / "ws" / "client" / "portal", {"package.json": "{}"})
    (work / "ws" / "client" / "upload.p12").write_bytes(b"key")
    (work / "ws" / "app" / "backups").mkdir()
    (work / "ws" / "app" / "backups" / "snapshot.sqlite3").write_bytes(b"db")
    inventory = work / "inventory.json"
    run(BACKUP, "inventory", "--root", work / "ws", "--output", inventory)
    data = json.loads(inventory.read_text())
    check("inventory lists a file beside a nested project", str(work / "ws" / "client" / "upload.p12") in data["unassigned_paths"],
          str(data["unassigned_paths"]))
    app = next(p for p in data["projects"] if p["id"] == "app")
    check("inventory lists a .sqlite3 export, as build would take it",
          "backups/snapshot.sqlite3" in [c["path"] for c in app["local_recovery_candidates"]])
finally:
    shutil.rmtree(work)


# A remote on an IPv6 address keeps a valid URL.
sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPTS))
import strongbox  # noqa: E402
for url, want in {
    "ssh://git@[2001:db8::1]:2222/repo.git": "ssh://[2001:db8::1]:2222/repo.git",
    "https://user:pass@[2001:db8::1]/repo.git": "https://[2001:db8::1]/repo.git",
    "https://token@example.com/repo.git": "https://example.com/repo.git",
    "git@example.com:repo.git": "git@example.com:repo.git",
}.items():
    got = strongbox.clean_remote(url)
    check(f"clean_remote({url})", got == want, got)

# Broadened discovery + seal & verify-encrypted round-trip (openssl via 0600 FD).
work = Path(tempfile.mkdtemp(prefix="junk-drawer-strongbox."))
try:
    proj = work / "ws" / "infra"
    proj.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(proj)], check=True, env=GIT_ENV)
    (proj / "README.md").write_text("# infra\n")
    (proj / ".env.tracked").write_text("PUBLIC=1\n")
    (proj / "wrangler.toml").write_text('name = "demo"\n')
    subprocess.run(["git", "-C", str(proj), "add", "README.md", ".env.tracked", "wrangler.toml"], check=True, env=GIT_ENV)
    subprocess.run(["git", "-C", str(proj), "commit", "-qm", "init"], check=True, env=GIT_ENV)
    # Untracked local secrets across stacks
    (proj / "terraform.tfvars").write_text('api_key = "secret"\n')
    (proj / "local.properties").write_text("sdk.dir=/tmp/sdk\n")
    (proj / ".npmrc").write_text("//registry.npmjs.org/:_authToken=secret\n")
    (proj / ".mcp.json").write_text('{"mcpServers":{}}\n')

    inv_file = work / "inv.json"
    run(BACKUP, "inventory", "--root", work / "ws", "--output", inv_file)
    inv_data = json.loads(inv_file.read_text())
    infra = next(p for p in inv_data["projects"] if p["id"] == "infra")
    cand_paths = {c["path"] for c in infra["local_recovery_candidates"]}
    check("inventory catches terraform.tfvars", "terraform.tfvars" in cand_paths, str(cand_paths))
    check("inventory catches local.properties", "local.properties" in cand_paths, str(cand_paths))
    check("inventory catches .npmrc", ".npmrc" in cand_paths, str(cand_paths))
    check("inventory catches .mcp.json", ".mcp.json" in cand_paths, str(cand_paths))
    check("inventory excludes git-tracked .env.tracked", ".env.tracked" not in cand_paths, str(cand_paths))
    check("inventory detects Cloudflare remote secret source", any("Cloudflare" in s for s in infra["remote_secret_sources"]), str(infra["remote_secret_sources"]))

    prof = work / "profile.json"
    prof.write_text(json.dumps({"schema_version": 1, "roots": [str(work / "ws")], "projects": {}}))
    pkg = work / "pkg"
    run(BACKUP, "build", "--profile", prof, "--destination", pkg)

    if shutil.which("openssl"):
        # World-readable passphrase file must be rejected
        bad_pass = work / "bad.pass"
        bad_pass.write_text("test-passphrase-123\n")
        os.chmod(bad_pass, 0o644)
        arc = work / "strongbox.tar.gz.enc"
        r_bad = subprocess.run([sys.executable, str(BACKUP), "seal", "--destination", str(pkg), "--output", str(arc), "--method", "openssl", "--passphrase-file", str(bad_pass)], capture_output=True, text=True, env=GIT_ENV)
        check("seal rejects 0644 passphrase file", r_bad.returncode != 0, r_bad.stdout + r_bad.stderr)

        os.chmod(bad_pass, 0o600)
        run(BACKUP, "seal", "--destination", pkg, "--output", arc, "--method", "openssl", "--passphrase-file", bad_pass, "--remove-plaintext")
        check("seal created encrypted archive", arc.is_file() and arc.stat().st_size > 0)
        check("seal wrote .sha256 sidecar", (work / "strongbox.tar.gz.enc.sha256").is_file())
        check("seal removed plaintext after verification", not pkg.exists())
        run(BACKUP, "verify-encrypted", "--archive", arc, "--method", "openssl", "--passphrase-file", bad_pass, "--deep")
finally:
    shutil.rmtree(work)


for failure in failures:
    print(f"FAIL: {failure}")
if failures:
    sys.exit(1)
print("test-strongbox: ok")
