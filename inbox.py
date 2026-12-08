"""Mechanical inbox workflow for Postplatonism.

The editorial work (reading passages, choosing dispositions, writing notes and
receipts) is done by the inbox thread.  This module does the reproducible parts:
locking, snapshotting, retaining original bytes, staging exact paths, checking,
pushing without force, verifying the remote, and emptying only verified files.

Typical use:

    python inbox.py begin --repo PATH --inbox PATH --branch main
    # ... edit the repository, write notes and records/<hash>.json ...
    python inbox.py publish --repo PATH --inbox PATH --batch BATCH \\
        --message "synoptic-reification first note"

The inbox directory is external to every checkout and has this layout:

    incoming/             files arrive here
    originals/<hash>/     exact retained bytes, with originals/index.json mapping
    batches/<batch>/      snapshot copies and holding area
    batch-journal.json    recoverable state for the current batch
    .lock                 OS-level writer lock

Nothing here deletes a directory recursively.  The only file removals are
verified snapshot duplicates after the published remote has been checked.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath


INTAKE_ROOT_DOCS = {"README.md", "INDEX.md"}
DOC_DIRS = {"notes", "theories", "archive"}
BRANCH_DIR = "branches"
BRANCH_FILES = {
    "branches/ontology.md",
    "branches/epistemology.md",
    "branches/axiology.md",
    "branches/logic.md",
}
INTAKE_DIRS = DOC_DIRS | {BRANCH_DIR}
HEX64 = re.compile(r"^[0-9a-f]{64}$")
SOURCE_SUFFIXES = {".txt", ".md"}


class InboxError(RuntimeError):
    pass


class TransientError(InboxError):
    pass


def need(ok, message):
    if not ok:
        raise InboxError(message)


def content_id(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def atomic_write_bytes(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def atomic_write_json(path: Path, value):
    data = (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")
    atomic_write_bytes(path, data)


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InboxError(f"Cannot read {path}: {exc}") from exc


def git(repo: Path, *args, check=True):
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="strict",
    )
    if check and result.returncode != 0:
        raise InboxError(f"git {' '.join(args)} failed: {(result.stderr or result.stdout).strip()}")
    return result


def git_bytes(repo: Path, *args, check=True):
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
    )
    if check and result.returncode != 0:
        raise InboxError(f"git {' '.join(args)} failed: "
                         f"{(result.stderr or result.stdout).decode('utf-8', 'replace').strip()}")
    return result.stdout


def ref_exists(repo: Path, ref: str):
    result = git(repo, "rev-parse", "--verify", "--quiet", ref, check=False)
    return result.returncode == 0


def current_commit(repo: Path, ref="HEAD"):
    result = git(repo, "rev-parse", "--verify", ref)
    return result.stdout.strip()


def git_status_paths(repo: Path):
    data = git_bytes(repo, "status", "--porcelain", "-z")
    return [part for part in data.split(b"\0") if part]


def allowed_intake_path(path: str) -> bool:
    pure = PurePosixPath(path)
    if path in INTAKE_ROOT_DOCS:
        return True
    if len(pure.parts) >= 2 and pure.parts[0] in INTAKE_DIRS and pure.suffix == ".md":
        if pure.parts[0] == BRANCH_DIR and path not in BRANCH_FILES:
            return False
        return True
    if (len(pure.parts) == 2 and pure.parts[0] == "records"
            and pure.suffix == ".json" and pure.stem and HEX64.fullmatch(pure.stem)):
        return True
    return False


def changed_paths(repo: Path, base: str):
    tracked = git_bytes(repo, "diff", "--name-only", "-z", "--no-renames", base, "--")
    untracked = git_bytes(repo, "ls-files", "--others", "--exclude-standard", "-z")
    names = [part for part in (tracked + untracked).split(b"\0") if part]
    return sorted({os.fsdecode(name) for name in names})


# ---------------------------------------------------------------------------
# Writer lock

class WriterLock:
    def __init__(self, inbox: Path):
        self.path = inbox / ".lock"
        self.stream = None
        self._msvcrt = None
        self._fcntl = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = open(self.path, "a+b")
        self.stream.seek(0, os.SEEK_END)
        if self.stream.tell() == 0:
            self.stream.write(b"\0")
            self.stream.flush()
        self.stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                self._msvcrt = msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                self._fcntl = fcntl
                fcntl.flock(self.stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.stream.close()
            self.stream = None
            raise InboxError("Another intake writer is active (could not acquire .lock)") from exc
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.stream:
            try:
                if self._msvcrt:
                    self.stream.seek(0)
                    self._msvcrt.locking(self.stream.fileno(), self._msvcrt.LK_UNLCK, 1)
                elif self._fcntl:
                    self._fcntl.flock(self.stream.fileno(), self._fcntl.LOCK_UN)
            except OSError:
                pass
            self.stream.close()
            self.stream = None
        return False


# ---------------------------------------------------------------------------
# JSON journal and originals

def journal_path(inbox: Path) -> Path:
    return inbox / "batch-journal.json"


def load_journal(inbox: Path):
    path = journal_path(inbox)
    if not path.is_file():
        return None
    return read_json(path)


def save_journal(inbox: Path, journal):
    journal["updated"] = now_iso()
    atomic_write_json(journal_path(inbox), journal)


def safe_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if not cleaned:
        cleaned = "source"
    stem = cleaned.split(".")[0].upper()
    if stem in {"CON", "PRN", "AUX", "NUL", *{f"COM{i}" for i in range(1, 10)},
                *{f"LPT{i}" for i in range(1, 10)}}:
        cleaned = "_" + cleaned
    return cleaned


def update_originals_index(inbox: Path, key: str, name: str, retained: Path, batch: str):
    index_path = inbox / "originals" / "index.json"
    if index_path.is_file():
        index = read_json(index_path)
    else:
        index = {"version": 1, "sources": {}}
    index.setdefault("version", 1)
    sources = index.setdefault("sources", {})
    entries = sources.setdefault(key, [])
    rel = retained.relative_to(inbox).as_posix()
    if not any(item.get("path") == rel for item in entries):
        entries.append({
            "name": name,
            "path": rel,
            "batch": batch,
            "retained": now_iso(),
            "bytes": retained.stat().st_size,
        })
    atomic_write_json(index_path, index)


def retain_original(inbox: Path, data: bytes, name: str, batch: str):
    key = content_id(data)
    directory = inbox / "originals" / key
    directory.mkdir(parents=True, exist_ok=True)
    filename = safe_filename(name)
    dest = directory / filename
    if dest.exists():
        existing = dest.read_bytes()
        if content_id(existing) != key:
            # An impossible hash-directory collision: fail closed.
            raise InboxError(f"Retained original collision at {dest}")
    else:
        atomic_write_bytes(dest, data)
    if content_id(dest.read_bytes()) != key:
        raise InboxError(f"Retained original failed rehash: {dest}")
    update_originals_index(inbox, key, name, dest, batch)
    return key, dest


# ---------------------------------------------------------------------------
# Begin / snapshot

def generate_batch_id() -> str:
    return dt.datetime.now().strftime("%Y%m%dT%H%M%S") + f"-{os.getpid()}"


def prepare_repo(repo: Path, branch: str):
    need(repo.is_dir(), f"Repository not found: {repo}")
    check = git(repo, "rev-parse", "--git-dir", check=False)
    need(check.returncode == 0, f"Not a Git checkout: {repo}")
    need(not git_status_paths(repo),
         "Inbox checkout is not clean; commit, stash, or discard its changes before beginning")
    remotes = git(repo, "remote", check=False).stdout.split()
    if remotes:
        fetched = git(repo, "fetch", "--prune", "--quiet", check=False)
        if fetched.returncode != 0:
            raise TransientError(f"git fetch failed: {(fetched.stderr or fetched.stdout).strip()}")
        remote_ref = f"origin/{branch}"
        if ref_exists(repo, remote_ref):
            remote_tip = current_commit(repo, remote_ref)
            head = current_commit(repo)
            if head != remote_tip:
                ancestor = git(repo, "merge-base", "--is-ancestor", head, remote_ref, check=False)
                need(ancestor.returncode == 0,
                     "Inbox checkout is not at the shared branch tip; fast-forward it first")
                git(repo, "merge", "--ff-only", remote_ref)
                head = current_commit(repo)
            return head
    return current_commit(repo)


def snapshot_inputs(inbox: Path, repo: Path, branch: str):
    incoming = inbox / "incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    base = prepare_repo(repo, branch)
    batch = generate_batch_id()
    batch_dir = inbox / "batches" / batch
    snapshots = batch_dir / "snapshots"
    snapshots.mkdir(parents=True, exist_ok=False)

    sources = []
    issues = []
    unsupported = []
    for candidate in sorted(incoming.iterdir(), key=lambda p: p.name):
        if candidate.is_dir() or candidate.name.startswith("."):
            continue
        if candidate.suffix.lower() not in SOURCE_SUFFIXES:
            unsupported.append(candidate.name)
            continue
        if candidate.is_symlink():
            issues.append({"name": candidate.name, "reason": "symlink rejected"})
            continue
        try:
            with open(candidate, "rb") as stream:
                data = stream.read()
        except OSError as exc:
            issues.append({"name": candidate.name, "reason": f"unreadable: {exc}"})
            continue
        key = content_id(data)
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            issues.append({"name": candidate.name,
                           "reason": f"not UTF-8; left in incoming ({exc})"})
            continue
        if not any(line.strip() for line in text.splitlines()):
            issues.append({"name": candidate.name,
                           "reason": "no nonblank source lines; left in incoming"})
            continue

        snapshot = snapshots / safe_filename(candidate.name)
        if snapshot.exists():
            snapshot = snapshots / f"{snapshot.stem}-{key[:8]}{snapshot.suffix}"
        atomic_write_bytes(snapshot, data)
        retained_key, retained = retain_original(inbox, data, candidate.name, batch)
        need(retained_key == key, "Internal hash mismatch while retaining source")

        already_imported = git(
            repo, "cat-file", "-e", f"{base}:records/{key}.json", check=False
        ).returncode == 0
        entry = {
            "name": candidate.name,
            "incoming": str(candidate.resolve()),
            "snapshot": str(snapshot.resolve()),
            "hash": key,
            "retained": str(retained.resolve()),
            "receipt": f"records/{key}.json",
            "already_imported": already_imported,
            "outcome": "already-imported" if already_imported else "pending",
            "holding": None,
            "finalized": False,
        }
        sources.append(entry)

    if not sources:
        try:
            snapshots.rmdir()
            batch_dir.rmdir()
        except OSError:
            pass
        detail = "; ".join(f"{item['name']}: {item['reason']}" for item in issues)
        raise InboxError("No eligible inputs were snapshotted"
                         + (f" ({detail})" if detail else ""))

    journal = {
        "version": 1,
        "batch": batch,
        "status": "editing",
        "created": now_iso(),
        "updated": now_iso(),
        "repo": str(repo.resolve()),
        "inbox": str(inbox.resolve()),
        "branch": branch,
        "base": base,
        "commit": None,
        "remote_tip": None,
        "sources": sources,
        "unsupported": unsupported,
        "issues": issues,
        "message": "",
    }
    save_journal(inbox, journal)
    return journal


# ---------------------------------------------------------------------------
# Checker invocation and staging

def run_checker(repo: Path, originals: Path, base: str, expected=None, fetch=False):
    command = [
        sys.executable, str(repo / "check.py"), "batch",
        "--repo", str(repo),
        "--originals", str(originals),
        "--base", base,
    ]
    if not fetch:
        command.append("--no-fetch")
    if expected is not None:
        for path in sorted(expected):
            command.extend(["--expected", path])
    result = subprocess.run(command, cwd=repo, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8")
    if result.returncode != 0:
        raise InboxError("Batch check failed: " + (result.stderr or result.stdout).strip())
    return result.stdout.strip()


def stage_exact(repo: Path, paths):
    for path in paths:
        result = git(repo, "add", "-A", "--", path, check=False)
        if result.returncode != 0:
            raise InboxError(f"Could not stage {path}: {(result.stderr or result.stdout).strip()}")


def staged_paths(repo: Path):
    data = git_bytes(repo, "diff", "--cached", "--name-only", "-z", "--no-renames")
    return sorted({os.fsdecode(part) for part in data.split(b"\0") if part})


def local_receipt(repo: Path, key: str):
    path = repo / "records" / f"{key}.json"
    return path if path.is_file() else None


def verify_remote_receipt(repo: Path, remote_ref: str, key: str, originals: Path,
                           compare_local=False):
    """Verify a receipt and its quotations as they exist on the fetched remote."""
    remote_receipt = repo / "records" / f"{key}.json"
    try:
        data = git_bytes(repo, "show", f"{remote_ref}:records/{key}.json")
    except InboxError:
        raise InboxError(f"Remote does not contain records/{key}.json")
    if compare_local and remote_receipt.is_file():
        need(remote_receipt.read_bytes() == data,
             f"Remote receipt differs from local: records/{key}.json")
    receipt = json.loads(data.decode("utf-8"))
    source = originals_for(originals, key)
    need(source is not None, f"Missing original {key} for remote verification")
    with tempfile.TemporaryDirectory(prefix="postplatonism-remote-") as temp:
        root = Path(temp)
        (root / "records").mkdir()
        (root / "records" / f"{key}.json").write_bytes(data)
        for passage in receipt.get("passages", []):
            if passage.get("state") == "omit":
                continue
            target = passage.get("target")
            need(isinstance(target, str), "Remote receipt passage has no target")
            pure = PurePosixPath(target)
            need((len(pure.parts) >= 2 and pure.parts[0] in INTAKE_DIRS
                  and pure.suffix == ".md" and not pure.is_absolute()
                  and ".." not in pure.parts and "\\" not in target and ":" not in target
                  and (pure.parts[0] != BRANCH_DIR or target in BRANCH_FILES)),
                 f"Unsafe remote receipt target: {target}")
            target_path = root / target
            target_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                target_bytes = git_bytes(repo, "show", f"{remote_ref}:{target}")
            except InboxError:
                raise InboxError(f"Remote is missing receipt target: {target}")
            target_path.write_bytes(target_bytes)
        # Use the repository's checker core for byte-level verification.
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "postplatonism_check", repo / "check.py")
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        checker.verify_record(root, source, root / "records" / f"{key}.json")


def originals_for(originals: Path, key: str):
    base = originals / key
    candidates = []
    if base.is_file():
        candidates.append(base)
    elif base.is_dir():
        candidates.extend(path for path in sorted(base.rglob("*")) if path.is_file())
    for path in candidates:
        data = path.read_bytes()
        if content_id(data) == key:
            return data
    return None


# ---------------------------------------------------------------------------
# Publish and finalize

def normalize_selected(repo: Path, paths):
    selected = []
    for raw in paths:
        text = str(raw)
        candidate = Path(raw)
        if candidate.is_absolute():
            try:
                candidate = candidate.resolve().relative_to(repo.resolve())
            except ValueError:
                raise InboxError(f"Selected path is outside the repository: {raw}")
        else:
            need("\\" not in text, f"Invalid selected path: {raw}")
        rel = PurePosixPath(candidate.as_posix())
        need(text and rel.as_posix() not in {"", "."} and not rel.is_absolute()
             and ".." not in rel.parts
             and all(part not in {"", "."} for part in rel.parts),
             f"Invalid selected path: {raw}")
        selected.append(rel.as_posix())
    return sorted(set(selected))


def publish(repo: Path, inbox: Path, batch: str, message: str | None,
            paths=None):
    journal = load_journal(inbox)
    need(journal, "No batch journal")
    need(journal.get("batch") == batch, f"Batch mismatch: journal is {journal.get('batch')}")
    if journal.get("status") == "done":
        print(f"Batch {batch} is already complete.")
        return journal

    repo = repo.resolve()
    originals = inbox / "originals"
    branch = journal["branch"]
    remote = "origin"
    need(repo.is_dir(), f"Repository not found: {repo}")
    check = git(repo, "rev-parse", "--git-dir", check=False)
    need(check.returncode == 0, f"Not a Git checkout: {repo}")

    # Fetch first: a retry must never act on a stale remote.
    fetch = git(repo, "fetch", "--prune", "--quiet", check=False)
    if fetch.returncode != 0:
        raise TransientError(f"git fetch failed: {(fetch.stderr or fetch.stdout).strip()}")
    remote_ref = f"{remote}/{branch}"
    remote_tip = current_commit(repo, remote_ref) if ref_exists(repo, remote_ref) else None

    base = journal["base"]
    need(ref_exists(repo, base), f"Journal base revision is missing: {base}")

    # Every snapshotted source must have a receipt before we publish anything.
    # A receipt already present on the shared revision is verified against the
    # retained bytes and does not need to be created again.
    changes = set(changed_paths(repo, base))
    keys = sorted({source["hash"] for source in journal["sources"]})
    receipt_ref = remote_ref if ref_exists(repo, remote_ref) else base
    for key in keys:
        relative = f"records/{key}.json"
        local_receipt_path = repo / relative
        if local_receipt_path.is_file():
            if relative not in changes:
                on_shared = git(repo, "cat-file", "-e",
                                f"{receipt_ref}:{relative}", check=False).returncode == 0
                need(on_shared,
                     f"Receipt {relative} exists locally but is not on the shared revision "
                     "and is not part of this batch")
        else:
            on_shared = git(repo, "cat-file", "-e",
                            f"{receipt_ref}:{relative}", check=False).returncode == 0
            need(on_shared, f"Missing receipt {relative} for snapshotted source {key}")
            verify_remote_receipt(repo, receipt_ref, key, originals)

    # If a commit was already made, keep it; otherwise commit only the paths
    # selected for this batch.  Unrelated work in the checkout is left alone.
    if journal.get("commit"):
        commit = journal["commit"]
        selected = journal.get("paths") or []
        need(git(repo, "cat-file", "-e", f"{commit}^{{commit}}", check=False).returncode == 0,
             f"Journal commit is missing: {commit}")
        need(git(repo, "merge-base", "--is-ancestor", commit, "HEAD", check=False).returncode == 0,
             "Journal commit is not on the current branch")
        need(current_commit(repo) == commit,
             "Unexpected commits after the journal commit; resolve the batch manually")
    else:
        if paths is not None:
            selected = normalize_selected(repo, paths)
            bad = [path for path in selected if not allowed_intake_path(path)]
            if bad:
                raise InboxError("Refusing selected paths outside the intake whitelist: "
                                 + ", ".join(bad))
            if selected:
                print("Staging selected intake paths: " + ", ".join(selected))
                stage_exact(repo, selected)
        else:
            selected = staged_paths(repo)
        bad = [path for path in selected if not allowed_intake_path(path)]
        if bad:
            raise InboxError("Refusing selected paths outside the intake whitelist: "
                             + ", ".join(bad))
        staged = staged_paths(repo)
        if set(staged) != set(selected):
            extra = sorted(set(staged) - set(selected))
            missing = sorted(set(selected) - set(staged))
            raise InboxError(
                "Staged paths do not match the selected batch"
                + (f"; extra: {extra}" if extra else "")
                + (f"; missing: {missing}" if missing else "")
            )
        absent = sorted(set(selected) - set(changes))
        if absent:
            raise InboxError("Selected paths have no changes: " + ", ".join(absent))
        if selected:
            run_checker(repo, originals, base, selected, fetch=False)
            commit_message = message.strip() if message and message.strip() else "process inbox batch"
            if not commit_message.startswith("notes:"):
                commit_message = "notes: " + commit_message
            git(repo, "commit", "-m", commit_message)
            commit = current_commit(repo)
        else:
            need(all(source.get("already_imported") for source in journal["sources"]),
                 "No paths selected; pass --paths or stage the organized files for this batch")
            commit = None
            commit_message = ""

        journal["commit"] = commit
        journal["paths"] = selected
        journal["status"] = "publishing"
        journal["message"] = commit_message if commit else ""
        save_journal(inbox, journal)

    # Reconcile if the remote advanced.  Rebase is non-destructive; conflicts
    # leave the batch pending and are never forced.  A lost push response is
    # recognized first: if the remote already contains our commit, do not
    # create a second one.
    if (remote_tip and commit and remote_tip != base
            and not remote_contains(repo, remote_ref, commit)):
        rebase = git(repo, "rebase", remote_ref, check=False)
        if rebase.returncode != 0:
            git(repo, "rebase", "--abort", check=False)
            raise InboxError(
                "Remote advanced and the content changes conflict; batch remains pending")
        commit = current_commit(repo)
        journal["commit"] = commit
        journal["base"] = remote_tip
        save_journal(inbox, journal)
        # Recheck the rebased content against the new base.
        expected = changed_paths(repo, remote_tip)
        bad = [path for path in expected if not allowed_intake_path(path)]
        if bad:
            raise InboxError("Refusing post-rebase changes outside the whitelist: "
                             + ", ".join(bad))
        run_checker(repo, originals, remote_tip, expected=None, fetch=False)
        base = remote_tip
        remote_tip = current_commit(repo, remote_ref)

    # Push, with one retry after a non-forced reconcile.
    for attempt in range(2):
        if commit:
            push = git(repo, "push", remote, f"HEAD:refs/heads/{branch}", check=False)
            if push.returncode != 0:
                fetch2 = git(repo, "fetch", "--prune", "--quiet", check=False)
                if fetch2.returncode != 0:
                    raise TransientError("Push failed and fetch failed; batch remains pending")
                if remote_contains(repo, remote_ref, commit) or remote_has_receipts(
                        repo, remote_ref, journal):
                    break
                if attempt == 0 and ref_exists(repo, remote_ref):
                    rebase = git(repo, "rebase", remote_ref, check=False)
                    if rebase.returncode != 0:
                        git(repo, "rebase", "--abort", check=False)
                        raise InboxError(
                            "Push rejected and rebase conflicted; batch remains pending")
                    commit = current_commit(repo)
                    journal["commit"] = commit
                    journal["base"] = current_commit(repo, remote_ref)
                    save_journal(inbox, journal)
                    expected = changed_paths(repo, journal["base"])
                    run_checker(repo, originals, journal["base"], expected=None, fetch=False)
                    continue
                raise TransientError("Push failed; batch remains pending")
            if os.environ.get("POSTPLATONISM_TEST_LOST_PUSH_RESPONSE") == "1":
                raise TransientError("Simulated lost push response after server acceptance")
            break
        else:
            need(remote_tip, "No local commit and no remote branch to verify")
            break

    # Verify the fetched remote state, not the push response.
    fetch = git(repo, "fetch", "--prune", "--quiet", check=False)
    if fetch.returncode != 0:
        raise TransientError("Could not fetch to verify the published batch")
    need(ref_exists(repo, remote_ref), "Remote branch is missing after publish")
    remote_tip = current_commit(repo, remote_ref)
    if commit:
        need(git(repo, "merge-base", "--is-ancestor", commit, remote_ref, check=False).returncode == 0,
             "Published commit is not on the remote branch")

    keys = sorted({source["hash"] for source in journal["sources"]})
    for key in keys:
        local = local_receipt(repo, key)
        if local:
            remote_bytes = git_bytes(repo, "show", f"{remote_ref}:records/{key}.json")
            need(local.read_bytes() == remote_bytes,
                 f"Remote receipt differs: records/{key}.json")
        verify_remote_receipt(repo, remote_ref, key, originals)

    # Also compare the files our commit touched, when we have a commit.
    if commit:
        for path in journal.get("paths", []):
            local_path = repo / path
            if local_path.exists():
                remote_bytes = git_bytes(repo, "show", f"{remote_ref}:{path}")
                need(local_path.read_bytes() == remote_bytes,
                     f"Remote file differs from published content: {path}")

    journal["status"] = "finalizing"
    journal["remote_tip"] = remote_tip
    journal["commit"] = commit
    save_journal(inbox, journal)
    finalize(inbox, journal)
    return journal


def remote_contains(repo: Path, remote_ref: str, commit: str):
    if not ref_exists(repo, remote_ref):
        return False
    return git(repo, "merge-base", "--is-ancestor", commit, remote_ref, check=False).returncode == 0


def remote_has_receipts(repo: Path, remote_ref: str, journal):
    if not ref_exists(repo, remote_ref):
        return False
    for key in sorted({source["hash"] for source in journal["sources"]}):
        result = git(repo, "cat-file", "-e", f"{remote_ref}:records/{key}.json", check=False)
        if result.returncode != 0:
            return False
    return True


def unique_restore_name(incoming: Path, name: str):
    candidate = incoming / name
    if not candidate.exists():
        return candidate
    suffix = Path(name).suffix
    stem = Path(name).stem
    stamp = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    for number in range(1, 1000):
        candidate = incoming / f"{stem}.changed-{stamp}-{number}{suffix}"
        if not candidate.exists():
            return candidate
    raise InboxError(f"Could not find a free restore name for {name}")


def finalize(inbox: Path, journal):
    incoming = inbox / "incoming"
    holding_root = inbox / "batches" / journal["batch"] / "holding"
    holding_root.mkdir(parents=True, exist_ok=True)

    for source in journal["sources"]:
        if source.get("finalized"):
            continue
        name = source["name"]
        incoming_path = Path(source["incoming"])
        holding = Path(source["holding"]) if source.get("holding") else None

        # A previous attempt may have moved the file already.
        if holding is None or not holding.exists():
            if not incoming_path.exists():
                source["outcome"] = "missing"
                save_journal(inbox, journal)
                continue
            holding = holding_root / f"{source['hash'][:8]}-{safe_filename(name)}"
            if holding.exists():
                holding = holding_root / f"{source['hash'][:8]}-{os.getpid()}-{safe_filename(name)}"
            source["holding"] = str(holding)
            save_journal(inbox, journal)
            try:
                os.replace(incoming_path, holding)
            except PermissionError:
                source["outcome"] = "locked"
                source["holding"] = None
                save_journal(inbox, journal)
                continue
            except OSError as exc:
                raise InboxError(f"Could not move {name} to holding: {exc}") from exc

        try:
            held_bytes = holding.read_bytes()
        except OSError as exc:
            raise InboxError(f"Could not read holding file {holding}: {exc}") from exc
        held_hash = content_id(held_bytes)
        if held_hash == source["hash"]:
            retained = Path(source["retained"])
            need(retained.is_file() and content_id(retained.read_bytes()) == source["hash"],
                 f"Retained original missing or changed for {name}")
            # The exact retained copy exists; disposal is only of a verified
            # duplicate of it.
            try:
                holding.unlink()
            except OSError as exc:
                raise InboxError(f"Could not remove verified holding duplicate: {exc}") from exc
            source["finalized"] = True
            source["outcome"] = "published"
            source["holding"] = None
            save_journal(inbox, journal)
        else:
            # The input changed after snapshot.  Put those newer bytes back for
            # a later batch, never overwriting a newer arrival.
            destination = unique_restore_name(incoming, name)
            try:
                os.replace(holding, destination)
            except OSError as exc:
                raise InboxError(f"Could not restore changed input {name}: {exc}") from exc
            source["outcome"] = "changed-since-snapshot"
            source["finalized"] = False
            source["holding"] = None
            source["restored_as"] = destination.name
            save_journal(inbox, journal)

    journal["status"] = "done"
    journal["finished"] = now_iso()
    save_journal(inbox, journal)


# ---------------------------------------------------------------------------
# Recovery and status

def recover(repo: Path | None, inbox: Path):
    journal = load_journal(inbox)
    need(journal, "No batch journal to recover")
    if journal["status"] == "done":
        print(f"Batch {journal['batch']} is already complete.")
        return journal
    if journal["status"] == "editing":
        print("Batch is still being edited; finish and publish it, or inspect it manually.")
        return journal
    repo = (repo or Path(journal["repo"])).resolve()
    # Reuse publish's remote verification path without creating a new commit.
    return publish(repo, inbox, journal["batch"], journal.get("message") or None)


def status(inbox: Path):
    journal = load_journal(inbox)
    if not journal:
        print("No batch journal.")
        return
    print(f"Batch:   {journal['batch']}")
    print(f"Status:  {journal['status']}")
    print(f"Base:    {journal.get('base')}")
    print(f"Commit:  {journal.get('commit')}")
    print(f"Remote:  {journal.get('remote_tip')}")
    print("Sources:")
    for source in journal.get("sources", []):
        print(f"  {source['hash'][:12]}  {source['name']}  "
              f"outcome={source.get('outcome')} finalized={source.get('finalized')}")
    if journal.get("issues"):
        print("Issues:")
        for issue in journal["issues"]:
            print(f"  {issue['name']}: {issue['reason']}")


# ---------------------------------------------------------------------------
# CLI

def parser():
    p = argparse.ArgumentParser(description="Postplatonism inbox workflow")
    sub = p.add_subparsers(dest="command", required=True)

    begin = sub.add_parser("begin", help="snapshot the inbox and create a batch journal")
    begin.add_argument("--repo", required=True)
    begin.add_argument("--inbox", required=True)
    begin.add_argument("--branch", default="main")

    pub = sub.add_parser("publish", help="check, commit, push, verify and finalize a batch")
    pub.add_argument("--repo", required=True)
    pub.add_argument("--inbox", required=True)
    pub.add_argument("--batch", required=True)
    pub.add_argument("--message", default=None)
    pub.add_argument("--paths", action="append", default=None,
                     help="exact repository path to publish; repeat for each path")

    rec = sub.add_parser("recover", help="finish or verify an interrupted batch")
    rec.add_argument("--repo", default=None)
    rec.add_argument("--inbox", required=True)

    stat = sub.add_parser("status", help="show the current batch journal")
    stat.add_argument("--inbox", required=True)
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    inbox = Path(args.inbox).resolve()
    try:
        inbox.mkdir(parents=True, exist_ok=True)
        with WriterLock(inbox):
            if args.command == "begin":
                existing = load_journal(inbox)
                if existing and existing.get("status") != "done":
                    raise InboxError(
                        f"Unfinished batch {existing['batch']} is in the journal; "
                        "recover or finish it first")
                journal = snapshot_inputs(inbox, Path(args.repo).resolve(), args.branch)
                print(f"Batch {journal['batch']} snapshotted at base {journal['base'][:12]}")
                print(f"Sources: {len(journal['sources'])}")
                for source in journal["sources"]:
                    print(f"  {source['hash']}  {source['name']}  -> {source['snapshot']}")
                if journal["unsupported"]:
                    print("Unsupported (left for a later run): " + ", ".join(journal["unsupported"]))
                if journal["issues"]:
                    for issue in journal["issues"]:
                        print(f"Left in incoming: {issue['name']}: {issue['reason']}")
            elif args.command == "publish":
                journal = publish(Path(args.repo).resolve(), inbox, args.batch,
                                  args.message, args.paths)
                print(f"Batch {journal['batch']} complete at remote {journal.get('remote_tip')}")
            elif args.command == "recover":
                journal = recover(Path(args.repo) if args.repo else None, inbox)
                print(f"Batch {journal['batch']} status: {journal['status']}")
            elif args.command == "status":
                status(inbox)
    except TransientError as exc:
        print(f"pending: {exc}", file=sys.stderr)
        return 2
    except (InboxError, OSError, ValueError) as exc:
        print(f"inbox failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
