"""Offline recovery of device-bound Studio workspaces."""

import argparse
import base64
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tempfile
from collections import defaultdict
from contextlib import closing
from pathlib import Path


BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
ADMIN_PREFIX = "admin_"
DEVICE_PREFIX = "device_"
USER_PREFIX = "user_"
SIDECARS = ("-wal", "-shm", "-journal")
SQLITE_HEADER = b"SQLite format 3\0"
MAX_CLAIM_BYTES = 16_384
MAX_INFERENCE_COMPARISONS = 150_000


def encode58(value):
    number = int.from_bytes(value, "big")
    suffix = ""
    while number:
        number, digit = divmod(number, 58)
        suffix = BASE58[digit] + suffix
    return "1" * (len(value) - len(value.lstrip(b"\0"))) + suffix


def decode58(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 29:
        return b""
    number = 0
    for digit in value:
        index = BASE58.find(digit)
        if index < 0:
            return b""
        number = 58 * number + index
    raw = b"\0" * (len(value) - len(value.lstrip("1"))) + number.to_bytes(
        (number.bit_length() + 7) // 8, "big"
    )
    return raw if len(raw) == 21 else b""


def valid_did(value):
    raw = decode58(value)
    return bool(raw and raw[-1:] == hashlib.sha256(raw[:-1]).digest()[:1])


def xor_names(left, right):
    left, right = decode58(left), decode58(right)
    if not (left and right):
        raise ValueError("Invalid workspace identifier")
    return encode58(bytes(a ^ b for a, b in zip(left, right)))


def workspace_name(device, owner, admin=""):
    return (ADMIN_PREFIX if owner == admin else "") + xor_names(device, owner)


def _identifier(name):
    return name.removeprefix(ADMIN_PREFIX)


def _kind(path):
    try:
        meta = path.lstat()
    except FileNotFoundError:
        return "missing"
    if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & 0x400:
        return "link"
    if stat.S_ISDIR(meta.st_mode):
        return "dir"
    if stat.S_ISREG(meta.st_mode):
        return "file"
    return "special"


def _public_claim(path, prefix):
    # Check the public claim's signature and compute the DID the same way as simpleai_base.
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    def key(value):
        return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)

    did = path.stem.removeprefix(prefix)
    if not valid_did(did) or _kind(path) != "file":
        return ""
    try:
        with path.open("rb") as source:
            data = source.read(MAX_CLAIM_BYTES + 1)
        if len(data) > MAX_CLAIM_BYTES:
            return ""
        claim = json.loads(data)
        fields = ("nickname", "verify_key", "cert_verify_key", "crypt_key", "fingerprint", "timestamp")
        if not isinstance(claim, dict) or not all(isinstance(claim[k], str) for k in fields[:-1]):
            return ""
        if type(claim.get("timestamp")) is not int or not 0 <= claim["timestamp"] < 2**64:
            return ""
        text = ",".join(f"{k}:{claim[k]}" for k in fields).encode("utf-8")
        digest = hashlib.new("ripemd160", hashlib.sha256(text).digest()).digest()
        if encode58(digest + hashlib.sha256(digest).digest()[:1]) != did:
            return ""
        Ed25519PublicKey.from_public_bytes(key(claim["verify_key"])).verify(key(claim["signature"]), text)
        return did
    except (OSError, ValueError, TypeError, KeyError, InvalidSignature):
        return ""


def _claims(roots):
    devices, users = set(), set()
    for root in roots:
        if _kind(root) != "dir":
            continue
        for path in root.iterdir():
            if path.suffix != ".did":
                continue
            if path.name.startswith(DEVICE_PREFIX):
                did = _public_claim(path, DEVICE_PREFIX)
                if did:
                    devices.add(did)
            elif path.name.startswith(USER_PREFIX):
                did = _public_claim(path, USER_PREFIX)
                if did:
                    users.add(did)
    return devices, users


def _workspaces(root):
    return {p.name for p in root.iterdir() if decode58(_identifier(p.name)) and _kind(p) == "dir"}


def _suggest_devices(names, current, admin):
    """Suggest a device when several independent old/current user directory pairs imply it."""
    old, live = [], []
    for name in names:
        if name.startswith(ADMIN_PREFIX):
            continue
        owner = xor_names(name, current)
        if valid_did(owner):
            if owner != admin:
                live.append(owner)
        else:
            old.append(name)
    if len(live) < 3 or len(old) < 3 or len(old) * len(live) > MAX_INFERENCE_COMPARISONS:
        return []
    counts = defaultdict(int)
    for folder in old:
        for owner in live:
            device = xor_names(folder, owner)
            if valid_did(device):
                counts[device] += 1
    return [
        {"device": device, "existing_user_pairs": count}
        for device, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        if count >= 3
    ]


