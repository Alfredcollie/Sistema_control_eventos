# -*- coding: utf-8 -*-
"""Busca credenciales accidentally versionadas en los archivos del repositorio.

No muestra los valores encontrados: solo la ruta, la línea y el tipo.
Se ejecuta en local y en el workflow de auditoría de seguridad.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

from preparar_config_local_build import es_campo_sensible

PATRONES = (
    ("github_token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")),
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_\-]{35}")),
    ("sk_key", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("aws_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("postgres_uri_password", re.compile(r"postgres(?:ql)?://[^:@/\s]+:[^@/\s]+@")),
)


def _claves_sensibles_no_vacias(datos, prefijo=""):
    """Rutas de campos sensibles con valor no vacío (para archivos de ejemplo
    o plantillas con las claves en blanco)."""
    encontradas = []
    if isinstance(datos, dict):
        for clave, valor in datos.items():
            ruta = prefijo + str(clave)
            if es_campo_sensible(clave):
                if valor not in ("", None, [], {}):
                    encontradas.append(ruta)
            else:
                encontradas.extend(_claves_sensibles_no_vacias(valor, ruta + "."))
    elif isinstance(datos, list):
        for indice, item in enumerate(datos):
            encontradas.extend(_claves_sensibles_no_vacias(item, "%s[%d]." % (prefijo, indice)))
    return encontradas


def main():
    try:
        crudo = subprocess.check_output(["git", "ls-files", "-z"])
    except Exception as e:
        print("No se pudo leer la lista de archivos versionados:", e)
        return 1
    archivos = [f for f in crudo.decode("utf-8", "replace").split("\0") if f]
    hallazgos = []
    for nombre in archivos:
        try:
            if not os.path.isfile(nombre):
                continue
            with open(nombre, "rb") as fh:
                datos = fh.read()
            if len(datos) > 2_000_000 or b"\x00" in datos[:2048]:
                continue
            texto = datos.decode("utf-8", "replace")
        except Exception:
            continue
        base = os.path.basename(nombre).lower()
        es_ejemplo = "ejemplo" in base or "example" in base or base.startswith(".env.")
        if base.endswith(".json") and not es_ejemplo:
            try:
                contenido = json.loads(texto.lstrip("\ufeff"))
            except Exception:
                contenido = None
            if contenido is not None:
                sensibles = _claves_sensibles_no_vacias(contenido)
                if sensibles:
                    hallazgos.append((nombre, 0, "json:" + ",".join(sensibles)))
        for numero, linea in enumerate(texto.splitlines(), 1):
            for tipo, patron in PATRONES:
                if patron.search(linea):
                    hallazgos.append((nombre, numero, tipo))
    for nombre, linea, tipo in hallazgos:
        print("HALLAZGO %s%s [%s]" % (nombre, (":%d" % linea) if linea else "", tipo))
    if hallazgos:
        print("ERROR: posibles credenciales versionadas (%d). Use variables de "
              "entorno o secretos del repositorio." % len(hallazgos))
        return 1
    print("REPO_SIN_SECRETOS_OK: %d archivos revisados" % len(archivos))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
