# Semantic Exit Codes

Every `mygit` subcommand returns a deterministic semantic exit code (mirrored in `exit_code` inside `--json` envelopes) so shell scripts and AI agents can branch safely without scraping text.

| Code | Meaning | Recommended Action |
| :---: | :--- | :--- |
| `0` | Success | Proceed to the next step. |
| `1` | Generic or unexpected error | Inspect `errors[]` and surface the root cause; do not blindly retry. |
| `2` | Invalid usage, invalid path, duplicate tag, or insecure `0600` permissions on `config.toml` / `token_file` | Fix flags, paths, or permissions (`chmod 600`); inspect `mygit capabilities --json`. |
| `4` | Authentication, SSH, network, Git timeout (`git_timeout_sec`), or forge API failure | Report sanitized error and `hints[]`; check token sources and SSH via `mygit doctor --json`, or raise `[defaults].git_timeout_sec` in [Configuration (`config.toml`)](../guides/configuration.md) if a long `pre-push` hook exceeded `300s`. |
| `5` | Partial batch failure, `DIVERGED` mirror target, or missing marker in `agent-init --check` | Inspect failing entries in `data` (`results`/`entries`); for `push`, retry with `--retry-failed`; for `DIVERGED`, ask before `--force`. |
| `6` | Blocked by safety guardrail (`MYGIT_READ_ONLY=1`, secret/oversized file, protected branch, or missing `--yes`/`--no-edit` in non-TTY) | **Stop and report to the user.** Never pass `--allow-risky`, `--allow-protected`, `--force`, or `--yes` without explicit authorization. |

## Non-TTY Fail-Fast Behavior

When `stdin` is not attached to a terminal:

- `mygit` automatically injects `GIT_TERMINAL_PROMPT=0` and SSH `-o BatchMode=yes -o ConnectTimeout=15` (unless `GIT_SSH_COMMAND` already sets `BatchMode=yes`) so Git/SSH operations never hang waiting for interactive credentials.
- Confirmation-guarded actions (`reset-hard`, `upgrade`, interactive `release tag` without `--no-edit`/`--notes-file`) abort cleanly in `<= 1s` with exit code `6`.
- Exporting `MYGIT_READ_ONLY=1` (or setting `[safety].read_only = true`) blocks every mutating subcommand with exit code `6`.
