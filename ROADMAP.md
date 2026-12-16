# 🗺️ Hoja de Ruta Viva — mygit

> **Política Patrón A (Roadmap Vivo):** conserva únicamente hitos en curso o planificados. Al cerrar un hito al `100%`, resume los cambios orientados al usuario bajo `## [Unreleased]` en [`CHANGELOG.md`](CHANGELOG.md) y retíralo de este archivo (`verify_roadmap_consistency.py --graduate <N> --apply`).

| Hito | Alcance | Prioridad | Estado | Progreso |
| :--- | :--- | :--- | :--- | :--- |
| **Hito 2** | Conectores API adicionales (Bitbucket Cloud y Codeberg/Forgejo) | Media | ⏳ Pendiente | `0%` |
| **Hito 3** | Automatización periódica opcional (`systemd --user` timer) y servidor MCP opt-in | Baja | ⏳ Pendiente | `0%` |

## ⏳ Hito 2: Conectores API adicionales (v2.1)
- [ ] Implementar conector REST `BitbucketProvider` respetando límites de workspace.
- [ ] Implementar conector REST `ForgejoProvider` compatible con Codeberg y Gitea/Forgejo self-hosted.

## ⏳ Hito 3: Automatización y MCP opt-in (v2.2)
- [ ] Subcomando `mygit timer install|status|remove` para timers `systemd --user`.
- [ ] Evaluar modo `mygit mcp --stdio [--read-only]` en stdlib puro si surgen clientes sin shell.
