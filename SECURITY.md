# 🔒 Política de Seguridad — mygit

## Versiones Soportadas
| Versión | Soportada |
| :--- | :--- |
| `2.0.x` | ✅ Sí |
| `1.4.x` | ❌ Legado (solo archivo histórico en `master`) |

## Controles Activos (QA-11X / DISA STIG V6R5 / OWASP ASVS 5.0)
- **Higiene de credenciales (`REQ-002`):** tokens de API leídos exclusivamente desde variables de entorno (`token_env`), nunca escritos en `.git/config`, argumentos CLI ni salidas `stdout`/`stderr`/`--json` (redacción automática de patrones sensibles).
- **Permisos y transporte (`REQ-001`, `REQ-002`):** `config.toml` exige permisos `0600`; las APIs exigen `https://` salvo opt-in explícito `allow_insecure_http = true` para laboratorios locales; transporte Git basado en SSH con `BatchMode=yes` en entornos no interactivos.
- **Guardrails pre-commit y modo solo lectura (`REQ-017`):** detección de archivos sensibles (`.env`, `*.pem`, `*.key`, patrones de tokens) y binarios grandes antes de commitear, bloqueo `MYGIT_READ_ONLY=1` y protección de ramas ante `--prune`.
- **Ejecución segura:** cero invocaciones con shell interpretado (`subprocess.run` con listas de argumentos) y QA aislado en contenedores Docker efímeros sin root (`Rule Zero`).

## Reporte de Vulnerabilidades
Reporta vulnerabilidades de forma privada al mantenedor (@sinfallas) antes de abrir incidencias públicas.