def discover(root, current, admin, devices=(), users=(), *, selected="", anchor=None, restore_former_admin=False):
    """Build a deterministic plan; a checksum alone never establishes an owner's identity."""
    if not valid_did(current) or (admin and not valid_did(admin)):
        raise ValueError("Invalid current device or administrator DID")
    names = _workspaces(root)
    known = {did for did in users if valid_did(did)}
    if admin:
        known.add(admin)
    devices = {did for did in devices if valid_did(did) and did != current}
    if anchor:
        name, owner = anchor
        if name not in names or not name.startswith(ADMIN_PREFIX) or not valid_did(owner):
            raise ValueError("The old administrator directory and account DID must be valid")
        anchored = xor_names(_identifier(name), owner)
        if anchored == current or not valid_did(anchored) or (selected and selected != anchored):
            raise ValueError("The supplied administrator pair does not identify the selected old device")
        selected = anchored
        known.add(owner)
    if restore_former_admin and (not anchor or not admin or owner == admin):
        raise ValueError("Restoring a former administrator requires the verified old administrator pair and a current administrator")
    if selected and (not valid_did(selected) or selected == current):
        raise ValueError("The old device DID must differ from the current device")

    current_targets = {workspace_name(current, did, admin): did for did in known}
    candidates = []
    for device in sorted(devices | ({selected} if selected else set())):
        old_admin = bool(admin and workspace_name(device, admin, admin) in names)
        # A known ordinary user counts only when the prospective source is not a known live workspace.
        known_matches = sum(
            workspace_name(device, did) in names and workspace_name(device, did) not in current_targets
            for did in known - {admin}
        )
        candidates.append({"device": device, "admin_match": old_admin, "known_user_matches": known_matches})
    if not selected:
        supported = [c["device"] for c in candidates if c["admin_match"] or c["known_user_matches"] >= 2]
        if len(supported) == 1:
            selected = supported[0]
    suggestions = _suggest_devices(names, current, admin) if not selected else []
    selection_evidence = ""
    if selected:
        selection_evidence = "operator_verified" if anchor or selected not in devices else "device_claim"
    elif len(suggestions) == 1 and not any(c["admin_match"] or c["known_user_matches"] >= 2 for c in candidates):
        selected = suggestions[0]["device"]
        selection_evidence = "matching_user_folders"

    pairs, pending = [], []
    if selected:
        by_target = defaultdict(list)
        for name in sorted(names - current_targets.keys()):
            owner = xor_names(_identifier(name), selected)
            if not valid_did(owner):
                continue
            target = workspace_name(current, owner, admin)
            old_admin = name.startswith(ADMIN_PREFIX)
            verified_transfer = bool(restore_former_admin and (name, owner) == anchor)
            if verified_transfer:
                target = workspace_name(current, admin, admin)
            live_owner = xor_names(_identifier(name), current)
            could_be_current = valid_did(live_owner) and workspace_name(current, live_owner, admin) == name
            alternative = any(
                valid_did(other_owner := xor_names(_identifier(name), other))
                and (other_owner in known or workspace_name(current, other_owner, admin) in names)
                for other in devices - {selected}
            )
            if could_be_current:
                pending.append({"source": name, "reason": "could_be_current_workspace"})
            elif owner not in known and (target not in names or old_admin):
                pending.append({"source": name, "reason": "owner_unverified"})
            elif alternative:
                pending.append({"source": name, "reason": "multiple_device_matches"})
            elif old_admin and owner != admin and not verified_transfer:
                # Do not give a new administrator another account's private workspace.
                pending.append({"source": name, "reason": "former_administrator"})
            else:
                by_target[os.path.normcase(target)].append((name, target, owner, verified_transfer))
        for _, sources in sorted(by_target.items()):
            if len(sources) != 1:
                pending.extend({"source": name, "reason": "multiple_sources"} for name, *_ in sources)
                continue
            name, target, owner, verified_transfer = sources[0]
            if os.path.normcase(target) != os.path.normcase(name) and _kind(root / target) in {"dir", "missing"}:
                pairs.append({
                    "source": name, "target": target,
                    "account_did": admin if verified_transfer else owner,
                    "evidence": (
                        "administrator_transfer" if verified_transfer else
                        "known_account" if owner in known else "matching_current_folder"
                    ),
                })
            else:
                pending.append({"source": name, "reason": "target_unavailable"})
        # No directory may be both the source and destination of this batch.
        targets = {os.path.normcase(i["target"]) for i in pairs}
        sources = {os.path.normcase(i["source"]) for i in pairs}
        safe = []
        for pair in pairs:
            if os.path.normcase(pair["source"]) in targets or os.path.normcase(pair["target"]) in sources:
                pending.append({"source": pair["source"], "reason": "overlapping_workspaces"})
            else:
                safe.append(pair)
        pairs = safe
    # Include unrelated or older folders without treating any as a recovery source.
    occupied = set(current_targets) | {i["target"] for i in pairs}
    examined = {i["source"] for i in pairs + pending}
    for name in sorted(names - occupied - examined):
        did = xor_names(_identifier(name), current)
        if not valid_did(did) or workspace_name(current, did, admin) != name:
            pending.append({"source": name, "reason": "device_or_owner_unverified"})
    plan = {"old_device": selected, "selection_evidence": selection_evidence,
            "candidates": candidates, "suggested_devices": suggestions,
            "migrations": pairs, "pending": pending}
    plan["plan_id"] = hashlib.sha256(json.dumps(
        [os.fspath(root), current, admin, plan], sort_keys=True
    ).encode("utf-8")).hexdigest()[:20]
    return plan


