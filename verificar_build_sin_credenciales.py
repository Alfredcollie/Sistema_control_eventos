# -*- coding: utf-8 -*-
"""Verifica que el build distribuible de Eventos no contenga credenciales."""
from __future__ import annotations

import json
import os
import sys

from preparar_config_local_build import es_campo_sensible


def _claves_sensibles(datos, prefijo=""):
    """Recorre dicts/listas y devuelve las rutas de campos sensibles."""
    encontradas = []
    if isinstance(datos, dict):
        for clave, valor in datos.items():
            ruta = prefijo + str(clave)
            if es_campo_sensible(clave):
                encontradas.append(ruta)
            else:
                encontradas.extend(_claves_sensibles(valor, ruta + "."))
    elif isinstance(datos, list):
        for indice, item in enumerate(datos):
            encontradas.extend(_claves_sensibles(item, "%s[%d]." % (prefijo, indice)))
    return encontradas


def main():
    raiz = sys.argv[1] if len(sys.argv) > 1 else os.path.join("dist", "ControlEventos")
    no_permitidos = {
        "config_db.json", "config_licencia.json", "github_token.txt",
        ".github_token", ".env", "id_rsa", "id_ed25519",
    }
    encontrados = []
    configs_con_sensibles = []
    for base, _dirs, archivos in os.walk(raiz):
        for nombre in archivos:
            ruta = os.path.join(base, nombre)
            es_env = nombre == ".env" or nombre.startswith(".env.")
            es_llave_privada = (nombre.lower().endswith(".pem")
                                and "private" in nombre.lower())
            if nombre in no_permitidos or es_env or es_llave_privada:
                encontrados.append(ruta)
            if "config_local" in nombre and nombre.endswith(".json"):
                try:
                    with open(ruta, "r", encoding="utf-8-sig") as fh:
                        cfg = json.load(fh)
                except Exception as e:
                    configs_con_sensibles.append("%s (ilegible: %s)" % (ruta, e))
                    continue
                sensibles = _claves_sensibles(cfg)
                if sensibles:
                    configs_con_sensibles.append(
                        "%s -> %s" % (ruta, ", ".join(sensibles)))
    if encontrados:
        print("ERROR: el build contiene archivos de credenciales:", encontrados)
        raise SystemExit(1)
    if configs_con_sensibles:
        print("ERROR: config_local.json contiene campos sensibles:",
              configs_con_sensibles)
        raise SystemExit(1)
    print("BUILD_SIN_CREDENCIALES_OK", raiz)


if __name__ == "__main__":
    main()
