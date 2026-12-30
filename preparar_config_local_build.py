# -*- coding: utf-8 -*-
"""Crea el config_local.json del instalador de Eventos SIN credenciales.

Parte de CONFIG_LOCAL_JSON (si existe) o de config_local.ejemplo.json, conserva
las preferencias no sensibles y elimina toda clave de conexión, licencias, IA,
Nubefact y credenciales de servicios.
"""
from __future__ import annotations

import json
import os
import sys


NOMBRES_SENSIBLES = {
    "gemini_api_key", "ia_gemini_api_key", "ia_qwen_api_key", "qwen_api_key",
    "supabase_db_user", "supabase_db_password",
    "supabase_lic_user", "supabase_lic_password",
    "token_api_fe", "url_api_fe",
    "clave_sol", "client_secret_sire",
    "tel_bot_token", "email_pass", "twi_token",
}
FRAGMENTOS_SENSIBLES = (
    "password", "passwd", "secret", "api_key", "apikey", "token",
    "clave", "credencial", "credential", "private_key", "contrasena",
)


def es_campo_sensible(nombre: str) -> bool:
    normal = str(nombre or "").strip().lower()
    if normal in NOMBRES_SENSIBLES or normal in ("clave_sol", "clave_sire"):
        return True
    return any(fragmento in normal for fragmento in FRAGMENTOS_SENSIBLES)


def quitar_campos_sensibles(datos, prefijo=""):
    """Elimina campos sensibles en cualquier nivel (dicts y listas).

    Devuelve las rutas eliminadas. Se usa para que ni el instalador ni la
    configuración compartida en la base guarden credenciales.
    """
    eliminados = []
    if isinstance(datos, dict):
        for clave in list(datos.keys()):
            valor = datos.get(clave)
            ruta = prefijo + str(clave)
            if es_campo_sensible(clave):
                datos.pop(clave, None)
                eliminados.append(ruta)
            else:
                eliminados.extend(quitar_campos_sensibles(valor, ruta + "."))
    elif isinstance(datos, list):
        for indice, item in enumerate(datos):
            eliminados.extend(quitar_campos_sensibles(item, "%s[%d]." % (prefijo, indice)))
    return eliminados


def cargar_config():
    crudo = os.environ.get("CONFIG_LOCAL_JSON", "")
    if crudo and len(crudo.strip()) > 10:
        try:
            datos = json.loads(crudo.lstrip("\ufeff"))
            if isinstance(datos, dict):
                return datos
        except Exception:
            print("AVISO: CONFIG_LOCAL_JSON no es JSON válido; se usará la plantilla.")
    ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config_local.ejemplo.json")
    try:
        with open(ruta, "r", encoding="utf-8-sig") as fh:
            datos = json.load(fh)
        if isinstance(datos, dict):
            return datos
    except Exception:
        pass
    return {}


def main():
    datos = cargar_config()
    eliminados = quitar_campos_sensibles(datos)
    destino = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.getcwd(), "config_local.json")
    with open(destino, "w", encoding="utf-8") as fh:
        json.dump(datos, fh, ensure_ascii=False, indent=4)
    print("config_local.json saneado:", len(datos), "campos;", len(eliminados),
          "sensibles eliminados:", ", ".join(sorted(eliminados)) or "(ninguno)")


if __name__ == "__main__":
    main()