def _insert_file(staged, target):
    # Publish a fully written file and fail if anything has appeared at the destination.
    if os.name == "nt":
        staged.rename(target)
    else:
        os.link(staged, target)


def _copy_file(source, target):
    with source.open("rb") as stream:
        sqlite = stream.read(len(SQLITE_HEADER)) == SQLITE_HEADER
    sidecars = [(suffix, source.with_name(source.name + suffix)) for suffix in SIDECARS]
    if sqlite and any(_kind(target.with_name(target.name + suffix)) != "missing" for suffix in SIDECARS):
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(prefix=".workspace-copy-", dir=target.parent) as scratch:
        temp = Path(scratch)
        snapshot = temp / "output"
        if sqlite and any(_kind(path) != "missing" for _, path in sidecars):
            # Work on a private copy to include committed WAL data without opening or changing the original.
            db_copy = temp / "input"
            shutil.copyfile(source, db_copy)
            for suffix, path in sidecars:
                kind = _kind(path)
                if kind == "file" and suffix != "-shm":
                    shutil.copyfile(path, db_copy.with_name(db_copy.name + suffix))
                elif kind not in {"file", "missing"}:
                    raise ValueError("Unsafe database companion file")
            with closing(sqlite3.connect(db_copy, timeout=2)) as old, closing(sqlite3.connect(snapshot, timeout=2)) as new:
                old.backup(new)
            shutil.copystat(source, snapshot)
        else:
            shutil.copy2(source, snapshot)
        _insert_file(snapshot, target)


def _same_contents(source, target):
    if source.stat().st_size != target.stat().st_size:
        return False
    with source.open("rb") as left, target.open("rb") as right:
        while chunk := left.read(1024 * 1024):
            if chunk != right.read(len(chunk)):
                return False
    return True


def _copy_tree(source, target, result, relative=Path()):
    if _kind(source) != "dir" or _kind(target) not in {"missing", "dir"}:
        result["conflicts"].append(relative.as_posix())
        return
    target.mkdir(mode=0o700, exist_ok=True)
    for entry in sorted(source.iterdir()):
        name = entry.name
        path = relative / name
        dest = target / name
        kind = _kind(entry)
        if name.startswith(".workspace-copy-"):
            continue
        if name.endswith(SIDECARS):
            # Companions are handled with their main DB; never copy a standalone WAL into a live path.
            continue
        dest_kind = _kind(dest)
        try:
            if kind == "dir" and dest_kind in {"missing", "dir"}:
                _copy_tree(entry, dest, result, path)
            elif kind == "file" and dest_kind == "missing":
                _copy_file(entry, dest)
                result["copied"] += 1
            elif kind == dest_kind == "file" and not any(
                _kind(entry.with_name(name + suffix)) != "missing" for suffix in SIDECARS
            ) and _same_contents(entry, dest):
                result["already_present"] += 1
            else:
                result["conflicts"].append(path.as_posix())
        except FileExistsError:
            result["conflicts"].append(path.as_posix())
        except (OSError, ValueError, sqlite3.Error, RecursionError) as exc:
            result["errors"].append({"path": path.as_posix(), "error": type(exc).__name__})


def apply_plan(root, plan):
    if not plan["migrations"]:
        return []
    lock = root / ".workspace-migration.lock"
    if _kind(lock) not in {"missing", "file"}:
        raise ValueError("Invalid recovery lock")
    # Keep the lock file: the operating system unlocks it if the process exits during a copy.
    with lock.open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        results = []
        for pair in plan["migrations"]:
            result = {**pair, "copied": 0, "already_present": 0, "conflicts": [], "errors": []}
            try:
                _copy_tree(root / pair["source"], root / pair["target"], result)
            except (OSError, ValueError) as exc:
                result["errors"].append({"path": ".", "error": type(exc).__name__})
            results.append(result)
        return results


