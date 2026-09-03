# mygit
===========

[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/sinfallas/mygit)
[![GitHub license](https://sinfallas.files.wordpress.com/2016/02/gpl.png)](https://github.com/sinfallas/mygit/blob/master/LICENSE)

Script en Bash diseñado para automatizar y simplificar tareas comunes en Git. Permite gestionar confirmaciones (*commits*), subidas, firmas GPG, limpieza de bloqueos y múltiples entornos de trabajo (*worktrees*) tanto en un repositorio individual como iterando en lotes sobre múltiples subdirectorios.

## Instalación y Configuración Inicial

Si necesitas instalar las dependencias requeridas (Git, GnuPG, SSH) en un sistema Debian/Ubuntu, puedes ejecutar el script con privilegios de superusuario:

```bash
sudo ./mygit instalar
```

Para configurar tus credenciales globales de Git de forma rápida:

```bash
./mygit config Nombre Apellido mi@correo.com
```

## Uso

```bash
./mygit [opción] [argumentos]
```

### Operaciones Básicas
Ideal para el flujo de trabajo diario y despliegues rápidos.

| Comando | Argumentos | Descripción |
| :--- | :--- | :--- |
| **`up`** | `[msj]` | Agrega cambios, hace commit (mensaje opcional) y push. |
| **`up-all`** | `[msj]` | Ejecuta `up` iterando de forma segura en todos los subdirectorios. |
| **`change`** | | Genera un historial gráfico (`changelog`), hace commit y push. |
| **`change-all`** | | Genera el changelog para todos los subdirectorios. |
| **`refresh`** | | Descarga cambios, limpia ramas obsoletas y hace un rebase automático protegiendo cambios no guardados. |
| **`refresh-all`** | | Ejecuta el refresco en todos los subdirectorios. |

### Operaciones Firmadas (GPG)
Para entornos que requieren verificación criptográfica estricta de los commits.

| Comando | Argumentos | Descripción |
| :--- | :--- | :--- |
| **`sconfig`** | `<ID>` | Configura globalmente la llave GPG para firmar los commits. |
| **`sup`** | `[msj]` | Equivalente a `up`, pero firmando el commit con GPG (`-S`). |
| **`sup-all`** | `[msj]` | Equivalente a `up-all`, pero con commits firmados. |
| **`schange`** | | Equivalente a `change`, pero con commit firmado. |
| **`schange-all`**| | Equivalente a `change-all`, pero con commits firmados. |

### Gestión de Worktrees (Entornos Paralelos)
Permite trabajar en múltiples ramas de un mismo proyecto de forma simultánea en carpetas separadas, compartiendo el mismo historial sin necesidad de clonar el repositorio desde cero.

| Comando | Argumentos | Descripción |
| :--- | :--- | :--- |
| **`wt-add`** | `<ruta> <rama>` | Crea un nuevo entorno de trabajo en la ruta indicada y extrae la rama especificada. |
| **`wt-list`** | | Muestra todos los entornos de trabajo vinculados al repositorio actual. |
| **`wt-rm`** | `<ruta>` | Elimina un entorno de trabajo de forma segura. |

### Mantenimiento y Utilidades
Herramientas para resolver bloqueos de índice y deshacer cambios locales.

| Comando | Argumentos | Descripción |
| :--- | :--- | :--- |
| **`reset-soft`**| | Retrocede un commit en el historial, pero conserva los archivos modificados en el disco. |
| **`reset-hard`**| | Retrocede un commit y **elimina** permanentemente los archivos modificados. |
| **`unlock`** | | Elimina archivos `.lock` huérfanos/atascados y sincroniza la rama con el remoto. |
| **`unlock-all`**| | Ejecuta el desbloqueo iterando en todos los subdirectorios. |
