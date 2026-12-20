#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Offline Cosign v3 detached .cosign.bundle sidecar signer & verifier (M49)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess  # nosec B404
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _common import (  # noqa: E402
    compact_json_dumps,
    redact_secrets,
    reject_duplicate_json_keys,
)

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_CLI_ERROR = 2
EXIT_SKIPPED = 20

COSIGN_BUNDLE_SUFFIX = ".cosign.bundle"
OFFLINE_SIGNING_CONFIG: dict[str, Any] = {
    "mediaType": "application/vnd.dev.sigstore.signingconfig.v0.2+json",
    "rekorTlogConfig": {},
    "tsaConfig": {},
}


class CosignSidecarError(ValueError):
    """Raised on SEC-PATH-01, in-repo private key, or missing cosign binary."""


@dataclass(frozen=True)
class CosignResult:
    """Deterministic structured result for cosign_sidecar sign/verify."""

    status: str
    verified: bool | None
    artifact: str
    bundle: str
    algorithm: str
    artifact_sha256: str
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize outcome into deterministic JSON dict."""
        return {
            "status": self.status,
            "verified": self.verified,
            "artifact": self.artifact,
            "bundle": self.bundle,
            "algorithm": self.algorithm,
            "artifact_sha256": self.artifact_sha256,
            "error": self.error,
        }


def default_bundle_path(artifact: Path) -> Path:
    """Return detached <artifact>.cosign.bundle sidecar path (I1)."""
    return Path(f"{artifact}{COSIGN_BUNDLE_SUFFIX}")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65_536), b""):
            h.update(chunk)
    return f"sha256:{h.hexdigest()}"


def _resolve_cosign_binary(explicit: str | None = None) -> str:
    candidate = explicit or os.environ.get("QA11X_COSIGN_BIN") or "cosign"
    resolved = shutil.which(candidate)
    if not resolved:
        raise CosignSidecarError(
            "QA-COSIGN-NO-BIN: 'cosign' binary not found on PATH. "
            "Run inside pinned sinfallas/base-python-uv:3.15 container."
        )
    return resolved


def _assert_not_symlink(path: Path, label: str) -> None:
    if path.is_symlink():
        raise CosignSidecarError(f"SEC-PATH-01 symlink rejected for {label}: {path}")


def _find_git_root(start: Path) -> Path | None:
    cur = start.resolve()
    if cur.is_file():
        cur = cur.parent
    for parent in (cur, *cur.parents):
        if (parent / ".git").exists():
            return parent
    return None


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def assert_private_key_outside_repo(key_path: Path, workspace: Path | None) -> Path:
    """Fail closed if a private PEM key resides inside workspace or Git worktree."""
    _assert_not_symlink(key_path, "private key")
    if not key_path.is_file():
        raise CosignSidecarError(
            f"QA-COSIGN-KEY-MISSING: private key not found: {key_path}"
        )
    key_real = key_path.resolve()
    if workspace is not None and _is_inside(key_real, workspace):
        raise CosignSidecarError(
            "QA-COSIGN-KEY-IN-REPO: private key inside workspace (SEC-06/SEC-10)."
        )
    git_root = _find_git_root(key_real)
    if git_root is not None:
        raise CosignSidecarError(
            "QA-COSIGN-KEY-IN-REPO: private key inside Git worktree rejected."
        )
    return key_real


def _validate_artifact_and_bundle(
    artifact: Path, bundle: Path | None, workspace: Path | None
) -> tuple[Path, Path]:
    _assert_not_symlink(artifact, "artifact")
    if not artifact.is_file():
        raise CosignSidecarError(f"Artifact file not found: {artifact}")
    art_real = artifact.resolve()
    if workspace is not None and not _is_inside(art_real, workspace):
        raise CosignSidecarError(f"SEC-PATH-01 artifact escapes workspace: {artifact}")
    b_path = bundle if bundle is not None else default_bundle_path(art_real)
    _assert_not_symlink(b_path, "bundle")
    if workspace is not None and not _is_inside(b_path.parent, workspace):
        raise CosignSidecarError(f"SEC-PATH-01 bundle escapes workspace: {b_path}")
    return art_real, b_path


def _cosign_env() -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("COSIGN_PASSWORD", "")
    env.setdefault("HOME", "/tmp")  # nosec B108
    return env


def _extract_bundle_algorithm(bundle_path: Path) -> str:
    raw = bundle_path.read_text(encoding="utf-8")
    doc = json.loads(raw, object_pairs_hook=reject_duplicate_json_keys)
    if not isinstance(doc, dict):
        raise CosignSidecarError("Cosign bundle root must be a JSON object.")
    msg_sig = doc.get("messageSignature")
    digest = msg_sig.get("messageDigest") if isinstance(msg_sig, dict) else None
    algo = digest.get("algorithm") if isinstance(digest, dict) else None
    return str(algo or "SHA2_256")


def sign_artifact_detached(
    artifact: Path,
    key_path: Path,
    *,
    bundle: Path | None = None,
    workspace: Path | None = None,
    cosign_bin: str | None = None,
) -> CosignResult:
    """Sign artifact offline via Cosign v3 emitting detached .cosign.bundle (I1)."""
    art_real, bundle_path = _validate_artifact_and_bundle(artifact, bundle, workspace)
    key_real = assert_private_key_outside_repo(key_path, workspace)
    binary = _resolve_cosign_binary(cosign_bin)
    before_sha = _sha256_file(art_real)
    with tempfile.TemporaryDirectory(prefix="qa11x-cosign-") as tmp_dir:
        tmp = Path(tmp_dir)
        cfg = tmp / "signing_config.json"
        cfg.write_text(json.dumps(OFFLINE_SIGNING_CONFIG), encoding="utf-8")
        tmp_bundle = tmp / "out.cosign.bundle"
        cmd = [
            binary,
            "sign-blob",
            "--yes",
            "--key",
            str(key_real),
            "--signing-config",
            str(cfg),
            "--bundle",
            str(tmp_bundle),
            str(art_real),
        ]
        proc = subprocess.run(  # nosec B603
            cmd, capture_output=True, text=True, check=False, env=_cosign_env()
        )
        if proc.returncode != 0 or not tmp_bundle.is_file():
            err = redact_secrets((proc.stderr or proc.stdout).strip())
            raise CosignSidecarError(f"QA-COSIGN-SIGN-FAIL: {err}")
        payload = tmp_bundle.read_text(encoding="utf-8")
        json.loads(payload, object_pairs_hook=reject_duplicate_json_keys)
        bundle_path.parent.mkdir(parents=True, exist_ok=True)
        fd, stage_name = tempfile.mkstemp(
            prefix=".cosign-", suffix=".tmp", dir=bundle_path.parent
        )
        stage_path = Path(stage_name)
        try:
            os.chmod(stage_path, 0o644)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(stage_path, bundle_path)
            os.chmod(bundle_path, 0o644)
        except Exception:
            stage_path.unlink(missing_ok=True)
            raise
    after_sha = _sha256_file(art_real)
    if before_sha != after_sha:
        raise CosignSidecarError(
            "I1 invariant violation: target artifact mutated during signing."
        )
    algo = _extract_bundle_algorithm(bundle_path)
    return CosignResult(
        status="SIGNED",
        verified=True,
        artifact=str(art_real),
        bundle=str(bundle_path),
        algorithm=algo,
        artifact_sha256=after_sha,
    )


def _handle_missing_bundle(
    art_real: Path, bundle_path: Path, art_sha: str, require_cosign: bool
) -> tuple[int, CosignResult]:
    if require_cosign:
        return (
            EXIT_FAIL,
            CosignResult(
                status="FAILED",
                verified=False,
                artifact=str(art_real),
                bundle=str(bundle_path),
                algorithm="unknown",
                artifact_sha256=art_sha,
                error="QA-COSIGN-MISSING: detached .cosign.bundle sidecar not found.",
            ),
        )
    return (
        EXIT_SKIPPED,
        CosignResult(
            status="SKIPPED",
            verified=None,
            artifact=str(art_real),
            bundle=str(bundle_path),
            algorithm="none",
            artifact_sha256=art_sha,
        ),
    )


def verify_artifact_detached(
    artifact: Path,
    pub_path: Path,
    *,
    bundle: Path | None = None,
    workspace: Path | None = None,
    require_cosign: bool = False,
    cosign_bin: str | None = None,
) -> tuple[int, CosignResult]:
    """Verify detached .cosign.bundle strictly offline (--insecure-ignore-tlog=true)."""
    art_real, bundle_path = _validate_artifact_and_bundle(artifact, bundle, workspace)
    art_sha = _sha256_file(art_real)
    if not bundle_path.exists():
        return _handle_missing_bundle(art_real, bundle_path, art_sha, require_cosign)
    _assert_not_symlink(pub_path, "public key")
    if not pub_path.is_file():
        raise CosignSidecarError(
            f"QA-COSIGN-PUB-MISSING: public key not found: {pub_path}"
        )
    try:
        algo = _extract_bundle_algorithm(bundle_path)
    except (OSError, ValueError, CosignSidecarError) as exc:
        return (
            EXIT_FAIL,
            CosignResult(
                status="FAILED",
                verified=False,
                artifact=str(art_real),
                bundle=str(bundle_path),
                algorithm="unknown",
                artifact_sha256=art_sha,
                error=f"QA-COSIGN-INVALID-BUNDLE: {redact_secrets(str(exc))}",
            ),
        )
    binary = _resolve_cosign_binary(cosign_bin)
    cmd = [
        binary,
        "verify-blob",
        "--key",
        str(pub_path.resolve()),
        "--bundle",
        str(bundle_path.resolve()),
        "--insecure-ignore-tlog=true",
        str(art_real),
    ]
    proc = subprocess.run(  # nosec B603
        cmd, capture_output=True, text=True, check=False, env=_cosign_env()
    )
    if proc.returncode != 0:
        err = redact_secrets((proc.stderr or proc.stdout).strip())
        return (
            EXIT_FAIL,
            CosignResult(
                status="FAILED",
                verified=False,
                artifact=str(art_real),
                bundle=str(bundle_path),
                algorithm=algo,
                artifact_sha256=art_sha,
                error=f"QA-COSIGN-VERIFY-FAIL: {err}",
            ),
        )
    return (
        EXIT_OK,
        CosignResult(
            status="VERIFIED",
            verified=True,
            artifact=str(art_real),
            bundle=str(bundle_path),
            algorithm=algo,
            artifact_sha256=art_sha,
        ),
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline Cosign v3 .cosign.bundle sidecar signer/verifier (M49).",
        epilog=(
            "Examples:\n"
            "  python3 .agents/scripts/cosign_sidecar.py sign "
            "--artifact .agents/artifacts/pr_verdict_attestation.json "
            "--key /tmp/cosign.key --workspace . --json\n"
            "  python3 .agents/scripts/cosign_sidecar.py verify "
            "--artifact .agents/artifacts/pr_verdict_attestation.json "
            "--pub /tmp/cosign.pub --workspace . --json\n\n"
            "Exit codes: 0=OK, 1=VERIFY_FAIL, 2=CLI/KEY/SEC-PATH-01, 20=SKIPPED."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_sign = sub.add_parser(
        "sign", help="Sign artifact offline into detached .cosign.bundle."
    )
    p_sign.add_argument("--artifact", required=True, help="Target artifact file path.")
    p_sign.add_argument(
        "--key", required=True, help="External private PEM key path (outside repo)."
    )
    p_sign.add_argument("--bundle", default=None, help="Optional output bundle path.")
    p_sign.add_argument(
        "--workspace", default=None, help="Optional workspace root for containment."
    )
    p_sign.add_argument(
        "--json", action="store_true", help="Emit deterministic JSON output."
    )

    p_ver = sub.add_parser(
        "verify", help="Verify detached .cosign.bundle strictly offline."
    )
    p_ver.add_argument("--artifact", required=True, help="Target artifact file path.")
    p_ver.add_argument("--pub", required=True, help="Public PEM key path.")
    p_ver.add_argument("--bundle", default=None, help="Optional bundle path.")
    p_ver.add_argument(
        "--workspace", default=None, help="Optional workspace root for containment."
    )
    p_ver.add_argument(
        "--require-cosign",
        action="store_true",
        help="Fail closed (exit 1) if sidecar is absent.",
    )
    p_ver.add_argument(
        "--json", action="store_true", help="Emit deterministic JSON output."
    )
    return parser


def _print_outcome(res: CosignResult, as_json: bool) -> None:
    if as_json:
        print(compact_json_dumps(res.to_dict()))
        return
    if res.status == "SKIPPED":
        print(
            f"⚠️ [SKIPPED] Sin sidecar Cosign para {res.artifact} "
            "(modo compatible sin firma)."
        )
        return
    icon = "✔" if res.verified else "❌"
    print(
        f"{icon} [cosign-sidecar] status={res.status} "
        f"bundle={res.bundle} algo={res.algorithm}"
    )
    if res.error:
        print(f"  - {redact_secrets(res.error)}", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning 0 (ok), 1 (failed), 2 (error), or 20 (skipped)."""
    args = _build_parser().parse_args(argv)
    ws = Path(args.workspace) if args.workspace else None
    bundle = Path(args.bundle) if args.bundle else None
    try:
        if args.command == "sign":
            res = sign_artifact_detached(
                Path(args.artifact), Path(args.key), bundle=bundle, workspace=ws
            )
            _print_outcome(res, bool(args.json))
            return EXIT_OK
        rc, res = verify_artifact_detached(
            Path(args.artifact),
            Path(args.pub),
            bundle=bundle,
            workspace=ws,
            require_cosign=bool(args.require_cosign),
        )
        _print_outcome(res, bool(args.json))
        return rc
    except (CosignSidecarError, OSError, ValueError) as exc:
        msg = redact_secrets(str(exc))
        if args.json:
            print(
                compact_json_dumps(
                    {"status": "ERROR", "exit_code": EXIT_CLI_ERROR, "error": msg}
                )
            )
        else:
            print(f"❌ [cosign-sidecar] {msg}", file=sys.stderr)
        return EXIT_CLI_ERROR


if __name__ == "__main__":  # pragma: no cover  # QA11X-APPROVED-EXCLUSION(CLI)
    raise SystemExit(main())