def _inputs(token, claim_roots):
    current = token.get_device_did()
    admin = token.get_admin_did() or ""
    devices, users = _claims(claim_roots)
    try:
        records = json.loads(token.get_user_access_list() or "[]")
        users.update(entry["did"] for entry in records if isinstance(entry, dict) and isinstance(entry.get("did"), str))
    except (AttributeError, ValueError, TypeError):
        pass
    return current, admin, devices, users


def _claim_roots(studio_root):
    home = Path.home() / ".simpleai.vip"
    return [home / ".token", home / "token", Path(studio_root) / ".did"]


def startup_notice(root, token, studio_root, logger, language):
    """Read-only discovery. Production migrations run offline on the server."""
    root = Path(root).absolute()
    if not root.is_dir():
        return
    try:
        current = token.get_device_did()
        admin = token.get_admin_did() or ""
        names = _workspaces(root)
        if not valid_did(current):
            return
        if all(
            valid_did(owner := xor_names(_identifier(n), current)) and workspace_name(current, owner, admin) == n
            for n in names
        ):
            return
        plan = discover(root, *_inputs(token, _claim_roots(studio_root)))
    except (OSError, ValueError, TypeError, AttributeError):
        return
    count, pending = len(plan["migrations"]), len(plan["pending"])
    if count or pending:
        logger.warning(
            ("发现 %d 个可恢复的旧工作区，%d 个待核实。停服后可运行 Recover-Workspaces.bat 查看。"
             if language == "cn" else
             "Found %d recoverable workspaces and %d to verify. Stop Studio and run --workspace-recovery guided."),
            count, pending,
        )


def run_cli(studio_root):
    """Called by both real entry scripts before updating or starting Studio."""
    import sys

    if "--workspace-recovery" not in sys.argv[1:]:
        return
    parser = argparse.ArgumentParser(description="Discover and recover old SimpAI Studio workspaces offline.")
    parser.add_argument("--workspace-recovery", choices=("scan", "apply", "guided"), required=True)
    parser.add_argument("--userhome-path", type=Path, help="The server's configured users directory (required for scan/apply).")
    parser.add_argument("--old-claims", type=Path, action="append", default=[], help="Optional directory containing backed up public .did files.")
    parser.add_argument("--old-device-did", default="")
    anchor_options = parser.add_argument_group("Optional verified old administrator pair")
    anchor_options.add_argument("--old-admin-folder")
    owner = anchor_options.add_mutually_exclusive_group()
    owner.add_argument("--old-admin-did")
    owner.add_argument("--same-admin", action="store_true", help="Use the current DID only if the old directory belonged to that same account.")
    anchor_options.add_argument("--restore-former-admin", action="store_true", help="Copy the verified former administrator workspace to the current administrator.")
    parser.add_argument("--recovery-plan", help="Plan ID from scan; required for apply.")
    args = parser.parse_args()
    if args.workspace_recovery == "guided":
        from modules.workspace_recovery_wizard import wizard

        def load_inputs():
            nonlocal token
            if token is None:
                from simpleai_base import simpleai_base
                token = simpleai_base.init_local()
            return _inputs(token, _claim_roots(studio_root))

        token = None
        try:
            sys.exit(wizard(studio_root, load_inputs))
        except (EOFError, KeyboardInterrupt):
            sys.exit(130)
        except (ValueError, OSError, AttributeError) as exc:
            parser.exit(2, f"恢复失败：{exc}\n")
    if args.userhome_path is None:
        parser.error("--userhome-path is required for scan and apply")
    try:
        root = Path(os.path.abspath(args.userhome_path))
        if _kind(root) != "dir" or root.resolve() != root:
            raise ValueError("Use the actual users directory, without aliases or junctions")
        from simpleai_base import simpleai_base
        token = simpleai_base.init_local()
        current, admin, devices, users = _inputs(token, _claim_roots(Path(studio_root)) + args.old_claims)
        anchor = None
        if args.old_admin_folder or args.old_admin_did or args.same_admin:
            name = args.old_admin_folder or ""
            owner_did = admin if args.same_admin else (args.old_admin_did or "")
            if not owner_did and name.startswith(ADMIN_PREFIX) and args.old_device_did:
                owner_did = xor_names(_identifier(name), args.old_device_did)
            anchor = (name, owner_did)
        plan = discover(root, current, admin, devices, users, selected=args.old_device_did, anchor=anchor,
                        restore_former_admin=args.restore_former_admin)
        result = {"current_device": current, "current_admin": admin, **plan}
        if args.workspace_recovery == "apply":
            if args.recovery_plan != plan["plan_id"]:
                raise ValueError("The plan changed or was not approved. Run scan again and supply its plan ID.")
            result["results"] = apply_plan(root, plan)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        sys.exit(int(any(r["errors"] or r["conflicts"] for r in result.get("results", []))))
    except (ValueError, OSError, AttributeError) as exc:
        parser.exit(2, f"Workspace recovery: {exc}\n")
