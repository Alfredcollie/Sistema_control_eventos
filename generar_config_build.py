# -*- coding: utf-8 -*-
"""
GENERAR_CONFIG_BUILD.PY
Genera el config_local.json final para el empaquetado, inyectando los valores
secretos desde variables de entorno (GitHub Secrets).

Se ejecuta SOLO en el CI (GitHub Actions), justo antes de PyInstaller.
No debe ejecutarse en las máquinas de los usuarios finales.
"""
import json
import os

BASE = "config_local.json"

# clave en config_local.json  ->  variable de entorno (GitHub Secret)
SECRETOS = {
    "supabase_db_user": "SUPABASE_DB_USER",
    "supabase_db_password": "SUPABASE_DB_PASSWORD",
    "supabase_lic_user": "SUPABASE_LIC_USER",
    "supabase_lic_password": "SUPABASE_LIC_PASSWORD",
    "url_api_fe": "NUBEFACT_URL",
    "token_api_fe": "NUBEFACT_TOKEN",
    # 🤖 Lectura de comprobantes con IA (Google Gemini). Es opcional: si el
    #    secreto no existe, el programa usa el OCR del sistema.
    "gemini_api_key": "GEMINI_API_KEY",
}


EJEMPLO = "config_local.ejemplo.json"


def main():
    # Si no existe config_local.json, se parte de la plantilla (o de un config vacío)
    if not os.path.exists(BASE):
        if os.path.exists(EJEMPLO):
            with open(EJEMPLO, "r", encoding="utf-8") as f:
                config = json.load(f)
            print("config_local.json creado desde la plantilla del repositorio")
        else:
            config = {}
            print("AVISO: no hay plantilla; se crea un config vacío")
    else:
        with open(BASE, "r", encoding="utf-8") as f:
            config = json.load(f)

    detalle = []
    for clave, env in SECRETOS.items():
        valor = os.environ.get(env)
        if valor:
            config[clave] = valor
            if "user" in clave:
                detalle.append(f"{clave}=len{len(valor)}:{valor[:3]}...{valor[-3:]}")
            else:
                detalle.append(f"{clave}=len{len(valor)}")

    with open(BASE, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=4)

    print("config_local.json generado. Detalle: " + (", ".join(detalle) if detalle else "(ninguno)"))

    # 🚫 Sin credenciales de licencia la app no puede validar: se corta la compilación
    faltan = [env for env in ("SUPABASE_DB_USER", "SUPABASE_DB_PASSWORD",
                              "SUPABASE_LIC_USER", "SUPABASE_LIC_PASSWORD")
              if not os.environ.get(env)]
    if faltan:
        print("ERROR: faltan secretos en GitHub Actions: " + ", ".join(faltan))
        raise SystemExit(1)
    if not str(config.get("supabase_lic_password") or "").strip():
        print("ERROR: config_local.json quedó sin supabase_lic_password.")
        raise SystemExit(1)
    print("Credenciales de licencia y base incluidas correctamente.")


if __name__ == "__main__":
    main()
