# 🗺️ Living Roadmap — mygit

> **Living Roadmap Policy (Pattern A):** keep only active or planned milestones here. When a milestone reaches `100%`, summarize user-facing changes under `## [Unreleased]` in [`CHANGELOG.md`](CHANGELOG.md) and graduate it out of this file (`verify_roadmap_consistency.py --graduate <N> --apply`).

| Milestone | Scope | Priority | Status | Progress |
| :--- | :--- | :--- | :--- | :--- |
| **Milestone 2** | Additional REST API connectors (Bitbucket Cloud and Codeberg/Forgejo) | Medium | ⏳ Pending | `0%` |
| **Milestone 3** | Optional periodic automation (`systemd --user` timer) and live sandbox smoke target | Low | 🚧 In Progress | `50%` |

## ⏳ Milestone 2: Additional REST API connectors (v2.1)
- [ ] Implement `BitbucketProvider` REST connector respecting workspace quotas.
- [ ] Implement `ForgejoProvider` REST connector for Codeberg and self-hosted Gitea/Forgejo.

## 🚧 Milestone 3: Periodic automation & live sandbox smoke (v2.2)
- [ ] Add `mygit timer install|status|remove` for local `systemd --user` timers.
- [x] Add opt-in `@pytest.mark.live` smoke test target against a dedicated disposable sandbox repo.
