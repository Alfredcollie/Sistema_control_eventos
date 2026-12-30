# -*- coding: utf-8 -*-
import tkinter as tk
from tkinter import messagebox
import customtkinter as ctk
import psycopg2
import subprocess
import re
import sys
import os
import uuid
from datetime import datetime

# keyring es opcional: si no está instalado, se usan variables de entorno.
try:
    import keyring
except ImportError:
    keyring = None

# =========================================================
# ⚙️ BASE DE DATOS DE LICENCIAS (SOLO LECTURA)
# Usuario/contraseña NO se hardcodean: se leen del llavero o de variables de entorno.
# =========================================================
SERVICE_NAME = "ControlEventosLicencias"
SUPABASE_HOST = "aws-1-us-west-2.pooler.supabase.com"
SUPABASE_DB_NAME = "postgres"
SUPABASE_PORT = "6543"


def _licencias_locales_permitidas():
    """True solo en desarrollo/pruebas; la app instalada valida por la API."""
    if not getattr(sys, "frozen", False):
        return True
    return os.environ.get("EVENTOS_PERMITIR_CREDENCIALES_LICENCIA_LOCALES") == "1"


def leer_credenciales_licencia():
    """Devuelve (usuario, contraseña) del rol de solo-lectura de licencias.
    Prioridad: keyring > variables de entorno > config_local.json empaquetado."""
    if not _licencias_locales_permitidas():
        return "", ""
    # Base: config empaquetado
    config = {}
    try:
        from app_paths import cargar_config_local
        config = cargar_config_local()
    except Exception:
        config = {}

    user = config.get("supabase_lic_user")
    password = config.get("supabase_lic_password")

    # Si el config empaquetado trae credenciales válidas, limpia el llavero
    # para que entradas viejas no pisen las correctas.
    if user and password and keyring is not None:
        try:
            for _k in ("SUPABASE_LIC_USER", "SUPABASE_LIC_PASSWORD"):
                try:
                    keyring.delete_password(SERVICE_NAME, _k)
                except Exception:
                    pass
        except Exception:
            pass

    # Variables de entorno
    user = os.environ.get("SUPABASE_LIC_USER") or user
    password = os.environ.get("SUPABASE_LIC_PASSWORD") or password

    # Llavero del sistema (máxima prioridad)
    if keyring is not None:
        try:
            k_user = keyring.get_password(SERVICE_NAME, "SUPABASE_LIC_USER")
            k_pass = keyring.get_password(SERVICE_NAME, "SUPABASE_LIC_PASSWORD")
            if k_user:
                user, password = k_user, k_pass
        except Exception:
            pass
    return user, password

# =========================================================
# 🚀 IDENTIFICADOR DEL SOFTWARE
# =========================================================
# Cambia este texto por el nombre exacto del software.
SOFTWARE_ASIGNADO = "Control de Eventos" 

def obtener_hwid():
    """Genera o extrae el ID de Hardware único de la PC (HWID)"""
    hwid = ""
    try:
        if sys.platform == "win32":
            # 'wmic' está deprecado/eliminado en Windows 11. Usar CIM de PowerShell (Win10/11).
            hwid = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-CimInstance Win32_ComputerSystemProduct).UUID"],
                timeout=15
            ).decode("utf-8", errors="ignore").strip()
        elif sys.platform == "darwin":
            # 🍎 ioreg con RUTA COMPLETA: dentro del .app compilado (PyInstaller) el
            #    PATH es limitado y "ioreg" a secas NO se encuentra; entonces se caía
            #    al identificador de red (distinto del registrado) y la licencia no
            #    aparecía: el programa pedía registrarse en el Mac.
            out = ""
            for comando in (["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                            ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"]):
                try:
                    out = subprocess.check_output(comando, timeout=15).decode("utf-8", "replace")
                    if "IOPlatformUUID" in out:
                        break
                except Exception:
                    out = ""
            for linea in (out or "").splitlines():
                if "IOPlatformUUID" in linea:
                    parecido = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', linea)
                    if parecido:
                        hwid = parecido.group(1).strip().upper()
                        break
            if not hwid:
                # Respaldo: system_profiler (también con ruta completa)
                for comando in (["/usr/sbin/system_profiler", "SPHardwareDataType"],
                                ["system_profiler", "SPHardwareDataType"]):
                    try:
                        salida_sp = subprocess.check_output(comando, timeout=20).decode("utf-8", "replace")
                        parecido = re.search(r"Hardware\s+UUID:\s*([A-Fa-f0-9-]+)", salida_sp, re.IGNORECASE)
                        if parecido:
                            hwid = parecido.group(1).strip().upper()
                            break
                    except Exception:
                        continue
        else:
            hwid = subprocess.check_output(["/bin/cat", "/etc/machine-id"]).decode("utf-8", "replace").strip()
    except Exception:
        hwid = str(uuid.UUID(int=uuid.getnode())).upper()
    # 🔤 macOS devuelve el UUID con distinta capitalización o con espacios: se
    #    normaliza (sin comillas ni espacios, en mayúsculas) para que coincida
    #    con el HWID registrado en la base de licencias.
    hwid = str(hwid or "").strip().strip('"').strip()
    return hwid.upper()

