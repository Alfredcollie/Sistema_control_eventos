# -*- coding: utf-8 -*-
"""Verifica que el build distribuible de Eventos no contenga credenciales."""
from __future__ import annotations

import json
import os
import sys

from preparar_config_local_build import es_campo_sensible


def main():
    raiz = sys.argv[1] if len(sys.argv) > 1 else os.path.join("dist", "ControlEventos")
    no_permitidos = ("config_db.json", "config_licencia.json")
    encontrados = []
    for base, _dirs, archivos in os.walk(raiz):
        for nombre in no_permitidos:
            if nombre in archivos:
                encontrados.append(os.path.join(base, nombre))
    if encontrados:
        print("ERROR: el build contiene archivos de credenciales:", encontrados)
        raise SystemExit(1)
    for base, _dirs, archivos in os.walk(raiz):
        if "config_local.json" not in archivos:
            continue
        ruta = os.path.join(base, "config_local.json")
        with open(ruta, "r", encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
        sensibles = [k for k in cfg if es_campo_sensible(k)]
        if sensibles:
            print("ERROR: config_local.json contiene campos sensibles:", ruta, sensibles)
            raise SystemExit(1)
    print("BUILD_SIN_CREDENCIALES_OK", raiz)


if __name__ == "__main__":
    main()
