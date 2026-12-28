# Control de Eventos — Empaquetado y despliegue (CI/CD)

## 1. Publicar cambios de código SIN compilar

El workflow `.github/workflows/compilar_unificado.yml` **solo** se ejecuta al
subir un tag `v*`/`V*` o al lanzarlo a mano (`workflow_dispatch`). Un `push`
normal a `main` no compila nada.

```bash
git add -A
git commit -m "Seguridad: descripción del cambio"
git push origin main
```

También se puede usar el script local sin pedir versión, tag ni compilación:

```bash
python subir_github.py --no-compilar --no-release --mensaje "Seguridad: descripción"
```

No crees ni subas un tag `v*` si no quieres compilar. Antes de cerrar, revisa en
GitHub → Actions que no apareció una ejecución de compilación nueva.

## 2. Compilación y secretos

- La app instalada ya **no recibe contraseñas** de Supabase, licencias, Gemini
  ni Nubefact. Inicia sesión contra la API segura; la API le entrega un rol de
  PostgreSQL temporal (12 h) que solo existe en memoria.
- La API guarda esas credenciales en las variables de entorno de Render. Las
  variables necesarias son, entre otras: `EVENTOS_DB_HOST`, `EVENTOS_DB_PORT`,
  `EVENTOS_DB_NAME`, `EVENTOS_DB_USER`, `EVENTOS_DB_PASSWORD`,
  `NUBEFACT_URL`, `NUBEFACT_TOKEN`, `GEMINI_API_KEY` y
  `SUPABASE_LIC_DB_PASSWORD`. No deben copiarse al repositorio ni a archivos del
  cliente.
- El paso de build `preparar_config_local_build.py` parte de `CONFIG_LOCAL_JSON`
  (o de `config_local.ejemplo.json`), conserva solo preferencias no sensibles y
  elimina cualquier campo de contraseña, token o clave.
- Antes de subir artifacts, `verificar_build_sin_credenciales.py` falla si
  encuentra `config_db.json`, `config_licencia.json` o campos sensibles dentro
  de `config_local.json`.
- El antiguo `generar_config_build.py` se conserva solo por compatibilidad y
  ahora llama al saneador; ya no inyecta secretos.
- GitHub ya no necesita `SUPABASE_DB_*`, `SUPABASE_LIC_*`, `NUBEFACT_*` ni
  `GEMINI_API_KEY` para construir Eventos.

## 3. Disparadores del workflow

- `push` a `main`/`master`: **no compila**.
- Tag `v*`: compila y publica un Release.
- `workflow_dispatch` manual: permite elegir `plataforma` (`ambos`,
  `solo_windows` o `solo_mac`). Opcionalmente con `tag_name` para publicar
  Release; los builds "solo" no publican Release.
- El job de macOS usa `macos-15` (ARM64) para no depender del alias móvil
  `macos-latest`, que actualmente apunta a macOS 26.
- Un push de fuente en `main` solo actualiza el repositorio; no modifica la API
  de Render ni los instaladores ya distribuidos.

## 4. Qué hace la API de Eventos

- `POST /eventos/escritorio/login/`: valida el usuario con bcrypt, limita
  intentos y crea un rol `eventos_ses_*` con vencimiento. La contraseña real de
  la base ya no viaja al equipo.
- `POST /eventos/escritorio/licencia/verificar/`: consulta la licencia desde el
  servidor.
- `POST /eventos/escritorio/ia/generar/`: intermediario de Gemini.
- `POST /eventos/escritorio/nubefact/emitir/`: reenvía el comprobante a Nubefact
  usando el token del servidor.

## 5. Actualización en equipos que ya tenían Eventos

Los instaladores antiguos llevaban credenciales embebidas. Hay que generar un
**build nuevo** e instalarlo. Las contraseñas antiguas de la base y el login del
rol antiguo ya fueron revocados. Las preferencias del usuario se conservan;
`seguridad_local.py` elimina al actualizar los campos de credenciales antiguos.

## 6. Publicar un Release existente sin recompilar

Usa **Actions → Publicar release existente (solo Release) → Run workflow**.
Necesita tres datos obligatorios:

- `tag_name`: por ejemplo `V1.5.8`; debe ser la misma versión con la que se
  construyeron los artifacts.
- `run_id_windows`: ID de la ejecución que tiene el artifact `windows`.
- `run_id_mac`: ID de la ejecución que tiene el artifact `mac`.

Los dos IDs pueden ser distintos. El flujo descarga ambos artifacts y publica
o actualiza el Release del tag indicado, sin compilar de nuevo.