def _log_licencia(mensaje):
    """Escribe un registro de diagnóstico en la carpeta de datos real de la app."""
    try:
        from datetime import datetime as _dt
        import platform
        try:
            from app_paths import DATA_DIR as _DATA_DIR
            carpeta = str(_DATA_DIR)
        except Exception:
            carpeta = os.path.join(os.path.expanduser("~"), "Library", "Application Support",
                                   "BlackCube") if sys.platform == "darwin" else \
                      os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "BlackCube")
        os.makedirs(carpeta, exist_ok=True)
        with open(os.path.join(carpeta, "licencia_debug.log"), "a", encoding="utf-8") as f:
            f.write("%s | %s | %s" % (_dt.now().strftime("%Y-%m-%d %H:%M:%S"),
                                      platform.platform(), mensaje) + chr(10))
    except Exception:
        pass


def candidatos_credenciales_licencia():
    """Pares (usuario, contraseña) a probar, en orden.

    Primero el llavero y la configuración; si el llavero tiene una clave vieja,
    se prueba también la que trae el build (config_local.json), así una entrada
    antigua del Keychain/Credential Manager no deja la app sin licencia.
    """
    if not _licencias_locales_permitidas():
        return []
    pares = []

    # 1) llavero
    try:
        if keyring is not None:
            u = keyring.get_password(SERVICE_NAME, "SUPABASE_LIC_USER")
            p = keyring.get_password(SERVICE_NAME, "SUPABASE_LIC_PASSWORD")
            if u and p:
                pares.append((u, p))
    except Exception:
        pass

    # 2) configuración empaquetada / del usuario
    try:
        from app_paths import cargar_config_local
        cfg = cargar_config_local()
        u = cfg.get("supabase_lic_user")
        p = cfg.get("supabase_lic_password")
        if u and p:
            pares.append((u, p))
    except Exception:
        pass

    # 3) variables de entorno
    u = os.environ.get("SUPABASE_LIC_USER")
    p = os.environ.get("SUPABASE_LIC_PASSWORD")
    if u and p:
        pares.append((u, p))

    # sin repetidos, conservando el orden
    vistos, salida = set(), []
    for u, p in pares:
        if (u, p) not in vistos:
            vistos.add((u, p))
            salida.append((u, p))
    return salida


