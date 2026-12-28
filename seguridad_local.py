# -*- coding: utf-8 -*-
"""Quita credenciales antiguas de la configuración local al actualizar Eventos."""
from __future__ import annotations

import json
import os
import sys

CAMPOS_ANTIGUOS = (
    "supabase_db_user", "supabase_db_password",
    "supabase_lic_user", "supabase_lic_password",
    "gemini_api_key", "ia_gemini_api_key", "ia_qwen_api_key",
    "token_api_fe",
)


def _quitar_campos(ruta: str) -> bool:
    try:
        if not ruta or not os.path.exists(ruta):
            return False
        with open(ruta, "r", encoding="utf-8-sig") as fh:
            datos = json.load(fh)
        if not isinstance(datos, dict):
            return False
        quitados = [k for k in CAMPOS_ANTIGUOS if k in datos]
        if not quitados:
            return False
        for clave in quitados:
            datos.pop(clave, None)
        temporal = ruta + ".limpio.tmp"
        with open(temporal, "w", encoding="utf-8") as fh:
            json.dump(datos, fh, ensure_ascii=False, indent=4)
        os.replace(temporal, ruta)
        return True
    except Exception:
        return False


def _rutas_config_local(base_dir):
    """Mismas ubicaciones que revisa app_paths.cargar_config_local()."""
    rutas = {os.path.join(str(base_dir), "config_local.json"),
             os.path.join(str(base_dir), "_internal", "config_local.json")}
    try:
        carpeta_ejecutable = os.path.dirname(os.path.realpath(sys.executable))
        contenido = os.path.dirname(carpeta_ejecutable)
        for extra in (
            os.path.join(contenido, "Frameworks", "config_local.json"),
            os.path.join(contenido, "Resources", "config_local.json"),
            os.path.join(carpeta_ejecutable, "config_local.json"),
        ):
            rutas.add(extra)
    except Exception:
        pass
    try:
        rutas.add(os.path.join(sys._MEIPASS, "config_local.json"))
        rutas.add(os.path.join(sys._MEIPASS, "_internal", "config_local.json"))
    except Exception:
        pass
    return rutas


def limpiar_credenciales_legadas():
    """Solo en la app compilada; en código fuente no altera archivos."""
    if not getattr(sys, "frozen", False):
        return
    try:
        from app_paths import BASE_DIR, CONFIG_FILE
    except Exception:
        return
    for ruta in _rutas_config_local(BASE_DIR):
        _quitar_campos(ruta)
    _quitar_campos(str(CONFIG_FILE))