def consultar_licencia_supabase(hwid):
    """Se conecta a Supabase y verifica el estado de TODAS las licencias asociadas a este HWID y Software"""
    # App instalada / sesión normal: la consulta la hace la API; la contraseña
    # de la base de licencias no viaja al cliente.
    try:
        import api_cliente
        if api_cliente.hay_sesion():
            try:
                respuesta = api_cliente.verificar_licencia(hwid, SOFTWARE_ASIGNADO)
                return bool(respuesta.get("valido")), str(respuesta.get("mensaje") or "")
            except api_cliente.ErrorConexion:
                return False, "Error: No hay conexión a Internet o el servidor de licencias no responde."
            except api_cliente.ErrorAPI as e:
                detalle = str(getattr(e, "detail", "") or e)
                if getattr(e, "status_code", 0) == 401:
                    detalle = "La sesión venció. Cierra la aplicación y vuelve a iniciar sesión."
                return False, "Error al verificar la licencia:\n" + detalle
    except ImportError:
        pass

    # Compatibilidad para desarrollo/pruebas locales desde el código fuente.
    if not _licencias_locales_permitidas():
        return False, ("No se pudo verificar la licencia en línea. Inicie sesión "
                       "con conexión a Internet e inténtelo de nuevo.")
    pares = candidatos_credenciales_licencia()
    _log_licencia("HWID consultado=%r" % (hwid,))
    _log_licencia("candidatos=%d usuarios=%s" % (len(pares), [u for u, _p in pares]))
    if not pares:
        _log_licencia("SIN credenciales: llavero/config/entorno vacíos")
        return False, "Error: credenciales de licencias no configuradas. Ejecute 'guardar_credenciales.py'."

    conn, ultimo_error = None, None
    for user, password in pares:
        try:
            conn = psycopg2.connect(
                dbname=SUPABASE_DB_NAME,
                user=user,
                password=password,
                host=SUPABASE_HOST,
                port=SUPABASE_PORT,
                sslmode="require",
                connect_timeout=8
            )
            break
        except Exception as e:
            ultimo_error = e
            conn = None
            continue
    if conn is None:
        _log_licencia("FALLO al conectar: %s" % str(ultimo_error)[:300])
        return False, ("No hay conexión a Internet o el servidor de licencias no responde.\n\n"
                       f"Detalle: {str(ultimo_error)[:120]}\n"
                       f"Credenciales probadas: {len(pares)}")

    try:
        cursor = conn.cursor()
        
        query = """
            SELECT e.estado, e.fecha_vencimiento, l.estado, l.fecha_vencimiento
            FROM lic_equipos e
            JOIN lic_asignaciones l ON e.licencia_id = l.id
            WHERE UPPER(TRIM(e.hwid)) = UPPER(TRIM(%s))
              AND UPPER(TRIM(l.software)) = UPPER(TRIM(%s))
        """
        cursor.execute(query, (hwid, SOFTWARE_ASIGNADO))
        resultados = cursor.fetchall()
        conn.close()
        _log_licencia("CONEXION OK: %d registro(s) de licencia" % len(resultados))

        if not resultados:
            return False, ("Este equipo no cuenta con una licencia para el software "
                           f"'{SOFTWARE_ASIGNADO}'.\n\nHWID consultado:\n{hwid}\n\n"
                           "Copie ese código y envíelo a soporte para registrarlo.")

        hoy = datetime.now()
        fmt = "%d/%m/%Y"
        errores = []

        # Revisar si al menos una de las licencias asignadas a este equipo es válida
        for res in resultados:
            estado_eq, venc_eq, estado_lic, venc_lic = res
            valido = True
            
            if estado_eq != 'Activa':
                errores.append(f"Acceso del equipo: {estado_eq.upper()}")
                valido = False
            if estado_lic != 'Activa':
                errores.append(f"Licencia general: {estado_lic.upper()}")
                valido = False

            try:
                if venc_eq:
                    if isinstance(venc_eq, str):
                        venc_eq = datetime.strptime(venc_eq, fmt)
                    if hoy > venc_eq:
                        errores.append("Licencia de equipo vencida")
                        valido = False
            except Exception: pass

            try:
                if venc_lic:
                    if isinstance(venc_lic, str):
                        venc_lic = datetime.strptime(venc_lic, fmt)
                    if hoy > venc_lic:
                        errores.append("Licencia general vencida")
                        valido = False
            except Exception: pass

            if valido:
                return True, "Licencia Válida"

        motivos = "\n".join(list(set(errores)))
        return False, f"Acceso denegado. Razones:\n{motivos}"

    except psycopg2.OperationalError:
        return False, "Error: No hay conexión a Internet o el servidor de licencias no responde."
    except Exception as e:
        return False, f"Error al verificar la licencia:\n{str(e)}"

def mostrar_pantalla_bloqueo(hwid, mensaje_error):
    app = ctk.CTk()
    app.title(f"Verificación de Licencia - {SOFTWARE_ASIGNADO}")
    app.geometry("600x400")
    app.resizable(False, False)
    ctk.set_appearance_mode("Light")

    app.update_idletasks()
    x = (app.winfo_screenwidth() // 2) - (600 // 2)
    y = (app.winfo_screenheight() // 2) - (400 // 2)
    app.geometry(f"+{x}+{y}")

    ctk.CTkLabel(app, text="🚫 ACCESO RESTRINGIDO", font=("Arial", 20, "bold"), text_color="#c0392b").pack(pady=(30, 10))
    ctk.CTkLabel(app, text=mensaje_error, font=("Arial", 12), text_color="#333333", justify="center").pack(pady=10)
    
    f_hwid = ctk.CTkFrame(app, fg_color="#f0f0f0", border_width=1, border_color="#cccccc")
    f_hwid.pack(fill="x", padx=40, pady=15)
    
    ctk.CTkLabel(f_hwid, text="CÓDIGO DE HARDWARE DE ESTE EQUIPO (HWID):", font=("Arial", 10, "bold"), text_color="#1f538d").pack(pady=(10, 5))
    
    ent_hwid = ctk.CTkEntry(f_hwid, font=("Courier", 12, "bold"), justify="center")
    ent_hwid.pack(fill="x", padx=20, pady=(0, 15))
    ent_hwid.insert(0, hwid)
    ent_hwid.configure(state="readonly")

    def copiar_hwid():
        app.clipboard_clear()
        app.clipboard_append(hwid)
        app.update()
        messagebox.showinfo("Copiado", "HWID copiado al portapapeles.")

    ctk.CTkButton(app, text="📋 Copiar Código HWID", font=("Arial", 12, "bold"), fg_color="#1f538d", hover_color="#163b65", command=copiar_hwid).pack(pady=5)
    ctk.CTkButton(app, text="❌ Cerrar Aplicación", font=("Arial", 12, "bold"), fg_color="#7f8c8d", hover_color="#606b6b", command=app.destroy).pack(pady=5)

    app.mainloop()

def comprobar_acceso():
    hwid = obtener_hwid()
    valido, mensaje = consultar_licencia_supabase(hwid)
    if valido: return True
    else:
        mostrar_pantalla_bloqueo(hwid, mensaje)
        return False

if __name__ == "__main__":
    comprobar_acceso()
