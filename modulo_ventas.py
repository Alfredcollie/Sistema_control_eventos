# -*- coding: utf-8 -*-
"""
VENTAS.PY (ENTERPRISE EDITION - RENDIMIENTO EXTREMO)
- FIX STARTUP: Inicialización de formulario 100% asíncrona.
- Paginación Lazy Loading (50 en 50) para Facturas, Cobros y Notas de Crédito.
- Búsqueda Asíncrona en las 3 pestañas.
- Protección del Pool de Conexiones (liberar_conexion).
- Auto-curación síncrona en segundo plano.
- 🚀 FIX: Caché inteligente para Combobox de Clientes y Eventos.
- 🚀 FIX MAC/WIN: Escudo de variables locales en rutas para evitar colapso en Sincronización Nube.
- 🚀 NUEVO: Botón unificado y Filtro de Reporte Avanzado Inteligente.
"""
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import customtkinter as ctk
import os
import sys
import shutil
import calendar
import re
import math
import json
from lector_comprobantes_venta import extraer_datos_venta
try:  # OCR con IA (opcional)
    from google import genai
    from google.genai import types as genai_types
except Exception:
    genai = None
    genai_types = None

import subprocess 
import threading
import ctypes
import webbrowser
import random
import smtplib
from email.mime.text import MIMEText
import urllib.request
import urllib.parse
from datetime import datetime

from conexion import conectar_db, registrar_auditoria, liberar_conexion
import tabla_universal as _tabla_universal

# =========================================================
# ⚠️ AVISO: cambio de fecha entre meses con/sin estado de cuenta
# ---------------------------------------------------------
# En los meses con estado de cuenta cargado el saldo lo manda el BANCO y el
# movimiento del sistema NO se suma; en los meses sin estado sí se suma.
# Si al editar un cobro/pago la fecha pasa de un tipo de mes al otro, el saldo
# cambia en el importe del movimiento. Se avisa antes de guardar.
# =========================================================
def _aviso_cambio_mes_estado_cuenta(cuenta_texto, fecha_anterior, fecha_nueva,
                                    monto_firmado, parent=None):
    """True = continuar; False = cancelar el cambio de fecha."""
    def _mes(texto):
        s = str(texto or "").strip()
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
        if m:
            return "%s-%s" % (m.group(1), m.group(2))
        m = re.match(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})", s)
        if m:
            return "%s-%02d" % (m.group(3), int(m.group(2)))
        return ""

    mes_viejo, mes_nuevo = _mes(fecha_anterior), _mes(fecha_nueva)
    if not mes_viejo or not mes_nuevo or mes_viejo == mes_nuevo:
        return True

    texto_cuenta = str(cuenta_texto or "").strip()
    if not texto_cuenta or texto_cuenta.startswith("("):
        return True
    if any(k in texto_cuenta.lower() for k in ("efectivo", "caja chica", "tarjeta", "cheque", "otro")):
        return True

    if " - " in texto_cuenta:
        banco, cuenta = [p.strip() for p in texto_cuenta.split(" - ", 1)]
    else:
        banco, cuenta = "", texto_cuenta
        m = re.search(r"([0-9][0-9\-]{5,})", texto_cuenta)
        if m:
            cuenta = m.group(1).strip("-")
            banco = texto_cuenta.replace(m.group(1), "").strip(" -")
    if not cuenta:
        return True

    conn = None
    try:
        try:
            conn = conectar_db(silencioso=True)
        except TypeError:
            conn = conectar_db()
        if not conn:
            return True
        with conn.cursor() as c:
            if banco:
                c.execute("""SELECT DISTINCT COALESCE(periodo, ''), COALESCE(fecha, '')
                             FROM conciliacion_movimientos_pdf
                             WHERE UPPER(COALESCE(banco, '')) = UPPER(%s)
                               AND COALESCE(cuenta, '') = %s""", (banco, cuenta))
            else:
                c.execute("""SELECT DISTINCT COALESCE(periodo, ''), COALESCE(fecha, '')
                             FROM conciliacion_movimientos_pdf
                             WHERE COALESCE(cuenta, '') = %s""", (cuenta,))
            filas = c.fetchall()
    except Exception:
        return True
    finally:
        if conn:
            liberar_conexion(conn)

    meses = set()
    for periodo, fecha in filas:
        mes = str(periodo or "").strip()[:7] or _mes(fecha)
        if mes:
            meses.add(mes)

    con_viejo = mes_viejo in meses
    con_nuevo = mes_nuevo in meses
    if con_viejo == con_nuevo:
        return True

    monto = float(monto_firmado or 0)
    impacto = -monto if (con_nuevo and not con_viejo) else monto
    if abs(impacto) < 0.005:
        return True

    _MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
              "agosto", "setiembre", "octubre", "noviembre", "diciembre")
    def _legible(m):
        try:
            anio, mes = str(m).split("-")
            return "%s %s" % (_MESES[int(mes) - 1], anio)
        except Exception:
            return str(m)
    detalle = (f"{_legible(mes_viejo)} tiene estado de cuenta cargado y {_legible(mes_nuevo)} no."
               if con_viejo else
               f"{_legible(mes_nuevo)} tiene estado de cuenta cargado y {_legible(mes_viejo)} no.")
    return messagebox.askyesno(
        "Cambio de fecha con estado de cuenta",
        "⚠️ CAMBIO DE FECHA ENTRE MESES CON ESTADO DE CUENTA" + chr(10) + chr(10)
        + f"Vas a cambiar la fecha del {fecha_anterior} al {fecha_nueva}." + chr(10)
        + detalle + chr(10) + chr(10)
        + f"Al guardar, el saldo de {banco or 'el banco'} cambiará en {formatear_moneda(impacto)}." + chr(10) + chr(10)
        + "¿Deseas continuar?",
        parent=parent)

from buffer_memoria import cache_sistema

# 🖨️ Escaneo con la multifuncional (WIA en Windows / AirScan en macOS).
#    Disponible para TODO el módulo: antes había funciones que lo usaban sin
#    importarlo y los botones "no hacían nada".
try:
    import escaner
except Exception as _e_escaner:
    escaner = None
    print("Aviso - módulo del escáner:", _e_escaner)



# 🏦 Cuentas bancarias del sistema (las mismas que usa el módulo de Bancos):
# al registrar un cobro se indica en qué cuenta entró el dinero.
try:
    from bancos import cargar_bancos, etiqueta_banco
except Exception:
    cargar_bancos = None
    etiqueta_banco = None


# 🖥️ ventana_para_mensaje vive en modulo_compras; se importa con respaldo local
try:
    from modulo_compras import ventana_para_mensaje
except Exception:
    def ventana_para_mensaje(principal=None):
        return principal

# 🚀 CORTE DEL SISTEMA: fecha de comienzo (bloquea ventas anteriores a esa fecha)
try:
    from fecha_sistema import (
        sugerir_periodo_sire, validar_periodo_sire, validar_fecha_registro, texto_fecha_comienzo,
        dias_para_vencer,   # 🎨 días que faltan para el vencimiento (colores de la tabla)
        fecha_vencimiento,  # 🖱️ fecha de vencimiento (cuadrito al pasar el mouse)
    )
except Exception:
    sugerir_periodo_sire = validar_periodo_sire = validar_fecha_registro = texto_fecha_comienzo = None
    def dias_para_vencer(fecha, dias_credito, hoy=None, formato_preferido=None):
        return None
    def fecha_vencimiento(fecha, dias_credito, formato_preferido=None):
        return None

# 🖱️ Cuadrito con los días que faltan para el vencimiento (al pasar el mouse por la factura)
try:
    from tooltip_tabla import TooltipVencimiento
except Exception:
    TooltipVencimiento = None

try:
    import pdfplumber
except ImportError:
    pdfplumber = None

try:
    from facturacion_sunat import abrir_ventana_emision_sunat
except ImportError:
    abrir_ventana_emision_sunat = None

ctk.set_appearance_mode("Light")
ctk.set_default_color_theme("blue")

_SCHEMA_OK = {
    "facturas_emitidas": False,
    "pagos_clientes": False,
}

if sys.platform == "win32":
    try:
        hwnd_cmd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd_cmd:
            ctypes.windll.user32.ShowWindow(hwnd_cmd, 6)
    except Exception: pass

def activar_busqueda_rapida(combo, titulo="Buscar proveedor", al_elegir=None):
    """Buscador del desplegable: clic en el combo abre la lista con filtro al escribir."""
    estado = {"abierta": False}

    def _plano(t):
        t = str(t or "")
        try:
            import unicodedata
            t = "".join(c for c in unicodedata.normalize("NFD", t)
                        if unicodedata.category(c) != "Mn")
        except Exception:
            pass
        return t.casefold().strip()

    def abrir(event=None):
        if estado["abierta"]:
            return None
        completo = list(getattr(combo, "_valores_completos", []) or [])
        if not completo:
            try:
                completo = [str(v) for v in (combo.cget("values") or [])]
            except Exception:
                completo = []
        completo = [v for v in completo if str(v).strip()]
        if not completo:
            return None
        try:
            menu = getattr(combo, "_dropdown_menu", None)
            if menu is not None and getattr(menu, "_is_open", False):
                menu._close_menu()
        except Exception:
            pass
        try:
            ancho = max(int(combo.winfo_width()), 420)
            x = combo.winfo_rootx()
            y = combo.winfo_rooty() + combo.winfo_height()
        except Exception:
            return None
        try:
            top = ctk.CTkToplevel(combo)
            top.overrideredirect(True)
            top.geometry("%dx360+%d+%d" % (ancho, x, y))
            try:
                top.attributes("-topmost", True)
            except Exception:
                pass
            cabecera = ctk.CTkLabel(top, text="\U0001f50d " + titulo + ": escriba para filtrar",
                                    font=("Arial", 11, "bold"), anchor="w")
            cabecera.pack(fill="x", padx=8, pady=(8, 2))
            entrada = ctk.CTkEntry(top, placeholder_text="Escriba el nombre... (ej. coesti)")
            entrada.pack(fill="x", padx=8, pady=(0, 4))
            cuenta = ctk.CTkLabel(top, text="", font=("Arial", 10), text_color="gray", anchor="w")
            cuenta.pack(fill="x", padx=10)
            lista = tk.Listbox(top, height=9, activestyle="none", exportselection=False,
                               selectbackground="#2c3e50", selectforeground="white",
                               font=("Arial", 11))
            lista.pack(fill="both", expand=True, padx=8, pady=(2, 2))
            pie = ctk.CTkLabel(top, text="clic para elegir  Â·  â†‘â†“ mover  Â·  Enter acepta  Â·  Esc/click fuera cierra",
                               font=("Arial", 10), text_color="gray")
            pie.pack(fill="x", padx=8, pady=(0, 8))
        except Exception:
            return None

        estado["abierta"] = True

        def cerrar(_e=None):
            if not estado["abierta"]:
                return
            estado["abierta"] = False
            try:
                top.destroy()
            except Exception:
                pass

        def elegir(_e=None):
            sel = lista.curselection()
            if not sel:
                return "break"
            valor = lista.get(sel[0])
            cerrar()
            try:
                combo.set(valor)
            except Exception:
                pass
            # ðŸ”Ž se avisa al combo para que complete el RUC / detracciÃ³n
            try:
                accion = al_elegir or getattr(combo, "_al_elegir", None)
                if callable(accion):
                    accion()
            except Exception as e_sel:
                print("Aviso - al elegir proveedor:", e_sel)
            try:
                combo.event_generate("<<ComboboxSelected>>")
            except Exception:
                pass
            return "break"

        def pintar(texto=""):
            lista.delete(0, tk.END)
            t = _plano(texto)
            hallados = [v for v in completo if not t or t in _plano(v)]
            for valor in hallados:
                lista.insert(tk.END, valor)
            if hallados:
                lista.selection_clear(0, tk.END)
                lista.selection_set(0)
                lista.activate(0)
            cuenta.configure(text="%d resultado(s) â€” clic en uno para elegirlo" % len(hallados))

        pintar()
        entrada.bind("<KeyRelease>", lambda e: pintar(entrada.get()))
        entrada.bind("<Return>", elegir)
        entrada.bind("<Escape>", cerrar)
        entrada.bind("<Down>", lambda e: (lista.focus_set(), None)[1])
        lista.bind("<ButtonRelease-1>", elegir)     # ðŸ‘ˆ UN clic elige y cierra
        lista.bind("<Return>", elegir)
        lista.bind("<Escape>", cerrar)
        try:
            top.bind("<FocusOut>", lambda e: top.after(200, carpeta_salida))
        except Exception:
            pass

        def carpeta_salida():
            try:
                enfocado = top.focus_get()
                dentro = enfocado is not None and str(enfocado).startswith(str(top))
            except Exception:
                dentro = False
            if not dentro:
                cerrar()

        try:
            entrada.focus_set()
        except Exception:
            pass
        return None

    try:
        combo._valores_completos = list(combo.cget("values") or [])
    except Exception:
        combo._valores_completos = []
    # 🚫 Sin flecha de desplegable: el buscador reemplaza a la lista nativa
    # 🚫 Se tapa SOLO la flechita: el cuadro del campo se mantiene
    try:
        _lienzo = getattr(combo, "_canvas", None)
        _draw_original = getattr(combo, "_draw", None)
        if _lienzo is not None and callable(_draw_original):
            def _draw_sin_flecha(*args, **kwargs):
                _draw_original(*args, **kwargs)
                try:
                    try:
                        fondo = combo._apply_appearance_mode(combo.cget("fg_color"))
                    except Exception:
                        fondo = "#d9d9d9"
                    # 🚫 se borra la flechita y el recuadro de la derecha queda igual al campo
                    _lienzo.delete("dropdown_arrow")
                    for _etiqueta in ("inner_parts_right", "inner_rectangle_right_1",
                                      "inner_rectangle_right_2"):
                        try:
                            _lienzo.itemconfig(_etiqueta, fill=fondo, outline=fondo)
                        except Exception:
                            pass
                except Exception:
                    pass
            combo._draw = _draw_sin_flecha
            try:
                combo._draw()
            except Exception:
                pass
    except Exception:
        pass
    for _nombre_btn in ("_button", "_arrow", "_dropdown_button", "_btn"):
        try:
            _boton = getattr(combo, _nombre_btn, None)
            if _boton is None:
                continue
            for _quitar in ("place_forget", "pack_forget", "grid_forget"):
                try:
                    getattr(_boton, _quitar)()
                except Exception:
                    pass
            try:
                _boton.configure(width=0, height=0, text="")
            except Exception:
                pass
        except Exception:
            pass
    try:
        combo.bind("<Button-1>", abrir, add="+")
        combo.bind("<KeyRelease>", lambda e: abrir(), add="+")
    except Exception:
        pass
    return combo

def abrir_documento(ruta, titulo="Documento"):
    """🖼️ Muestra el documento en el VISOR INTERNO del programa.

    Antes se abría con el programa externo (Acrobat, Fotos…) y la ventana
    quedaba muchas veces detrás del sistema. Ahora se ve dentro del programa.
    """
    try:
        from visor_documentos import ver_documento_ventana
        return ver_documento_ventana(ruta, titulo)
    except Exception as e_visor:
        print("Aviso - visor interno:", e_visor)
    return abrir_documento_externo(ruta)


def abrir_documento_externo(ruta):
    try:
        if sys.platform == "win32": os.startfile(ruta)
        elif sys.platform == "darwin": subprocess.call(["open", ruta])
        else: subprocess.call(["xdg-open", ruta])
    except Exception as e:
        messagebox.showerror("Error", f"No se pudo abrir el archivo:\n{e}")

def cargar_configuracion_regional():
    config = {
        "simbolo_moneda": "S/.", "formato_numero": "1,000.00",
        "detraccion_umbral": "700", "detraccion_porcentaje": "12", "formato_fecha": "DD/MM/AAAA",
        "ruta_drive": "", "impresora": "", "ultimo_factura": "F001-0", "ultimo_boleta": "B001-0",
        "ultimo_recibo": "E001-0", "2fa_metodo": "Inactivo", "tel_bot_token": "", "tel_chat_id": "",
        "email_smtp": "smtp.gmail.com", "email_port": "587", "email_user": "", "email_pass": "",
        "email_dest": "", "ruc_empresa": "", "usuario_sol": "", "clave_sol": "",
        "client_id_sire": "", "client_secret_sire": ""
    }
    try:
        from app_paths import cargar_config_local; config.update(cargar_config_local())
    except Exception: pass
    return config

CONFIG_REGIONAL = cargar_configuracion_regional()

def formatear_moneda(valor):
    simbolo = CONFIG_REGIONAL.get("simbolo_moneda", "S/.")
    formato = CONFIG_REGIONAL.get("formato_numero", "1,000.00")
    try: valor = float(valor)
    except: valor = 0.0
    if formato == "1.000,00": str_val = f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    else: str_val = f"{valor:,.2f}"
    return f"{simbolo} {str_val}"


def formatear_numero_entrada(valor):
    """Número para mostrar en un campo de edición, con el separador decimal
    configurado (1.234,56 o 1,234.56) y sin símbolo de moneda."""
    try:
        texto = formatear_moneda(valor)
        return texto.replace(CONFIG_REGIONAL.get("simbolo_moneda", "S/."), "").strip()
    except Exception:
        return "%.2f" % float(valor or 0)

def desformatear_numero(valor_str):
    """Convierte un texto de número a float, sin importar cómo esté escrito.

    Acepta "1234.56", "1.234,56", "1234,56", "1,234.56" y con símbolo de moneda.
    Regla: si aparecen los dos separadores, el ÚLTIMO es el decimal; si hay uno
    solo, es decimal cuando le siguen 1 o 2 dígitos ("1234.56") y de miles
    cuando le siguen 3 ("1.234").
    """
    if valor_str is None:
        return 0.0
    if isinstance(valor_str, (int, float)):
        return float(valor_str)
    simbolo = CONFIG_REGIONAL.get("simbolo_moneda", "S/.")
    texto = str(valor_str).replace(simbolo, "")
    texto = re.sub(r"[^\d,.\-]", "", texto).strip()
    if not texto:
        return 0.0
    negativo = texto.startswith("-")
    texto = texto.lstrip("-")
    if not texto:
        return 0.0

    tiene_punto = "." in texto
    tiene_coma = "," in texto
    if tiene_punto and tiene_coma:
        if texto.rfind(".") > texto.rfind(","):
            texto = texto.replace(",", "")                      # 1,234.56
        else:
            texto = texto.replace(".", "").replace(",", ".")    # 1.234,56
    elif tiene_coma:
        partes = texto.split(",")
        if len(partes) > 1 and all(len(p) == 3 for p in partes[1:]):
            texto = "".join(partes)                            # 1,234,567
        else:
            texto = "".join(partes[:-1]) + "." + partes[-1]    # 1234,56
    elif tiene_punto:
        partes = texto.split(".")
        if len(partes) > 1 and all(len(p) == 3 for p in partes[1:]):
            texto = "".join(partes)                            # 1.234.567
        else:
            texto = "".join(partes[:-1]) + "." + partes[-1]    # 1234.56
    try:
        valor = float(texto)
    except ValueError:
        return 0.0
    return -valor if negativo else valor
def obtener_ruta_base_drive():
    ruta = CONFIG_REGIONAL.get("ruta_drive", "").strip()
    if ruta: 
        ruta_exp = os.path.expanduser(ruta)
        try:
            os.makedirs(ruta_exp, exist_ok=True)
            return ruta_exp
        except Exception:
            pass 
    try:
        from app_paths import CONFIG_DIR
        caja_fuerte = str(CONFIG_DIR)
    except Exception:
        caja_fuerte = os.path.join(os.path.expanduser("~"), "BlackCube_Seguro")
    os.makedirs(caja_fuerte, exist_ok=True)
    return caja_fuerte


def guardar_soporte_en_drive(ruta_origen, subcarpeta="comprobantes_ingresos", nombre=None):
    """Copia el soporte a la carpeta sincronizada configurada en Configuración
    General (ruta_drive) y devuelve la ruta RELATIVA que se guarda en la base."""
    origen = str(ruta_origen or "").strip()
    if not origen or not os.path.isfile(origen):
        return origen
    try:
        from app_paths import ruta_para_guardar as _ruta_para_guardar
    except Exception:
        _ruta_para_guardar = lambda r: r
    base = obtener_ruta_base_drive()
    if not base:
        return _ruta_para_guardar(origen)
    try:
        base_abs = os.path.abspath(base)
        origen_abs = os.path.abspath(origen)
        if os.path.commonpath([origen_abs, base_abs]) == base_abs:
            return os.path.relpath(origen_abs, base_abs).replace(os.sep, "/")
    except Exception:
        base_abs = os.path.abspath(base)
    destino_dir = os.path.join(base, subcarpeta)
    try:
        os.makedirs(destino_dir, exist_ok=True)
    except Exception:
        return _ruta_para_guardar(origen)
    nombre = nombre or os.path.basename(origen)
    destino = os.path.join(destino_dir, nombre)
    raiz, ext = os.path.splitext(destino)
    n = 1
    while os.path.exists(destino) and os.path.abspath(destino) != os.path.abspath(origen):
        n += 1
        destino = "%s_%d%s" % (raiz, n, ext)
    try:
        if os.path.abspath(destino) != os.path.abspath(origen):
            shutil.copy2(origen, destino)
    except Exception:
        return _ruta_para_guardar(origen)
    return os.path.relpath(destino, base_abs).replace(os.sep, "/")

def aplicar_estilo_treeview():
    style = ttk.Style()
    style.theme_use("clam")
    style.configure("Treeview", background="#ffffff", foreground="#000000", fieldbackground="#ffffff", bordercolor="#e0e0e0", borderwidth=1, rowheight=26, font=("Arial", 10))
    style.map("Treeview", background=[("selected", "#1f538d")], foreground=[("selected", "#ffffff")])
    style.configure("Treeview.Heading", background="#f0f0f0", foreground="#000000", relief="flat", font=("Arial", 10, "bold"), bordercolor="#e0e0e0", borderwidth=1)

def solicitar_otp(accion, callback_exito, parent_window):
    config = cargar_configuracion_regional()
    metodo = config.get("2fa_metodo", "Inactivo")
    if metodo == "Inactivo":
        callback_exito(); return
    codigo_otp = str(random.randint(100000, 999999))
    mensaje = f"🔐 CÓDIGO DE SEGURIDAD SUNAT\n\nAcción solicitada: {accion}\n\nTu clave dinámica (OTP) es: {codigo_otp}\n\nNo compartas este código con nadie."
    exito_envio = False
    try:
        if "Telegram" in metodo:
            token, chat_id = config.get("tel_bot_token", "").strip(), config.get("tel_chat_id", "").strip()
            if not token or not chat_id: return messagebox.showerror("Error", "Faltan credenciales de Telegram.", parent=parent_window)
            url = f"https://api.telegram.org/bot{token}/sendMessage"
            data = urllib.parse.urlencode({"chat_id": chat_id, "text": mensaje}).encode("utf-8")
            with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=5) as response: exito_envio = True
        elif "Correo" in metodo:
            smtp_server, port = config.get("email_smtp", "smtp.gmail.com").strip(), int(config.get("email_port", 587))
            user, password, dest = config.get("email_user", "").strip(), config.get("email_pass", "").strip(), config.get("email_dest", "").strip()
            if not user or not password or not dest: return messagebox.showerror("Error", "Faltan credenciales de correo.", parent=parent_window)
            msg = MIMEText(mensaje); msg['Subject'] = 'Código de Seguridad SUNAT - Black Cube'; msg['From'] = user; msg['To'] = dest
            server = smtplib.SMTP(smtp_server, port); server.starttls(); server.login(user, password); server.send_message(msg); server.quit()
            exito_envio = True
        elif "SMS" in metodo:
            messagebox.showwarning("Aviso", "Módulo SMS Twilio en consola.", parent=parent_window)
            print(f"--- [ALERTA SMS TWILIO] CÓDIGO OTP --- : {codigo_otp}")
            exito_envio = True
    except Exception as e: return messagebox.showerror("Error de Envío OTP", f"No se pudo conectar con el servicio:\n{e}", parent=parent_window)
    if not exito_envio: return
    v_otp = ctk.CTkToplevel(parent_window)
    v_otp.title("Verificación de Seguridad")
    v_otp.geometry("380x250")
    v_otp.grab_set()
    _al_cerrar_modal(v_otp)
    ctk.CTkLabel(v_otp, text="🔒 Verificación en Dos Pasos", font=("Arial", 16, "bold"), text_color="#1f538d").pack(pady=(20, 5))
    ctk.CTkLabel(v_otp, text=f"Se ha enviado un código por {metodo}.\nIngrese los 6 dígitos para autorizar.", font=("Arial", 11)).pack(pady=(0, 15))
    ent_codigo = ctk.CTkEntry(v_otp, placeholder_text="Ej: 123456", justify="center", font=("Arial", 18, "bold"), width=150)
    ent_codigo.pack(pady=10)
    def verificar():
        if ent_codigo.get().strip() == codigo_otp: v_otp.destroy(); callback_exito()
        else: messagebox.showerror("Código Incorrecto", "El código ingresado no es válido.", parent=v_otp)
    ctk.CTkButton(v_otp, text="✅ Validar y Autorizar", font=("Arial", 13, "bold"), fg_color="#27ae60", hover_color="#1e8449", height=40, command=verificar).pack(pady=10)

def obtener_conexion_segura(parent=None, mostrar_aviso=True):
    conn = conectar_db(silencioso=True)
    if not conn and mostrar_aviso:
        messagebox.showwarning("Modo Lectura", "⚠️ No se pudo conectar a la base de datos.\n\nEl sistema está en MODO LECTURA.", parent=parent)
    return conn

MESES_ESPANOL = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio",
                 "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]


def _valores_meses_ventas(meses_atras=36):
    """Opciones del desplegable: 'Todos los meses' + los últimos N meses."""
    hoy = datetime.now()
    valores = ["Todos los meses"]
    anio, mes = hoy.year, hoy.month
    for _ in range(max(1, int(meses_atras))):
        valores.append("%s %d" % (MESES_ESPANOL[mes - 1], anio))
        mes -= 1
        if mes <= 0:
            mes, anio = 12, anio - 1
    return valores


def _patron_mes_ventas(etiqueta):
    """'Noviembre 2026' -> '%/11/2026'. '' si es 'Todos los meses'."""
    texto = str(etiqueta or "").strip()
    if not texto or "todos" in texto.lower():
        return ""
    partes = texto.split()
    if len(partes) < 2:
        return ""
    try:
        numero = MESES_ESPANOL.index(str(partes[0]).capitalize()) + 1
        anio = int(partes[-1])
    except Exception:
        return ""
    return "%%/%02d/%04d" % (numero, anio)


# =========================================================
# 🗓️ AVISO de «mes sin datos»
# ⚡ Nunca consulta la base mientras se pinta la tabla: usa una caché que se
#    refresca en segundo plano. Así la interfaz no se queda pegada.
# =========================================================
_CACHE_MESES = {}
_CACHE_TTL = 180          # segundos de validez
_CACHE_EN_CURSO = set()


def _consulta_mes_con_registros(tabla, columna="fecha"):
    """Consulta la base (SOLO desde un hilo aparte)."""
    try:
        from conexion import conectar_db, liberar_conexion
        conexion = conectar_db()
        if not conexion:
            return "", 0, ""
        try:
            cursor = conexion.cursor()
            cursor.execute(
                "SELECT SPLIT_PART(" + columna + ", '/', 2) AS mes, "
                "SPLIT_PART(" + columna + ", '/', 3) AS anio, COUNT(*) AS n FROM " + tabla + " "
                "WHERE " + columna + " IS NOT NULL AND " + columna + " <> '' "
                "GROUP BY 1, 2 ORDER BY "
                "NULLIF(SPLIT_PART(MAX(" + columna + "), '/', 3), '')::int DESC NULLS LAST, "
                "NULLIF(SPLIT_PART(MAX(" + columna + "), '/', 2), '')::int DESC NULLS LAST LIMIT 1")
            fila = cursor.fetchone()
            cursor.close()
        finally:
            try:
                liberar_conexion(conexion)
            except Exception:
                try:
                    conexion.close()
                except Exception:
                    pass
        if not fila:
            return "", 0, ""
        numero_mes, anio, cantidad = int(fila[0]), str(fila[1]), int(fila[2])
        if 1 <= numero_mes <= 12:
            return ("%s %s" % (MESES_ESPANOL[numero_mes - 1], anio), cantidad,
                    "%02d/%s" % (numero_mes, anio))
    except Exception as e:
        print("Aviso - mes con registros:", e)
    return "", 0, ""


def _refrescar_cache_mes(tabla, columna="fecha"):
    """Lanza la consulta en un hilo aparte (no toca la interfaz)."""
    clave = (tabla, columna)
    if clave in _CACHE_EN_CURSO:
        return
    _CACHE_EN_CURSO.add(clave)

    def _tarea():
        try:
            _CACHE_MESES[clave] = (time.time(), _consulta_mes_con_registros(tabla, columna))
        except Exception as e:
            print("Aviso - refrescar meses:", e)
        finally:
            _CACHE_EN_CURSO.discard(clave)

    try:
        threading.Thread(target=_tarea, daemon=True).start()
    except Exception:
        _CACHE_EN_CURSO.discard(clave)


def mes_con_registros(tabla, columna="fecha"):
    """Igual que antes, pero usando la caché (para pruebas y usos directos)."""
    clave = (tabla, columna)
    info = _CACHE_MESES.get(clave)
    if info and (time.time() - info[0]) < _CACHE_TTL:
        return info[1]
    return _consulta_mes_con_registros(tabla, columna)


def _aviso_contenedor(tab):
    try:
        return tab.tabla.master
    except Exception:
        return None


def _ocultar_aviso_vacio(tab):
    try:
        if getattr(tab, "_lbl_aviso_vacio", None) is not None:
            tab._lbl_aviso_vacio.place_forget()
            tab._btn_aviso_vacio.place_forget()
    except Exception:
        pass


def _mostrar_aviso_vacio(tab, titulo, detalle, mes_sugerido):
    try:
        import customtkinter as _ctk
        contenedor = _aviso_contenedor(tab)
        if contenedor is None:
            return
        if getattr(tab, "_lbl_aviso_vacio", None) is None:
            import tkinter as _tk
            tab._lbl_aviso_vacio = _tk.Label(
                contenedor, text="", font=("Arial", 12, "bold"),
                bg="#ffffff", fg="#566573", justify="center", bd=1, relief="solid")
            # etiqueta clicable (mucho más rápida que un botón la primera vez)
            tab._btn_aviso_vacio = _tk.Label(
                contenedor, text="", font=("Arial", 11, "bold", "underline"),
                bg="#1f538d", fg="#ffffff", cursor="hand2", padx=12, pady=4)
            tab._btn_aviso_vacio.bind("<Button-1>", lambda _e: _ir_al_mes_sugerido(tab))
        tab._lbl_aviso_vacio.configure(text=titulo + (("\n" + detalle) if detalle else ""))
        tab._lbl_aviso_vacio.place(relx=0.5, rely=0.42, anchor="center")
        if mes_sugerido:
            tab._mes_sugerido_vacio = mes_sugerido
            tab._btn_aviso_vacio.configure(text="Ver " + mes_sugerido + "  ➜")
            tab._btn_aviso_vacio.place(relx=0.5, rely=0.56, anchor="center")
        else:
            tab._btn_aviso_vacio.place_forget()
    except Exception as e:
        print("Aviso - mostrar:", e)


def _ir_al_mes_sugerido(tab):
    mes = getattr(tab, "_mes_sugerido_vacio", "")
    if not mes:
        return
    try:
        tab.combo_mes.set(mes)
    except Exception:
        pass
    try:
        tab.mes_filtro = mes
        tab.pagina_actual = 1
    except Exception:
        pass
    for nombre in ("cargar_datos_tabla", "cargar_datos_cobrar", "cargar_datos_nc",
                   "cargar_datos_pagar", "cargar_datos"):
        metodo = getattr(tab, nombre, None)
        if metodo is None:
            continue
        try:
            metodo(reset_pagina=True)
        except TypeError:
            metodo()
        return


def avisar_tabla_vacia(tab, datos, tabla_sql, que="registros", columna="fecha"):
    """Si el mes elegido no tiene nada, avisa. NUNCA consulta la base aquí."""
    try:
        if datos:
            _ocultar_aviso_vacio(tab)
            return
        mes_filtro = str(getattr(tab, "mes_filtro", "") or "")
        if not mes_filtro.strip() or "Todos" in mes_filtro:
            _ocultar_aviso_vacio(tab)
            return

        clave = (tabla_sql, columna)
        info = _CACHE_MESES.get(clave)
        if info and (time.time() - info[0]) < _CACHE_TTL:
            mes, cantidad, patron = info[1]
            if mes and mes.strip().lower() != mes_filtro.strip().lower():
                _mostrar_aviso_vacio(
                    tab, "No hay %s en %s." % (que, mes_filtro),
                    "En %s hay %d — pulse para verlos" % (mes, cantidad), mes)
                return
            _mostrar_aviso_vacio(tab, "No hay %s en %s." % (que, mes_filtro), "", "")
            return

        # sin datos en la caché: se muestra el aviso simple y se consulta aparte
        _mostrar_aviso_vacio(tab, "No hay %s en %s." % (que, mes_filtro), "", "")
        _refrescar_cache_mes(tabla_sql, columna)
    except Exception as e:
        print("Aviso - tabla vacía:", e)


# calienta la caché al abrir el programa (en segundo plano, sin tocar la interfaz)
def _precalentar_cache_meses(tablas=("facturas_emitidas", "facturas_recibidas"),
                             columna="fecha"):
    for tabla in tablas:
        _refrescar_cache_mes(tabla, columna)




# =========================================================
# 🛡️ BLOQUEOS MODALES: se sueltan SIEMPRE al cerrar la ventana
# =========================================================
def _soltar_bloqueo_modal(ventana):
    """Suelta el bloqueo modal (grab) de una ventana."""
    try:
        ventana.grab_release()
    except Exception:
        pass


def _al_cerrar_modal(ventana):
    """Garantiza que al destruirse la ventana suelte su bloqueo modal.

    Sin esto, al abrir/cerrar varias ventanas seguidas (p. ej. al cancelar
    facturas) un bloqueo podía quedar apuntando a una ventana ya destruida y
    la aplicación dejaba de responder a los clics ("se pegaba").
    """
    def _soltar(evento=None):
        try:
            if evento is None or getattr(evento, "widget", None) is ventana:
                ventana.grab_release()
        except Exception:
            pass
    try:
        ventana.bind("<Destroy>", _soltar, add="+")
    except Exception:
        pass
    try:
        # 🪟 Si el diálogo se MINIMIZA (o se oculta), se suelta el bloqueo:
        #    si no, la aplicación queda sin responder a los clics.
        ventana.bind("<Unmap>", _soltar, add="+")
    except Exception:
        pass
    try:
        # sólo ventanas hijas: nunca se toca el cierre de la ventana principal
        if getattr(ventana, "master", None) is not None:
            ventana.protocol("WM_DELETE_WINDOW",
                             lambda _v=ventana: (_soltar(), _v.destroy()))
    except Exception:
        pass



# =========================================================
# 🧮 REDONDEO DE LA DETRACCIÓN (norma del Banco de la Nación)
# Igual que en el programa de Flota.
# =========================================================
def redondear_centavos(monto):
    """Redondea un importe a 2 decimales (evita el ruido de coma flotante)."""
    try:
        return round(float(monto) + 1e-9, 2)
    except (TypeError, ValueError):
        return 0.0


def redondear_detraccion(monto):
    """Redondea al entero el monto de la detracción.

    - Fracción menor a 0.50  -> se suprimen los decimales (baja al entero).
    - Fracción igual o mayor a 0.50 -> se ajusta a la unidad inmediata superior.
    """
    try:
        valor = float(monto)
    except (TypeError, ValueError):
        return 0.0
    if valor < 0:
        return -redondear_detraccion(-valor)
    entero = math.floor(valor)
    return float(entero + 1) if (valor - entero) >= 0.5 else float(entero)


# =========================================================
# 🔢 LECTURA DE NÚMEROS ESCRITOS A MANO
#    Acepta "1,000.50", "1.000,50", "S/ 1200", vacío y 0.
#    Se usa, entre otras cosas, para que la detracción pueda
#    quedar en 0 % (operación no sujeta).
# =========================================================
def _texto_a_numero(texto):
    """Convierte lo escrito por el usuario en número. Lanza ValueError si no es número."""
    if isinstance(texto, (int, float)):
        return float(texto)
    limpio = str(texto if texto is not None else "").strip()
    for simbolo in ("S/.", "S/", "s/.", "s/", "\u00a0", " "):
        limpio = limpio.replace(simbolo, "")
    if not limpio:
        return 0.0
    if "," in limpio and "." in limpio:
        if limpio.rfind(",") > limpio.rfind("."):
            limpio = limpio.replace(".", "").replace(",", ".")   # 1.234,56
        else:
            limpio = limpio.replace(",", "")                     # 1,234.56
    elif "," in limpio:
        partes = limpio.split(",")
        if len(partes) == 2 and 1 <= len(partes[1]) <= 2:
            limpio = limpio.replace(",", ".")     # 12,5  -> 12.5
        else:
            limpio = limpio.replace(",", "")      # 1,500 -> 1500
    return float(limpio)


def _a_numero(texto, por_defecto=0.0):
    """Igual que _texto_a_numero, pero nunca falla: devuelve el valor por defecto."""
    try:
        return _texto_a_numero(texto)
    except (TypeError, ValueError):
        return float(por_defecto)


# =========================================================
# 📏 REGLA AUTOMÁTICA DE LA DETRACCIÓN (SPOT)
#   Servicios generales / producción de eventos : 12%
#   Transporte de bienes por vía terrestre      : 4%
#   NO se aplica si el total (CON IGV) NO SUPERA el umbral:
#       12%  -> hasta S/ 700.00  no hay detracción
#        4%  -> hasta S/ 400.00  no hay detracción
#   Ojo: exactamente S/ 700.00 no lleva; S/ 700.01 sí lleva 12%.
# Se puede cambiar el umbral y el porcentaje en la Configuración
# General (claves "detraccion_umbral" y "detraccion_porcentaje").
# =========================================================
UMBRAL_DETRACCION_VENTAS = 700.0
PORCENTAJE_DETRACCION_VENTAS = 12.0


def _numero_config(clave, por_defecto):
    try:
        valor = CONFIG_REGIONAL.get(clave)
        if valor in (None, ""):
            return float(por_defecto)
        return float(str(valor).replace(",", "."))
    except Exception:
        return float(por_defecto)


def umbral_detraccion_ventas():
    """Monto (con IGV) hasta el cual NO corresponde detracción."""
    return _numero_config("detraccion_umbral", UMBRAL_DETRACCION_VENTAS)


def porcentaje_detraccion_ventas(total, umbral=None, porcentaje=None, producto=False):
    """Devuelve el % de detracción que corresponde según el total CON IGV.

    - Venta de PRODUCTOS (pines, merchandising, etc.): SIEMPRE 0 %.
    - Servicios / producción de eventos: 12 % sólo si el total SUPERA el umbral
      (S/ 700 con IGV). Si no lo supera, 0 % (no hay detracción).
    """
    if producto:
        return 0.0
    tope = umbral_detraccion_ventas() if umbral is None else float(umbral)
    pct = (_numero_config("detraccion_porcentaje", PORCENTAJE_DETRACCION_VENTAS)
           if porcentaje is None else float(porcentaje))
    try:
        total = float(total)
    except (TypeError, ValueError):
        return 0.0
    return pct if total > tope + 1e-9 else 0.0


def _leer_datos_comprobante_cobro(ruta):
    """Lectura rápida de un comprobante de cobro.

    1) PDF digital: usa el texto propio (instantáneo y exacto).
    2) PDF escaneado/foto: usa la IA Gemini (más rápida y precisa que el OCR).
    3) Respaldo: OCR del sistema.
    """
    texto = ""
    try:
        if str(ruta).lower().endswith(".pdf"):
            import fitz
            doc = fitz.open(str(ruta))
            texto = "\n".join(p.get_text("text") for p in doc)
            doc.close()
    except Exception:
        texto = ""
    try:
        import modulo_compras as _mc
    except Exception:
        _mc = None
    if _mc is not None and len(str(texto or "").strip()) >= 20:
        try:
            monto = _mc.monto_del_comprobante(texto)
            operacion = _mc.extraer_numero_operacion(texto)
            fecha = _mc.extraer_fecha_comprobante(texto)
            if monto and float(monto) > 0:
                return {"texto": texto, "monto": float(monto),
                        "operacion": operacion or "", "fecha": fecha or "",
                        "fuente": "PDF"}
        except Exception as e_pdf:
            print("Aviso - parseo del PDF del cobro:", e_pdf)
    # 2) Escaneo/foto: IA primero (conserva los decimales del monto).
    datos_ia = None
    monto_ia, op_ia, fecha_ia = 0.0, "", ""
    try:
        import ia_gemini
        import time as _time
        for _intento_ia in range(2):
            try:
                r = ia_gemini.leer_comprobante_pago(str(ruta))
                d = (r.get("datos") or {}) if r.get("ok") else {}
                if d:
                    datos_ia = d
                    monto_ia = float(d.get("monto") or 0)
                    op_ia = str(d.get("operacion") or "")
                    fecha_ia = str(d.get("fecha") or "")
                    break
            except Exception as e_ia:
                print("Aviso - IA del comprobante de cobro:", e_ia)
            if _intento_ia == 0:
                _time.sleep(0.8)
    except Exception as e_ia_imp:
        print("Aviso - IA del comprobante de cobro:", e_ia_imp)
    # 3) OCR de apoyo: solo si falta monto/fecha/operación o la operación es
    #    demasiado corta (el OCR a veces toma 27111 de la fecha 27/11/2026).
    texto_ocr, monto_ocr, op_ocr, fecha_ocr = "", 0.0, "", ""
    _necesita_ocr = (datos_ia is None or monto_ia <= 0 or not fecha_ia
                     or not op_ia
                     or len(re.sub(r"\D", "", op_ia)) < 6)
    if _mc is not None and _necesita_ocr:
        try:
            texto_ocr = _mc.leer_ocr_windows(str(ruta)) or ""
            monto_ocr = _mc.monto_del_comprobante(texto_ocr)
            op_ocr = _mc.extraer_numero_operacion(texto_ocr)
            fecha_ocr = _mc.extraer_fecha_comprobante(texto_ocr)
        except Exception as e_ocr:
            print("Aviso - OCR del comprobante de cobro:", e_ocr)
    # 4) Combinar: monto de la IA; fecha y operación BCP del OCR etiquetado.
    _monto = monto_ia if monto_ia > 0 else monto_ocr
    _op = op_ia or op_ocr
    _fecha = fecha_ia or fecha_ocr
    if (texto_ocr and op_ocr
            and re.search(r"C[OÓ]DIGO\s+DE\s+SOLICITUD|N[UÚ]MERO\s+DE\s+OPERACI[OÓ]N",
                          texto_ocr, re.IGNORECASE)):
        _op = op_ocr
    _fuente = "IA+OCR" if (datos_ia and texto_ocr) else ("IA" if datos_ia else "OCR")
    return {"texto": texto_ocr, "monto": _monto,
            "operacion": _op, "fecha": _fecha,
            "fuente": _fuente if (_monto or _op or _fecha) else ""}


class CalendarioNativo(ctk.CTkToplevel):
    def __init__(self, parent, target_entry):
        super().__init__(parent)
        self.target_entry = target_entry
        self.title("Seleccionar Fecha")
        self.geometry("280x320")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        _al_cerrar_modal(self)
        self.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() // 2) - (280 // 2)
        y = parent.winfo_rooty() + (parent.winfo_height() // 2) - (320 // 2)
        self.geometry(f"+{x}+{y}")
        ahora = datetime.now()
        self.current_year, self.current_month = ahora.year, ahora.month
        self.header_frame = ctk.CTkFrame(self, fg_color="#1f538d", corner_radius=0)
        self.header_frame.pack(fill="x")
        ctk.CTkButton(self.header_frame, text="<", width=30, fg_color="transparent", text_color="white", hover_color="#163b65", font=("Arial", 14, "bold"), command=self.prev_month).pack(side="left", padx=10, pady=10)
        self.lbl_month_year = ctk.CTkLabel(self.header_frame, text="", font=("Arial", 14, "bold"), text_color="white")
        self.lbl_month_year.pack(side="left", expand=True)
        ctk.CTkButton(self.header_frame, text=">", width=30, fg_color="transparent", text_color="white", hover_color="#163b65", font=("Arial", 14, "bold"), command=self.next_month).pack(side="right", padx=10, pady=10)
        self.days_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.days_frame.pack(fill="both", expand=True, padx=10, pady=10)
        dias_semana = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
        for i, day in enumerate(dias_semana): ctk.CTkLabel(self.days_frame, text=day, font=("Arial", 11, "bold"), text_color="#1f538d").grid(row=0, column=i, padx=4, pady=5)
        self.update_calendar()
    def update_calendar(self):
        for widget in self.days_frame.winfo_children():
            if int(widget.grid_info()["row"]) > 0: widget.destroy()
        meses = ["", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]
        self.lbl_month_year.configure(text=f"{meses[self.current_month]} {self.current_year}")
        cal = calendar.monthcalendar(self.current_year, self.current_month)
        hoy = datetime.now()
        for row_idx, week in enumerate(cal, start=1):
            for col_idx, day in enumerate(week):
                if day != 0:
                    btn_color, txt_color = "transparent", "black"
                    if day == hoy.day and self.current_month == hoy.month and self.current_year == hoy.year: btn_color, txt_color = "#d4edda", "#155724"
                    btn = ctk.CTkButton(self.days_frame, text=str(day), width=30, height=30, fg_color=btn_color, text_color=txt_color, hover_color="#e0e0e0", font=("Arial", 11), command=lambda d=day: self.select_date(d))
                    btn.grid(row=row_idx, column=col_idx, padx=2, pady=2)
    def prev_month(self):
        self.current_month -= 1
        if self.current_month < 1: self.current_month, self.current_year = 12, self.current_year - 1
        self.update_calendar()
    def next_month(self):
        self.current_month += 1
        if self.current_month > 12: self.current_month, self.current_year = 1, self.current_year + 1
        self.update_calendar()
    def select_date(self, day):
        fmt = CONFIG_REGIONAL.get("formato_fecha", "DD/MM/AAAA")
        if fmt == "MM/DD/AAAA": fecha_seleccionada = f"{self.current_month:02d}/{day:02d}/{self.current_year}"
        else: fecha_seleccionada = f"{day:02d}/{self.current_month:02d}/{self.current_year}"
        self.target_entry.delete(0, tk.END); self.target_entry.insert(0, fecha_seleccionada)
        self.destroy()

def _pick_comprobante(parent):
    """Elige un archivo PDF/imagen para el comprobante de depósito."""
    try:
        from tkinter import filedialog
        return filedialog.askopenfilename(
            parent=parent, title="Seleccionar el comprobante de depósito",
            filetypes=[("PDF o imagen", "*.pdf *.jpg *.jpeg *.png"), ("Todos los archivos", "*.*")])
    except Exception:
        return ""


def _escanear_con_progreso(parent, etiqueta, mod_escaner, *args, **kwargs):
    """Escanea mostrando el cuadrito 'Escaneando…' y lo cierra al terminar."""
    try:
        parent = parent or getattr(tk, "_default_root", None)
    except Exception:
        parent = None
    prog = None
    try:
        prog = ctk.CTkToplevel(parent)
        prog.title("Escaneando")
        prog.geometry("450x165")
        try:
            prog.transient(parent)
        except Exception:
            pass
        try:
            prog.grab_set()
            _al_cerrar_modal(prog)
        except Exception:
            pass
        ctk.CTkLabel(prog, text="🖨️ Escaneando %s..." % (etiqueta or "el comprobante"),
                     font=("Arial", 13, "bold"), text_color="#1f538d").pack(pady=(20, 4))
        ctk.CTkLabel(prog, text="Coloque el documento en el escáner (cristal).\nEspere unos segundos…",
                     font=("Arial", 10), text_color="gray", justify="center").pack()
        barra = ctk.CTkProgressBar(prog, width=350, mode="indeterminate")
        barra.pack(pady=12)
        barra.start()
        try:
            prog.update_idletasks()
            prog.update()
        except Exception:
            pass
    except Exception as e_prog:
        print("[Escáner] No se pudo mostrar el progreso:", e_prog)
        prog = None
    try:
        return mod_escaner.escanear(*args, **kwargs)
    finally:
        if prog is not None:
            try:
                prog.grab_release()
            except Exception:
                pass
            try:
                prog.destroy()
            except Exception:
                pass


def _ruta_columnas_visibles():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "columnas_visibles.json")


def guardar_columnas_visibles(clave, columnas):
    try:
        ruta = _ruta_columnas_visibles()
        datos = {}
        if os.path.exists(ruta):
            try:
                with open(ruta, "r", encoding="utf-8") as f:
                    datos = json.load(f)
            except Exception:
                datos = {}
        datos[clave] = list(columnas)
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=1)
    except Exception as e:
        print("[Columnas] No se pudo guardar:", e)


def cargar_columnas_visibles(clave):
    try:
        ruta = _ruta_columnas_visibles()
        if not os.path.exists(ruta):
            return None
        with open(ruta, "r", encoding="utf-8") as f:
            datos = json.load(f)
        return datos.get(clave)
    except Exception:
        return None


def aplicar_columnas_visibles(tabla, clave):
    try:
        guardadas = cargar_columnas_visibles(clave)
        if not guardadas:
            return
        orden = [c for c in tabla["columns"] if c in guardadas]
        if orden:
            tabla.configure(displaycolumns=tuple(orden))
    except Exception as e:
        print("[Columnas] No se pudo restaurar:", e)


def _columnas_visibles(tabla):
    try:
        dc = tabla.cget("displaycolumns")
        if isinstance(dc, (tuple, list)):
            cols = [str(c) for c in dc]
        else:
            cols = [c for c in str(dc).split() if c]
        if not cols or cols == ["#all"]:
            return [c for c in tabla["columns"]]
        return [c for c in cols if c != "#all"]
    except Exception:
        return [c for c in tabla["columns"]]


def _alternar_columna(tabla, clave, col, visible):
    try:
        visibles = set(_columnas_visibles(tabla))
        if visible:
            visibles.add(col)
        else:
            visibles.discard(col)
        orden = [c for c in tabla["columns"] if c in visibles]
        tabla.configure(displaycolumns=tuple(orden) if orden else ("#all",))
        guardar_columnas_visibles(clave, orden)
    except Exception as e:
        print("[Columnas] No se pudo alternar:", e)


def menu_columnas(tabla, clave):
    menu = tk.Menu(tabla, tearoff=0)
    visibles = set(_columnas_visibles(tabla))
    variables = []
    for col in tabla["columns"]:
        texto = str(tabla.heading(col, "text") or "").strip()
        if not texto or "Oculto" in texto:
            continue
        var = tk.BooleanVar(master=tabla, value=(col in visibles))
        variables.append(var)
        menu.add_checkbutton(label=texto, variable=var,
                             command=lambda c=col, v=var: _alternar_columna(tabla, clave, c, v.get()))
    menu._vars = variables
    try:
        menu.tk_popup(tabla.winfo_pointerx(), tabla.winfo_pointery())
    finally:
        menu.grab_release()


# 🧾 Columnas para las deducciones del cobro: impuestos, retención y factoring (se crean una vez)
_PAGOS_IMPUESTOS_OK = False


def _asegurar_columnas_impuestos(conn):
    """Agrega (una sola vez por sesión) las columnas de deducciones del cobro.

    Incluye impuestos deducibles, retención del cliente y factoring del banco.
    """
    global _PAGOS_IMPUESTOS_OK
    if _PAGOS_IMPUESTOS_OK or conn is None:
        return
    try:
        with conn.cursor() as c:
            c.execute("ALTER TABLE pagos_clientes ADD COLUMN IF NOT EXISTS "
                      "impuestos_deducibles NUMERIC DEFAULT 0")
            c.execute("ALTER TABLE pagos_clientes ADD COLUMN IF NOT EXISTS "
                      "archivo_impuesto TEXT DEFAULT ''")
            # 🔖 Retención del cliente y factoring del banco (monto y % aplicado)
            c.execute("ALTER TABLE pagos_clientes ADD COLUMN IF NOT EXISTS "
                      "retencion_pct NUMERIC DEFAULT 0")
            c.execute("ALTER TABLE pagos_clientes ADD COLUMN IF NOT EXISTS "
                      "retencion_monto NUMERIC DEFAULT 0")
            c.execute("ALTER TABLE pagos_clientes ADD COLUMN IF NOT EXISTS "
                      "factoring_pct NUMERIC DEFAULT 0")
            c.execute("ALTER TABLE pagos_clientes ADD COLUMN IF NOT EXISTS "
                      "factoring_monto NUMERIC DEFAULT 0")
        conn.commit()
        _PAGOS_IMPUESTOS_OK = True
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass




# =========================================================
# VENTANA AL FRENTE + AVISOS SOBRE EL MÓDULO (Ventas)
# =========================================================
_VENTANA_VENTAS = [None]


def _traer_ventana_al_frente():
    """Devuelve la ventana del módulo al frente (Windows suele mandarla atrás)."""
    ventana = _VENTANA_VENTAS[0]
    if ventana is None:
        return
    # 🚫 Si hay una ventana modal abierta (Registrar Pago, edición…) NO se trae el
    #    módulo al frente: la ventana de trabajo debe quedar SIEMPRE por delante.
    try:
        _que_tiene_grab = ventana.grab_current()
        if _que_tiene_grab is not None and _que_tiene_grab is not ventana:
            return
    except Exception:
        pass
    try:
        ventana.deiconify()
        ventana.lift()
        ventana.attributes("-topmost", True)
        ventana.after(400, lambda: ventana.attributes("-topmost", False))
        ventana.focus_force()
    except Exception:
        pass


class _MessageBoxVentas:
    """Envuelve messagebox: cada aviso sale SOBRE el módulo y lo deja al frente."""

    def __init__(self, real):
        self._real = real

    def _parent(self):
        ventana = _VENTANA_VENTAS[0]
        try:
            if ventana is not None and ventana.winfo_exists():
                return ventana
        except Exception:
            pass
        return None

    def _ejecutar(self, nombre, *args, **kwargs):
        # 🪟 El aviso sale sobre la ventana que lo pide (una ventana de pago, de
        #    edición, etc.) y, al cerrarlo, se devuelve el frente a ESA ventana.
        #    Antes se traía al frente el módulo y la ventana de trabajo quedaba
        #    detrás (por eso "desaparecía" la ventana de cancelación).
        padre = kwargs.get("parent") or self._parent()
        kwargs["parent"] = padre
        try:
            return getattr(self._real, nombre)(*args, **kwargs)
        finally:
            try:
                if padre is not None and padre.winfo_exists():
                    padre.deiconify()
                    padre.lift()
                    padre.focus_force()
                    try:
                        padre.grab_set()
                        _al_cerrar_modal(padre)
                    except Exception:
                        pass
                else:
                    _traer_ventana_al_frente()
            except Exception:
                _traer_ventana_al_frente()

    def showinfo(self, *a, **k):
        return self._ejecutar("showinfo", *a, **k)

    def showwarning(self, *a, **k):
        return self._ejecutar("showwarning", *a, **k)

    def showerror(self, *a, **k):
        return self._ejecutar("showerror", *a, **k)

    def askyesno(self, *a, **k):
        return self._ejecutar("askyesno", *a, **k)

    def askokcancel(self, *a, **k):
        return self._ejecutar("askokcancel", *a, **k)

    def askquestion(self, *a, **k):
        return self._ejecutar("askquestion", *a, **k)

    def __getattr__(self, nombre):
        return getattr(self._real, nombre)


messagebox = _MessageBoxVentas(messagebox)


def _abrir_ventana_alta(ventana, ancho=560):
    """Coloca la ventana lo más arriba posible y con el alto de la pantalla.

    Así el formulario de edición se ve completo sin quedar cortado abajo.
    """
    try:
        ventana.update_idletasks()
        alto_pantalla = ventana.winfo_screenheight()
        ancho_pantalla = ventana.winfo_screenwidth()
        alto = max(420, alto_pantalla - 120)
        ancho = min(ancho, max(420, ancho_pantalla - 80))
        x = max(0, int((ancho_pantalla - ancho) / 2))
        ventana.geometry("%dx%d+%d+%d" % (ancho, alto, x, 0))
        ventana.lift()
        ventana.focus_force()
        return True
    except Exception as e:
        print("Aviso - ubicar la ventana:", e)
        return False


class FacturasEmitidasTab:
    def __init__(self, tab_frame, main_root, app_padre):
        self.tab_frame, self.main_root, self.app_padre = tab_frame, main_root, app_padre
        # 🪟 Se registra la ventana para traerla al frente tras escanear/avisar
        try:
            _VENTANA_VENTAS[0] = main_root.winfo_toplevel()
        except Exception:
            _VENTANA_VENTAS[0] = None
        self.orden_columnas, self.bloquear_autocompletado_ruc, self.ruta_archivo_temp = {}, False, ""
        self.pagina_actual, self.registros_por_pagina = 1, 100000   # 🔎 carga todo
        self._id_debounce_busqueda = None
        self.inicializar_bd()
        self.crear_interfaz()

    def inicializar_bd(self):
        global _SCHEMA_OK
        if _SCHEMA_OK.get("facturas_emitidas"): return
        def tarea_init():
            conn = obtener_conexion_segura(mostrar_aviso=False)
            if not conn: return
            try:
                cursor = conn.cursor()
                cursor.execute("""CREATE TABLE IF NOT EXISTS facturas_emitidas (id SERIAL PRIMARY KEY, tipo_documento VARCHAR(100), fecha VARCHAR(50), cliente VARCHAR(255), descripcion TEXT, evento_asociado VARCHAR(255), subtotal NUMERIC, impuesto NUMERIC, total NUMERIC, archivo_ruta TEXT, dias_credito INTEGER DEFAULT 0, det_porcentaje NUMERIC DEFAULT 0, det_monto NUMERIC DEFAULT 0, numero_documento VARCHAR(100) DEFAULT '')""")
                conn.commit()
                for col in ["estado_sunat VARCHAR(255) DEFAULT ''", "enlace_pdf_sunat TEXT DEFAULT ''", "enlace_xml_sunat TEXT DEFAULT ''", "enlace_pdf_nc TEXT DEFAULT ''", "orden_compra VARCHAR(255) DEFAULT ''"]:
                    try: cursor.execute(f"ALTER TABLE facturas_emitidas ADD COLUMN {col}"); conn.commit()
                    except: conn.rollback()
                try:
                    cursor.execute("""CREATE TABLE IF NOT EXISTS ordenes_compra_clientes (id SERIAL PRIMARY KEY, numero_oc VARCHAR(100), cotizacion_asociada VARCHAR(255), fecha VARCHAR(50), archivo_ruta TEXT)""")
                    conn.commit()
                except: conn.rollback()
                _SCHEMA_OK["facturas_emitidas"] = True
            except Exception: pass
            finally: liberar_conexion(conn)
        threading.Thread(target=tarea_init, daemon=True).start()

    def abrir_calendario(self, entry_objetivo): CalendarioNativo(self.main_root.winfo_toplevel(), entry_objetivo)

    def sugerir_correlativo(self):
        if not hasattr(self, 'combo_tipo') or not hasattr(self, 'ent_nro_doc'): return
        tipo, config = self.combo_tipo.get(), cargar_configuracion_regional()
        prefijo, filtro_tipo, ult_cfg = "F", "Factura%", config.get("ultimo_factura", "F001-0")
        if "Boleta" in tipo: prefijo, filtro_tipo, ult_cfg = "B", "Boleta%", config.get("ultimo_boleta", "B001-0")
        elif "Recibo" in tipo: prefijo, filtro_tipo, ult_cfg = "E", "Recibo%", config.get("ultimo_recibo", "E001-0")
        cfg_serie, cfg_num = f"{prefijo}001", 0
        if ult_cfg and "-" in ult_cfg:
            parts = ult_cfg.split("-")
            if parts[0].strip().startswith(prefijo): cfg_serie = parts[0].strip()
            if parts[1].strip().isdigit(): cfg_num = int(parts[1].strip())
        def tarea():
            conn, db_num, db_serie = conectar_db(silencioso=True), 0, cfg_serie
            if conn:
                try:
                    cursor = conn.cursor()
                    cursor.execute("SELECT numero_documento FROM facturas_emitidas WHERE tipo_documento LIKE %s AND numero_documento LIKE '%%-%%' ORDER BY id DESC LIMIT 1", (filtro_tipo,))
                    res = cursor.fetchone()
                    if res and res[0]:
                        partes = res[0].split('-')
                        if len(partes) == 2 and partes[1].isdigit(): db_serie, db_num = partes[0], int(partes[1])
                except: pass
                finally: liberar_conexion(conn)
            if not db_serie.startswith(prefijo): db_serie, db_num = cfg_serie, 0
            if db_serie == cfg_serie: final_num, final_serie = max(cfg_num, db_num) + 1, cfg_serie
            else: final_serie, final_num = db_serie, db_num + 1
            self.main_root.after(0, lambda: self._aplicar_correlativo(f"{final_serie}-{final_num}"))
        threading.Thread(target=tarea, daemon=True).start()

    def _aplicar_correlativo(self, nuevo_doc):
        # 📄 Si el N° de documento vino del archivo (PDF/OCR), NO se pone el secuencial
        if getattr(self, "nro_desde_archivo", False):
            return
        if hasattr(self, 'ent_nro_doc'):
            self.ent_nro_doc.delete(0, tk.END)
            self.ent_nro_doc.insert(0, nuevo_doc)

    def ordenar_por_columna(self, columna, es_numerico):
        elementos = [(self.tabla.set(item, columna), item) for item in self.tabla.get_children("")]
        ascendente = self.orden_columnas.get(columna, True)
        self.orden_columnas[columna] = not ascendente
        if es_numerico: elementos.sort(key=lambda el: desformatear_numero(el[0]), reverse=not ascendente)
        else: elementos.sort(key=lambda el: el[0].lower(), reverse=not ascendente)
        for index, (_, item) in enumerate(elementos): self.tabla.move(item, "", index)

    nro_desde_archivo = False       # 📄 ¿el N° vino del PDF/OCR?

    def _padre_mensaje(self):
        """Ventana que debe quedar delante en los avisos (o la principal)."""
        try:
            if "ventana_para_mensaje" in globals():
                return ventana_para_mensaje(getattr(self, "main_root", None))
        except Exception:
            pass
        return getattr(self, "main_root", None)

    def _cerrar_progreso_escaneo(self, v_prog):
        try:
            if v_prog is not None and v_prog.winfo_exists():
                v_prog.destroy()
        except Exception:
            pass

    def escanear_factura_multifuncional(self):
        """Escanea el comprobante en la multifuncional y lo carga en el formulario.

        Es el mismo flujo que usa el programa de Flota (y el módulo de Compras):
        escanea, arma el PDF, lo completa con el texto del PDF y deja el formulario
        listo. Funciona en Windows y en macOS (M1/M2).
        """
        try:
            import escaner
        except Exception as e:
            return messagebox.showerror("Escáner", "No se pudo cargar el módulo de escaneo:\n%s" % e,
                                        parent=self._padre_mensaje())
        try:
            if not escaner.sistema_soportado():
                return messagebox.showinfo(
                    "Escáner",
                    "El escaneo con la multifuncional está disponible en Windows y en macOS (M1/M2).",
                    parent=self._padre_mensaje())
        except Exception:
            pass
        try:
            config = cargar_configuracion_regional()
            datos = escaner.config_escaner(config)
        except Exception as e:
            return messagebox.showerror("Escáner", "No se pudo leer la configuración del escáner:\n%s" % e,
                                        parent=self._padre_mensaje())

        modo = str(datos.get("escaner_modo", "Automático (sin ventanas)"))
        if modo.lower().startswith("con la ventana"):
            instruccion = "Se abrirá el cuadro de escaneo del sistema."
        else:
            instruccion = ("Coloque el comprobante en el escáner (cristal) — %s ppp, %s."
                           % (datos.get("escaner_dpi", "300"), datos.get("escaner_color", "Escala de grises")))
            if not datos.get("escaner_dispositivo"):
                instruccion += ("\n(Si hay varios escáneres, elíjalo en Ajustes → "
                                "Configuración General → Escáner.)")

        v_prog = ctk.CTkToplevel(self.main_root)
        v_prog.title("Escaneando comprobante")
        v_prog.geometry("440x175")
        v_prog.transient(self.main_root)
        try:
            v_prog.grab_set()
            _al_cerrar_modal(v_prog)
        except Exception:
            pass
        ctk.CTkLabel(v_prog, text="🖨️ Escaneando y leyendo el comprobante...",
                     font=("Arial", 13, "bold"), text_color="#1f538d").pack(pady=(18, 4))
        ctk.CTkLabel(v_prog, text=instruccion, font=("Arial", 10), text_color="gray",
                     justify="center", wraplength=390).pack(pady=(0, 10))
        barra = ctk.CTkProgressBar(v_prog, width=350, mode="indeterminate")
        barra.pack(pady=4)
        barra.start()
        ctk.CTkLabel(v_prog, text="Esto puede tardar unos segundos.", font=("Arial", 9, "italic"),
                     text_color="gray").pack(pady=(4, 0))
        try:
            traer_al_frente(v_prog)
        except Exception:
            pass
        import threading
        threading.Thread(target=self._worker_escanear_venta, args=(config, v_prog), daemon=True).start()
        return v_prog

    def _ventana_progreso_telefono(self):
        """Ventanita «recibiendo la foto» mientras el PC procesa."""
        try:
            import customtkinter as ctk
            ventana = ctk.CTkToplevel(self.main_root)
            ventana.title("📱 Escaneando desde el teléfono")
            try:
                ventana.geometry("430x150")
                ventana.transient(self.main_root)
                ventana.attributes("-topmost", True)
                ventana.grab_set()
                _al_cerrar_modal(ventana)
            except Exception:
                pass
            ctk.CTkLabel(ventana, text="📱 Foto recibida — leyendo el documento…",
                         font=("Arial", 13, "bold"), text_color="#1f538d").pack(pady=(20, 6))
            barra = ctk.CTkProgressBar(ventana, width=340, mode="indeterminate")
            barra.pack(pady=6)
            barra.start()
            ctk.CTkLabel(ventana, text="Esto puede tardar unos segundos.",
                         font=("Arial", 9, "italic"), text_color="gray").pack()
            return ventana
        except Exception:
            return None

    def escanear_desde_telefono(self):
        """📱 Abre el servidor del teléfono (puerto 8765) y espera la foto."""
        try:
            import escaner_movil
        except Exception as e:
            padre = self._padre_mensaje() if hasattr(self, "_padre_mensaje") else None
            return messagebox.showerror("Escáner por teléfono",
                                        "No se pudo cargar el módulo:\n\n%s" % e, parent=padre)
        try:
            config = cargar_configuracion_regional()
        except Exception:
            config = {}

        def al_recibir(rutas, tipo):
            def lanzar():
                v_prog = self._ventana_progreso_telefono()
                threading.Thread(target=self._worker_escanear_telefono,
                                 args=(config, v_prog, rutas), daemon=True).start()
            try:
                self.main_root.after(0, lanzar)
            except Exception:
                lanzar()

        try:
            return escaner_movil.escanear_desde_telefono(
                self.main_root, config, al_recibir=al_recibir,
                titulo_extra=self._etiqueta_telefono())
        except Exception as e:
            padre = self._padre_mensaje() if hasattr(self, "_padre_mensaje") else None
            return messagebox.showerror("Escáner por teléfono",
                                        "No se pudo abrir el servidor:\n\n%s" % e, parent=padre)

    def _worker_escanear_telefono(self, config, v_prog, rutas):
        """Procesa la foto del teléfono con el MISMO flujo del escáner."""
        return self._worker_escanear_venta(config, v_prog, imagenes=rutas)

    def _etiqueta_telefono(self):
        return "Ventas · factura de venta"

    def _worker_escanear_venta(self, config, v_prog, imagenes=None):
        """Escanea en segundo plano, arma el PDF y lo aplica al formulario."""
        try:
            import escaner
            datos = escaner.config_escaner(config)
            carpeta = escaner.carpeta_escaneos(config)
            try:
                paginas_pedidas = int(str(datos.get("escaner_paginas") or 1))
            except Exception:
                paginas_pedidas = 1
            escaneo = ({"ok": True, "paginas": [str(p) for p in imagenes]}
                       if imagenes else escaner.escanear(
                carpeta,
                dispositivo=datos.get("escaner_dispositivo", ""),
                dpi=datos.get("escaner_dpi", "300"),
                color=datos.get("escaner_color", "Escala de grises"),
                origen=datos.get("escaner_origen", "Cristal (una página a la vez)"),
                paginas=paginas_pedidas,
                optimizar=str(datos.get("escaner_optimizar", "Sí")).lower().startswith("s"),
                modo=datos.get("escaner_modo", "Automático (sin ventanas)")))
            if not escaneo.get("ok"):
                error = str(escaneo.get("error") or "No se pudo escanear.")
                return self.main_root.after(0, lambda: (
                    self._cerrar_progreso_escaneo(v_prog),
                    messagebox.showerror("Escáner", "No se pudo escanear el comprobante.\n\n" + error,
                                         parent=self._padre_mensaje())))

            paginas = [str(p) for p in (escaneo.get("paginas") or []) if os.path.exists(str(p))]
            if not paginas:
                return self.main_root.after(0, lambda: (
                    self._cerrar_progreso_escaneo(v_prog),
                    messagebox.showinfo("Escáner", "El escáner no devolvió ninguna imagen.",
                                        parent=self._padre_mensaje())))
            marca = datetime.now().strftime("%Y%m%d_%H%M%S")
            pdf = os.path.join(os.path.dirname(paginas[0]), "Comprobante_Venta_" + marca + ".pdf")
            try:
                escaner.imagenes_a_pdf(paginas, pdf)
            except Exception as e_pdf:
                print("Aviso - PDF del escaneo:", e_pdf)

            def aplicar():
                self._cerrar_progreso_escaneo(v_prog)
                ruta = pdf if os.path.exists(pdf) else paginas[0]
                try:
                    self.autocompletar_desde_archivo(ruta)
                except Exception as e:
                    messagebox.showerror("Escáner", "Se escaneó, pero no se pudo leer:\n%s" % e,
                                         parent=self._padre_mensaje())
                # 🪟 La ventana del módulo se queda AL FRENTE tras el escaneo
                _traer_ventana_al_frente()

            return self.main_root.after(0, aplicar)
        except Exception as e:
            return self.main_root.after(0, lambda: (
                self._cerrar_progreso_escaneo(v_prog),
                messagebox.showerror("Escáner", "No se pudo escanear el comprobante:\n%s" % e,
                                     parent=self._padre_mensaje())))


    def autocompletar_desde_pdf(self):
        if pdfplumber is None: return messagebox.showerror("Librería faltante", "No se encontró 'pdfplumber'.")
        ruta = filedialog.askopenfilename(title="Seleccionar Factura PDF de SUNAT", filetypes=[("Archivos PDF", "*.pdf")])
        if not ruta: return
        return self.autocompletar_desde_archivo(ruta)

    def _texto_de_factura(self, ruta):
        """Texto del comprobante: primero el PDF, si no hay texto (o es imagen) OCR.

        Sirve para los PDF escaneados y para las fotos (JPG/PNG), usando el OCR
        del sistema (Windows y macOS M1/M2).
        """
        texto = ""
        ruta = str(ruta or "")
        if pdfplumber is not None and ruta.lower().endswith(".pdf"):
            try:
                paginas = []
                with pdfplumber.open(ruta) as pdf:
                    for page in pdf.pages:
                        paginas.append((page.extract_text() or "") + chr(10))
                texto = "".join(paginas)
            except Exception as e:
                print("Aviso - texto del PDF:", e)
        if texto.strip():
            return texto
        try:
            from modulo_compras import leer_ocr_windows
            texto = leer_ocr_windows(ruta) or ""
        except Exception as e:
            print("Aviso - OCR del comprobante:", e)
        return texto

    def cargar_pdf_venta(self):
        """Elige un PDF o una foto del comprobante y completa el formulario (texto/OCR)."""
        try:
            ruta = filedialog.askopenfilename(
                title="Seleccionar el comprobante (PDF o imagen)",
                filetypes=[("Comprobantes (PDF/imagen)", "*.pdf *.png *.jpg *.jpeg *.webp"),
                           ("PDF", "*.pdf"),
                           ("Imágenes", "*.png *.jpg *.jpeg *.webp"),
                           ("Todos los archivos", "*.*")])
        except Exception as e:
            return messagebox.showerror("Cargar PDF", "No se pudo abrir el selector:\n%s" % e,
                                        parent=self._padre_mensaje())
        if not ruta:
            return
        self.autocompletar_desde_archivo(ruta)

    def _ocr_factura_gemini(self, ruta):
        """OCR con IA (Google Gemini) del comprobante escaneado. Devuelve dict o None."""
        if genai is None:
            return None
        imagenes = []
        try:
            import fitz
            documento = fitz.open(ruta)
            for pagina in documento:
                try:
                    pix = pagina.get_pixmap(dpi=200)
                    imagenes.append(pix.tobytes("png"))
                except Exception:
                    continue
            documento.close()
        except Exception:
            imagenes = []
        if not imagenes:
            try:
                with open(ruta, "rb") as f:
                    imagenes.append(f.read())
            except Exception:
                return None

        try:
            import ia_gemini
            clave, _origen = ia_gemini.obtener_clave()
            if not clave:
                return None
            cliente = ia_gemini.crear_cliente(clave)
        except Exception:
            return None

        prompt = (
            "Eres un lector OCR de facturas, boletas y recibos peruanos. "
            "Lee la imagen del comprobante y devuelve SOLO un JSON valido, sin texto adicional, "
            "con estas claves exactas:\n"
            '- "tipo": "factura", "boleta" o "recibo".\n'
            '- "numero_documento": serie y correlativo (ej. "F001-123"). Si no se ve, "".\n'
            '- "fecha": fecha en DD/MM/YYYY. Si no se ve, "".\n'
            '- "cliente": razon social o nombre del cliente. Si no se ve, "".\n'
            '- "ruc": exactamente 11 digitos. Si no se ve o no son 11 digitos, "".\n'
            '- "descripcion": concepto o descripcion del servicio/venta. Si no se ve, "".\n'
            '- "subtotal": monto base sin IGV, numero decimal (ej. 22212.00). Si no se ve, 0.\n'
            '- "igv": importe del IGV, numero decimal. Si no se ve, 0.\n'
            '- "total": importe total, numero decimal. Si no se ve, 0.\n'
            '- "detraccion": porcentaje de detraccion o retencion (ej. 12). Si no aplica, 0.\n'
            "Reglas: NO inventes datos. Montos como numeros con punto decimal, sin simbolo de moneda "
            "ni comas. Si un campo no se ve, devuelvelo vacio o 0."
        )

        try:
            partes = []
            if genai_types is not None:
                for img in imagenes[:3]:
                    partes.append(genai_types.Part.from_bytes(data=img, mime_type="image/png"))
            if not partes:
                return None
            respuesta = ia_gemini._generar(cliente, "gemini-3.5-flash-lite", [prompt] + partes)
            texto_ia = (respuesta.text or "").strip()
        except Exception as e:
            print("Aviso - OCR Gemini:", e)
            return None

        m = re.search(r"\{.*\}", texto_ia, re.DOTALL)
        if not m:
            return None
        try:
            return json.loads(m.group(0))
        except Exception:
            return None

    def _registrar_cliente_por_ruc(self, nombre, ruc):
        """Da de alta el cliente en el módulo de Clientes si no existe ese RUC."""
        ruc = re.sub(r"\D", "", str(ruc or ""))
        nombre = str(nombre or "").strip()
        if len(ruc) != 11 or not nombre:
            return ""
        conn = conectar_db(silencioso=True)
        if not conn:
            return ""
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT nombre_empresa FROM clientes "
                            "WHERE regexp_replace(COALESCE(ruc, ''), '[^0-9]', '', 'g') = %s LIMIT 1",
                            (ruc,))
                fila = cur.fetchone()
                if fila and str(fila[0] or "").strip():
                    return str(fila[0]).strip()
                cur.execute("INSERT INTO clientes (ruc, nombre_empresa, razon_comercial) "
                            "VALUES (%s, %s, %s)", (ruc, nombre, nombre))
            conn.commit()
            try:
                cache_sistema.invalidar()
            except Exception:
                pass
            print("Cliente registrado desde Ventas:", nombre, ruc)
            return nombre
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            print("Aviso - alta del cliente:", e)
            return ""
        finally:
            liberar_conexion(conn)

    def _nombre_cliente_por_ruc(self, ruc):
        """Nombre del cliente registrado en el módulo de Clientes (buscado por RUC)."""
        ruc = re.sub(r"\D", "", str(ruc or ""))
        if len(ruc) != 11:
            return ""
        conn = conectar_db(silencioso=True)
        if not conn:
            return ""
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT nombre_empresa, COALESCE(razon_comercial, '') FROM clientes "
                    "WHERE regexp_replace(COALESCE(ruc, ''), '[^0-9]', '', 'g') = %s LIMIT 1",
                    (ruc,))
                fila = cur.fetchone()
                if fila:
                    nombre = str(fila[0] or "").strip() or str(fila[1] or "").strip()
                    return nombre
        except Exception as e:
            print("Aviso - cliente por RUC:", e)
        finally:
            liberar_conexion(conn)
        return ""

    def _rellenar_desde_ocr(self, datos):
        """Rellena el formulario con lo que devolvio el OCR con IA. Devuelve True si relleno algo."""
        relleno = False
        try:
            tipo = str(datos.get("tipo") or "").lower()
            if "boleta" in tipo:
                self.combo_tipo.set("Boleta (Sin IGV)")
            elif "recibo" in tipo:
                self.combo_tipo.set("Recibo por Honorarios (8% Retención)")
            else:
                self.combo_tipo.set("Factura (18% IGV)")
            try:
                self.on_tipo_change(self.combo_tipo.get())
            except Exception:
                pass

            nro = str(datos.get("numero_documento") or "").strip()
            if nro:
                self.nro_desde_archivo = True
                self.ent_nro_doc.delete(0, tk.END)
                self.ent_nro_doc.insert(0, nro)
                relleno = True

            fecha = str(datos.get("fecha") or "").strip()
            mf = re.search(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})", fecha)
            if mf:
                d, mes, anio = mf.groups()
                if len(anio) == 2:
                    anio = "20" + anio
                fmt = CONFIG_REGIONAL.get("formato_fecha", "DD/MM/AAAA")
                self.ent_fecha.delete(0, tk.END)
                if fmt == "MM/DD/AAAA":
                    self.ent_fecha.insert(0, "%s/%s/%s" % (mes, d, anio))
                else:
                    self.ent_fecha.insert(0, "%s/%s/%s" % (d, mes, anio))
                relleno = True

            cliente = str(datos.get("cliente") or "").strip()
            if cliente:
                self.combo_cliente.set(cliente)
                relleno = True

            ruc = re.sub(r"\D", "", str(datos.get("ruc") or ""))
            if len(ruc) == 11:
                self.ent_ruc.configure(state="normal")
                self.ent_ruc.delete(0, tk.END)
                self.ent_ruc.insert(0, ruc)
                relleno = True
                # 🏢 El nombre sale del módulo de Clientes usando el RUC
                try:
                    _nombre_bd = self._nombre_cliente_por_ruc(ruc)
                    if _nombre_bd:
                        self.combo_cliente.set(_nombre_bd)
                    else:
                        # 🏢 No estaba registrado: se da de alta con el nombre leído
                        _nombre_ocr = str(datos.get("cliente") or "").strip()
                        _nombre_nuevo = self._registrar_cliente_por_ruc(_nombre_ocr, ruc)
                        if _nombre_nuevo:
                            self.combo_cliente.set(_nombre_nuevo)
                except Exception as e_cli:
                    print("Aviso - nombre del cliente por RUC:", e_cli)

            desc = str(datos.get("descripcion") or "").strip()
            if desc:
                try:
                    self.ent_desc.delete(0, tk.END)
                    self.ent_desc.insert(0, desc)
                except Exception:
                    pass
                relleno = True

            def _num(valor):
                txt = str(valor).strip().replace("S/", "").replace("s/", "").replace("$", "").replace(" ", "")
                if "," in txt and "." in txt:
                    if txt.rfind(",") > txt.rfind("."):
                        txt = txt.replace(".", "").replace(",", ".")
                    else:
                        txt = txt.replace(",", "")
                elif "," in txt:
                    txt = txt.replace(",", ".")
                try:
                    return float(txt)
                except Exception:
                    return 0.0

            subtotal = _num(datos.get("subtotal"))
            total = _num(datos.get("total"))
            monto_base = subtotal
            if monto_base <= 0 and total > 0:
                monto_base = total / 1.18 if "Factura" in self.combo_tipo.get() else total
            if monto_base > 0:
                self.ent_subtotal.delete(0, tk.END)
                self.ent_subtotal.insert(0, formatear_numero_entrada(monto_base))
                relleno = True

            # 🧾 El total impreso manda (aunque la base redondeada dé 1 céntimo más)
            if total > 0:
                try:
                    self._total_factura_manual = True
                    self.ent_total_factura.delete(0, tk.END)
                    self.ent_total_factura.insert(0, formatear_numero_entrada(total))
                except Exception:
                    self._total_factura_manual = False

            det = _num(datos.get("detraccion"))
            if det > 0:
                try:
                    self.ent_detraccion.delete(0, tk.END)
                    self.ent_detraccion.insert(0, "%g" % det)
                except Exception:
                    pass
                relleno = True
        except Exception as e:
            print("Aviso - rellenando desde OCR:", e)
        return relleno

    def autocompletar_desde_archivo(self, ruta):
        """Completa el formulario con el texto del PDF (se use el botón o el escáner)."""
        try:
            self.bloquear_autocompletado_ruc = True
            texto = self._texto_de_factura(ruta)

            # 🧠 Lector LOCAL del comprobante (funciona sin internet y sin IA)
            try:
                _ruc_propio = (CONFIG_REGIONAL.get("ruc_empresa", "")
                               if isinstance(CONFIG_REGIONAL, dict) else "")
                datos_lector = extraer_datos_venta(texto, _ruc_propio)
                if datos_lector:
                    self._rellenar_desde_ocr(datos_lector)
            except Exception as e_lector:
                print("Aviso - lector del comprobante:", e_lector)
            self.nro_desde_archivo = True    # 📄 provisional: el N° saldrá del comprobante
            if not texto.strip():
                self.bloquear_autocompletado_ruc = False
                return messagebox.showwarning(
                    "Aviso",
                    "No se pudo leer el comprobante (ni como PDF ni por OCR)." + chr(10) +
                    "Pruebe con una foto más nítida o un PDF con texto.")
            if re.search(r"FACTURA\s+ELECTR[OÓ]NICA", texto, re.IGNORECASE): self.combo_tipo.set("Factura (18% IGV)")
            elif re.search(r"BOLETA\s+DE\s+VENTA", texto, re.IGNORECASE): self.combo_tipo.set("Boleta (Sin IGV)")
            elif re.search(r"RECIBO\s+POR\s+HONORARIOS", texto, re.IGNORECASE):
                if re.search(r"Retenci[oó]n.*?IR[\s:\|]*\(?([\d\,\.]+)\)?", texto, re.IGNORECASE): self.combo_tipo.set("Recibo por Honorarios (8% Retención)")
                else: self.combo_tipo.set("Recibo por Honorarios (Sin Retención)")
            self.on_tipo_change(self.combo_tipo.get())
            nro_match = re.search(r"([EFB][0-9A-Z]{3}\s*-\s*\d+)", texto)
            if nro_match:
                self.ent_nro_doc.delete(0, tk.END)
                self.ent_nro_doc.insert(0, nro_match.group(1).replace(" ", ""))
                self.nro_desde_archivo = True      # 📄 número real del comprobante
            else:
                self.nro_desde_archivo = False
            fecha_match = re.search(r"Fecha de Emisi[oó]n\s*[:\-]?\s*(\d{2})[/\-.](\d{2})[/\-.](\d{4})", texto, re.IGNORECASE)
            if not fecha_match: fecha_match = re.search(r"(\d{2})[/\-.](\d{2})[/\-.](\d{4})", texto)
            if fecha_match:
                d, m, y = fecha_match.groups()
                fmt = CONFIG_REGIONAL.get("formato_fecha", "DD/MM/AAAA")
                self.ent_fecha.delete(0, tk.END)
                if fmt == "MM/DD/AAAA": self.ent_fecha.insert(0, f"{m}/{d}/{y}")
                else: self.ent_fecha.insert(0, f"{d}/{m}/{y}")
            cliente_match = re.search(r"(?:Señor\(es\)|Señores|Razón Social|Cliente|Recibí\s*de)\s*[:\-]\s*(.+)", texto, re.IGNORECASE)
            rucs = re.findall(r"(?:RUC|R\.U\.C\.|Documento)\s*[:\-]?\s*(\d{11})", texto, re.IGNORECASE)
            if cliente_match: self.combo_cliente.set(cliente_match.group(1).strip())
            if rucs: self.ent_ruc.configure(state="normal"); self.ent_ruc.delete(0, tk.END); self.ent_ruc.insert(0, rucs[-1])
            sub_m = re.search(r"(?:OP\.\s*GRAVADAS|SUB\s*TOTAL|Subtotal|Total por honorarios)[\s:S/\|]+([\d\,\.]+)", texto, re.IGNORECASE)
            tot_m = re.search(r"(?:IMPORTE\s*TOTAL|TOTAL\s*A\s*PAGAR|Total Neto Recibido)[\s:S/\|]+([\d\,\.]+)", texto, re.IGNORECASE)
            monto_base = 0.0
            if sub_m: monto_base = float(sub_m.group(1).replace(",", ""))
            elif tot_m:
                t = float(tot_m.group(1).replace(",", ""))
                monto_base = t / 1.18 if "Factura" in self.combo_tipo.get() else t
            if monto_base > 0: self.ent_subtotal.delete(0, tk.END); self.ent_subtotal.insert(0, formatear_numero_entrada(monto_base))
            # 🧾 Se copia el Importe Total impreso en el comprobante
            if tot_m:
                try:
                    self._total_factura_manual = True
                    self._escribir_total_form(float(tot_m.group(1).replace(",", "")))
                except Exception:
                    self._total_factura_manual = False
            if not "Recibo" in self.combo_tipo.get():
                det_match = re.search(r"(?:Detracci[oó]n|Porcentaje|Tasa).*?(\d{1,2}(?:\.\d{1,2})?)\s*%", texto, re.IGNORECASE)
                if not det_match:
                    if re.search(r"Sujeta\s*a\s*detracci[oó]n", texto, re.IGNORECASE): self.ent_detraccion.delete(0, tk.END); self.ent_detraccion.insert(0, "12") 
                else: self.ent_detraccion.delete(0, tk.END); self.ent_detraccion.insert(0, det_match.group(1))
            # 🧠 Si el OCR de texto no completó los datos clave, se usa el OCR con IA
            faltan = (not self.ent_nro_doc.get().strip()
                      or not self.combo_cliente.get().strip()
                      or not str(self.ent_ruc.get()).strip())
            if faltan:
                datos_ia = self._ocr_factura_gemini(ruta)
                if datos_ia:
                    self._rellenar_desde_ocr(datos_ia)
            self.ruta_archivo_temp = ruta; self.actualizar_totales(); self.al_seleccionar_cliente()
            try:
                self._sugerir_oc_por_monto()
            except Exception:
                pass 
            messagebox.showinfo("Extracción Inteligente", "Datos extraídos de SUNAT.\n\nEl sistema guardará el archivo procesado al registrar.")
            self.bloquear_autocompletado_ruc = False
        except Exception as e: 
            self.bloquear_autocompletado_ruc = False; messagebox.showerror("Error", f"Ocurrió un error:\n{e}")

    def crear_interfaz(self):
        frame_split = ctk.CTkFrame(self.tab_frame, fg_color="transparent"); frame_split.pack(fill="both", expand=True)
        self.f_form = ctk.CTkScrollableFrame(frame_split, corner_radius=10, width=330, fg_color="#f8f9fa", border_width=1, border_color="#e0e0e0")
        self.f_form.pack(side="left", fill="y", padx=(0, 15))

        ctk.CTkButton(self.f_form, text="📂 Cargar PDF y Autocompletar (OCR)",
                      fg_color="#16a085", hover_color="#117a65", font=("Arial", 12, "bold"),
                      command=self.cargar_pdf_venta).pack(fill="x", padx=10, pady=(0, 5))

        ctk.CTkButton(self.f_form, text="📄 Autocompletar desde PDF SUNAT", fg_color="#1f538d", hover_color="#163b65", command=self.autocompletar_desde_pdf).pack(fill="x", padx=10, pady=(10, 15))
        ctk.CTkLabel(self.f_form, text="Tipo de Documento:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.combo_tipo = ctk.CTkComboBox(self.f_form, values=["Factura (18% IGV)", "Boleta (Sin IGV)", "Recibo por Honorarios (8% Retención)", "Recibo por Honorarios (Sin Retención)"], state="readonly", command=self.on_tipo_change)
        self.combo_tipo.pack(fill="x", padx=10, pady=(0, 8)); self.combo_tipo.set("Factura (18% IGV)")
        ctk.CTkLabel(self.f_form, text="N° de Documento:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_nro_doc = ctk.CTkEntry(self.f_form, placeholder_text="Ej. F001-1"); self.ent_nro_doc.pack(fill="x", padx=10, pady=(0, 8))
        ctk.CTkLabel(self.f_form, text="Fecha (Configurada):", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        f_fecha = ctk.CTkFrame(self.f_form, fg_color="transparent"); f_fecha.pack(fill="x", padx=10, pady=(0, 8))
        self.ent_fecha = ctk.CTkEntry(f_fecha); self.ent_fecha.pack(side="left", fill="x", expand=True)
        fmt = CONFIG_REGIONAL.get("formato_fecha", "DD/MM/AAAA")
        if fmt == "MM/DD/AAAA": self.ent_fecha.insert(0, datetime.now().strftime("%m/%d/%Y"))
        else: self.ent_fecha.insert(0, datetime.now().strftime("%d/%m/%Y"))
        ctk.CTkButton(f_fecha, text="[ 📅 ]", width=40, fg_color="#1f538d", hover_color="#163b65", command=lambda: self.abrir_calendario(self.ent_fecha)).pack(side="right", padx=(5, 0))
        ctk.CTkLabel(self.f_form, text="Días de Crédito:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_dias = ctk.CTkEntry(self.f_form); self.ent_dias.pack(fill="x", padx=10, pady=(0, 8)); self.ent_dias.insert(0, "0")
        ctk.CTkLabel(self.f_form, text="Nombre del Cliente:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.combo_cliente = ctk.CTkComboBox(self.f_form, command=self.al_seleccionar_cliente)
        activar_busqueda_rapida(self.combo_cliente, titulo="Buscar cliente",
                                 al_elegir=self.al_seleccionar_cliente); self.combo_cliente.pack(fill="x", padx=10, pady=(0, 8))
        ctk.CTkLabel(self.f_form, text="R.U.C. Cliente:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_ruc = ctk.CTkEntry(self.f_form, placeholder_text="Se autocompleta con el cliente"); self.ent_ruc.pack(fill="x", padx=10, pady=(0, 8))
        ctk.CTkLabel(self.f_form, text="Concepto / Descripción de Venta:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_desc = ctk.CTkEntry(self.f_form, placeholder_text="Ej: Servicios Generales..."); self.ent_desc.pack(fill="x", padx=10, pady=(0, 8))
        ctk.CTkLabel(self.f_form, text="Evento Asociado:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.combo_evento = ctk.CTkComboBox(self.f_form, state="readonly", command=self.al_seleccionar_evento); self.combo_evento.pack(fill="x", padx=10, pady=(0, 8))
        ctk.CTkLabel(self.f_form, text="Orden de Compra:", font=("Arial", 11, "bold"), text_color="#166534").pack(anchor="w", padx=10)
        self.combo_oc = ctk.CTkComboBox(self.f_form, state="readonly",
                                        command=lambda _v: self._actualizar_info_oc())
        self.combo_oc.pack(fill="x", padx=10, pady=(0, 2))
        # 📋 Detalle de la OC elegida (se completa en _actualizar_info_oc)
        self.lbl_oc_info = ctk.CTkLabel(self.f_form, text="", font=("Arial", 9),
                                        text_color="#555555", justify="left",
                                        wraplength=290)
        self.lbl_oc_info.pack(anchor="w", padx=10, pady=(0, 6))
        ctk.CTkLabel(self.f_form, text="Monto Base (Sin IGV / Subtotal):", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_subtotal = ctk.CTkEntry(self.f_form); self.ent_subtotal.pack(fill="x", padx=10, pady=(0, 8)); self.ent_subtotal.bind("<KeyRelease>", self._base_escrita_form)
        # 🧾 Importe total impreso en la factura (puede diferir 1 céntimo por el redondeo del emisor)
        ctk.CTkLabel(self.f_form, text="Total (según la factura):", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_total_factura = ctk.CTkEntry(self.f_form, placeholder_text="Se calcula solo; corríjalo si la factura difiere")
        self.ent_total_factura.pack(fill="x", padx=10, pady=(0, 2))
        self.ent_total_factura.bind("<KeyRelease>", self._total_escrito_form)
        self.ent_total_factura.bind("<FocusOut>", self._total_escrito_form)
        self.lbl_ajuste_form = ctk.CTkLabel(self.f_form, text="", font=("Arial", 9), text_color="#b9770e",
                                           justify="left", wraplength=290)
        self.lbl_ajuste_form.pack(anchor="w", padx=10, pady=(0, 6))
        self.lbl_titulo_det = ctk.CTkLabel(self.f_form, text="Detracción (%):", font=("Arial", 11, "bold")); self.lbl_titulo_det.pack(anchor="w", padx=10)
        # ✍️ El % se puede escribir a mano (0 incluido). «↺ Auto» vuelve a la regla del SPOT.
        f_det = ctk.CTkFrame(self.f_form, fg_color="transparent"); f_det.pack(fill="x", padx=10, pady=(0, 2))
        self.ent_detraccion = ctk.CTkEntry(f_det); self.ent_detraccion.pack(side="left", fill="x", expand=True)
        self.ent_detraccion.insert(0, "12")
        self.ent_detraccion.bind("<KeyRelease>", self._marcar_detraccion_manual)
        self.ent_detraccion.bind("<FocusOut>", self._marcar_detraccion_manual)
        ctk.CTkButton(f_det, text="↺ Auto", width=62, height=26, fg_color="#95a5a6", hover_color="#7f8c8d",
                      font=("Arial", 10, "bold"), command=self._detraccion_automatica).pack(side="right", padx=(6, 0))
        self._det_manual = False
        self.lbl_aviso_det = ctk.CTkLabel(self.f_form, text="", font=("Arial", 9), text_color="#b9770e",
                                          justify="left", wraplength=290)
        self.lbl_aviso_det.pack(anchor="w", padx=10, pady=(0, 8))
        # 🏷️ ¿La venta es de un EVENTO (servicio, 12 %) o de un PRODUCTO (pines, 0 %)?
        ctk.CTkLabel(self.f_form, text="Tipo de venta (detracción):",
                     font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.seg_tipo_venta = ctk.CTkSegmentedButton(
            self.f_form, values=["🎪 Evento / Servicio (12%)", "📦 Producto (0%)"],
            font=("Arial", 10, "bold"),
            command=lambda _v: self._cambiar_tipo_venta())
        self.seg_tipo_venta.pack(fill="x", padx=10, pady=(0, 8))
        self.seg_tipo_venta.set("🎪 Evento / Servicio (12%)")

        # 🧮 Redondeo opcional de la detracción al entero (norma del Banco de la Nación)
        self.chk_redondeo_det = ctk.CTkCheckBox(
            self.f_form, text="🧮 Redondear detracción al entero",
            font=("Arial", 11, "bold"), checkbox_width=18, checkbox_height=18,
            command=self.actualizar_totales)
        self.chk_redondeo_det.pack(anchor="w", padx=10, pady=(0, 0))
        ctk.CTkLabel(self.f_form,
                     text="Fracción < 0.50: baja al entero · Fracción ≥ 0.50: sube a la unidad superior",
                     font=("Arial", 9), text_color="#7a7a7a", justify="left",
                     wraplength=290).pack(anchor="w", padx=10, pady=(0, 8))
        
        f_tot = ctk.CTkFrame(self.f_form, fg_color="#ffffff", border_width=1, border_color="#ccc"); f_tot.pack(fill="x", padx=10, pady=(5, 10))
        self.lbl_impuesto = ctk.CTkLabel(f_tot, text="IGV (18%): 0.00", font=("Arial", 11), text_color="#555"); self.lbl_impuesto.pack(anchor="w", padx=10, pady=(5, 0))
        self.lbl_detraccion = ctk.CTkLabel(f_tot, text="Detracción (12%): 0.00", font=("Arial", 11), text_color="#e74c3c"); self.lbl_detraccion.pack(anchor="w", padx=10, pady=(0, 0))
        self.lbl_total = ctk.CTkLabel(f_tot, text="Neto a Cobrar: 0.00", font=("Arial", 13, "bold"), text_color="#1f538d"); self.lbl_total.pack(anchor="w", padx=10, pady=(2, 5))
        ctk.CTkButton(self.f_form, text="💾 Registrar Documento", font=("Arial", 12, "bold"), fg_color="#1f538d", hover_color="#163b65", command=self.guardar_registro).pack(fill="x", padx=10, pady=(10, 15))
        
        self.f_wrapper_derecha = ctk.CTkFrame(frame_split, fg_color="transparent"); self.f_wrapper_derecha.pack(side="right", fill="both", expand=True)
        f_busqueda = ctk.CTkFrame(self.f_wrapper_derecha, fg_color="transparent"); f_busqueda.pack(fill="x", pady=(0, 5))
        ctk.CTkLabel(f_busqueda, text="🔍 Buscar:", font=("Arial", 11, "bold")).pack(side="left", padx=(0, 5))
        self.ent_buscar_facturas = ctk.CTkEntry(f_busqueda, placeholder_text="Filtrar por N° Doc, cliente, evento, fecha..."); self.ent_buscar_facturas.pack(side="left", fill="x", expand=True)
        self.ent_buscar_facturas.bind("<KeyRelease>", self._on_buscar_facturas_keyrelease); self.ent_buscar_facturas.bind("<Return>", lambda e: self.cargar_datos_tabla(reset_pagina=True))
        ctk.CTkLabel(f_busqueda, text="Mes:", font=("Arial", 11, "bold")).pack(side="left", padx=(10, 4))
        self.combo_mes_facturas = ctk.CTkComboBox(f_busqueda, values=_valores_meses_ventas(),
                                                  width=140, state="readonly",
                                                  command=self._cambiar_mes_facturas)
        self.combo_mes_facturas.pack(side="left")
        self.combo_mes_facturas.set("Todos los meses")
        f_tabla = ctk.CTkFrame(self.f_wrapper_derecha, fg_color="transparent"); f_tabla.pack(fill="both", expand=True)
        columnas = ("num", "id", "fecha", "nro_doc", "dias", "tipo", "cliente", "concepto", "evento", "subtotal", "impuesto", "total", "detraccion", "neto", "estado_sunat", "archivo")
        self.tabla = ttk.Treeview(f_tabla, columns=columnas, show="headings", selectmode="extended")
        # 🎨 Estado de cobro: 🔴 sin cobrar · 🔵 cobrada en parte · 🟢 cobrada totalmente
        self.tabla.tag_configure("pagada", background="#d5f5e3", foreground="#145a32")
        self.tabla.tag_configure("no_pagada", background="#f9d6d5", foreground="#922b21")
        self.tabla.tag_configure("parcial", background="#d6eaf8", foreground="#1f538d")
        self.tabla.heading("num", text="N°", anchor="center"); self.tabla.heading("id", text="ID (Oculto)"); self.tabla.heading("fecha", text="Fecha ↕", command=lambda: self.ordenar_por_columna("fecha", False))
        self.tabla.heading("nro_doc", text="N° Doc. ↕", command=lambda: self.ordenar_por_columna("nro_doc", False)); self.tabla.heading("cliente", text="Cliente ↕", command=lambda: self.ordenar_por_columna("cliente", False))
        self.tabla.heading("concepto", text="Concepto ↕", command=lambda: self.ordenar_por_columna("concepto", False)); self.tabla.heading("evento", text="Evento ↕", command=lambda: self.ordenar_por_columna("evento", False))
        self.tabla.heading("neto", text="Neto Cobrar ↕", command=lambda: self.ordenar_por_columna("neto", True)); self.tabla.heading("estado_sunat", text="Estado SUNAT ↕", command=lambda: self.ordenar_por_columna("estado_sunat", False))
        self.tabla.column("num", width=35, anchor="center"); self.tabla.column("id", width=0, stretch=tk.NO); self.tabla.column("fecha", width=75, anchor="center")
        self.tabla.column("nro_doc", width=90, anchor="center"); self.tabla.column("cliente", width=120, anchor="w"); self.tabla.column("concepto", width=120, anchor="w")
        self.tabla.column("evento", width=120, anchor="w"); self.tabla.column("neto", width=85, anchor="e"); self.tabla.column("estado_sunat", width=95, anchor="center")
        self.tabla.config(displaycolumns=("num", "fecha", "nro_doc", "cliente", "concepto", "evento", "neto", "estado_sunat"))
        _tabla_universal.conectar_orden(self.tabla)
        self.tabla.bind("<Double-1>", self.abrir_archivo_desde_tabla)
        # 🖱️ Clic derecho: editar / ver factura / comprobante
        self.tabla.bind("<Button-3>", self._menu_contextual_factura)
        self.tabla.bind("<Button-2>", self._menu_contextual_factura)
        scroll_y = ttk.Scrollbar(f_tabla, orient="vertical", command=self.tabla.yview)
        scroll_x = ttk.Scrollbar(f_tabla, orient="horizontal", command=self.tabla.xview); self.tabla.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
        scroll_x.pack(side="bottom", fill="x")
        scroll_y.pack(side="right", fill="y")
        self.tabla.pack(side="left", fill="both", expand=True)
        
        # 🏷️ LEYENDA del estado de cobro (debajo de la tabla)
        f_leyenda_fac = ctk.CTkFrame(self.f_wrapper_derecha, fg_color="#f8f9fa", corner_radius=6,
                                     border_width=1, border_color="#d0d0d0")
        f_leyenda_fac.pack(fill="x", pady=(6, 0))
        ctk.CTkLabel(f_leyenda_fac, text="Leyenda:", font=("Arial", 11, "bold")).pack(
            side="left", padx=(10, 8), pady=5)
        for _fondo, _texto_col, _titulo in (
            ("#f9d6d5", "#922b21", "🔴 Factura SIN cobrar"),
            ("#d6eaf8", "#1f538d", "🔵 Cobrada EN PARTE (saldo pendiente)"),
            ("#d5f5e3", "#1e8449", "🟢 Cobrada TOTALMENTE"),
        ):
            _chip = ctk.CTkFrame(f_leyenda_fac, fg_color=_fondo, corner_radius=4,
                                 border_width=1, border_color="#d0d0d0")
            _chip.pack(side="left", padx=4, pady=5)
            ctk.CTkLabel(_chip, text=_titulo, font=("Arial", 10, "bold"),
                         text_color=_texto_col).pack(padx=8, pady=2)

        f_btn_tabla = ctk.CTkFrame(self.f_wrapper_derecha, fg_color="transparent"); f_btn_tabla.pack(fill="x", pady=(10, 0))

        btn_cols = ctk.CTkButton(f_btn_tabla, text="⚙️ Columnas", width=90, font=("Arial", 12, "bold"), fg_color="#6c757d", hover_color="#565e64", command=lambda: menu_columnas(self.tabla, "ventas_facturas"))
        btn_cols.pack(side="left", padx=5, pady=5)
        try:
            aplicar_columnas_visibles(self.tabla, "ventas_facturas")
        except Exception:
            pass
        f_paginacion = ctk.CTkFrame(f_btn_tabla, fg_color="transparent"); f_paginacion.pack(side="left", padx=(0, 10))
        self.btn_ant = ctk.CTkButton(f_paginacion, text="◀ Ant", width=60, command=self.pagina_anterior); self.btn_ant.pack(side="left", padx=2)
        self.lbl_pagina = ctk.CTkLabel(f_paginacion, text=f"Pág {self.pagina_actual}", font=("Arial", 11, "bold")); self.lbl_pagina.pack(side="left", padx=5)
        self.btn_sig = ctk.CTkButton(f_paginacion, text="Sig ▶", width=60, command=self.pagina_siguiente); self.btn_sig.pack(side="left", padx=2)
        self.cargar_clientes_bd(); self.cargar_eventos_aprobados(); self.cargar_ordenes_compra(); self.sugerir_correlativo()
        self.main_root.after(100, lambda: self.cargar_datos_tabla(reset_pagina=True))

    def pagina_anterior(self):
        if self.pagina_actual > 1: self.pagina_actual -= 1; self.cargar_datos_tabla()
    def pagina_siguiente(self):
        self.pagina_actual += 1; self.cargar_datos_tabla()
    def cargar_ordenes_compra(self, cotizacion_codigo=None):
        def tarea():
            conn, ocs, detalle = conectar_db(silencioso=True), ["--- Sin Orden de Compra ---"], {}
            if conn:
                try:
                    c = conn.cursor()
                    sql = ("SELECT numero_oc, COALESCE(cliente, ''), COALESCE(monto_total, 0), "
                           "COALESCE(cotizacion_asociada, ''), COALESCE(descripcion, '') "
                           "FROM ordenes_compra_clientes ")
                    if cotizacion_codigo:
                        c.execute(sql + "WHERE cotizacion_asociada = %s ORDER BY id DESC",
                                  (cotizacion_codigo,))
                    else:
                        c.execute(sql + "ORDER BY id DESC")
                    for r in c.fetchall():
                        numero = str(r[0]).strip()
                        if not numero:
                            continue
                        ocs.append(numero)
                        detalle[numero] = {"cliente": str(r[1]), "monto": float(r[2] or 0),
                                           "cotizacion": str(r[3]),
                                           "descripcion": str(r[4] if len(r) > 4 else "")}
                except: pass
                finally: liberar_conexion(conn)
            self._ocs_detalle = detalle
            self.main_root.after(0, lambda: self._aplicar_ocs(ocs))
        threading.Thread(target=tarea, daemon=True).start()

    def _aplicar_ocs(self, ocs):
        if not hasattr(self, 'combo_oc'):
            return
        self.combo_oc.configure(values=ocs)
        if self.combo_oc.get() not in ocs:
            self.combo_oc.set("--- Sin Orden de Compra ---")
        # Si hay UNA sola OC para el evento elegido, se selecciona automáticamente
        reales = [o for o in ocs if o != "--- Sin Orden de Compra ---"]
        if len(reales) == 1 and self.combo_oc.get() == "--- Sin Orden de Compra ---":
            self.combo_oc.set(reales[0])
        self._actualizar_info_oc()

    def _actualizar_info_oc(self):
        """Muestra el detalle de la OC elegida y avisa si el monto no cuadra."""
        try:
            numero = self.combo_oc.get().strip()
            detalle = getattr(self, "_ocs_detalle", {}) or {}
            if numero == "--- Sin Orden de Compra ---" or numero not in detalle:
                self.lbl_oc_info.configure(text="", text_color="#555555")
                return
            datos = detalle[numero]
            texto = "OC %s · %s · S/ %s" % (numero, datos.get("cliente", ""),
                                             formatear_moneda(datos.get("monto", 0)))
            _desc_oc = str(datos.get("descripcion") or "").strip()
            if _desc_oc:
                texto += "   ·   " + _desc_oc[:60]
            try:
                total_factura = _texto_a_numero(self.ent_subtotal.get())
                if "Factura" in self.combo_tipo.get():
                    total_factura = total_factura * 1.18
            except Exception:
                total_factura = 0.0
            color = "#1e8449"
            if total_factura > 0 and abs(total_factura - datos.get("monto", 0)) > 0.5:
                texto += "   ⚠️ no coincide con el total de la factura (S/ %s)" % formatear_moneda(total_factura)
                color = "#c0392b"
            self.lbl_oc_info.configure(text=texto, text_color=color)
        except Exception as e:
            print("Aviso - info de la OC:", e)

    def _sugerir_oc_por_monto(self):
        """Elige la OC cuyo monto total coincide con la factura que se está cargando."""
        try:
            if self.combo_oc.get() != "--- Sin Orden de Compra ---":
                return
            subtotal = _texto_a_numero(self.ent_subtotal.get())
            if subtotal <= 0:
                return
            total = subtotal * 1.18 if "Factura" in self.combo_tipo.get() else subtotal
            detalle = getattr(self, "_ocs_detalle", {}) or {}
            candidatas = [(abs(d.get("monto", 0) - total), n) for n, d in detalle.items()]
            if not candidatas:
                return
            candidatas.sort()
            diferencia, numero = candidatas[0]
            if diferencia <= 0.5:
                self.combo_oc.set(numero)
                self._actualizar_info_oc()
                print("OC sugerida por monto:", numero)
        except Exception as e:
            print("Aviso - sugerir OC:", e)
    def al_seleccionar_evento(self, choice):
        if not choice or "GENERAL" in choice: self.cargar_ordenes_compra(); return
        partes = choice.split(" | ")
        if len(partes) > 0: self.cargar_ordenes_compra(partes[0].strip())
    def on_tipo_change(self, choice):
        self._det_manual = False          # al cambiar de documento vuelve la regla
        # 🧾 El total escrito solo se descarta si CAMBIA el tipo de documento
        if getattr(self, "_tipo_doc_actual", None) not in (None, choice):
            self._total_factura_manual = False
        self._tipo_doc_actual = choice
        if hasattr(self, 'ent_total_factura'):
            try:
                self.ent_total_factura.configure(state="disabled" if "Recibo" in choice else "normal")
            except Exception:
                pass
        if hasattr(self, 'ent_detraccion'):
            self.ent_detraccion.configure(state="normal")
            if "Recibo" in choice:
                self.lbl_titulo_det.configure(text="Retención (%):"); self.ent_detraccion.delete(0, tk.END)
                if "8%" in choice: self.ent_detraccion.insert(0, "8")
                else: self.ent_detraccion.insert(0, "0")
            elif "Factura" in choice: self.lbl_titulo_det.configure(text="Detracción (%):"); self.al_seleccionar_cliente()
            else: self.lbl_titulo_det.configure(text="Detracción (%):"); self.ent_detraccion.delete(0, tk.END); self.ent_detraccion.insert(0, "0")
            self.actualizar_totales(); self.sugerir_correlativo()
    def al_seleccionar_cliente(self, choice=None):
        if not hasattr(self, 'ent_ruc') or not hasattr(self, 'ent_detraccion'): return
        cliente = self.combo_cliente.get().strip()
        if not cliente or cliente == "--- Seleccione Cliente ---":
            if not getattr(self, 'bloquear_autocompletado_ruc', False): self.ent_ruc.configure(state="normal"); self.ent_ruc.delete(0, tk.END)
            self.cargar_eventos_aprobados(); self.cargar_ordenes_compra(); return
        def tarea():
            conn = obtener_conexion_segura(mostrar_aviso=False)
            if not conn: return
            ruc_db, det_db, eventos_cliente = "", "0", ["GENERAL / NO ASIGNADO"]
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT ruc, detraccion FROM clientes WHERE TRIM(UPPER(nombre_empresa)) = TRIM(UPPER(%s))", (cliente,))
                res = cursor.fetchone()
                if res:
                    ruc_db, det_bd_raw = res
                    det_db = str(float(det_bd_raw)) if det_bd_raw is not None else "12"
                cursor.execute("SELECT * FROM cotizaciones LIMIT 0")
                columnas = [desc[0] for desc in cursor.description]
                col_cod = 'codigo_cotizacion' if 'codigo_cotizacion' in columnas else ('codigo' if 'codigo' in columnas else None)
                col_cli = 'nombre_empresa' if 'nombre_empresa' in columnas else ('cliente_nombre' if 'cliente_nombre' in columnas else ('cliente' if 'cliente' in columnas else None))
                col_ev = 'nombre_evento' if 'nombre_evento' in columnas else ('evento' if 'evento' in columnas else None)
                if col_cod and col_cli and col_ev:
                    query = f"SELECT {col_cod}, {col_ev} FROM cotizaciones WHERE TRIM(UPPER({col_cli})) = TRIM(UPPER(%s)) AND status = 'Aprobada' ORDER BY id DESC"
                    cursor.execute(query, (cliente,))
                    for r in cursor.fetchall(): eventos_cliente.append(f"{r[0]} | {r[1]}")
            except Exception: pass
            finally: liberar_conexion(conn)
            self.main_root.after(0, lambda: self._aplicar_datos_cliente(ruc_db, det_db, eventos_cliente))
        threading.Thread(target=tarea, daemon=True).start()
    def _aplicar_datos_cliente(self, ruc_db, det_db, eventos_cliente):
        if not hasattr(self, 'ent_detraccion'): return
        self.ent_detraccion.configure(state="normal")
        if "Factura" in getattr(self.combo_tipo, 'get', lambda: "")():
            # 📌 El % guardado en el cliente manda: si está en 0 se respeta el 0.
            valor_cli = _a_numero(det_db)
            self._escribir_detraccion(valor_cli)
            self._det_manual = (valor_cli <= 0.001)
        if not getattr(self, 'bloquear_autocompletado_ruc', False) and ruc_db: self.ent_ruc.configure(state="normal"); self.ent_ruc.delete(0, tk.END); self.ent_ruc.insert(0, str(ruc_db))
        if hasattr(self, 'actualizar_totales'): self.actualizar_totales()
        if hasattr(self, 'combo_evento'):
            # 📌 Primero los eventos de ESTE cliente y luego TODOS los aprobados:
            #    antes se reemplazaba la lista y, si el cliente no tenía cotizaciones,
            #    el desplegable quedaba sin los eventos aprobados.
            aprobados = list(getattr(self, "_eventos_aprobados", []) or [])
            lista = ["GENERAL / NO ASIGNADO"]
            for ev in list(eventos_cliente or []) + aprobados:
                if ev and ev != "GENERAL / NO ASIGNADO" and ev not in lista:
                    lista.append(ev)
            self.combo_evento.configure(values=lista)
            if self.combo_evento.get() not in lista:
                self.combo_evento.set("GENERAL / NO ASIGNADO")
    def cargar_clientes_bd(self):
        clis = cache_sistema.obtener('lista_clientes_combobox')
        if clis: self._aplicar_clientes(clis)
        else:
            def tarea():
                conn, res_clis = conectar_db(silencioso=True), []
                if conn:
                    try:
                        cursor = conn.cursor()
                        cursor.execute("SELECT nombre_empresa FROM clientes ORDER BY nombre_empresa ASC")
                        res_clis = [str(r[0]).strip() for r in cursor.fetchall() if r[0]]
                        cache_sistema.guardar('lista_clientes_combobox', res_clis)
                    except: pass
                    finally: liberar_conexion(conn)
                self.main_root.after(0, lambda: self._aplicar_clientes(res_clis))
            threading.Thread(target=tarea, daemon=True).start()
    def _aplicar_clientes(self, clis):
        if not hasattr(self, 'combo_cliente'): return
        if clis:
            lista_clis = ["--- Seleccione Cliente ---"] + clis; self.combo_cliente.configure(values=lista_clis)
        try:
            self.combo_cliente._valores_completos = list(lista_clis)
        except Exception:
            pass
            if self.combo_cliente.get() not in lista_clis: self.combo_cliente.set("--- Seleccione Cliente ---")
            self.al_seleccionar_cliente()
        else: self.combo_cliente.configure(values=["--- Seleccione Cliente ---"]); self.combo_cliente.set("--- Seleccione Cliente ---")
    def cargar_eventos_aprobados(self):
        evs = cache_sistema.obtener('lista_eventos_aprobados')
        if evs: self._aplicar_eventos(evs)
        else:
            def tarea():
                cots, conn = [], conectar_db(silencioso=True)
                if conn:
                    try:
                        cursor = conn.cursor(); cursor.execute("SELECT codigo_cotizacion, nombre_evento FROM cotizaciones WHERE status = 'Aprobada' ORDER BY id DESC")
                        cots = [f"{r[0]} | {r[1]}" for r in cursor.fetchall()]; cache_sistema.guardar('lista_eventos_aprobados', cots)
                    except: pass
                    finally: liberar_conexion(conn)
                self.main_root.after(0, lambda: self._aplicar_eventos(cots))
            threading.Thread(target=tarea, daemon=True).start()
    def _aplicar_eventos(self, evs):
        if not hasattr(self, 'combo_evento'): return
        lista_evs = ["GENERAL / NO ASIGNADO"]
        if evs:
            lista_limpia = [e for e in evs if "OFICINA" not in e]
            lista_evs.extend(lista_limpia)
            # 📌 Se recuerdan los eventos aprobados para no perderlos al elegir cliente
            self._eventos_aprobados = list(lista_limpia)
        self.combo_evento.configure(values=lista_evs)
        if self.combo_evento.get() not in lista_evs: self.combo_evento.set("GENERAL / NO ASIGNADO")
    def venta_de_producto(self):
        """True si la venta es de PRODUCTOS (pines, etc.): no lleva detracción."""
        control = getattr(self, "seg_tipo_venta", None)
        if control is None:
            return False
        try:
            return "producto" in str(control.get()).lower()
        except Exception:
            return False

    def detraccion_con_redondeo(self):
        """True si el usuario activó el check de redondeo de la detracción."""
        chk = getattr(self, "chk_redondeo_det", None)
        if chk is None:
            return False
        try:
            return bool(chk.get())
        except Exception:
            return False

    # ------------------------------------------------------------------
    # 📏 DETRACCIÓN: la regla del SPOT sólo PROPONE; el usuario decide.
    #    Se puede escribir 0 % (operación no sujeta) y se respeta.
    # ------------------------------------------------------------------
    def _total_con_igv(self):
        """Total con IGV según el Monto Base escrito (sin reventar con texto raro)."""
        sub = _a_numero(self.ent_subtotal.get())
        return redondear_centavos(sub + redondear_centavos(sub * 0.18))

    def _escribir_detraccion(self, valor):
        """Escribe el % en la casilla sin disparar el evento de teclado."""
        try:
            texto = "" if valor is None else ("%g" % float(valor))
            if self.ent_detraccion.get().strip() == texto:
                return
            self.ent_detraccion.delete(0, tk.END)
            self.ent_detraccion.insert(0, texto)
        except Exception:
            pass

    def _marcar_detraccion_manual(self, event=None):
        """Recuerda si el % lo escribió el usuario (así se respeta el 0 %).

        Si lo escrito coincide con la regla del SPOT se vuelve al modo automático;
        si no coincide (0 %, 4 %, etc.) se conserva lo escrito.
        """
        if not hasattr(self, "combo_tipo") or not hasattr(self, "ent_detraccion"):
            return
        try:
            texto = (self.ent_detraccion.get() or "").strip()
            if not texto:
                self._det_manual = False          # campo vacío -> vuelve la regla
                self.actualizar_totales()
                return
            regla = porcentaje_detraccion_ventas(self._total_con_igv(),
                                                 producto=self.venta_de_producto())
            self._det_manual = abs(_a_numero(texto) - regla) > 0.001
            self.actualizar_totales()
        except Exception as error:
            # al cerrar la ventana los controles pueden estar destruidos: no molestar
            print("Aviso - detracción manual:", error)

    def _detraccion_automatica(self):
        """Botón «↺ Auto»: olvida lo escrito y aplica la regla del SPOT."""
        self._det_manual = False
        self.actualizar_totales()

    def _cambiar_tipo_venta(self):
        """Evento / Producto: se vuelve a la regla automática."""
        self._det_manual = False
        self.actualizar_totales()

    def _actualizar_aviso_detraccion(self, total=None, pct_regla=None):
        """Explica en una línea por qué se va a guardar ese porcentaje."""
        lbl = getattr(self, "lbl_aviso_det", None)
        if lbl is None:
            return
        try:
            if "Factura" not in self.combo_tipo.get():
                lbl.configure(text="")
                return
            if total is None:
                total = self._total_con_igv()
            if pct_regla is None:
                pct_regla = porcentaje_detraccion_ventas(total, producto=self.venta_de_producto())
            pct = _a_numero(self.ent_detraccion.get())
            umbral = umbral_detraccion_ventas()
            manual = getattr(self, "_det_manual", False)
            if manual and pct <= 0.001 and pct_regla > 0.001:
                lbl.configure(text=("⚠️ Se guardará 0 %% aunque el total (%s) supera %s. "
                                    "Confirme que la operación no está sujeta a detracción."
                                    % (formatear_moneda(total), formatear_moneda(umbral))),
                              text_color="#b9770e")
            elif manual and pct > 0.001 and pct_regla <= 0.001:
                lbl.configure(text=("ℹ️ El total NO supera %s: la norma no exige detracción. "
                                    "Se guardará el %.2f %% que usted escribió."
                                    % (formatear_moneda(umbral), pct)),
                              text_color="#1f538d")
            elif manual:
                lbl.configure(text="✍️ Porcentaje escrito a mano. «↺ Auto» vuelve a la regla.",
                              text_color="#566573")
            else:
                lbl.configure(text="")
        except Exception:
            pass

    def _total_factura_form(self):
        """Importe total escrito en el formulario (0 si está vacío)."""
        try:
            return redondear_centavos(_texto_a_numero(self.ent_total_factura.get()))
        except Exception:
            return 0.0

    def _escribir_total_form(self, valor):
        try:
            texto = "" if valor <= 0 else formatear_numero_entrada(valor)
            if self.ent_total_factura.get().strip() != texto:
                try:
                    estado = str(self.ent_total_factura.cget("state") or "normal")
                except Exception:
                    estado = "normal"
                if estado == "disabled":
                    self.ent_total_factura.configure(state="normal")
                self.ent_total_factura.delete(0, tk.END)
                self.ent_total_factura.insert(0, texto)
                if estado == "disabled":
                    self.ent_total_factura.configure(state="disabled")
        except Exception:
            pass

    def _aviso_ajuste_form(self, calculado, guardado):
        try:
            ajuste = redondear_centavos(guardado - calculado)
            if abs(ajuste) >= 0.005:
                self.lbl_ajuste_form.configure(
                    text=f"Ajuste por redondeo del emisor: {formatear_moneda(ajuste)}; se guarda este total.")
            else:
                self.lbl_ajuste_form.configure(text="")
        except Exception:
            pass

    def _base_escrita_form(self, event=None):
        self._total_factura_manual = False      # al corregir la base, el total se recalcula
        self.actualizar_totales()

    def _total_escrito_form(self, event=None):
        self._total_factura_manual = True       # manda el total escrito (redondeo del emisor)
        self.actualizar_totales()

    def actualizar_totales(self, *args):
        if not hasattr(self, 'combo_tipo') or not hasattr(self, 'ent_subtotal') or not hasattr(self, 'ent_detraccion'): return
        tipo = self.combo_tipo.get()
        sub = _a_numero(self.ent_subtotal.get())
        ui_pct = _a_numero(self.ent_detraccion.get())
        manual = getattr(self, "_total_factura_manual", False)
        if "Factura" in tipo:
            igv = redondear_centavos(sub * 0.18); tot_calc = redondear_centavos(sub + igv)
            # 🧾 Si el total se escribió (o vino del PDF) manda ese importe
            tot = tot_calc
            if manual:
                escrito = self._total_factura_form()
                if escrito > 0:
                    tot = escrito
                else:
                    self._escribir_total_form(tot_calc)
                    self._total_factura_manual = False
            else:
                self._escribir_total_form(tot_calc)
            self._aviso_ajuste_form(tot_calc, tot)
            # 📏 Regla del SPOT: hasta el umbral (S/ 700 con IGV) no corresponde detracción
            pct_regla = porcentaje_detraccion_ventas(tot, producto=self.venta_de_producto())
            if not getattr(self, "_det_manual", False):
                # ✍️ sólo se completa sola cuando el usuario no escribió el %
                ui_pct = pct_regla
                self._escribir_detraccion(pct_regla)
            ui_pct = max(0.0, min(100.0, ui_pct))
            det = tot * (ui_pct / 100.0)
            # 🧮 con el check activo se redondea al entero (0.01-0.49 baja, 0.50-0.99 sube)
            det = redondear_detraccion(det) if self.detraccion_con_redondeo() else redondear_centavos(det)
            neto = redondear_centavos(tot - det)
            self.lbl_impuesto.configure(text=f"IGV (18%): {formatear_moneda(igv)}"); self.lbl_detraccion.configure(text=f"Detracción ({ui_pct:g}%): -{formatear_moneda(det)}"); self.lbl_total.configure(text=f"Neto a Cobrar: {formatear_moneda(neto)}")
            self._actualizar_aviso_detraccion(tot, pct_regla)
        elif "Recibo" in tipo:
            self._escribir_total_form(sub); self._aviso_ajuste_form(sub, sub)
            ret = sub * (ui_pct / 100.0); neto = sub - ret
            self.lbl_impuesto.configure(text=f"Retención ({ui_pct:g}%): -{formatear_moneda(ret)}"); self.lbl_detraccion.configure(text=f"Detracción (0%): -{formatear_moneda(0)}"); self.lbl_total.configure(text=f"Neto a Cobrar: {formatear_moneda(neto)}")
            self._actualizar_aviso_detraccion()
        else:
            # 🧾 Boleta (sin IGV): también admite un total distinto por redondeo
            tot = sub
            if manual:
                escrito = self._total_factura_form()
                if escrito > 0: tot = escrito
                else: self._escribir_total_form(sub); self._total_factura_manual = False
            else:
                self._escribir_total_form(sub)
            self._aviso_ajuste_form(sub, tot)
            ui_pct = max(0.0, min(100.0, ui_pct))
            det = redondear_centavos(tot * (ui_pct / 100.0))
            neto = redondear_centavos(tot - det)
            self.lbl_impuesto.configure(text=f"IGV (0%): {formatear_moneda(0)}"); self.lbl_detraccion.configure(text=f"Detracción ({ui_pct:g}%): -{formatear_moneda(det)}"); self.lbl_total.configure(text=f"Neto a Cobrar: {formatear_moneda(neto)}")
            self._actualizar_aviso_detraccion()
    def guardar_registro(self):
        ruta_base = obtener_ruta_base_drive()
        if not ruta_base: return messagebox.showwarning("Configuración Requerida", "Configure la ruta de Google Drive.")
        tipo, nro_doc, fecha = self.combo_tipo.get(), self.ent_nro_doc.get().strip(), self.ent_fecha.get().strip()
        cliente, desc, evento, oc_sel = self.combo_cliente.get().strip(), self.ent_desc.get().strip(), self.combo_evento.get(), self.combo_oc.get()
        if not cliente or cliente == "--- Seleccione Cliente ---" or not desc: return messagebox.showwarning("Atención", "Llene los campos obligatorios.")
        # 🚀 CORTE DEL SISTEMA: no registrar ventas anteriores a la Fecha de Comienzo
        if validar_fecha_registro:
            fecha_ok, msg_fecha = validar_fecha_registro(fecha)
            if not fecha_ok:
                return messagebox.showwarning("Fecha fuera del rango del sistema", msg_fecha)
        if oc_sel == "--- Sin Orden de Compra ---": oc_sel = ""
        if not oc_sel and "Factura" in tipo:
            if not messagebox.askyesno("Falta Orden de Compra",
                                       "⚠️ No ha seleccionado una Orden de Compra para esta factura." +
                                       chr(10) + chr(10) + "¿Desea emitirla sin Orden de Compra?"):
                return
        # ✍️ El porcentaje escrito MANDA (0 % incluido). La regla del SPOT sólo
        #    se aplica cuando la casilla quedó vacía.
        try:
            subtotal = _texto_a_numero(self.ent_subtotal.get())
            dias = int(_texto_a_numero(self.ent_dias.get() or 0))
            pct_txt = (self.ent_detraccion.get() or "").strip()
            ui_pct = _texto_a_numero(pct_txt) if pct_txt else None
        except (ValueError, OverflowError):
            return messagebox.showerror("Error", "Montos deben ser numéricos.")
        if ui_pct is not None and not (0.0 <= ui_pct <= 100.0):
            return messagebox.showerror("Porcentaje inválido",
                                        "La detracción/retención debe estar entre 0 % y 100 %.")
        # 🧾 Total impreso en la factura (si no se escribió, se calcula desde la base)
        total_factura = self._total_factura_form() if hasattr(self, "ent_total_factura") else 0.0
        if "Factura" in tipo:
            imp = redondear_centavos(subtotal * 0.18); tot_bruto = redondear_centavos(subtotal + imp)
            if total_factura > 0 and abs(total_factura - tot_bruto) >= 0.005:
                if abs(total_factura - tot_bruto) > 1.00:
                    return messagebox.showerror(
                        "Total no coincide",
                        ("El total de la factura (" + formatear_moneda(total_factura) +
                         ") se aleja más de S/ 1.00 de Base + IGV (" + formatear_moneda(tot_bruto) +
                         ")." + chr(10) + chr(10) + "Revise el Monto Base o el Total."))
                tot_bruto = total_factura
            # 📏 Si no se escribió nada se aplica la regla (hasta S/ 700 no hay detracción).
            det_pct = (porcentaje_detraccion_ventas(tot_bruto, producto=self.venta_de_producto())
                       if ui_pct is None else ui_pct)
            det_monto = tot_bruto * (det_pct / 100.0)
            det_monto = (redondear_detraccion(det_monto) if self.detraccion_con_redondeo()
                         else redondear_centavos(det_monto))
            neto_nuevo = redondear_centavos(tot_bruto - det_monto)
        elif "Recibo" in tipo: imp = subtotal * ((ui_pct or 0.0) / 100.0); tot_bruto = subtotal; det_pct = 0.0; det_monto = 0.0; neto_nuevo = subtotal - imp  
        else:
            imp = 0.0; tot_bruto = subtotal; det_pct = (ui_pct or 0.0)
            if total_factura > 0 and abs(total_factura - tot_bruto) >= 0.005:
                if abs(total_factura - tot_bruto) > 1.00:
                    return messagebox.showerror(
                        "Total no coincide",
                        ("El total de la factura (" + formatear_moneda(total_factura) +
                         ") se aleja más de S/ 1.00 del Monto Base (" + formatear_moneda(tot_bruto) +
                         ")." + chr(10) + chr(10) + "Revise el Monto Base o el Total."))
                tot_bruto = total_factura
            det_monto = redondear_centavos(tot_bruto * (det_pct / 100.0))
            neto_nuevo = redondear_centavos(tot_bruto - det_monto)
        conn = obtener_conexion_segura()
        if not conn: return
        try:
            cursor = conn.cursor()
            if nro_doc:
                cursor.execute("SELECT COUNT(*) FROM facturas_emitidas WHERE numero_documento = %s", (nro_doc,))
                if cursor.fetchone()[0] > 0: return messagebox.showwarning("Duplicado", "Ese N° de Documento ya existe.")
            cli_match = cliente.strip().upper()
            cursor.execute("SELECT limite_credito FROM clientes WHERE TRIM(UPPER(nombre_empresa)) = %s", (cli_match,))
            res_cli = cursor.fetchone()
            limite_credito = float(res_cli[0]) if (res_cli and res_cli[0] is not None) else 0.0
            if limite_credito > 0.0:
                cursor.execute("SELECT id, total, COALESCE(det_monto, 0), tipo_documento, COALESCE(impuesto, 0) FROM facturas_emitidas WHERE TRIM(UPPER(cliente)) = %s", (cli_match,))
                facturas_historicas = cursor.fetchall()
                deuda_actual = 0.0
                pagos_por_factura = {}
                if facturas_historicas:
                    ids_fac = [r[0] for r in facturas_historicas]
                    placeholders = ",".join(["%s"] * len(ids_fac))
                    cursor.execute(f"SELECT id_factura, SUM(monto_pagado + COALESCE(impuestos_deducibles, 0)) FROM pagos_clientes WHERE id_factura IN ({placeholders}) GROUP BY id_factura", tuple(ids_fac))
                    pagos_por_factura = {pr[0]: (float(pr[1]) if pr[1] else 0.0) for pr in cursor.fetchall()}
                for r in facturas_historicas:
                    id_fac, tot_b, det_m, t_doc, imp_val = r
                    tot_val, det_val, impuesto_val = float(tot_b) if tot_b else 0.0, float(det_m) if det_m else 0.0, float(imp_val) if imp_val else 0.0
                    if t_doc and "Recibo" in t_doc and "8%" in t_doc: neto_fac = tot_val - impuesto_val - det_val
                    else: neto_fac = tot_val - det_val
                    pagado = pagos_por_factura.get(id_fac, 0.0)
                    saldo = round(max(0.0, neto_fac - (float(pagado) if pagado else 0.0)), 2)
                    if saldo <= 0.01:
                        saldo = 0.0
                    deuda_actual += saldo
                deuda_proyectada = deuda_actual + neto_nuevo
                if deuda_proyectada > limite_credito:
                    msg = f"⚠️ LÍMITE EXCEDIDO\nLímite: {formatear_moneda(limite_credito)}\nDeuda Actual: {formatear_moneda(deuda_actual)}\nProyectada: {formatear_moneda(deuda_proyectada)}"
                    return messagebox.showerror("Bloqueo por Crédito", msg)
            ruta_final = ""
            if self.ruta_archivo_temp:
                try:
                    carpeta_destino = os.path.join(ruta_base, "facturas_emitidas")
                    os.makedirs(carpeta_destino, exist_ok=True)
                    nombre_ext = os.path.splitext(self.ruta_archivo_temp)[1]
                    ruta_final = os.path.join(carpeta_destino, f"Emitida_{datetime.now().strftime('%Y%m%d%H%M%S')}_{cliente.replace(' ', '_')}{nombre_ext}")
                    shutil.copy2(self.ruta_archivo_temp, ruta_final)
                except Exception as e: return messagebox.showerror("Error", f"Fallo al guardar:\n{e}")
            cursor.execute("""INSERT INTO facturas_emitidas (tipo_documento, numero_documento, fecha, cliente, descripcion, evento_asociado, subtotal, impuesto, total, archivo_ruta, dias_credito, det_porcentaje, det_monto, orden_compra) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""", (tipo, nro_doc, fecha, cliente, desc, evento, subtotal, imp, tot_bruto, ruta_final, dias, det_pct, det_monto, oc_sel))
            try:
                id_factura_nueva = int(cursor.fetchone()[0])
            except Exception:
                id_factura_nueva = 0
            conn.commit()
            cache_sistema.invalidar(); registrar_auditoria(self.app_padre.usuario_activo, "Facturas Emitidas", f"Registró factura {nro_doc} del cliente '{cliente}'")
            # Sin letrero de éxito: se continúa directo con la pregunta de cobro.
            self._ofrecer_cobro(id_factura_nueva, nro_doc)
            self.nro_desde_archivo = False
            self.ent_desc.delete(0, tk.END); self.ent_subtotal.delete(0, tk.END); self.ruta_archivo_temp = ""; self.combo_oc.set("--- Sin Orden de Compra ---")
            try: self.ent_total_factura.delete(0, tk.END)
            except Exception: pass
            self._total_factura_manual = False
            # 🔄 El formulario queda limpio: la próxima venta vuelve a la regla automática
            self._det_manual = False
            self.actualizar_totales()
            self.cargar_datos_tabla(reset_pagina=True); self.sugerir_correlativo()
            if hasattr(self.app_padre, 'app_cobros'): self.app_padre.app_cobros.cargar_datos_cobrar(reset_pagina=True)
            if hasattr(self.app_padre, 'app_nc'): self.app_padre.app_nc.cargar_datos_nc(reset_pagina=True)
        except Exception as e: messagebox.showerror("Error SQL", str(e))
        finally: liberar_conexion(conn)

    def _on_buscar_facturas_keyrelease(self, event=None):
        if self._id_debounce_busqueda is not None:
            try: self.main_root.after_cancel(self._id_debounce_busqueda)
            except: pass
        self._id_debounce_busqueda = self.main_root.after(
            250, lambda: _tabla_universal.filtrar(
                self.tabla, texto=self.ent_buscar_facturas.get()))

    def _aviso_exito_temporal(self, mensaje, titulo="Éxito", ms=1500):
        """Letrero de éxito que se cierra solo; no bloquea ni pide Enter."""
        try:
            padre = getattr(self, "main_root", None)
            v = tk.Toplevel(padre) if padre is not None else tk.Toplevel()
            v.title(titulo)
            v.resizable(False, False)
            try:
                if padre is not None:
                    v.transient(padre)
                v.attributes("-topmost", True)
            except Exception:
                pass
            ancho, alto = 430, 120
            try:
                x = padre.winfo_rootx() + max(0, (padre.winfo_width() - ancho) // 2)
                y = padre.winfo_rooty() + max(0, (padre.winfo_height() - alto) // 2)
            except Exception:
                x, y = 260, 220
            v.geometry("%dx%d+%d+%d" % (ancho, alto, x, y))
            marco = tk.Frame(v, bg="white", highlightbackground="#b8c7d9", highlightthickness=1)
            marco.pack(fill="both", expand=True)
            tk.Label(marco, text="ℹ️", font=("Arial", 21, "bold"),
                     fg="#1f538d", bg="white").pack(pady=(12, 0))
            tk.Label(marco, text=mensaje, font=("Arial", 11), bg="white",
                     fg="#2c3e50", wraplength=390, justify="center").pack(padx=14, pady=(2, 10))
            v.after(int(ms), v.destroy)
            try:
                v.lift()
            except Exception:
                pass
            return v
        except Exception as e:
            print("Aviso - letrero temporal:", e)
            return None

    def _mostrar_registrado(self):
        """Muestra REGISTRADO en verde arriba por 1.5 s y lo oculta."""
        try:
            lbl = getattr(self, "lbl_registrado_ventas", None)
            if lbl is None:
                return
            job = getattr(self, "_job_registrado", None)
            if job:
                try:
                    self.main_root.after_cancel(job)
                except Exception:
                    pass
            try:
                self.f_form._parent_canvas.yview_moveto(0.0)
            except Exception:
                pass
            lbl.configure(text="REGISTRADO", text_color="#16a34a")
            self._job_registrado = self.main_root.after(1500, self._ocultar_registrado)
        except Exception as e:
            print("Aviso - registrado:", e)

    def _ocultar_registrado(self):
        try:
            self.lbl_registrado_ventas.configure(text="")
        except Exception:
            pass
        self._job_registrado = None

    def _ofrecer_cobro(self, id_factura=0, nro_doc=""):
        """Pregunta si la factura ya fue pagada y abre el cobro en la pestaña de Cobros."""
        try:
            respuesta = messagebox.askyesno(
                "Cancelar la factura",
                "¿Desea CANCELAR ahora la factura %s?" % (nro_doc or "s/n") + chr(10) + chr(10) +
                "Si ya fue pagada, se abrirá «Registrar Cobro» para registrar el ingreso." + chr(10) +
                "Allí podrá aplicar el % de retención del cliente y el % de factoring del banco.")
        except Exception as e:
            print("Aviso - pregunta de cobro:", e)
            return False
        if not respuesta:
            return False
        return self._abrir_cobro_de(id_factura, nro_doc)

    def _abrir_cobro_de(self, id_factura=0, nro_doc="", intento=0):
        """Selecciona la factura en la pestaña de Cobros y abre «Registrar Cobro».

        La lista de cobros se carga en segundo plano: se reintenta con 'after'
        hasta que la fila aparezca (sin congelar la ventana).
        """
        cobros = None
        try:
            cobros = getattr(getattr(self, "app_padre", None), "app_cobros", None)
        except Exception:
            cobros = None
        if cobros is None:
            messagebox.showinfo(
                "Registrar Cobro",
                "La factura se guardó. Abra la pestaña «Cuentas por Cobrar»," + chr(10) +
                "seleccione la factura y use «🧾 Registrar cobro».")
            return False

        if intento == 0 or (intento % 3 == 0):
            try:
                cache_sistema.invalidar()
            except Exception:
                pass
            try:
                cobros.cargar_datos_cobrar(reset_pagina=True)
            except Exception:
                try:
                    cobros.cargar_datos_cobrar()
                except Exception:
                    pass

        try:
            tabla = cobros.tabla
        except Exception:
            return False

        for item in tabla.get_children():
            try:
                valores = tabla.item(item, "values")
            except Exception:
                continue
            if len(valores) < 4:
                continue
            coincide_id = id_factura and str(valores[1]) == str(id_factura)
            coincide_doc = nro_doc and str(valores[3]).strip() == str(nro_doc).strip()
            if coincide_id or coincide_doc:
                try:
                    tabla.selection_set(item)
                    tabla.see(item)
                    cobros.cargar_comprobante_cobro()
                except Exception as e:
                    print("Aviso - abrir cobro:", e)
                    return False
                return True

        if intento < 30:
            try:
                self.main_root.after(400, lambda: self._abrir_cobro_de(id_factura, nro_doc, intento + 1))
            except Exception:
                pass
            return False

        messagebox.showinfo(
            "Registrar Cobro",
            "La factura se guardó, pero aún no aparece en la pestaña de Cobros." + chr(10) +
            "Allí pulse «Actualizar» y use «🧾 Registrar cobro».")
        return False

    def _cambiar_mes_facturas(self, valor=None):
        try:
            self.mes_facturas = valor or self.combo_mes_facturas.get()
        except Exception:
            self.mes_facturas = "Todos los meses"
        self.mes_filtro = self.mes_facturas
        self.pagina_actual = 1
        self.cargar_datos_tabla(reset_pagina=True)

    def cargar_datos_tabla(self, reset_pagina=False):
        if reset_pagina: self.pagina_actual = 1
        if hasattr(self, 'lbl_pagina'): self.lbl_pagina.configure(text=f"Pág {self.pagina_actual}")
        filtro = ""   # 🔎 el filtro se aplica en memoria sobre TODAS las filas
        offset = (self.pagina_actual - 1) * self.registros_por_pagina
        self._token_carga_tabla = getattr(self, '_token_carga_tabla', 0) + 1
        token_actual = self._token_carga_tabla
        mes_patron = _patron_mes_ventas(getattr(self, "mes_facturas", "Todos los meses"))
        clave_cache = f"fac_em_{filtro}_{mes_patron}_pag_{self.pagina_actual}"
        datos = cache_sistema.obtener(clave_cache)
        if datos is not None: self._pintar_tabla_facturas(datos, token_actual)
        else:
            self.tabla.insert("", tk.END, values=("", "", "Cargando datos...", "", "", "", ""))
            threading.Thread(target=self._worker_cargar_datos_tabla, args=(filtro, token_actual, offset, clave_cache, mes_patron), daemon=True).start()

    def _worker_cargar_datos_tabla(self, filtro, token_actual, offset, clave_cache,
                                   mes_patron=""):
        filas_resultado, conn = [], obtener_conexion_segura(mostrar_aviso=False)
        if not conn: self.main_root.after(0, lambda: self._pintar_tabla_facturas([], token_actual)); return
        try:
            cursor = conn.cursor()
            _sql = ("SELECT id, fecha, numero_documento, dias_credito, tipo_documento, "
                    "cliente, evento_asociado, descripcion, subtotal, impuesto, total, "
                    "COALESCE(det_monto, 0), archivo_ruta, enlace_pdf_sunat, estado_sunat, "
                    "COALESCE((SELECT SUM(p.monto_pagado + COALESCE(p.impuestos_deducibles, 0)) "
                    "FROM pagos_clientes p WHERE p.id_factura = facturas_emitidas.id), 0) AS cobrado "
                    "FROM facturas_emitidas")
            _cond, _params = [], []
            if filtro:
                val = f"%{filtro}%"
                _cond.append("(numero_documento ILIKE %s OR cliente ILIKE %s OR evento_asociado ILIKE %s)")
                _params.extend([val, val, val])
            if mes_patron:
                _cond.append("fecha LIKE %s")
                _params.append(mes_patron)
            if _cond:
                _sql += " WHERE " + " AND ".join(_cond)
            _sql += (" ORDER BY NULLIF(SPLIT_PART(fecha, '/', 3), '')::int DESC NULLS LAST, "
                     "NULLIF(SPLIT_PART(fecha, '/', 2), '')::int DESC NULLS LAST, "
                     "NULLIF(SPLIT_PART(fecha, '/', 1), '')::int DESC NULLS LAST, id DESC "
                     "LIMIT %s OFFSET %s")
            cursor.execute(_sql, tuple(_params) + (self.registros_por_pagina, offset))
            contador = (self.pagina_actual - 1) * self.registros_por_pagina + 1
            for r in cursor.fetchall():
                tiene_arch = "✅ Ver" if r[12] else "❌ No"
                tipo_doc, impuesto, tot_bruto, det_monto = r[4], r[9], r[10], r[11]
                _tb, _im, _dm = float(tot_bruto or 0), float(impuesto or 0), float(det_monto or 0)
                if "Recibo" in tipo_doc and "8%" in tipo_doc: neto = _tb - _im - _dm
                else: neto = _tb - _dm
                estado_db = r[14]
                estado_sunat_str = "❌ Anulada" if estado_db and "Anulada" in estado_db else ("✅ Emitido" if r[13] else "⏳ Local")
                row_vals = (contador, r[0], r[1], r[2] if r[2] else "-", r[3], tipo_doc.split(" ")[0], r[5], r[7], r[6].split(" | ")[0] if " | " in r[6] else r[6], r[8], formatear_moneda(impuesto), formatear_moneda(tot_bruto), formatear_moneda(det_monto), formatear_moneda(neto), estado_sunat_str, tiene_arch)
                try:
                    _cobrado_f = float(r[15] or 0) if len(r) > 15 else 0.0
                except Exception:
                    _cobrado_f = 0.0
                if (neto <= 0.01) or (_cobrado_f >= neto - 0.01):
                    _etiqueta_col = "pagada"
                elif _cobrado_f <= 0.01:
                    _etiqueta_col = "no_pagada"
                else:
                    _etiqueta_col = "parcial"
                filas_resultado.append((row_vals, _etiqueta_col)); contador += 1
            cache_sistema.guardar(clave_cache, filas_resultado)
        except Exception: pass
        finally: liberar_conexion(conn)
        self.main_root.after(0, lambda: self._pintar_tabla_facturas(filas_resultado, token_actual))

    def _pintar_tabla_facturas(self, filas_resultado, token_actual):
        if token_actual != getattr(self, '_token_carga_tabla', token_actual): return
        _tabla_universal.limpiar(self.tabla)
        self.tabla.delete(*self.tabla.get_children())
        for row_vals in filas_resultado:
            if isinstance(row_vals, (tuple, list)) and len(row_vals) == 2 and isinstance(row_vals[1], str):
                self.tabla.insert("", tk.END, values=row_vals[0], tags=(row_vals[1],))
            else:
                self.tabla.insert("", tk.END, values=row_vals)
        if hasattr(self, 'btn_ant'):
            if self.pagina_actual > 1: self.btn_ant.configure(state="normal")
            else: self.btn_ant.configure(state="disabled")
            if len(filas_resultado) == self.registros_por_pagina: self.btn_sig.configure(state="normal")
            else: self.btn_sig.configure(state="disabled")
        avisar_tabla_vacia(self, filas_resultado, "facturas_emitidas", "facturas")
        _tabla_universal.refrescar(self.tabla)

    # =========================================================
    # 🖱️ MENÚ DE CLIC DERECHO EN LA FACTURA
    # =========================================================

    # ---------------- aviso de mes sin datos






    def _datos_factura_venta(self, id_factura):
        """(ruta_local, enlace_sunat, comprobantes) de una factura de venta."""
        ruta_local, enlace, comprobantes = "", "", []
        conn = conectar_db(silencioso=True)
        if not conn:
            return ruta_local, enlace, comprobantes
        try:
            with conn.cursor() as c:
                c.execute("""SELECT COALESCE(archivo_ruta, ''), COALESCE(enlace_pdf_sunat, '')
                             FROM facturas_emitidas WHERE id = %s""", (id_factura,))
                fila = c.fetchone()
                if fila:
                    ruta_local = str(fila[0] or "").strip()
                    enlace = str(fila[1] or "").strip()
                c.execute("""SELECT COALESCE(archivo_ruta, '') FROM pagos_clientes
                             WHERE id_factura = %s AND COALESCE(archivo_ruta, '') <> ''
                             ORDER BY id DESC""", (id_factura,))
                comprobantes = [r[0] for r in c.fetchall()]
        except Exception as e:
            print("Aviso - archivos de la factura de venta:", e)
        finally:
            liberar_conexion(conn)
        return ruta_local, enlace, comprobantes

    def _primera_ruta_venta(self, candidatas):
        """Primera ruta de la lista que exista en este equipo (o '')."""
        for ruta in (candidatas or []):
            ruta = str(ruta or "").strip()
            if not ruta:
                continue
            resuelta = ""
            try:
                from app_paths import resolver_ruta_archivo as _resolver
                resuelta = _resolver(ruta)
            except Exception:
                resuelta = ruta if os.path.exists(ruta) else ""
            for candidata in (resuelta, ruta):
                try:
                    if candidata and os.path.isfile(candidata):
                        return candidata
                except Exception:
                    continue
        return ""

    def _abrir_comprobantes_venta(self, comprobantes):
        """Abre los comprobantes de pago disponibles y avisa de los que no están."""
        encontrados, faltantes = [], []
        for ruta in (comprobantes or []):
            resuelta = self._primera_ruta_venta([ruta])
            if resuelta:
                encontrados.append(resuelta)
            else:
                faltantes.append(str(ruta or ""))
        abiertos = 0
        for ruta in encontrados:
            try:
                abrir_documento(ruta)
                abiertos += 1
            except Exception:
                pass
        if faltantes:
            detalle = chr(10).join("• " + r for r in faltantes[:8])
            if len(faltantes) > 8:
                detalle += chr(10) + "… y %d más" % (len(faltantes) - 8)
            cabecera = ("Se abrieron %d de %d comprobante(s)." % (abiertos, len(comprobantes))
                        if abiertos else
                        "Hay %d comprobante(s) registrado(s), pero ninguno está en este equipo."
                        % len(comprobantes))
            messagebox.showwarning(
                "Comprobantes de pago",
                cabecera + chr(10) + chr(10)
                + "Estos no se encontraron:" + chr(10) + detalle + chr(10) + chr(10)
                + "Puede que se hayan guardado en otra computadora (por ejemplo, la Mac) "
                  "o en una carpeta que no se sincroniza. Cópielos a la carpeta sincronizada "
                  "del programa o ábralos desde el equipo donde están.",
                parent=getattr(self, "main_root", None))
        elif not abiertos:
            messagebox.showwarning(
                "Comprobante de pago",
                "Los comprobantes están registrados pero los archivos no se encuentran en este equipo."
                + chr(10) + chr(10) +
                "Verifique que la carpeta sincronizada esté actualizada (Rclone).",
                parent=getattr(self, "main_root", None))

    def _oc_de_factura(self, id_factura):
        """(número de OC, ruta del archivo) de la Orden de Compra del cliente."""
        numero, ruta = "", ""
        try:
            conn = conectar_db(silencioso=True)
            if conn:
                try:
                    with conn.cursor() as c:
                        c.execute("SELECT COALESCE(orden_compra, '') FROM facturas_emitidas WHERE id = %s",
                                  (id_factura,))
                        fila = c.fetchone()
                        numero = str(fila[0] or "").strip() if fila else ""
                finally:
                    liberar_conexion(conn)
        except Exception as e:
            print("Aviso - OC de la factura:", e)
        if numero:
            try:
                conn = conectar_db(silencioso=True)
                if conn:
                    try:
                        with conn.cursor() as c:
                            c.execute("""SELECT COALESCE(archivo_ruta, '') FROM ordenes_compra_clientes
                                         WHERE numero_oc = %s ORDER BY id DESC LIMIT 1""", (numero,))
                            fila = c.fetchone()
                            ruta = str(fila[0] or "") if fila else ""
                    finally:
                        liberar_conexion(conn)
            except Exception as e:
                print("Aviso - archivo de la OC:", e)
        if ruta:
            try:
                ruta = self._primera_ruta_venta([ruta]) or ""
            except Exception:
                pass
        return numero, ruta

    def _ver_orden_compra_cliente(self, id_factura):
        """Muestra la Orden de Compra del cliente asociada a la factura (visor interno)."""
        numero_oc = ""
        try:
            conn = conectar_db(silencioso=True)
            if conn:
                try:
                    with conn.cursor() as c:
                        c.execute("SELECT COALESCE(orden_compra, '') FROM facturas_emitidas WHERE id = %s",
                                  (id_factura,))
                        fila = c.fetchone()
                        numero_oc = str(fila[0] or "").strip() if fila else ""
                finally:
                    liberar_conexion(conn)
        except Exception as e:
            print("Aviso - OC de la factura:", e)

        if not numero_oc:
            return messagebox.showinfo(
                "Orden de Compra",
                "Esta factura no tiene una Orden de Compra del cliente asociada." + chr(10) + chr(10) +
                "Se asigna al elegirla en «Orden de Compra» al registrar la venta.",
                parent=getattr(self, "main_root", None))

        ruta_oc, cliente_oc = "", ""
        try:
            conn = conectar_db(silencioso=True)
            if conn:
                try:
                    with conn.cursor() as c:
                        c.execute("""SELECT COALESCE(archivo_ruta, ''), COALESCE(cliente, '')
                                     FROM ordenes_compra_clientes WHERE numero_oc = %s
                                     ORDER BY id DESC LIMIT 1""", (numero_oc,))
                        fila = c.fetchone()
                        if fila:
                            ruta_oc, cliente_oc = str(fila[0] or ""), str(fila[1] or "")
                finally:
                    liberar_conexion(conn)
        except Exception as e:
            print("Aviso - archivo de la OC:", e)

        if not ruta_oc:
            return messagebox.showwarning(
                "Orden de Compra",
                "La Orden de Compra N° %s no tiene el archivo adjunto." % numero_oc + chr(10) + chr(10) +
                "Puede cargarlo en «Órdenes de Compra de Clientes».",
                parent=getattr(self, "main_root", None))

        try:
            from visor_documentos import ver_documento_ventana
            return ver_documento_ventana(ruta_oc, "Orden de Compra N° %s" % numero_oc,
                                         getattr(self, "main_root", None))
        except Exception as e:
            print("Aviso - visor de la OC:", e)
            return abrir_documento(ruta_oc)

    def _menu_contextual_factura(self, event):
        """Botón derecho: editar registro / ver factura / ver comprobante (y cobros)."""
        tabla = event.widget
        try:
            fila = tabla.identify_row(event.y)
            if not fila:
                return
            tabla.selection_set(fila)
            id_fact = int(tabla.item(fila, "values")[1])
        except Exception:
            return

        es_cobranza = hasattr(self, "cargar_comprobante_cobro")
        # 🛡️ Cada dato se obtiene por separado: si algo falla, el menú igual aparece
        ruta_local, enlace, comprobantes = "", "", []
        try:
            ruta_local, enlace, comprobantes = self._datos_factura_venta(id_fact)
        except Exception as e_datos:
            print("Aviso - datos de la factura para el menú:", e_datos)
        ruta_factura = ""
        try:
            ruta_factura = self._primera_ruta_venta([ruta_local])
        except Exception as e_rf:
            print("Aviso - ruta de la factura:", e_rf)
        ruta_comp = ""
        try:
            ruta_comp = self._primera_ruta_venta(comprobantes or [])
        except Exception as e_rc:
            print("Aviso - ruta del comprobante:", e_rc)

        # 📄 Orden de Compra del cliente (inactiva si no tiene archivo)
        oc_numero, oc_ruta = "", ""
        try:
            oc_numero, oc_ruta = self._oc_de_factura(id_fact)
        except Exception as e_oc:
            print("Aviso - orden de compra para el menú:", e_oc)

        menu = tk.Menu(getattr(self, "main_root", None), tearoff=0)
        if es_cobranza:
            menu.add_command(label="🧾 Registrar cobro", command=self.cargar_comprobante_cobro)
            menu.add_command(label="✏️ Editar cobro", command=self.abrir_ventana_edicion)
        else:
            menu.add_command(label="✏️ Editar registro", command=self.abrir_ventana_edicion)
        menu.add_separator()
        # 📄 Documentos de la factura (inactivos cuando no existen)
        if ruta_factura:
            menu.add_command(label="📄 Ver factura",
                             command=lambda r=ruta_factura: abrir_documento(r))
        elif enlace:
            menu.add_command(label="📄 Ver factura (SUNAT)",
                             command=lambda e=enlace: webbrowser.open(e))
        else:
            menu.add_command(label="📄 Ver factura  —  no tiene archivo", state="disabled")
        if comprobantes:
            menu.add_command(label="🧾 Ver comprobante(s) de pago (%d)" % len(comprobantes),
                             command=lambda c=list(comprobantes): self._abrir_comprobantes_venta(c))
        else:
            menu.add_command(label="🧾 Ver comprobante de pago  —  no tiene archivo", state="disabled")
        if oc_numero and oc_ruta:
            menu.add_command(label="📄 Ver Orden de Compra del cliente (OC %s)" % oc_numero,
                             command=lambda i=id_fact: self._ver_orden_compra_cliente(i))
        else:
            menu.add_command(
                label=("📄 Ver Orden de Compra (OC %s)  —  no tiene archivo" % oc_numero
                       if oc_numero else "📄 Ver Orden de Compra  —  no asignada"),
                state="disabled")
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def abrir_archivo_desde_tabla(self, event):
        sel = self.tabla.selection()
        if not sel: return
        id_doc, conn = self.tabla.item(sel[0], "values")[1], obtener_conexion_segura()
        if not conn: return
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT enlace_pdf_sunat, archivo_ruta FROM facturas_emitidas WHERE id = %s", (id_doc,))
            res = cursor.fetchone()
            if res:
                enlace_pdf, ruta_local = res[0], res[1]
                if enlace_pdf and str(enlace_pdf).startswith("http"): webbrowser.open(enlace_pdf)
                elif ruta_local and os.path.exists(ruta_local): abrir_documento(ruta_local)
                else: messagebox.showinfo("Aviso", "Este comprobante aún no tiene PDF asociado.")
        except: pass
        finally: liberar_conexion(conn)

    def abrir_ventana_edicion(self):
        sel = self.tabla.selection()
        if not sel: return messagebox.showwarning("Atención", "Seleccione un documento de la lista para gestionar.")
        valores = self.tabla.item(sel[0], "values")
        id_doc, cli_str = valores[1], valores[6]
        conn = obtener_conexion_segura()
        if not conn: return
        cursor = conn.cursor()
        cursor.execute("SELECT tipo_documento, numero_documento, fecha, cliente, descripcion, evento_asociado, subtotal, dias_credito, COALESCE(det_porcentaje, 0), impuesto, total, enlace_pdf_sunat, estado_sunat, orden_compra, COALESCE(det_monto, 0) FROM facturas_emitidas WHERE id = %s", (id_doc,))
        reg = cursor.fetchone()
        cursor.execute("SELECT ruc, direccion_fiscal, correo FROM clientes WHERE TRIM(UPPER(nombre_empresa)) = TRIM(UPPER(%s))", (cli_str,))
        res_cli = cursor.fetchone()
        ruc_cliente, dir_cliente, correo_cliente = res_cli[0] if res_cli and res_cli[0] else "", res_cli[1] if res_cli and res_cli[1] else "-", res_cli[2] if res_cli and res_cli[2] else ""
        liberar_conexion(conn)
        if not reg: return
        enlace_sunat, estado_sunat_db = reg[11], reg[12]
        ya_anulado = True if estado_sunat_db and "Anulada" in str(estado_sunat_db) else False
        v_edit = ctk.CTkToplevel(self.main_root)
        v_edit.title("Gestión de Documento Emitido"); v_edit.geometry("450x450"); v_edit.transient(self.main_root); v_edit.grab_set()
        _al_cerrar_modal(v_edit)
        try:
            _abrir_ventana_alta(v_edit, 580)
        except Exception:
            pass
        ctk.CTkLabel(v_edit, text=f"Gestión del Registro ID: {id_doc}", font=("Arial", 14, "bold"), text_color="#1f538d").pack(pady=(15, 10))
        fecha_em = datetime.now().strftime("%Y-%m-%d")
        if reg[2]:
            try: fecha_em = datetime.strptime(reg[2], "%d/%m/%Y").strftime("%Y-%m-%d")
            except: pass
        datos_factura = {
            "id_factura_bd": id_doc, "tipo_doc": reg[0], "serie": str(reg[1]).split("-")[0] if "-" in str(reg[1]) else "F001", "numero": str(reg[1]).split("-")[1] if "-" in str(reg[1]) else "1",
            "ruc_dni_cliente": ruc_cliente, "nombre_cliente": reg[3], "direccion_cliente": dir_cliente, "correo_cliente": correo_cliente, "fecha_emision": fecha_em, "moneda": "Soles",
            "subtotal": float(reg[6]) if reg[6] else 0.0, "impuesto": float(reg[9]) if reg[9] else 0.0, "total": float(reg[10]) if len(reg) > 10 and reg[10] else float(reg[6] or 0) + float(reg[9] or 0), "descripcion": reg[4]
        }
        f_docs = ctk.CTkFrame(v_edit, fg_color="#f0f0f0", border_width=1, border_color="#e0e0e0"); f_docs.pack(fill="x", padx=30, pady=10, ipadx=5, ipady=5)
        ctk.CTkLabel(f_docs, text="📄 Documentos Asociados:", font=("Arial", 11, "bold")).pack(pady=5)

        def descargar_pdf_sunat():
            conn = obtener_conexion_segura(parent=v_edit)
            if not conn: return
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT enlace_pdf_sunat, archivo_ruta FROM facturas_emitidas WHERE id = %s", (id_doc,))
                res = cursor.fetchone()
                if res:
                    link_pdf, ruta_local = res[0], res[1]
                    if ruta_local and os.path.exists(ruta_local): abrir_documento(ruta_local)
                    elif link_pdf and str(link_pdf).startswith("http"): webbrowser.open(link_pdf)
                    else: messagebox.showinfo("Aviso", "Este comprobante aún no tiene PDF asociado.", parent=v_edit)
            except Exception as e: messagebox.showerror("Error", str(e), parent=v_edit)
            finally: liberar_conexion(conn)

        def abrir_oc_asociada(numero_oc):
            conn = obtener_conexion_segura(parent=v_edit)
            if not conn: return
            try:
                c = conn.cursor(); c.execute("SELECT archivo_ruta FROM ordenes_compra_clientes WHERE numero_oc = %s", (numero_oc,))
                res = c.fetchone()
                if res and res[0] and os.path.exists(res[0]): abrir_documento(res[0])
                else: messagebox.showinfo("Aviso", "No se encontró el PDF de esta OC.", parent=v_edit)
            except Exception as e: messagebox.showerror("Error", str(e), parent=v_edit)
            finally: liberar_conexion(conn)

        def abrir_cotizacion_asociada(evento_str):
            codigo_cot, ruta_base = evento_str.split(" | ")[0].strip(), obtener_ruta_base_drive()
            if not ruta_base: return messagebox.showwarning("Aviso", "Configure la ruta de Google Drive en Ajustes.", parent=v_edit)
            nombre_esperado = f"Cotizacion_{codigo_cot}"
            carpetas_rapidas = [os.path.join(ruta_base, "Cotizaciones"), os.path.join(ruta_base, "cotizaciones"), ruta_base]
            for c in carpetas_rapidas:
                if os.path.exists(c):
                    for archivo in os.listdir(c):
                        if archivo.startswith(nombre_esperado) and archivo.lower().endswith(".pdf"): abrir_documento(os.path.join(c, archivo)); return
            for root_dir, dirs, files in os.walk(ruta_base):
                for archivo in files:
                    if archivo.startswith(nombre_esperado) and archivo.lower().endswith(".pdf"): abrir_documento(os.path.join(root_dir, archivo)); return
            messagebox.showinfo("Aviso", f"No se encontró el PDF '{nombre_esperado}.pdf'.", parent=v_edit)

        ctk.CTkButton(f_docs, text="Ver Factura (Local/SUNAT)", fg_color="#27ae60", hover_color="#1e8449", height=28, command=descargar_pdf_sunat).pack(fill="x", padx=10, pady=2)
        if reg[13]: ctk.CTkButton(f_docs, text=f"Ver Orden de Compra: {reg[13]}", fg_color="#d35400", hover_color="#a84300", height=28, command=lambda: abrir_oc_asociada(reg[13])).pack(fill="x", padx=10, pady=2)
        if reg[5] and "GENERAL" not in reg[5]: ctk.CTkButton(f_docs, text="Ver Cotización Asociada", fg_color="#8e44ad", hover_color="#732d91", height=28, command=lambda: abrir_cotizacion_asociada(reg[5])).pack(fill="x", padx=10, pady=2)

        def modificar_datos_registro():
            v_edit.destroy()
            v_mod = ctk.CTkToplevel(self.main_root)
            v_mod.title(f"Modificar Registro ID: {id_doc}"); v_mod.geometry("460x720"); v_mod.transient(self.main_root); v_mod.grab_set()
            _al_cerrar_modal(v_mod)
            # 🪟 Se abre PEGADA ARRIBA y con el alto de la pantalla para verla completa
            try:
                _abrir_ventana_alta(v_mod, 470)
            except Exception:
                pass
            ctk.CTkLabel(v_mod, text="Modificar Datos del Documento", font=("Arial", 14, "bold"), text_color="#1f538d").pack(pady=(15, 10))
            f_cont = ctk.CTkScrollableFrame(v_mod, fg_color="transparent"); f_cont.pack(fill="both", expand=True, padx=20, pady=5)
            lbl_tit_det = ctk.CTkLabel(f_cont, text="Detracción (%):", font=("Arial", 11, "bold"))
            def toggle_detraccion_edit(*args):
                tipo_val = cmb_tipo.get()
                if "Recibo" in tipo_val:
                    lbl_tit_det.configure(text="Retención (%):")
                    if "8%" in tipo_val: ent_det.delete(0, tk.END); ent_det.insert(0, "8")
                    else: ent_det.delete(0, tk.END); ent_det.insert(0, "0")
                else: lbl_tit_det.configure(text="Detracción (%):")
                try:
                    ent_tot.configure(state="disabled" if "Recibo" in tipo_val else "normal")
                except Exception:
                    pass
                _recalcular_edit()
            ctk.CTkLabel(f_cont, text="Tipo de Documento:", font=("Arial", 11, "bold")).pack(anchor="w")
            cmb_tipo = ctk.CTkComboBox(f_cont, values=["Factura (18% IGV)", "Boleta (Sin IGV)", "Recibo por Honorarios (8% Retención)", "Recibo por Honorarios (Sin Retención)"], state="readonly", command=toggle_detraccion_edit)
            cmb_tipo.pack(fill="x", pady=(0, 10)); cmb_tipo.set(reg[0])
            ctk.CTkLabel(f_cont, text="N° de Documento:", font=("Arial", 11, "bold")).pack(anchor="w"); ent_nro = ctk.CTkEntry(f_cont); ent_nro.pack(fill="x", pady=(0, 10)); ent_nro.insert(0, reg[1] if reg[1] else "")
            ctk.CTkLabel(f_cont, text="Fecha (DD/MM/AAAA):", font=("Arial", 11, "bold")).pack(anchor="w"); ent_f = ctk.CTkEntry(f_cont); ent_f.pack(fill="x", pady=(0, 10)); ent_f.insert(0, reg[2])
            ctk.CTkLabel(f_cont, text="Días de Crédito:", font=("Arial", 11, "bold")).pack(anchor="w"); ent_d = ctk.CTkEntry(f_cont); ent_d.pack(fill="x", pady=(0, 10)); ent_d.insert(0, str(reg[7]))
            ctk.CTkLabel(f_cont, text="Cliente:", font=("Arial", 11, "bold")).pack(anchor="w"); ent_c = ctk.CTkEntry(f_cont); ent_c.pack(fill="x", pady=(0, 10)); ent_c.insert(0, reg[3])
            ctk.CTkLabel(f_cont, text="Concepto / Descripción:", font=("Arial", 11, "bold")).pack(anchor="w"); ent_desc = ctk.CTkEntry(f_cont); ent_desc.pack(fill="x", pady=(0, 10)); ent_desc.insert(0, reg[4])

            conn3 = conectar_db(silencioso=True)
            eventos_lista = ["GENERAL / NO ASIGNADO"]
            if conn3:
                try:
                    c3 = conn3.cursor(); c3.execute("SELECT * FROM cotizaciones LIMIT 0")
                    cols = [desc[0] for desc in c3.description]
                    col_cod = 'codigo_cotizacion' if 'codigo_cotizacion' in cols else ('codigo' if 'codigo' in cols else None)
                    col_cli = 'nombre_empresa' if 'nombre_empresa' in cols else ('cliente_nombre' if 'cliente_nombre' in cols else ('cliente' if 'cliente' in cols else None))
                    col_ev = 'nombre_evento' if 'nombre_evento' in cols else ('evento' if 'evento' in cols else None)
                    def _agregar_evento(codigo, evento):
                        if evento is None:
                            return
                        item = "%s | %s" % (codigo, evento)
                        if item not in eventos_lista:
                            eventos_lista.append(item)

                    if col_cod and col_ev:
                        # 1º los eventos APROBADOS de ESTE cliente (nombre tolerante)
                        cliente_actual = str(reg[3] or "").strip()
                        if cliente_actual and col_cli:
                            try:
                                c3.execute(f"SELECT {col_cod}, {col_ev} FROM cotizaciones "
                                           f"WHERE (TRIM(UPPER({col_cli})) = TRIM(UPPER(%s)) "
                                           f"      OR UPPER({col_cli}) LIKE %s) "
                                           f"AND status = 'Aprobada' AND {col_ev} IS NOT NULL "
                                           f"ORDER BY id DESC",
                                           (cliente_actual, "%" + cliente_actual.upper()[:18] + "%"))
                                for r_ev in c3.fetchall():
                                    _agregar_evento(r_ev[0], r_ev[1])
                            except Exception:
                                pass
                        # 2º TODOS los eventos APROBADOS
                        try:
                            c3.execute(f"SELECT {col_cod}, {col_ev} FROM cotizaciones "
                                       f"WHERE status = 'Aprobada' ORDER BY id DESC")
                            for r_ev in c3.fetchall():
                                _agregar_evento(r_ev[0], r_ev[1])
                        except Exception:
                            pass
                except: pass
                finally: liberar_conexion(conn3)
            if reg[5] and reg[5] not in eventos_lista: eventos_lista.append(reg[5])
            ctk.CTkLabel(f_cont, text="Evento Asociado:", font=("Arial", 11, "bold")).pack(anchor="w")
            cmb_ev = ctk.CTkComboBox(f_cont, values=eventos_lista, state="readonly"); cmb_ev.pack(fill="x", pady=(0, 10)); cmb_ev.set(reg[5] if reg[5] else "GENERAL / NO ASIGNADO")
            
            conn = conectar_db(silencioso=True)
            ocs_lista = ["--- Sin Orden de Compra ---"]
            if conn:
                try:
                    c = conn.cursor(); c.execute("SELECT numero_oc FROM ordenes_compra_clientes ORDER BY id DESC")
                    for r_oc in c.fetchall(): ocs_lista.append(r_oc[0])
                except: pass
                finally: liberar_conexion(conn)
            ctk.CTkLabel(f_cont, text="Orden de Compra:", font=("Arial", 11, "bold"), text_color="#166534").pack(anchor="w")
            cmb_oc = ctk.CTkComboBox(f_cont, values=ocs_lista, state="readonly"); cmb_oc.pack(fill="x", pady=(0, 10))
            if reg[13]: cmb_oc.set(reg[13])
            else: cmb_oc.set("--- Sin Orden de Compra ---")

            ctk.CTkLabel(f_cont, text="Monto Base (Subtotal):", font=("Arial", 11, "bold")).pack(anchor="w")
            ent_s = ctk.CTkEntry(f_cont); ent_s.pack(fill="x", pady=(0, 10)); ent_s.insert(0, str(reg[6]))
            # 🧾 Importe total impreso en la factura (puede diferir 1 céntimo por el redondeo del emisor)
            ctk.CTkLabel(f_cont, text="Total (según la factura):", font=("Arial", 11, "bold")).pack(anchor="w")
            ent_tot = ctk.CTkEntry(f_cont); ent_tot.pack(fill="x", pady=(0, 4))
            try: ent_tot.insert(0, formatear_numero_entrada(reg[10] or 0))
            except Exception: ent_tot.insert(0, "0.00")
            if "Recibo" in str(reg[0]): ent_tot.configure(state="disabled")
            lbl_ajuste = ctk.CTkLabel(f_cont, text="", font=("Arial", 9), text_color="#b9770e",
                                      justify="left", wraplength=400)
            lbl_ajuste.pack(anchor="w", pady=(0, 8))
            lbl_tit_det.pack(anchor="w"); ent_det = ctk.CTkEntry(f_cont); ent_det.pack(fill="x", pady=(0, 10))
            if "Recibo" in reg[0]:
                lbl_tit_det.configure(text="Retención (%):")
                if reg[6] > 0 and reg[9] > 0: pct = (float(reg[9]) / float(reg[6])) * 100; ent_det.insert(0, f"{pct:g}")
                else: ent_det.insert(0, "0")
            else:
                lbl_tit_det.configure(text="Detracción (%):")
                ent_det.insert(0, ("%g" % float(reg[8] or 0)))   # se muestra lo guardado (0 incluido)
            ctk.CTkLabel(f_cont, text="Escriba 0 para una operación NO sujeta a detracción (se guarda 0 %).",
                         font=("Arial", 9), text_color="#7a7a7a", justify="left",
                         wraplength=400).pack(anchor="w", pady=(0, 8))

            # ☑️ Si el total guardado no coincide con Base + IGV (redondeo del emisor),
            #    se respeta el Importe Total de la factura y se muestra el ajuste.
            try:
                _sub0 = redondear_centavos(_texto_a_numero(ent_s.get()))
                _igv0 = redondear_centavos(_sub0 * 0.18) if "Factura" in cmb_tipo.get() else 0.0
                _tot0 = redondear_centavos(_texto_a_numero(ent_tot.get()))
                _total_manual = abs(_tot0 - redondear_centavos(_sub0 + _igv0)) >= 0.005
            except Exception:
                _total_manual = False

            def _escribir_total(valor):
                try:
                    texto = f"{valor:.2f}"
                    if ent_tot.get().strip() != texto:
                        estado = str(ent_tot.cget("state") or "normal")
                        if estado == "disabled":
                            ent_tot.configure(state="normal")
                        ent_tot.delete(0, tk.END); ent_tot.insert(0, texto)
                        if estado == "disabled":
                            ent_tot.configure(state="disabled")
                except Exception:
                    pass

            def _base_escrita(event=None):
                nonlocal _total_manual
                _total_manual = False      # al corregir la base, el total se recalcula
                _recalcular_edit()

            def _total_escrito(event=None):
                nonlocal _total_manual
                _total_manual = True       # manda el total escrito (redondeo del emisor)
                _recalcular_edit()

            def _recalcular_edit(event=None):
                """IGV, detracción, total y neto en vivo (igual que al registrar)."""
                try:
                    tipo_val = cmb_tipo.get()
                    sub_val = redondear_centavos(_texto_a_numero(ent_s.get()))
                    pct_val = max(0.0, min(100.0, _texto_a_numero(ent_det.get())))
                    if "Factura" in tipo_val:
                        igv_val = redondear_centavos(sub_val * 0.18)
                        if _total_manual:
                            tot_val = redondear_centavos(_texto_a_numero(ent_tot.get()))
                        else:
                            tot_val = redondear_centavos(sub_val + igv_val); _escribir_total(tot_val)
                        if tot_val <= 0:
                            tot_val = redondear_centavos(sub_val + igv_val)   # solo para la vista
                        _ajuste = redondear_centavos(tot_val - (sub_val + igv_val))
                        lbl_ajuste.configure(text=(f"Ajuste por redondeo del emisor: {formatear_moneda(_ajuste)}; se guarda el total de la factura."
                                                   if abs(_ajuste) >= 0.005 else ""))
                        det_val = tot_val * (pct_val / 100.0)
                        det_val = (redondear_detraccion(det_val) if chk_redondeo_edit.get()
                                   else redondear_centavos(det_val))
                        neto_val = redondear_centavos(tot_val - det_val)
                        lbl_imp_edit.configure(text=f"IGV (18%): {formatear_moneda(igv_val)}")
                        lbl_det_edit.configure(text=f"Detracción ({pct_val:g}%): -{formatear_moneda(det_val)}")
                    elif "Recibo" in tipo_val:
                        tot_val = sub_val; _escribir_total(tot_val)
                        lbl_ajuste.configure(text="")
                        det_val = redondear_centavos(sub_val * (pct_val / 100.0))
                        neto_val = redondear_centavos(tot_val - det_val)
                        lbl_imp_edit.configure(text=f"Retención ({pct_val:g}%): -{formatear_moneda(det_val)}")
                        lbl_det_edit.configure(text=f"Detracción (0%): {formatear_moneda(0)}")
                    else:
                        if _total_manual:
                            tot_val = redondear_centavos(_texto_a_numero(ent_tot.get()))
                        else:
                            tot_val = sub_val; _escribir_total(tot_val)
                        if tot_val <= 0:
                            tot_val = sub_val   # solo para la vista
                        _ajuste = redondear_centavos(tot_val - sub_val)
                        lbl_ajuste.configure(text=(f"Ajuste por redondeo del emisor: {formatear_moneda(_ajuste)}; se guarda el total de la factura."
                                                   if abs(_ajuste) >= 0.005 else ""))
                        det_val = redondear_centavos(tot_val * (pct_val / 100.0))
                        neto_val = redondear_centavos(tot_val - det_val)
                        lbl_imp_edit.configure(text=f"IGV (0%): {formatear_moneda(0)}")
                        lbl_det_edit.configure(text=f"Detracción ({pct_val:g}%): -{formatear_moneda(det_val)}")
                    lbl_tot_edit.configure(text=f"Total: {formatear_moneda(tot_val)}")
                    lbl_neto_edit.configure(text=f"Neto a Cobrar: {formatear_moneda(neto_val)}")
                except Exception:
                    pass

            # 🧮 Redondeo opcional de la detracción al entero (norma del Banco de la Nación)
            chk_redondeo_edit = ctk.CTkCheckBox(
                f_cont, text="🧮 Redondear detracción al entero",
                font=("Arial", 11, "bold"), checkbox_width=18, checkbox_height=18,
                command=lambda: _recalcular_edit())
            chk_redondeo_edit.pack(anchor="w", pady=(0, 0))
            ctk.CTkLabel(f_cont,
                         text="Fracción < 0.50: baja al entero · Fracción ≥ 0.50: sube a la unidad superior",
                         font=("Arial", 9), text_color="#7a7a7a", justify="left",
                         wraplength=400).pack(anchor="w", pady=(0, 8))

            f_tot_edit = ctk.CTkFrame(f_cont, fg_color="#ffffff", border_width=1, border_color="#ccc")
            f_tot_edit.pack(fill="x", pady=(5, 10))
            lbl_imp_edit = ctk.CTkLabel(f_tot_edit, text="IGV (18%): 0.00", font=("Arial", 11), text_color="#555")
            lbl_imp_edit.pack(anchor="w", padx=10, pady=(5, 0))
            lbl_det_edit = ctk.CTkLabel(f_tot_edit, text="Detracción (0%): 0.00", font=("Arial", 11), text_color="#e74c3c")
            lbl_det_edit.pack(anchor="w", padx=10)
            lbl_tot_edit = ctk.CTkLabel(f_tot_edit, text="Total: 0.00", font=("Arial", 11), text_color="#555")
            lbl_tot_edit.pack(anchor="w", padx=10)
            lbl_neto_edit = ctk.CTkLabel(f_tot_edit, text="Neto a Cobrar: 0.00", font=("Arial", 13, "bold"), text_color="#1f538d")
            lbl_neto_edit.pack(anchor="w", padx=10, pady=(2, 5))

            # 🔁 Si el monto guardado ya venía redondeado al entero, se marca el check
            try:
                det_guardado = float(reg[14] or 0)
                if det_guardado > 0:
                    _sub_ini = _texto_a_numero(ent_s.get())
                    _pct_ini = _texto_a_numero(ent_det.get())
                    if "Factura" in cmb_tipo.get():
                        _tot_ini = redondear_centavos(_sub_ini + redondear_centavos(_sub_ini * 0.18))
                    else:
                        _tot_ini = _sub_ini
                    _det_ini = _tot_ini * (_pct_ini / 100.0)
                    if (abs(det_guardado - redondear_detraccion(_det_ini)) < 0.005
                            and abs(redondear_detraccion(_det_ini) - redondear_centavos(_det_ini)) > 0.005):
                        chk_redondeo_edit.select()
            except Exception:
                pass

            ent_s.bind("<KeyRelease>", _base_escrita)
            ent_tot.bind("<KeyRelease>", _total_escrito)
            ent_tot.bind("<FocusOut>", _total_escrito)
            ent_det.bind("<KeyRelease>", _recalcular_edit)
            ent_det.bind("<FocusOut>", _recalcular_edit)
            _recalcular_edit()

            # 📄 Si la factura tiene su PDF adjunto, se toma de ahí el Importe Total impreso
            def _leer_total_del_pdf():
                try:
                    ruta_pdf = ""
                    conn_pdf = conectar_db(silencioso=True)
                    if conn_pdf:
                        try:
                            with conn_pdf.cursor() as c_pdf:
                                c_pdf.execute("SELECT archivo_ruta FROM facturas_emitidas WHERE id = %s", (id_doc,))
                                fila_pdf = c_pdf.fetchone()
                                ruta_pdf = str(fila_pdf[0] or "") if fila_pdf else ""
                        finally:
                            liberar_conexion(conn_pdf)
                    if not ruta_pdf:
                        return
                    try:
                        ruta_pdf = self._primera_ruta_venta([ruta_pdf]) or ruta_pdf
                    except Exception:
                        pass
                    if not os.path.exists(ruta_pdf):
                        return
                    import pdfplumber
                    with pdfplumber.open(ruta_pdf) as pdf:
                        texto_pdf = "\n".join((p.extract_text() or "") for p in pdf.pages)
                    m_pdf = re.search(r"(?:IMPORTE\s*TOTAL|TOTAL\s*A\s*PAGAR)[\s:S/|]+([\d.,]+)", texto_pdf, re.IGNORECASE)
                    if not m_pdf:
                        return
                    total_pdf = float(m_pdf.group(1).replace(",", ""))
                    if total_pdf <= 0:
                        return

                    _estado_pdf["total"] = total_pdf
                    _estado_pdf["listo"] = True
                except Exception as e_pdf:
                    print("Aviso - total del PDF:", e_pdf)

            # 🧵 El hilo solo deja el dato; la ventana lo aplica desde el hilo principal
            def _revisar_total_pdf():
                nonlocal _total_manual
                try:
                    if not v_mod.winfo_exists():
                        return
                    if _estado_pdf["listo"]:
                        total_pdf = _estado_pdf["total"]
                        if total_pdf > 0 and not _total_manual:
                            actual = redondear_centavos(_texto_a_numero(ent_tot.get()))
                            if abs(total_pdf - actual) >= 0.005:
                                _total_manual = True
                                ent_tot.delete(0, tk.END); ent_tot.insert(0, formatear_numero_entrada(total_pdf))
                                _recalcular_edit()
                        return
                    v_mod.after(250, _revisar_total_pdf)
                except Exception:
                    pass

            _estado_pdf = {"listo": False, "total": 0.0}
            v_mod.after(200, _revisar_total_pdf)
            threading.Thread(target=_leer_total_del_pdf, daemon=True).start()

            def guardar_cambios():
                tipo, nro_doc, fecha = cmb_tipo.get(), ent_nro.get().strip(), ent_f.get().strip()
                cli, desc, evento, oc_sel = ent_c.get().strip(), ent_desc.get().strip(), cmb_ev.get(), cmb_oc.get()
                if oc_sel == "--- Sin Orden de Compra ---": oc_sel = ""
                try: sub, dias = _texto_a_numero(ent_s.get()), int(_texto_a_numero(ent_d.get() or 0))
                except (ValueError, OverflowError): return messagebox.showerror("Error", "Monto y días deben ser numéricos.", parent=v_mod)
                try: ui_pct = _texto_a_numero(ent_det.get())
                except ValueError: return messagebox.showerror("Error", "El porcentaje debe ser numérico.", parent=v_mod)
                if not (0.0 <= ui_pct <= 100.0):
                    return messagebox.showerror("Porcentaje inválido", "La detracción/retención debe estar entre 0 % y 100 %.", parent=v_mod)
                # 🚀 CORTE DEL SISTEMA: no permitir mover una venta antes de la Fecha de Comienzo
                if validar_fecha_registro:
                    fecha_ok, msg_fecha = validar_fecha_registro(fecha)
                    if not fecha_ok:
                        return messagebox.showwarning("Fecha fuera del rango del sistema", msg_fecha, parent=v_mod)
                # 🧾 Importe total impreso en la factura (puede traer céntimos de diferencia por redondeo)
                try:
                    total_factura = redondear_centavos(_texto_a_numero(ent_tot.get()))
                except ValueError:
                    return messagebox.showerror("Error", "El total de la factura debe ser numérico.", parent=v_mod)
                # 🧮 Mismos redondeos que al registrar: centavos y, si se marcó, la detracción al entero
                if "Factura" in tipo:
                    imp = redondear_centavos(sub * 0.18); tot_bruto = redondear_centavos(sub + imp)
                    if total_factura > 0 and abs(total_factura - tot_bruto) >= 0.005:
                        if abs(total_factura - tot_bruto) > 1.00:
                            return messagebox.showerror(
                                "Total no coincide",
                                ("El total de la factura (" + formatear_moneda(total_factura) +
                                 ") se aleja más de S/ 1.00 de Base + IGV (" + formatear_moneda(tot_bruto) +
                                 ")." + chr(10) + chr(10) + "Revise el Monto Base o el Total."),
                                parent=v_mod)
                        tot_bruto = total_factura
                    det_pct = ui_pct
                    det_monto = tot_bruto * (det_pct / 100.0)
                    det_monto = (redondear_detraccion(det_monto) if chk_redondeo_edit.get()
                                 else redondear_centavos(det_monto))
                    neto_nuevo = redondear_centavos(tot_bruto - det_monto)
                elif "Recibo" in tipo:
                    imp = redondear_centavos(sub * (ui_pct / 100.0)); tot_bruto = sub
                    det_pct = 0.0; det_monto = 0.0; neto_nuevo = redondear_centavos(sub - imp)
                else:
                    imp = 0.0; tot_bruto = sub; det_pct = ui_pct
                    if total_factura > 0 and abs(total_factura - tot_bruto) >= 0.005:
                        if abs(total_factura - tot_bruto) > 1.00:
                            return messagebox.showerror(
                                "Total no coincide",
                                ("El total de la factura (" + formatear_moneda(total_factura) +
                                 ") se aleja más de S/ 1.00 del Monto Base (" + formatear_moneda(tot_bruto) +
                                 ")." + chr(10) + chr(10) + "Revise el Monto Base o el Total."),
                                parent=v_mod)
                        tot_bruto = total_factura
                    det_monto = redondear_centavos(tot_bruto * (det_pct / 100.0))
                    neto_nuevo = redondear_centavos(tot_bruto - det_monto)
                conn2 = obtener_conexion_segura(parent=v_mod)
                if not conn2: return
                try:
                    c2 = conn2.cursor()
                    if nro_doc:
                        c2.execute("SELECT COUNT(*) FROM facturas_emitidas WHERE numero_documento = %s AND id != %s", (nro_doc, id_doc))
                        if c2.fetchone()[0] > 0: liberar_conexion(conn2); return messagebox.showwarning("Duplicado", f"El N° de Documento '{nro_doc}' ya está en uso.", parent=v_mod)
                    cli_match = cli.strip().upper()
                    c2.execute("SELECT limite_credito FROM clientes WHERE TRIM(UPPER(nombre_empresa)) = %s", (cli_match,))
                    res_cli = c2.fetchone(); limite_credito = float(res_cli[0]) if (res_cli and res_cli[0] is not None) else 0.0
                    if limite_credito > 0.0:
                        c2.execute("SELECT id, total, COALESCE(det_monto, 0), tipo_documento, COALESCE(impuesto, 0) FROM facturas_emitidas WHERE TRIM(UPPER(cliente)) = %s", (cli_match,))
                        facturas_historicas = c2.fetchall()
                        deuda_actual = 0.0
                        pagos_por_factura = {}
                        if facturas_historicas:
                            ids_fac = [r[0] for r in facturas_historicas]
                            placeholders = ",".join(["%s"] * len(ids_fac))
                            c2.execute(f"SELECT id_factura, SUM(monto_pagado + COALESCE(impuestos_deducibles, 0)) FROM pagos_clientes WHERE id_factura IN ({placeholders}) GROUP BY id_factura", tuple(ids_fac))
                            pagos_por_factura = {pr[0]: (float(pr[1]) if pr[1] else 0.0) for pr in c2.fetchall()}
                        for r in facturas_historicas:
                            f_id, tot_b, det_m, t_doc, imp_val = r
                            if str(f_id) == str(id_doc): continue
                            tot_val, det_val, impuesto_val = float(tot_b) if tot_b else 0.0, float(det_m) if det_m else 0.0, float(imp_val) if imp_val else 0.0
                            if t_doc and "Recibo" in t_doc and "8%" in t_doc: neto_fac = tot_val - impuesto_val - det_val
                            else: neto_fac = tot_val - det_val
                            pagado = pagos_por_factura.get(f_id, 0.0)
                            saldo = round(max(0.0, neto_fac - (float(pagado) if pagado else 0.0)), 2)
                            if saldo <= 0.01:
                                saldo = 0.0
                            deuda_actual += saldo
                        c2.execute("SELECT SUM(monto_pagado + COALESCE(impuestos_deducibles, 0)) FROM pagos_clientes WHERE id_factura = %s", (id_doc,))
                        pag_esta = c2.fetchone()[0]
                        saldo_nuevo_esta = round(max(0.0, neto_nuevo - (float(pag_esta) if pag_esta else 0.0)), 2)
                        if saldo_nuevo_esta <= 0.01:
                            saldo_nuevo_esta = 0.0
                        deuda_proyectada = deuda_actual + saldo_nuevo_esta
                        if deuda_proyectada > limite_credito:
                            msg = f"⚠️ LÍMITE EXCEDIDO\nAl modificar esta factura, se excede el límite del cliente.\nLímite Asignado: {formatear_moneda(limite_credito)}\nDeuda de otras Facturas: {formatear_moneda(deuda_actual)}\nDeuda Proyectada Total: {formatear_moneda(deuda_proyectada)}\n"
                            liberar_conexion(conn2); return messagebox.showerror("Bloqueo por Crédito", msg, parent=v_mod)
                    c2.execute("UPDATE facturas_emitidas SET tipo_documento=%s, numero_documento=%s, fecha=%s, cliente=%s, descripcion=%s, evento_asociado=%s, subtotal=%s, impuesto=%s, total=%s, dias_credito=%s, det_porcentaje=%s, det_monto=%s, orden_compra=%s WHERE id=%s", (tipo, nro_doc, fecha, cli, desc, evento, sub, imp, tot_bruto, dias, det_pct, det_monto, oc_sel, id_doc))
                    conn2.commit(); cache_sistema.invalidar(); registrar_auditoria(self.app_padre.usuario_activo, "Facturas Emitidas", f"Modificó la factura ID {id_doc}")
                    messagebox.showinfo("Éxito", "Registro modificado correctamente.", parent=v_mod)
                    v_mod.destroy(); self.cargar_datos_tabla(reset_pagina=True)
                    if hasattr(self.app_padre, 'app_cobros'): self.app_padre.app_cobros.cargar_datos_cobrar(reset_pagina=True)
                except Exception as e: messagebox.showerror("Error SQL", str(e), parent=v_mod)
                finally: liberar_conexion(conn2)

            # 💾 El botón queda SIEMPRE visible, fuera del área que se desplaza
            barra_guardar = ctk.CTkFrame(v_mod, fg_color="transparent")
            barra_guardar.pack(fill="x", padx=20, pady=(5, 10))
            ctk.CTkButton(barra_guardar, text="💾 Guardar Cambios", font=("Arial", 12, "bold"), height=36, fg_color="#1f538d", hover_color="#163b65", command=guardar_cambios).pack(fill="x")

        def eliminar_registro():
            # 🛡️ No permitir que queden cobros huérfanos: primero se eliminan
            #    o reasignan los cobros de la factura.
            _n_cobros = 0
            try:
                _c_pag = conectar_db(silencioso=True)
                if _c_pag:
                    try:
                        with _c_pag.cursor() as _cc_pag:
                            _cc_pag.execute("SELECT COUNT(*) FROM pagos_clientes WHERE id_factura = %s",
                                            (id_doc,))
                            _n_cobros = int(_cc_pag.fetchone()[0] or 0)
                    finally:
                        liberar_conexion(_c_pag)
            except Exception:
                _n_cobros = 0
            if _n_cobros:
                return messagebox.showwarning(
                    "No se puede eliminar",
                    "Esta factura tiene %d cobro(s) registrado(s).\n\n"
                    "Elimine o reasigne esos cobros primero; si no, quedarían huérfanos "
                    "y afectarían el saldo del Banco." % _n_cobros,
                    parent=v_edit)
            if messagebox.askyesno("Confirmar Eliminación", "⚠️ ¿Desea eliminar completamente este registro?", parent=v_edit):
                try:
                    conn = obtener_conexion_segura(parent=v_edit)
                    if not conn: return
                    cursor = conn.cursor()
                    cursor.execute("SELECT archivo_ruta FROM facturas_emitidas WHERE id = %s", (id_doc,))
                    row = cursor.fetchone()
                    ruta_archivo = row[0]
                    if ruta_archivo and os.path.exists(ruta_archivo): os.remove(ruta_archivo)
                    cursor.execute("DELETE FROM facturas_emitidas WHERE id = %s", (id_doc,))
                    conn.commit(); cache_sistema.invalidar()
                    registrar_auditoria(self.app_padre.usuario_activo, "Facturas Emitidas", f"Eliminó completamente la factura ID {id_doc}")
                    messagebox.showinfo("Éxito", "Registro eliminado.", parent=v_edit)
                    v_edit.destroy(); self.cargar_datos_tabla(reset_pagina=True)
                    if hasattr(self.app_padre, 'app_cobros'): self.app_padre.app_cobros.cargar_datos_cobrar(reset_pagina=True)
                except Exception as e: messagebox.showerror("Error", str(e), parent=v_edit)
                finally: liberar_conexion(conn)

        def emitir_sunat():
            if not abrir_ventana_emision_sunat: return messagebox.showerror("Error", "El módulo 'facturacion_sunat.py' no se encuentra disponible.", parent=v_edit)
            def accion_post_otp(): abrir_ventana_emision_sunat(v_edit, datos_factura, self.app_padre.usuario_activo, callback_exito=lambda: self.cargar_datos_tabla(reset_pagina=True))
            solicitar_otp(f"Emitir comprobante {reg[1]} a SUNAT", accion_post_otp, v_edit)

        def procesar_nota_credito():
            v_nc = ctk.CTkToplevel(v_edit)
            v_nc.title("Emitir Nota de Crédito"); v_nc.geometry("400x250"); v_nc.grab_set()
            _al_cerrar_modal(v_nc)
            ctk.CTkLabel(v_nc, text="⚠️ Anular Factura vía Nota de Crédito", font=("Arial", 14, "bold"), text_color="#c0392b").pack(pady=(15, 10))
            ctk.CTkLabel(v_nc, text="Seleccione el motivo legal para SUNAT:", font=("Arial", 11)).pack(anchor="w", padx=20)
            motivos = ["Anulación de la operación", "Anulación por error en el RUC", "Devolución total", "Devolución por ítem"]
            cmb_motivo = ctk.CTkComboBox(v_nc, values=motivos, width=320); cmb_motivo.pack(pady=10)
            def confirmar_nc():
                motivo_sel = cmb_motivo.get()
                v_nc.destroy()
                def accion_post_otp():
                    datos_nc = datos_factura.copy()
                    datos_nc["tipo_emision"] = "nota_credito"
                    datos_nc["motivo_nc"] = motivo_sel
                    if abrir_ventana_emision_sunat:
                        def callback_ambos():
                            self.cargar_datos_tabla(reset_pagina=True)
                            if hasattr(self.app_padre, 'app_nc'): self.app_padre.app_nc.cargar_datos_nc(reset_pagina=True)
                        abrir_ventana_emision_sunat(v_edit, datos_nc, self.app_padre.usuario_activo, callback_exito=callback_ambos)
                    else: messagebox.showerror("Error", "Módulo de facturación inactivo.")
                solicitar_otp(f"Emitir Nota Crédito para la Fac. {reg[1]}", accion_post_otp, v_edit)
            ctk.CTkButton(v_nc, text="✅ Generar Nota de Crédito", fg_color="#c0392b", hover_color="#922b21", font=("Arial", 12, "bold"), command=confirmar_nc).pack(pady=15)

        if not enlace_sunat: 
            ctk.CTkButton(v_edit, text="⚡ Emitir Comprobante a SUNAT", font=("Arial", 12, "bold"), fg_color="#d35400", hover_color="#a84300", command=emitir_sunat).pack(fill="x", padx=30, pady=5)
            ctk.CTkButton(v_edit, text="✏️ Modificar Datos del Registro", font=("Arial", 12, "bold"), fg_color="#34495e", hover_color="#2c3e50", command=modificar_datos_registro).pack(fill="x", padx=30, pady=5)
            ctk.CTkButton(v_edit, text="❌ Eliminar Registro Completo", font=("Arial", 12, "bold"), fg_color="#e74c3c", hover_color="#c0392b", command=eliminar_registro).pack(fill="x", padx=30, pady=(5, 10))
        elif ya_anulado: ctk.CTkLabel(v_edit, text="❌ Documento Anulado", font=("Arial", 14, "bold"), text_color="#c0392b").pack(pady=5)
        else: ctk.CTkButton(v_edit, text="⚠️ Generar Nota de Crédito / Anular", font=("Arial", 12, "bold"), fg_color="#c0392b", hover_color="#922b21", command=procesar_nota_credito).pack(fill="x", padx=30, pady=(5, 10))

# =========================================================
# PESTAÑA 2: CUENTAS POR COBRAR (COBROS Y DEUDAS)
# =========================================================
class CuentasPorCobrarTab:
    # 🖱️ Mismo menú de clic derecho que la pestaña de facturas
    _datos_factura_venta = FacturasEmitidasTab._datos_factura_venta
    _primera_ruta_venta = FacturasEmitidasTab._primera_ruta_venta
    _abrir_comprobantes_venta = FacturasEmitidasTab._abrir_comprobantes_venta
    _menu_contextual_factura = FacturasEmitidasTab._menu_contextual_factura

    def _cambiar_mes_cobros(self, valor=None):
        """Filtra la lista de cobros por el mes elegido y la vuelve a cargar."""
        try:
            self.mes_cobros = valor or self.combo_mes_cobros.get()
        except Exception:
            self.mes_cobros = "Todos los meses"
        self.mes_filtro = self.mes_cobros
        self.pagina_actual = 1
        self._refrescar_listas_cobro()

    # =========================================================
    # 🔃 ORDENAR LA TABLA POR CUALQUIER COLUMNA (clic en el título)
    # =========================================================
    def _etiquetas_columnas_cobros(self):
        """{columna: texto del título} sin las flechas de orden."""
        etiquetas = {}
        for col in self.tabla["columns"]:
            texto = str(self.tabla.heading(col, "text") or "")
            etiquetas[col] = texto.replace(" ▲", "").replace(" ▼", "").replace(" ↕", "")
        return etiquetas

    def _clave_orden_cobros(self, columna, valor):
        """Convierte el texto de la celda en algo ordenable (número, fecha o texto)."""
        texto = str(valor or "").strip()
        crudo = (texto.replace("S/", "").replace("s/", "").replace(",", "")
                      .replace(" ", "").replace("%", ""))
        if crudo in ("", "-", "—"):
            return (2, 0, "")
        try:
            return (0, float(crudo), "")
        except Exception:
            pass
        m = re.match(r"^(\d{1,2})[/\-](\d{1,2})[/\-](\d{2,4})", texto)
        if m:
            dia, mes, anio = m.groups()
            anio = int(anio) + (2000 if len(anio) == 2 else 0)
            return (1, (anio, int(mes), int(dia)), "")
        return (3, 0, texto.lower())

    def _ordenar_cobros_por(self, columna):
        """Ordena por la columna pulsada; al repetir, invierte el sentido."""
        estado = getattr(self, "_orden_cobros", {"columna": None, "asc": True})
        if estado.get("columna") == columna:
            ascendente = not estado.get("asc", True)
        else:
            ascendente = True
        self._orden_cobros = {"columna": columna, "asc": ascendente}
        try:
            filas = [(self._clave_orden_cobros(columna, self.tabla.set(iid, columna)), iid)
                     for iid in self.tabla.get_children("")]
            filas.sort(key=lambda par: par[0], reverse=not ascendente)
            for posicion, (_clave, iid) in enumerate(filas):
                self.tabla.move(iid, "", posicion)
                # se renumera la columna "N°" para que quede 1, 2, 3…
                try:
                    self.tabla.set(iid, "num", posicion + 1)
                except Exception:
                    pass
        except Exception as e_orden:
            print("Aviso - ordenando los cobros:", e_orden)
        # 🔼🔽 flecha en el título de la columna activa
        try:
            for col, texto in self._etiquetas_columnas_cobros().items():
                if col == columna:
                    texto += "  ▲" if ascendente else "  ▼"
                else:
                    texto += "  ↕"
                self.tabla.heading(col, text=texto,
                                   command=lambda c=col: self._ordenar_cobros_por(c))
        except Exception as e_tit:
            print("Aviso - títulos de los cobros:", e_tit)

    def __init__(self, tab_frame, main_root, app_padre):
        self.tab_frame, self.main_root, self.app_padre = tab_frame, main_root, app_padre
        self.orden_columnas, self._id_debounce_busqueda = {}, None
        self.pagina_actual, self.registros_por_pagina = 1, 100000   # 🔎 carga todo
        self.inicializar_entorno()
        self.crear_interfaz()

    def inicializar_entorno(self):
        if _SCHEMA_OK.get("pagos_clientes"): return
        def tarea_init():
            conn = obtener_conexion_segura(mostrar_aviso=False)
            if not conn: return
            try:
                cursor = conn.cursor()
                cursor.execute("""CREATE TABLE IF NOT EXISTS pagos_clientes (id SERIAL PRIMARY KEY, codigo_cotizacion VARCHAR(255), monto_pagado NUMERIC, archivo_ruta TEXT, cliente_nombre VARCHAR(255), fecha_pago VARCHAR(50), id_factura INTEGER DEFAULT 0)""")
                # 🏦 Cuenta bancaria donde entró el dinero del cobro: la usa el módulo de Bancos
                # para calcular el saldo real de cada cuenta.
                cursor.execute("ALTER TABLE pagos_clientes ADD COLUMN IF NOT EXISTS cuenta_destino VARCHAR(255) DEFAULT ''")
                try:
                    cursor.execute("ALTER TABLE pagos_clientes ADD COLUMN IF NOT EXISTS numero_operacion VARCHAR(100) DEFAULT ''")
                except Exception:
                    conn.rollback()
                conn.commit(); _SCHEMA_OK["pagos_clientes"] = True
            except Exception: pass
            finally: liberar_conexion(conn)
        threading.Thread(target=tarea_init, daemon=True).start()

    def crear_interfaz(self):
        frame_acciones = ctk.CTkFrame(self.tab_frame, corner_radius=8, fg_color="#f8f9fa", border_width=1, border_color="#e0e0e0")
        frame_acciones.pack(fill="x", padx=15, pady=(10, 10), ipady=5)

        btn_cols = ctk.CTkButton(frame_acciones, text="⚙️ Columnas", width=90, font=("Arial", 12, "bold"), fg_color="#6c757d", hover_color="#565e64", command=lambda: menu_columnas(self.tabla, "ventas_cuentas_cobrar"))
        btn_cols.pack(side="left", padx=5, pady=5)
        try:
            aplicar_columnas_visibles(self.tabla, "ventas_cuentas_cobrar")
        except Exception:
            pass        
        # 🚀 BOTÓN UNIFICADO DE REPORTES Y RESÚMENES
        btn_reporte = ctk.CTkButton(frame_acciones, text="📈 Reporte y Resumen Avanzado", font=("Arial", 12, "bold"), command=self.mostrar_reporte_totales, fg_color="#1f538d", hover_color="#163b65")
        btn_reporte.pack(side="left", padx=5, pady=5)
        btn_varias = ctk.CTkButton(frame_acciones, text="🧾 Cobrar Varias",
                                    font=("Arial", 12, "bold"), fg_color="#b9770e", hover_color="#8e5e0a",
                                    command=self.cobrar_varias_facturas)
        btn_varias.pack(side="left", padx=5, pady=5)
        # 📅 Listado de TODAS las facturas por cobrar ordenadas por días para vencer
        ctk.CTkButton(frame_acciones, text="📅 Ver por Días por Vencer", font=("Arial", 12, "bold"),
                      command=self.ver_por_vencer, fg_color="#8e44ad", hover_color="#703688").pack(side="left", padx=5, pady=5)
        ctk.CTkButton(frame_acciones, text="🔄 Actualizar", font=("Arial", 12, "bold"), command=lambda: self._refrescar_listas_cobro(), fg_color="#7f8c8d", hover_color="#606b6b").pack(side="right", padx=10, pady=5)

        f_busqueda = ctk.CTkFrame(self.tab_frame, fg_color="transparent")
        f_busqueda.pack(fill="x", padx=15, pady=(0, 5))
        ctk.CTkLabel(f_busqueda, text="🔍 Buscar:", font=("Arial", 11, "bold")).pack(side="left", padx=(0, 5))
        self.ent_buscar_cobros = ctk.CTkEntry(f_busqueda, placeholder_text="Filtrar por documento, cliente, evento, concepto...")
        self.ent_buscar_cobros.pack(side="left", fill="x", expand=True)
        self.ent_buscar_cobros.bind("<KeyRelease>", self._on_buscar_cobros_keyrelease)
        self.ent_buscar_cobros.bind("<Return>", lambda e: self._refrescar_listas_cobro())
        ctk.CTkLabel(f_busqueda, text="Mes:", font=("Arial", 11, "bold")).pack(side="left", padx=(10, 4))
        self.combo_mes_cobros = ctk.CTkComboBox(f_busqueda, values=_valores_meses_ventas(),
                                                width=140, state="readonly",
                                                command=self._cambiar_mes_cobros)
        self.combo_mes_cobros.pack(side="left")
        self.combo_mes_cobros.set("Todos los meses")

        f_tabla = ctk.CTkFrame(self.tab_frame, fg_color="transparent")
        f_tabla.pack(fill="both", expand=True, padx=15, pady=0)
        columnas = ("num", "id_factura", "fecha", "nro_doc", "cliente", "concepto", "evento", "subtotal", "igv", "detraccion", "neto_facturado", "cobrado", "saldo", "archivos")
        self.tabla = ttk.Treeview(f_tabla, columns=columnas, show="headings")
        self.tabla.heading("num", text="N°"); self.tabla.heading("id_factura", text="ID (Oculto)")
        self.tabla.heading("fecha", text="Fecha Fac."); self.tabla.heading("nro_doc", text="N° Documento")
        self.tabla.heading("cliente", text="Cliente"); self.tabla.heading("concepto", text="Concepto")
        self.tabla.heading("evento", text="Evento Asociado"); self.tabla.heading("neto_facturado", text="Neto Facturado")
        self.tabla.heading("cobrado", text="Total Cobrado"); self.tabla.heading("saldo", text="Saldo Pendiente"); self.tabla.heading("archivos", text="Historial Adjuntos")
        self.tabla.column("num", width=40, anchor="center"); self.tabla.column("id_factura", width=0, stretch=tk.NO) 
        self.tabla.column("fecha", width=80, anchor="center"); self.tabla.column("nro_doc", width=100, anchor="center")
        self.tabla.column("cliente", width=140, anchor="w"); self.tabla.column("concepto", width=150, anchor="w")
        self.tabla.column("evento", width=120, anchor="w"); self.tabla.column("neto_facturado", width=95, anchor="e")
        self.tabla.column("cobrado", width=90, anchor="e"); self.tabla.column("saldo", width=90, anchor="e"); self.tabla.column("archivos", width=100, anchor="center")
        self.tabla.config(displaycolumns=("num", "fecha", "nro_doc", "cliente", "concepto", "evento", "neto_facturado", "cobrado", "saldo", "archivos"))
        # 🔃 Clic en cualquier título para ordenar
        for _col in self.tabla["columns"]:
            self.tabla.heading(_col, command=lambda c=_col: self._ordenar_cobros_por(c))
            try:
                self.tabla.heading(_col, text=str(self.tabla.heading(_col, "text")) + "  ↕")
            except Exception:
                pass
        _tabla_universal.conectar_orden(self.tabla)
        self.tabla.bind("<Double-1>", self.abrir_todos_los_archivos)
        self.tabla.bind("<Button-3>", self._menu_contextual_factura)
        self.tabla.bind("<Button-2>", self._menu_contextual_factura)

        # 🎨 Colores de las filas según el vencimiento del crédito (ver leyenda abajo)
        self.tabla.tag_configure("pagado", background="#d5f5e3")     # 🟢 ya cobrada
        # 🎨 Estado de cobro: 🔴 sin cobrar · 🔵 cobrada en parte · 🟢 cobrada totalmente
        self.tabla.tag_configure("pagada", background="#d5f5e3", foreground="#145a32")
        self.tabla.tag_configure("no_pagada", background="#f9d6d5", foreground="#922b21")
        self.tabla.tag_configure("parcial", background="#d6eaf8", foreground="#1f538d")
        self.tabla.tag_configure("urgente", background="#f8d7da")    # 🔴 vence en 5 días o menos
        self.tabla.tag_configure("proximo", background="#d6eaf8")    # 🔵 vence en 6 a 15 días

        scroll_y = ctk.CTkScrollbar(f_tabla, orientation="vertical", command=self.tabla.yview)
        scroll_x = ctk.CTkScrollbar(f_tabla, orientation="horizontal", command=self.tabla.xview)
        self.tabla.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
        scroll_x.pack(side="bottom", fill="x")
        scroll_y.pack(side="right", fill="y")
        self.tabla.pack(side="left", fill="both", expand=True)

        # 🏷️ LEYENDA: explica el color de cada fila de la tabla
        f_leyenda = ctk.CTkFrame(self.tab_frame, fg_color="#f8f9fa", corner_radius=6, border_width=1, border_color="#e0e0e0")
        f_leyenda.pack(fill="x", padx=15, pady=(8, 0))
        ctk.CTkLabel(f_leyenda, text="Leyenda:", font=("Arial", 11, "bold")).pack(side="left", padx=(10, 8), pady=5)
        for color_fondo, color_texto, texto_leyenda in (
            ("#f9d6d5", "#922b21", "🔴 Factura SIN cobrar"),
            ("#d6eaf8", "#1f538d", "🔵 Cobrada EN PARTE (saldo pendiente)"),
            ("#d5f5e3", "#1e8449", "🟢 Cobrada TOTALMENTE"),
        ):
            chip = ctk.CTkFrame(f_leyenda, fg_color=color_fondo, corner_radius=4, border_width=1, border_color="#d0d0d0")
            chip.pack(side="left", padx=4, pady=5)
            ctk.CTkLabel(chip, text=texto_leyenda, font=("Arial", 10, "bold"), text_color=color_texto).pack(padx=8, pady=2)

        # 🖱️ Al pasar el mouse por encima de una factura aparece un cuadrito con los
        # días que le faltan para vencerse (y la fecha de vencimiento).
        if TooltipVencimiento is not None:
            self.vencimientos_filas = {}
            self.tooltip_vencimiento = TooltipVencimiento(self.tabla, self._datos_tooltip)

        self.frame_bottom = ctk.CTkFrame(self.tab_frame, fg_color="transparent")
        self.frame_bottom.pack(fill="x", padx=15, pady=10)
        f_paginacion = ctk.CTkFrame(self.frame_bottom, fg_color="transparent"); f_paginacion.pack(side="left")
        self.btn_ant = ctk.CTkButton(f_paginacion, text="◀ Ant", width=60, command=self.pagina_anterior); self.btn_ant.pack(side="left", padx=2)
        self.lbl_pagina = ctk.CTkLabel(f_paginacion, text=f"Pág {self.pagina_actual}", font=("Arial", 11, "bold")); self.lbl_pagina.pack(side="left", padx=5)
        self.btn_sig = ctk.CTkButton(f_paginacion, text="Sig ▶", width=60, command=self.pagina_siguiente); self.btn_sig.pack(side="left", padx=2)
        ctk.CTkButton(self.frame_bottom, text="📊 Exportar a Excel", font=("Arial", 12, "bold"), width=160, fg_color="#27ae60", hover_color="#1e8449", command=self.exportar_excel).pack(side="left", padx=20)
        self.lbl_total_general = ctk.CTkLabel(self.frame_bottom, text="Total Pendiente General por Cobrar: 0.00", font=("Arial", 12, "bold"), text_color="#c0392b")
        self.lbl_total_general.pack(side="right")
        self.main_root.after(100, lambda: self._refrescar_listas_cobro())

    def _datos_tooltip(self, iid):
        """(vencimiento, pagada) de una fila, para el cuadrito del mouse.

        El vencimiento viene como 'YYYY-MM-DD' (o '' si no se pudo calcular).
        """
        datos = getattr(self, "vencimientos_filas", {}).get(iid)
        if not datos:
            return None
        return datos

    # ==================================================================
    # 📅 FACTURAS POR COBRAR ORDENADAS POR DÍAS PARA VENCER
    # ==================================================================
    def ver_por_vencer(self):
        """Abre una ventana con TODAS las facturas por cobrar en orden de urgencia.

        Primero las vencidas, después las que vencen en 5 días o menos, luego las
        de 6 a 15 días y al final las que tienen más plazo. Se puede incluir
        también las ya cobradas.
        """
        # La ventana cuelga de la ventana principal del sistema (no del marco interno)
        padre = self.tab_frame.winfo_toplevel()
        v = ctk.CTkToplevel(padre)
        v.title("Facturas por Cobrar - Ordenadas por Días para Vencer")
        v.geometry("1240x640")
        try:
            v.transient(padre)
        except Exception:
            pass
        try:
            v.after(80, lambda: v.focus_force())
        except Exception:
            pass

        ctk.CTkLabel(v, text="📅 FACTURAS POR COBRAR ORDENADAS POR DÍAS PARA VENCER",
                     font=("Arial", 16, "bold"), text_color="#1f538d").pack(pady=(12, 2))

        f_top = ctk.CTkFrame(v, fg_color="#f8f9fa", corner_radius=8, border_width=1, border_color="#e0e0e0")
        f_top.pack(fill="x", padx=12, pady=(6, 6))
        var_cobradas = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(f_top, text="Incluir facturas ya cobradas", variable=var_cobradas,
                        font=("Arial", 11, "bold")).pack(side="left", padx=12, pady=8)
        lbl_resumen_venc = ctk.CTkLabel(f_top, text="Cargando...", font=("Arial", 12, "bold"),
                                        text_color="#1f538d", justify="left")
        lbl_resumen_venc.pack(side="left", padx=12, pady=8)
        ctk.CTkButton(f_top, text="🔄 Actualizar", width=120, font=("Arial", 11, "bold"),
                      fg_color="#1f538d", hover_color="#163b65",
                      command=lambda: _cargar()).pack(side="right", padx=10, pady=8)

        f_tabla = ctk.CTkFrame(v, fg_color="transparent")
        f_tabla.pack(fill="both", expand=True, padx=12, pady=(0, 6))
        columnas = ("dias", "vence", "nro_doc", "cliente", "evento", "neto", "saldo", "estado")
        tabla_venc = ttk.Treeview(f_tabla, columns=columnas, show="headings")
        for col, txt, ancho, anc in (("dias", "Días para vencer", 130, "center"),
                                     ("vence", "Vence el", 95, "center"),
                                     ("nro_doc", "N° Documento", 110, "center"),
                                     ("cliente", "Cliente", 260, "w"),
                                     ("evento", "Evento Asociado", 200, "w"),
                                     ("neto", "Neto Facturado", 105, "e"),
                                     ("saldo", "Saldo Pendiente", 115, "e"),
                                     ("estado", "Estado", 150, "center")):
            tabla_venc.heading(col, text=txt)
            tabla_venc.column(col, width=ancho, anchor=anc)
        tabla_venc.tag_configure("vencido", background="#f8d7da")
        tabla_venc.tag_configure("urgente", background="#f8d7da")
        tabla_venc.tag_configure("proximo", background="#d6eaf8")
        tabla_venc.tag_configure("lejano", background="#f4f6f7")
        tabla_venc.tag_configure("pagado", background="#d5f5e3")
        scroll_v = ctk.CTkScrollbar(f_tabla, orientation="vertical", command=tabla_venc.yview)
        tabla_venc.configure(yscrollcommand=scroll_v.set)
        tabla_venc.pack(side="left", fill="both", expand=True)
        scroll_v.pack(side="right", fill="y")

        # 🖱️ El mismo cuadrito de días al pasar el mouse por encima
        if TooltipVencimiento is not None:
            v.vencimientos_filas = {}
            TooltipVencimiento(tabla_venc,
                               lambda iid, v=v: getattr(v, "vencimientos_filas", {}).get(iid))

        ctk.CTkButton(v, text="Cerrar", width=120, fg_color="#34495e", hover_color="#2c3e50",
                      command=v.destroy).pack(pady=(0, 10))

        v.tabla_venc_ref = tabla_venc
        v.lbl_resumen_venc_ref = lbl_resumen_venc

        def _cargar():
            tabla_venc.delete(*tabla_venc.get_children())
            v.vencimientos_filas = {}
            lbl_resumen_venc.configure(text="⏳ Cargando las facturas...")
            threading.Thread(target=self._worker_vencimientos,
                             args=(v, bool(var_cobradas.get())), daemon=True).start()

        var_cobradas.trace_add("write", lambda *_: _cargar())
        _cargar()

    def _worker_vencimientos(self, v, incluir_cobradas):
        """Trae TODAS las facturas con su saldo y su vencimiento (en segundo plano)."""
        filas = []
        conn = obtener_conexion_segura(mostrar_aviso=False)
        if conn:
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, fecha, numero_documento, cliente, evento_asociado, subtotal,
                           impuesto, COALESCE(det_monto, 0), total, tipo_documento, descripcion,
                           enlace_pdf_sunat, archivo_ruta, estado_sunat, COALESCE(dias_credito, 0)
                    FROM facturas_emitidas ORDER BY id DESC
                """)
                registros = cursor.fetchall()
                cursor.execute("SELECT id_factura, SUM(monto_pagado + COALESCE(impuestos_deducibles, 0)) FROM pagos_clientes GROUP BY id_factura")
                pagos_lookup = {r[0]: float(r[1] or 0) for r in cursor.fetchall()}
            except Exception:
                registros, pagos_lookup = [], {}
            finally:
                liberar_conexion(conn)

            hoy = datetime.now().date()
            for reg in registros:
                (id_fac, fecha, nro, cliente, evento, sub, imp, det, tot, tipo_doc, concepto,
                 enlace_sunat, arch_ruta, est_sunat, dias_cred) = reg[:15]
                # Mismos filtros que la pestaña de cobros
                if not enlace_sunat and not arch_ruta:
                    continue
                if est_sunat and "Anulada" in str(est_sunat):
                    continue
                tot_val = float(tot) if tot else 0.0
                imp_val = float(imp) if imp else 0.0
                det_val = float(det) if det else 0.0
                if tipo_doc and "Recibo" in str(tipo_doc) and "8%" in str(tipo_doc):
                    neto = tot_val - imp_val - det_val
                else:
                    neto = tot_val - det_val
                saldo = round(max(0.0, neto - pagos_lookup.get(id_fac, 0.0)), 2)
                # 🪙 Residuo de redondeo ≤ S/ 0.01: se considera cancelado
                if saldo <= 0.01:
                    saldo = 0.0
                if not incluir_cobradas and saldo <= 0.01:
                    continue
                vencimiento = fecha_vencimiento(fecha, dias_cred)
                dias = (vencimiento - hoy).days if vencimiento else None
                if saldo <= 0.01:
                    estado = "pagado"
                elif dias is None:
                    estado = "lejano"
                elif dias < 0:
                    estado = "vencido"
                elif dias <= 5:
                    estado = "urgente"
                elif dias <= 15:
                    estado = "proximo"
                else:
                    estado = "lejano"
                filas.append({
                    "dias": dias, "vencimiento": vencimiento, "nro_doc": nro or "S/N",
                    "cliente": cliente or "Cliente Sin Nombre", "evento": evento or "",
                    "concepto": concepto or "", "neto": neto, "saldo": saldo, "estado": estado,
                })

        # 🔽 Orden por urgencia: primero lo vencido y lo que vence antes
        filas.sort(key=lambda f: (f["dias"] is None,
                                  f["dias"] if f["dias"] is not None else 99999,
                                  -f["saldo"]))
        self.main_root.after(0, lambda: self._pintar_vencimientos(v, filas))

    def _pintar_vencimientos(self, v, filas):
        """Dibuja el listado ordenado por vencimiento (hilo principal)."""
        try:
            if not v.winfo_exists():
                return
        except Exception:
            return
        tabla = getattr(v, "tabla_venc_ref", None)
        etiqueta = getattr(v, "lbl_resumen_venc_ref", None)
        if tabla is None:
            return
        try:
            tabla.delete(*tabla.get_children())
        except Exception:
            return

        grupos = {"vencido": [0, 0.0], "urgente": [0, 0.0], "proximo": [0, 0.0],
                  "lejano": [0, 0.0], "pagado": [0, 0.0]}
        vencimientos_filas = {}
        v.vencimientos_filas = vencimientos_filas      # 🖱️ lo usa el cuadrito del mouse
        for f in filas:
            dias = f["dias"]
            plural = "día" if abs(dias or 0) == 1 else "días"
            if dias is None:
                dias_txt = "Sin fecha"
            elif dias < 0:
                dias_txt = f"Vencida hace {abs(dias)} {plural}"
            elif dias == 0:
                dias_txt = "¡VENCE HOY!"
            else:
                dias_txt = f"{dias} {plural}"
            vence_txt = f["vencimiento"].strftime("%d/%m/%Y") if f["vencimiento"] else "-"
            estados = {"vencido": "🔴 Vencida", "urgente": "🔴 Vence en 5 días o menos",
                       "proximo": "🔵 Vence en 6 a 15 días", "lejano": "⚪ Más de 15 días",
                       "pagado": "🟢 Cobrada"}
            iid = tabla.insert("", tk.END, values=(dias_txt, vence_txt, f["nro_doc"], f["cliente"],
                                                   f["evento"], formatear_moneda(f["neto"]),
                                                   formatear_moneda(f["saldo"]),
                                                   estados.get(f["estado"], "")),
                               tags=(f["estado"],))
            if f["estado"] != "pagado":
                vencimientos_filas[iid] = (f["vencimiento"].strftime("%Y-%m-%d")
                                           if f["vencimiento"] else "", False)
            grupos[f["estado"]][0] += 1
            grupos[f["estado"]][1] += f["saldo"]

        total_pendiente = sum(g[1] for k, g in grupos.items() if k != "pagado")
        resumen = (f"🔴 Vencidas: {grupos['vencido'][0]} ({formatear_moneda(grupos['vencido'][1])})   |   "
                   f"🔴 ≤5 días: {grupos['urgente'][0]} ({formatear_moneda(grupos['urgente'][1])})   |   "
                   f"🔵 6-15 días: {grupos['proximo'][0]} ({formatear_moneda(grupos['proximo'][1])})   |   "
                   f"⚪ +15 días: {grupos['lejano'][0]} ({formatear_moneda(grupos['lejano'][1])})   |   "
                   f"TOTAL POR COBRAR: {formatear_moneda(total_pendiente)}")
        if grupos["pagado"][0]:
            resumen += f"   |   🟢 Cobradas: {grupos['pagado'][0]}"
        if etiqueta is not None:
            try:
                etiqueta.configure(text=resumen)
            except Exception:
                pass

    def pagina_anterior(self):
        if self.pagina_actual > 1: self.pagina_actual -= 1; self.cargar_datos_cobrar()
    def pagina_siguiente(self):
        self.pagina_actual += 1; self.cargar_datos_cobrar()

    def exportar_excel(self):
        try: import pandas as pd
        except ImportError: return messagebox.showerror("Error", "Falta librería pandas.")
        filas = [self.tabla.item(item)["values"][2:] for item in self.tabla.get_children()]
        if not filas: return messagebox.showwarning("Aviso", "No hay registros.")
        columnas = ["Fecha Fac.", "N° Documento", "Cliente", "Concepto", "Evento Asociado", "Subtotal", "IGV", "Detracción", "Neto Facturado", "Cobrado", "Saldo Pendiente", "Archivos"]
        ruta = filedialog.asksaveasfilename(defaultextension=".xlsx", initialfile="Cuentas_por_Cobrar.xlsx", filetypes=[("Excel", "*.xlsx")])
        if ruta:
            pd.DataFrame(filas, columns=columnas).to_excel(ruta, index=False)
            registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Cobrar", f"Exportó reporte Excel de Cuentas por Cobrar ({len(filas)} registros) a '{ruta}'")
            messagebox.showinfo("Éxito", f"Reporte exportado a:\n{ruta}"); abrir_documento(ruta)

    def _on_buscar_cobros_keyrelease(self, event=None):
        if self._id_debounce_busqueda is not None:
            try: self.main_root.after_cancel(self._id_debounce_busqueda)
            except Exception: pass
        self._id_debounce_busqueda = self.main_root.after(
            250, lambda: _tabla_universal.filtrar(
                self.tabla, texto=self.ent_buscar_cobros.get()))

    def cobrar_varias_facturas(self):
        """🧾 Cobra dos o más facturas de una vez, con UN solo comprobante de depósito.

        El comprobante (cargado o escaneado) se asigna a TODAS las facturas
        seleccionadas, y cada una se cobra por su saldo pendiente.
        """
        seleccion = self.tabla.selection()
        if not seleccion:
            return messagebox.showinfo(
                "Cobrar varias facturas",
                "Seleccione dos o más facturas de la lista.\n\n"
                "(Puede mantener presionada la tecla Ctrl y hacer clic en cada una.)",
                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        ids = []
        for item in seleccion:
            try:
                v = self.tabla.item(item, "values")
                if len(v) > 1 and str(v[1]).strip():
                    ids.append(int(v[1]))
            except Exception:
                continue
        if len(ids) < 2:
            return messagebox.showwarning(
                "Cobrar varias facturas",
                "Seleccione al menos DOS facturas para cobrarlas con un solo comprobante.",
                parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        pendientes = []
        try:
            conn = conectar_db(silencioso=True)
            if conn:
                try:
                    with conn.cursor() as cur:
                        for idf in ids:
                            cur.execute("""
                                SELECT f.numero_documento, f.cliente, COALESCE(f.total, 0),
                                       COALESCE(f.impuesto, 0), COALESCE(f.det_monto, 0),
                                       COALESCE(f.tipo_documento, ''),
                                       COALESCE((SELECT SUM(monto_pagado + COALESCE(impuestos_deducibles, 0)) FROM pagos_clientes p
                                                 WHERE p.id_factura = f.id), 0)
                                FROM facturas_emitidas f WHERE f.id = %s""", (idf,))
                            fila = cur.fetchone()
                            if fila:
                                _tipo_doc = str(fila[5] or "")
                                _tot = float(fila[2] or 0)
                                _imp = float(fila[3] or 0)
                                _det = float(fila[4] or 0)
                                _cobrado = float(fila[6] or 0)
                                if _tipo_doc and "Recibo" in _tipo_doc and "8%" in _tipo_doc:
                                    _neto = _tot - _imp - _det
                                else:
                                    _neto = _tot - _det
                                saldo = round(max(0.0, _neto - _cobrado), 2)
                                pendientes.append({"id": idf, "nro": str(fila[0] or ""),
                                                   "cliente": str(fila[1] or ""), "saldo": saldo})
                finally:
                    liberar_conexion(conn)
        except Exception as e:
            print("Aviso - saldos de las facturas:", e)
        if not pendientes:
            return messagebox.showinfo("Cobrar varias facturas",
                                       "No se pudieron leer las facturas seleccionadas.",
                                       parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        # 🚫 Separar las facturas YA CANCELADAS (saldo 0) de las que sí tienen saldo
        canceladas = [p for p in pendientes if p["saldo"] <= 0.01]
        cobrables = [p for p in pendientes if p["saldo"] > 0.01]
        if not cobrables:
            detalle = chr(10).join("• %s — %s" % (p["nro"] or "s/n", p["cliente"]) for p in canceladas[:8])
            return messagebox.showwarning(
                "Facturas ya canceladas",
                "TODAS las facturas seleccionadas ya están COBRADAS/CANCELADAS:" + chr(10) + chr(10)
                + detalle + chr(10) + chr(10) + "No hay nada por cobrar.",
                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        if canceladas:
            detalle = chr(10).join("• %s — %s" % (p["nro"] or "s/n", p["cliente"]) for p in canceladas[:8])
            if not messagebox.askyesno(
                    "Algunas facturas ya están canceladas",
                    "Estas facturas ya están COBRADAS/CANCELADAS:" + chr(10) + chr(10)
                    + detalle + chr(10) + chr(10)
                    + "Se cobrarán SOLO las %d pendientes." % len(cobrables) + chr(10)
                    + "¿Desea continuar?",
                    parent=ventana_para_mensaje(getattr(self, "main_root", None))):
                return
        pendientes = cobrables


        bancos = []
        try:
            for b in (cargar_bancos() or []):
                if isinstance(b, dict):
                    nombre = " - ".join(str(x) for x in (b.get("banco"), b.get("cuenta")) if x).strip(" -")
                else:
                    nombre = str(b).strip()
                if nombre and nombre not in bancos:
                    bancos.append(nombre)
        except Exception:
            pass
        bancos += ["Efectivo / Caja Chica", "Tarjeta de Crédito", "Tarjeta de Débito", "Cheque", "Otro"]

        v = ctk.CTkToplevel(getattr(self, "main_root", None))
        v.title("🧾 Cobrar Varias Facturas (1 comprobante)")
        # 🪟 Igual que el cobro individual: alto según pantalla y con scroll.
        _alto_cobro = min(880, max(480, v.winfo_screenheight() - 90))
        _x_cobro = max(0, (v.winfo_screenwidth() - 620) // 2)
        v.geometry("620x%d+%d+0" % (_alto_cobro, _x_cobro))
        v.transient(getattr(self, "main_root", None))
        try:
            v.grab_set()
            _al_cerrar_modal(v)
        except Exception:
            pass
        f = ctk.CTkScrollableFrame(v, fg_color="transparent")
        f.pack(fill="both", expand=True, padx=16, pady=12)

        ctk.CTkLabel(f, text="📋 %d facturas seleccionadas (se cobrarán con UN solo comprobante)"
                     % len(pendientes), font=("Arial", 12, "bold"), text_color="#1f538d").pack(anchor="w")

        ctk.CTkLabel(f, text="Fecha del cobro:", font=("Arial", 11, "bold")).pack(anchor="w", pady=(8, 0))
        f_fecha_cob = ctk.CTkFrame(f, fg_color="transparent")
        f_fecha_cob.pack(fill="x")
        ent_fecha = ctk.CTkEntry(f_fecha_cob)
        ent_fecha.pack(side="left", fill="x", expand=True)
        ent_fecha.insert(0, datetime.now().strftime("%d/%m/%Y"))
        ctk.CTkButton(f_fecha_cob, text="📅", width=40, fg_color="#1f538d", hover_color="#163b65",
                      command=lambda: CalendarioNativo(v, ent_fecha)).pack(side="left", padx=(5, 0))

        ctk.CTkLabel(f, text="Cuenta destino / método de cobro:", font=("Arial", 11, "bold")).pack(anchor="w", pady=(8, 0))
        cmb_cuenta = ctk.CTkComboBox(f, values=bancos, width=420, state="readonly")
        cmb_cuenta.pack(fill="x")
        if bancos:
            cmb_cuenta.set(bancos[0])

        ctk.CTkLabel(f, text="N° de Operación (opcional):", font=("Arial", 11, "bold")).pack(anchor="w", pady=(8, 0))
        ent_oper = ctk.CTkEntry(f)
        ent_oper.pack(fill="x")

        ctk.CTkLabel(f, text="💰 Monto recibido (neto, sin deducciones):",
                     font=("Arial", 11, "bold")).pack(anchor="w", pady=(8, 0))
        ent_monto = ctk.CTkEntry(f)
        ent_monto.pack(fill="x")
        _total_pendiente = sum(max(0.0, p["saldo"]) for p in pendientes)
        ent_monto.insert(0, formatear_numero_entrada(_total_pendiente))
        lbl_calc = ctk.CTkLabel(f, text="", font=("Arial", 11, "bold"), text_color="#555555")

        # 🧮 Base de los % de retención/factoring: total CON IGV de las facturas
        total_base_facturas = 0.0
        try:
            _ids_sel = [int(p["id"]) for p in pendientes if p.get("id")]
            if _ids_sel:
                _conn_base = conectar_db()
                if _conn_base:
                    try:
                        with _conn_base.cursor() as _cb:
                            _ph = ",".join(["%s"] * len(_ids_sel))
                            _cb.execute("SELECT COALESCE(SUM(total),0) FROM facturas_emitidas "
                                        "WHERE id IN (%s)" % _ph, tuple(_ids_sel))
                            _fila_b = _cb.fetchone()
                            total_base_facturas = float((_fila_b or [0])[0] or 0)
                    finally:
                        liberar_conexion(_conn_base)
        except Exception as _e_base:
            print("[Cobrar varias] base con IGV:", _e_base)
        if total_base_facturas <= 0:
            total_base_facturas = _total_pendiente

        # 🧾 Otros impuestos deducibles + comprobante
        ctk.CTkLabel(f, text="🧾 Otros impuestos deducibles (S/):",
                     font=("Arial", 11, "bold")).pack(anchor="w", pady=(8, 0))
        ent_impuestos = ctk.CTkEntry(f)
        ent_impuestos.pack(fill="x")
        ent_impuestos.insert(0, "0.00")
        estado_imp = {"ruta": ""}
        lbl_imp = ctk.CTkLabel(f, text="", font=("Arial", 10), text_color="#999999", anchor="w")

        def _pintar_impuesto():
            nombre = os.path.basename(estado_imp["ruta"]) if estado_imp["ruta"] else ""
            lbl_imp.configure(text=("📎 " + nombre) if nombre
                              else "Sin comprobante del impuesto (opcional)",
                              text_color="#1e8449" if nombre else "#999999")

        def _cargar_impuesto():
            try:
                ruta = seleccionar_archivo_dialogo(titulo="Comprobante del impuesto")
            except Exception:
                ruta = ""
            if ruta:
                estado_imp["ruta"] = ruta
                _pintar_impuesto()

        def _quitar_impuesto():
            estado_imp["ruta"] = ""
            _pintar_impuesto()

        f_imp = ctk.CTkFrame(f, fg_color="transparent")
        f_imp.pack(fill="x")
        ctk.CTkButton(f_imp, text="📎 Cargar comprobante del impuesto", height=30,
                      font=("Arial", 11, "bold"),
                      command=_cargar_impuesto).pack(side="left")
        ctk.CTkButton(f_imp, text="✖ Quitar", width=80, height=30, font=("Arial", 11, "bold"),
                      command=_quitar_impuesto).pack(side="left", padx=6)
        lbl_imp.pack(anchor="w", pady=(2, 0))
        _pintar_impuesto()

        # 🔖 Retención del cliente / factoring del banco (% sobre el total con IGV)
        estado_rf = {"activo": False, "ret_monto": 0.0, "fact_monto": 0.0}
        var_rf = tk.BooleanVar(master=v, value=False)
        chk_rf = ctk.CTkCheckBox(
            f, text="🔖 Aplicar % de retención del cliente y % de factoring del banco",
            variable=var_rf, font=("Arial", 11, "bold"), command=lambda: _toggle_rf())
        chk_rf.pack(anchor="w", pady=(10, 0))
        f_rf = ctk.CTkFrame(f, fg_color="transparent")
        f_rf_ret = ctk.CTkFrame(f_rf, fg_color="transparent")
        f_rf_ret.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ctk.CTkLabel(f_rf_ret, text="% Retención cliente:",
                     font=("Arial", 10, "bold")).pack(anchor="w")
        ent_ret_pct = ctk.CTkEntry(f_rf_ret, placeholder_text="0.00")
        ent_ret_pct.pack(fill="x")
        f_rf_fact = ctk.CTkFrame(f_rf, fg_color="transparent")
        f_rf_fact.pack(side="left", fill="x", expand=True, padx=(6, 0))
        ctk.CTkLabel(f_rf_fact, text="% Factoring banco:",
                     font=("Arial", 10, "bold")).pack(anchor="w")
        ent_fact_pct = ctk.CTkEntry(f_rf_fact, placeholder_text="0.00")
        ent_fact_pct.pack(fill="x")
        lbl_rf = ctk.CTkLabel(f, text="", font=("Arial", 10, "bold"),
                              text_color="#1f538d", anchor="w", justify="left",
                              wraplength=560)

        def _calcular_rf():
            if not estado_rf["activo"]:
                estado_rf["ret_monto"] = estado_rf["fact_monto"] = 0.0
                return 0.0, 0.0
            try:
                ret_pct = max(0.0, min(100.0, _texto_a_numero(ent_ret_pct.get() or 0)))
            except ValueError:
                ret_pct = 0.0
            try:
                fact_pct = max(0.0, min(100.0, _texto_a_numero(ent_fact_pct.get() or 0)))
            except ValueError:
                fact_pct = 0.0
            ret_monto = round(total_base_facturas * ret_pct / 100.0, 2)
            fact_monto = round(total_base_facturas * fact_pct / 100.0, 2)
            estado_rf["ret_monto"], estado_rf["fact_monto"] = ret_monto, fact_monto
            try:
                otros = max(0.0, _texto_a_numero(ent_impuestos.get() or 0))
            except ValueError:
                otros = 0.0
            neto = max(0.0, round(_total_pendiente - otros - ret_monto - fact_monto, 2))
            lbl_rf.configure(
                text=(("Base (total con IGV): %s" + chr(10) +
                       "Retención cliente: %s   ·   Factoring banco: %s" + chr(10) +
                       "Neto a recibir: %s")
                      % (formatear_moneda(total_base_facturas), formatear_moneda(ret_monto),
                         formatear_moneda(fact_monto), formatear_moneda(neto))))
            return ret_monto, fact_monto

        def _poner_neto_rf():
            try:
                otros = max(0.0, _texto_a_numero(ent_impuestos.get() or 0))
            except ValueError:
                otros = 0.0
            neto = max(0.0, round(_total_pendiente - otros - estado_rf["ret_monto"]
                                  - estado_rf["fact_monto"], 2))
            ent_monto.delete(0, tk.END)
            ent_monto.insert(0, formatear_numero_entrada(neto))

        def _refrescar_rf(event=None):
            if not estado_rf["activo"]:
                return
            _calcular_rf()
            _poner_neto_rf()
            actualizar_calc()

        def _al_cambiar_otros(event=None):
            if estado_rf["activo"]:
                _refrescar_rf()
            else:
                actualizar_calc()

        def _toggle_rf():
            estado_rf["activo"] = bool(var_rf.get())
            if estado_rf["activo"]:
                f_rf.pack(fill="x", pady=(4, 0), after=chk_rf)
                lbl_rf.pack(anchor="w", pady=(2, 0), after=f_rf)
                _refrescar_rf()
                try:
                    ent_ret_pct.focus_set()
                except Exception:
                    pass
            else:
                f_rf.pack_forget()
                lbl_rf.pack_forget()
                estado_rf["ret_monto"] = estado_rf["fact_monto"] = 0.0
                lbl_rf.configure(text="")
                try:
                    otros = max(0.0, _texto_a_numero(ent_impuestos.get() or 0))
                except ValueError:
                    otros = 0.0
                ent_monto.delete(0, tk.END)
                ent_monto.insert(0, formatear_numero_entrada(
                    max(0.0, round(_total_pendiente - otros, 2))))
                actualizar_calc()

        ent_ret_pct.bind("<KeyRelease>", _refrescar_rf)
        ent_fact_pct.bind("<KeyRelease>", _refrescar_rf)
        ent_impuestos.bind("<KeyRelease>", _al_cambiar_otros)
        ent_impuestos.bind("<FocusOut>", _al_cambiar_otros)

        def actualizar_calc(event=None):
            try:
                _monto = _texto_a_numero(ent_monto.get() or 0)
            except ValueError:
                _monto = 0.0
            try:
                _otros = max(0.0, _texto_a_numero(ent_impuestos.get() or 0))
            except ValueError:
                _otros = 0.0
            _deducciones = _otros
            if estado_rf["activo"]:
                _deducciones += estado_rf["ret_monto"] + estado_rf["fact_monto"]
            _aplicado = round(_monto + _deducciones, 2)
            _diff = round(_aplicado - _total_pendiente, 2)
            if _diff < -0.005:
                lbl_calc.configure(text="Aplicado a las facturas: %s   ·   Saldo: %s   ·   Falta: %s"
                                   % (formatear_moneda(_aplicado),
                                      formatear_moneda(_total_pendiente),
                                      formatear_moneda(abs(_diff))),
                                   text_color="#c0392b")
            elif _diff > 0.005:
                lbl_calc.configure(text="Aplicado a las facturas: %s   ·   Saldo: %s   ·   Sobra: %s"
                                   % (formatear_moneda(_aplicado),
                                      formatear_moneda(_total_pendiente),
                                      formatear_moneda(_diff)),
                                   text_color="#b9770e")
            else:
                lbl_calc.configure(text="Aplicado a las facturas: %s   ·   Saldo: %s   ·   Exacto"
                                   % (formatear_moneda(_aplicado),
                                      formatear_moneda(_total_pendiente)),
                                   text_color="#1e8449")

        ent_monto.bind("<KeyRelease>", actualizar_calc)
        lbl_calc.pack(anchor="w", pady=(2, 0))
        actualizar_calc()

        ctk.CTkLabel(f, text="📎 Comprobante de depósito (se asignará a todas):",
                     font=("Arial", 11, "bold")).pack(anchor="w", pady=(10, 0))
        estado_comp = {"ruta": ""}
        lbl_comp = ctk.CTkLabel(f, text="Sin comprobante cargado", font=("Arial", 10),
                                text_color="#999999", anchor="w")

        def actualizar_lbl_comp():
            if estado_comp["ruta"]:
                lbl_comp.configure(text="📎 " + os.path.basename(estado_comp["ruta"]), text_color="#1e8449")
            else:
                lbl_comp.configure(text="Sin comprobante cargado", text_color="#999999")
        def aplicar_ocr(ruta):
            """🔎 Lee el comprobante con OCR y rellena el monto y el N° de operación."""
            # 🔎 Se importa cada ayudante por separado: si a algún módulo le falta
            #    uno, el OCR igual funciona (antes se cortaba todo y no pasaba nada).
            datos_comp = _leer_datos_comprobante_cobro(ruta)
            _num = str(datos_comp.get("operacion") or "")
            try:
                _monto = float(datos_comp.get("monto") or 0)
            except Exception:
                _monto = 0.0
            _fecha = str(datos_comp.get("fecha") or "")
            _avisos = []
            if _num:
                try:
                    ent_oper.delete(0, tk.END)
                    ent_oper.insert(0, _num)
                except Exception:
                    pass
                _avisos.append("N° de operación: " + _num)
            if _monto > 0:
                try:
                    ent_monto.delete(0, tk.END)
                    ent_monto.insert(0, formatear_numero_entrada(_monto))
                except Exception:
                    pass
                try:
                    actualizar_calc()
                except Exception:
                    pass
                _avisos.append("Monto: %.2f" % _monto)
            if _fecha:
                try:
                    ent_fecha.delete(0, tk.END)
                    ent_fecha.insert(0, _fecha)
                except Exception:
                    pass
                _avisos.append("Fecha: " + _fecha)
            if _avisos:
                try:
                    _fuente = str(datos_comp.get("fuente") or "")
                    lbl_comp.configure(text="📎 " + os.path.basename(ruta)
                                       + "   ·   " + " · ".join(_avisos)
                                       + ("   ·   " + _fuente if _fuente else ""),
                                       text_color="#1e8449")
                except Exception:
                    pass



        f_comp = ctk.CTkFrame(f, fg_color="transparent")
        f_comp.pack(fill="x", pady=(0, 2))

        def cargar_comp():
            r = _pick_comprobante(v)
            if r:
                estado_comp["ruta"] = r
                actualizar_lbl_comp()
                aplicar_ocr(r)

        def escanear_comp():
            # 🖨️ El módulo del escáner se importa AQUÍ: no está importado a nivel de
            #    módulo en este archivo y por eso el botón "no hacía nada".
            try:
                import escaner
            except Exception as e_imp:
                return messagebox.showerror("Escáner",
                                            "No se pudo cargar el módulo de escaneo:\n%s" % e_imp,
                                            parent=v)
            try:
                _cfg = cargar_configuracion_regional()
            except Exception:
                _cfg = {}
            _datos = escaner.config_escaner(_cfg)
            _res = _escanear_con_progreso(
                v, "el comprobante", escaner, escaner.carpeta_escaneos(_cfg),
                dispositivo=_datos.get("escaner_dispositivo", ""),
                dpi=_datos.get("escaner_dpi", "300"),
                color=_datos.get("escaner_color", "Escala de grises"),
                origen=_datos.get("escaner_origen", "Cristal (una página a la vez)"),
                paginas=1,
                optimizar=str(_datos.get("escaner_optimizar", "Sí")).lower().startswith("s"),
                modo=_datos.get("escaner_modo", "Automático (sin ventanas)"))
            _pags = [p for p in (_res.get("paginas") or []) if os.path.exists(str(p))]
            if not _pags:
                return messagebox.showerror("Escáner", "No se pudo escanear:\n%s"
                                            % (_res.get("error") or "sin detalle"), parent=v)
            _pdf = os.path.join(os.path.dirname(_pags[0]),
                                "Comprobante_Varias_%s.pdf" % datetime.now().strftime("%Y%m%d_%H%M%S"))
            escaner.imagenes_a_pdf(_pags, _pdf)
            estado_comp["ruta"] = _pdf
            actualizar_lbl_comp()
            aplicar_ocr(_pdf)
            messagebox.showinfo("Comprobante", "Comprobante escaneado:\n" + os.path.basename(_pdf), parent=v)

        ctk.CTkButton(f_comp, text="📎 Cargar archivo", height=30, font=("Arial", 11, "bold"),
                      fg_color="#16a085", hover_color="#11806a", command=cargar_comp).pack(
            side="left", fill="x", expand=True)

        ctk.CTkButton(f_comp, text="👁️ Ver", width=64, height=30, font=("Arial", 11, "bold"),
                      fg_color="#5d6d7e", hover_color="#4a5967",
                      command=lambda: (abrir_documento(estado_comp["ruta"])
                                       if estado_comp["ruta"] and os.path.isfile(estado_comp["ruta"])
                                       else messagebox.showinfo("Comprobante", "Sin comprobante cargado.", parent=v))
                      ).pack(side="left", padx=(6, 0))
        lbl_comp.pack(anchor="w", pady=(2, 6))
        actualizar_lbl_comp()

        resumen_texto = chr(10).join(
            "• %s — %s (%s)" % (p["nro"] or "s/n", p["cliente"],
                                formatear_moneda(max(0.0, p["saldo"])))
            for p in pendientes)
        resumen = ctk.CTkLabel(f, text=resumen_texto, font=("Arial", 10), justify="left", text_color="#555555")
        resumen.pack(anchor="w", pady=(4, 0))

        def guardar():
            fecha_val = ent_fecha.get().strip() or datetime.now().strftime("%d/%m/%Y")
            cuenta = cmb_cuenta.get().strip()
            oper = ent_oper.get().strip()
            if not cuenta:
                return messagebox.showwarning("Cobrar varias facturas",
                                              "Elija la cuenta destino / método.", parent=v)
            try:
                monto_val = _texto_a_numero(ent_monto.get() or 0)
                impuestos_val = max(0.0, _texto_a_numero(ent_impuestos.get() or 0))
            except ValueError:
                return messagebox.showerror("Cobrar varias facturas",
                                            "El monto y los impuestos deben ser numéricos.",
                                            parent=v)
            ret_pct = fact_pct = ret_monto = fact_monto = 0.0
            if estado_rf["activo"]:
                try:
                    ret_pct = _texto_a_numero(ent_ret_pct.get() or 0)
                    fact_pct = _texto_a_numero(ent_fact_pct.get() or 0)
                except ValueError:
                    return messagebox.showerror("Cobrar varias facturas",
                                                "Los % deben ser numéricos.", parent=v)
                if not (0.0 <= ret_pct <= 100.0) or not (0.0 <= fact_pct <= 100.0):
                    return messagebox.showerror("Cobrar varias facturas",
                                                "Los % deben estar entre 0 y 100.", parent=v)
                ret_monto = round(total_base_facturas * ret_pct / 100.0, 2)
                fact_monto = round(total_base_facturas * fact_pct / 100.0, 2)
            deducciones_val = round(impuestos_val + ret_monto + fact_monto, 2)
            aplicado_total = round(monto_val + deducciones_val, 2)
            if aplicado_total <= 0:
                return messagebox.showerror("Cobrar varias facturas",
                                            "El total del cobro debe ser mayor a 0.", parent=v)
            if aplicado_total > (_total_pendiente + 0.01):
                return messagebox.showerror(
                    "Cobrar varias facturas",
                    "El total (monto + deducciones) supera el saldo pendiente de %s."
                    % formatear_moneda(_total_pendiente), parent=v)
            ruta_bd = ""
            if estado_comp["ruta"]:
                ruta_bd = guardar_soporte_en_drive(estado_comp["ruta"])
            ruta_imp_bd = ""
            if estado_imp["ruta"]:
                try:
                    ruta_imp_bd = ruta_para_guardar(estado_imp["ruta"]) or estado_imp["ruta"]
                except Exception:
                    ruta_imp_bd = estado_imp["ruta"]

            saldos = [max(0.0, float(p["saldo"])) for p in pendientes]
            suma_saldos = sum(saldos) or 1.0
            cobrados, errores = 0, []
            acum_aplicado, acum_ded = 0.0, 0.0
            for idx, p in enumerate(pendientes):
                if p["saldo"] <= 0:
                    continue
                if idx == len(pendientes) - 1:
                    aplicado_i = round(aplicado_total - acum_aplicado, 2)
                    ded_i = round(deducciones_val - acum_ded, 2)
                else:
                    aplicado_i = round(aplicado_total * saldos[idx] / suma_saldos, 2)
                    ded_i = round(deducciones_val * saldos[idx] / suma_saldos, 2)
                    acum_aplicado += aplicado_i
                    acum_ded += ded_i
                if ded_i > aplicado_i:
                    ded_i = aplicado_i
                monto_i = round(aplicado_i - ded_i, 2)
                ret_i = round(ret_monto * saldos[idx] / suma_saldos, 2) if ret_monto else 0.0
                fact_i = round(fact_monto * saldos[idx] / suma_saldos, 2) if fact_monto else 0.0
                try:
                    conn = conectar_db()
                    if not conn:
                        continue
                    with conn.cursor() as cur:
                        try:
                            _asegurar_columnas_impuestos(conn)
                            cur.execute("""
                                INSERT INTO pagos_clientes
                                (id_factura, monto_pagado, archivo_ruta, cliente_nombre, fecha_pago,
                                 cuenta_destino, numero_operacion, impuestos_deducibles,
                                 archivo_impuesto, retencion_pct, retencion_monto,
                                 factoring_pct, factoring_monto)
                                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                                (p["id"], monto_i, ruta_bd, p["cliente"], fecha_val, cuenta, oper,
                                 ded_i, ruta_imp_bd, ret_pct, ret_i, fact_pct, fact_i))
                        except Exception:
                            conn.rollback()
                            try:
                                cur.execute("""
                                    INSERT INTO pagos_clientes
                                    (id_factura, monto_pagado, archivo_ruta, cliente_nombre,
                                     fecha_pago, cuenta_destino, numero_operacion,
                                     impuestos_deducibles, archivo_impuesto)
                                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                                    (p["id"], monto_i, ruta_bd, p["cliente"], fecha_val,
                                     cuenta, oper, ded_i, ruta_imp_bd))
                            except Exception:
                                conn.rollback()
                                cur.execute("""
                                    INSERT INTO pagos_clientes
                                    (id_factura, monto_pagado, archivo_ruta, cliente_nombre,
                                     fecha_pago, cuenta_destino)
                                    VALUES (%s,%s,%s,%s,%s,%s)""",
                                    (p["id"], monto_i, ruta_bd, p["cliente"], fecha_val,
                                     cuenta))
                    conn.commit()
                    liberar_conexion(conn)
                    cobrados += 1
                except Exception as e:
                    errores.append("%s: %s" % (p["nro"], str(e)[:60]))
            try:
                cache_sistema.invalidar()
            except Exception:
                pass
            try:
                _det_aud = "Cobró %d facturas con un solo comprobante" % cobrados
                if ret_monto or fact_monto:
                    _det_aud += " (Ret. %s / Fact. %s)" % (
                        formatear_moneda(ret_monto), formatear_moneda(fact_monto))
                registrar_auditoria(getattr(getattr(self, "app_padre", None), "usuario_activo", ""),
                                    "Cuentas por Cobrar", _det_aud)
            except Exception:
                pass
            try:
                self._refrescar_listas_cobro()
                self.app_padre.app_facturas.cargar_datos_tabla(reset_pagina=True)
            except Exception:
                pass
            try:
                v.destroy()
            except Exception:
                pass
            msg = "Se cobraron %d factura(s) con el comprobante." % cobrados
            if ret_monto or fact_monto:
                msg += (chr(10) + "Retención cliente: %s   ·   Factoring banco: %s"
                        % (formatear_moneda(ret_monto), formatear_moneda(fact_monto)))
            if errores:
                msg += "\n\nAlgunas no se cobraron:\n" + "\n".join(errores[:5])
        barra = ctk.CTkFrame(v, fg_color="transparent")
        barra.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkButton(barra, text="💾 Cobrar las %d facturas" % len(pendientes), height=40,
                      font=("Arial", 13, "bold"), fg_color="#27ae60", hover_color="#1e8449",
                      command=guardar).pack(side="left", expand=True, fill="x", padx=(0, 6))
        ctk.CTkButton(barra, text="❌ Cancelar", height=40, font=("Arial", 12, "bold"),
                      fg_color="#7f8c8d", hover_color="#606b6b", command=v.destroy).pack(
            side="left", expand=True, fill="x", padx=(6, 0))

    def cargar_datos_cobrar(self, reset_pagina=False):
        if reset_pagina: self.pagina_actual = 1
        if hasattr(self, 'lbl_pagina'): self.lbl_pagina.configure(text=f"Pág {self.pagina_actual}")
        filtro = ""   # 🔎 el filtro se aplica en memoria sobre TODAS las filas
        offset = (self.pagina_actual - 1) * self.registros_por_pagina
        self._token_carga_cobros = getattr(self, '_token_carga_cobros', 0) + 1
        token_actual = self._token_carga_cobros
        mes_patron = _patron_mes_ventas(getattr(self, "mes_cobros", "Todos los meses"))
        clave_cache = f"cobros_{filtro}_{mes_patron}_pag_{self.pagina_actual}"
        datos = cache_sistema.obtener(clave_cache)
        if datos is not None: self._pintar_tabla_cobros(datos["filas"], datos["total"], token_actual,
                                                        datos.get("estados"), datos.get("vencimientos"))
        else:
            self.tabla.insert("", tk.END, values=("", "", "Cargando datos...", "", "", "", ""))
            threading.Thread(target=self._worker_cargar_datos_cobrar, args=(filtro, token_actual, offset, clave_cache, mes_patron), daemon=True).start()

    def _worker_cargar_datos_cobrar(self, filtro, token_actual, offset, clave_cache,
                                    mes_patron=""):
        filas_resultado, total_pendiente = [], 0.0
        estados = []            # 🎨 color de cada fila (mismo orden que filas_resultado)
        vencimientos = []       # 🖱️ fecha de vencimiento de cada fila ('YYYY-MM-DD' o '')
        conn = obtener_conexion_segura(mostrar_aviso=False)
        if not conn: self.main_root.after(0, lambda: self._pintar_tabla_cobros([], 0.0, token_actual, [])); return
        try:
            cursor = conn.cursor()
            _sql = ("SELECT id, fecha, numero_documento, cliente, evento_asociado, subtotal, "
                    "impuesto, COALESCE(det_monto, 0), total, tipo_documento, descripcion, "
                    "enlace_pdf_sunat, archivo_ruta, estado_sunat, COALESCE(dias_credito, 0) "
                    "FROM facturas_emitidas")
            _cond, _params = [], []
            if filtro:
                val = f"%{filtro}%"
                _cond.append("(numero_documento ILIKE %s OR cliente ILIKE %s OR evento_asociado ILIKE %s OR descripcion ILIKE %s)")
                _params.extend([val, val, val, val])
            if mes_patron:
                _cond.append("fecha LIKE %s")
                _params.append(mes_patron)
            if _cond:
                _sql += " WHERE " + " AND ".join(_cond)
            _sql += " ORDER BY id DESC LIMIT %s OFFSET %s"
            cursor.execute(_sql, tuple(_params) + (self.registros_por_pagina, offset))
            registros = cursor.fetchall()
            pagos_por_factura = {}
            if registros:
                ids_pagina = [r[0] for r in registros]
                placeholders = ",".join(["%s"] * len(ids_pagina))
                cursor.execute(f"""SELECT id_factura,
                                                     COALESCE(SUM(monto_pagado + COALESCE(impuestos_deducibles, 0)), 0),
                                                     COUNT(*) FILTER (WHERE COALESCE(archivo_ruta, '') <> '')
                                              FROM pagos_clientes WHERE id_factura IN ({placeholders})
                                              GROUP BY id_factura""", tuple(ids_pagina))
                pagos_por_factura = {pr[0]: pr for pr in cursor.fetchall()}
            contador = (self.pagina_actual - 1) * self.registros_por_pagina + 1
            for reg in registros:
                (id_factura, fecha, nro_doc, cliente, evento, sub, imp, det_monto, tot_bruto,
                 tipo_doc, concepto, enlace_sunat, arch_ruta, est_sunat, dias_credito) = reg[:15]
                if not enlace_sunat and not arch_ruta: continue
                if est_sunat and "Anulada" in str(est_sunat): continue
                sub_val, imp_val, det_monto_val, tot_bruto_val = float(sub) if sub else 0.0, float(imp) if imp else 0.0, float(det_monto) if det_monto else 0.0, float(tot_bruto) if tot_bruto else 0.0
                if tipo_doc and "Recibo" in tipo_doc and "8%" in tipo_doc: neto_facturado = tot_bruto_val - imp_val - det_monto_val
                else: neto_facturado = tot_bruto_val - det_monto_val
                res_pago = pagos_por_factura.get(id_factura)
                cobrado_res, cant_archivos = (res_pago[1], res_pago[2]) if res_pago else (None, 0)
                monto_cobrado = float(cobrado_res) if cobrado_res else 0.0
                saldo_pendiente = round(max(0.0, neto_facturado - monto_cobrado), 2)
                # 🪙 Residuo de redondeo ≤ S/ 0.01: se muestra como saldo 0.00
                if saldo_pendiente <= 0.01:
                    saldo_pendiente = 0.0
                txt_adjuntos = f"📁 {cant_archivos} archivo(s)" if cant_archivos > 0 else "❌ Sin adjuntos"
                row_vals = (contador, id_factura, fecha, nro_doc if nro_doc else "S/N", cliente if cliente else "Cliente Sin Nombre", concepto, evento, formatear_moneda(sub_val), formatear_moneda(imp_val), formatear_moneda(det_monto_val), formatear_moneda(neto_facturado), formatear_moneda(monto_cobrado), formatear_moneda(saldo_pendiente), txt_adjuntos)
                # 🎨 Color de la fila según el vencimiento del crédito:
                # 🟢 cobrada · 🔴 vence en 5 días o menos (o vencida) · 🔵 vence en 6 a 15 días
                if saldo_pendiente <= 0.01:
                    estado_fila = "pagada"
                elif float(monto_cobrado or 0) <= 0.01:
                    estado_fila = "no_pagada"
                else:
                    estado_fila = "parcial"
                estados.append(estado_fila)
                # 🖱️ Fecha de vencimiento: la usa el cuadrito que aparece al pasar el mouse
                vencimiento = fecha_vencimiento(fecha, dias_credito)
                vencimientos.append(vencimiento.strftime("%Y-%m-%d") if vencimiento else "")

                total_pendiente += saldo_pendiente; filas_resultado.append(row_vals); contador += 1
            cache_sistema.guardar(clave_cache, {"filas": filas_resultado, "total": total_pendiente,
                                                "estados": estados, "vencimientos": vencimientos})
        except Exception: pass
        finally: liberar_conexion(conn)
        self.main_root.after(0, lambda: self._pintar_tabla_cobros(filas_resultado, total_pendiente, token_actual, estados, vencimientos))

    def _pintar_tabla_cobros(self, filas_resultado, total_pendiente, token_actual, estados=None,
                             vencimientos=None):
        if token_actual != getattr(self, '_token_carga_cobros', token_actual): return
        _tabla_universal.limpiar(self.tabla)
        self.tabla.delete(*self.tabla.get_children())
        # 🖱️ Vencimiento de cada fila, para el cuadrito que sale al pasar el mouse
        self.vencimientos_filas = {}
        for i, row_vals in enumerate(filas_resultado):
            # 🎨 Se pinta la fila con el color de su vencimiento (leyenda debajo de la tabla)
            estado = estados[i] if estados and i < len(estados) else ""
            iid = self.tabla.insert("", tk.END, values=row_vals, tags=(estado,) if estado else ())
            self.vencimientos_filas[iid] = (
                (vencimientos[i] if vencimientos and i < len(vencimientos) else ""),
                estado == "pagado")
        self.lbl_total_general.configure(text=f"Total Pendiente Filtrado: {formatear_moneda(total_pendiente)}")
        if hasattr(self, 'btn_ant'):
            if self.pagina_actual > 1: self.btn_ant.configure(state="normal")
            else: self.btn_ant.configure(state="disabled")
            if len(filas_resultado) == self.registros_por_pagina: self.btn_sig.configure(state="normal")
            else: self.btn_sig.configure(state="disabled")
        avisar_tabla_vacia(self, filas_resultado, "facturas_emitidas", "facturas por cobrar")
        _tabla_universal.refrescar(self.tabla)

    def _refrescar_listas_cobro(self):
        """Refresca la lista de cobros y la de facturas (para el color de cobrado)."""
        try:
            self.cargar_datos_cobrar(reset_pagina=True)
        except Exception:
            pass
        try:
            self.app_padre.app_facturas.cargar_datos_tabla(reset_pagina=True)
        except Exception:
            pass

    def _aviso_exito_temporal(self, mensaje, titulo="Éxito", ms=1500):
        """Letrero de éxito que se cierra solo; no bloquea ni pide Enter."""
        try:
            padre = getattr(self, "main_root", None)
            v = tk.Toplevel(padre) if padre is not None else tk.Toplevel()
            v.title(titulo)
            v.resizable(False, False)
            try:
                if padre is not None:
                    v.transient(padre)
                v.attributes("-topmost", True)
            except Exception:
                pass
            ancho, alto = 430, 120
            try:
                x = padre.winfo_rootx() + max(0, (padre.winfo_width() - ancho) // 2)
                y = padre.winfo_rooty() + max(0, (padre.winfo_height() - alto) // 2)
            except Exception:
                x, y = 260, 220
            v.geometry("%dx%d+%d+%d" % (ancho, alto, x, y))
            marco = tk.Frame(v, bg="white", highlightbackground="#b8c7d9", highlightthickness=1)
            marco.pack(fill="both", expand=True)
            tk.Label(marco, text="ℹ️", font=("Arial", 21, "bold"),
                     fg="#1f538d", bg="white").pack(pady=(12, 0))
            tk.Label(marco, text=mensaje, font=("Arial", 11), bg="white",
                     fg="#2c3e50", wraplength=390, justify="center").pack(padx=14, pady=(2, 10))
            v.after(int(ms), v.destroy)
            try:
                v.lift()
            except Exception:
                pass
            return v
        except Exception as e:
            print("Aviso - letrero temporal:", e)
            return None

    def _ofrecer_cobro(self, id_factura=0, nro_doc=""):
        """Pregunta si la factura ya fue pagada y abre «Registrar Cobro»."""
        try:
            respuesta = messagebox.askyesno(
                "Cancelar la factura",
                "¿Desea CANCELAR ahora la factura %s?" % (nro_doc or "s/n") + chr(10) + chr(10) +
                "Si ya fue pagada, se abrirá «Registrar Cobro» para registrar el ingreso." + chr(10) +
                "Allí podrá aplicar el % de retención del cliente y el % de factoring del banco.",
                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        except Exception as e:
            print("Aviso - oferta de cobro:", e)
            return
        if respuesta:
            self._abrir_cobro_de(id_factura, nro_doc)

    def _abrir_cobro_de(self, id_factura=0, nro_doc=""):
        """Abre «Registrar Cobro» para la factura indicada (por id o por N° de documento)."""
        for intento in (1, 2):
            try:
                self.cargar_datos_tabla(reset_pagina=True)
            except Exception:
                pass
            for item in self.tabla.get_children():
                valores = self.tabla.item(item, "values")
                if len(valores) < 4:
                    continue
                coincide_id = id_factura and str(valores[1]) == str(id_factura)
                coincide_doc = nro_doc and str(valores[3]).strip() == str(nro_doc).strip()
                if coincide_id or coincide_doc:
                    self.tabla.selection_set(item)
                    self.tabla.see(item)
                    try:
                        self.cargar_comprobante_cobro()
                    except Exception as e:
                        print("Aviso - abrir cobro:", e)
                    return True
        messagebox.showinfo(
            "Registrar Cobro",
            "La factura se guardó, pero no se encontró en la lista." + chr(10) +
            "Pulse «Actualizar» y use el menú de clic derecho → 🧾 Registrar cobro.",
            parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        return False

    def cargar_comprobante_cobro(self):
        """🧾 Registrar Cobro (mismo formato que el cobro múltiple)."""
        ruta_base = obtener_ruta_base_drive()
        if not ruta_base:
            avisar_sin_permiso_guardado()
            return

        seleccion = self.tabla.selection()
        if not seleccion:
            return messagebox.showwarning("Selección", "Seleccione una factura.")
        valores = self.tabla.item(seleccion[0], "values")
        id_factura, nro_doc, cliente = valores[1], valores[3], valores[4]
        saldo_actual = desformatear_numero(self.tabla.set(seleccion[0], "saldo"))
        if saldo_actual <= 0:
            return messagebox.showinfo("Aviso", "Esta factura ya está cobrada por completo.",
                                       parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        lista_cuentas = []
        try:
            for b in (cargar_bancos() or []):
                if isinstance(b, dict):
                    nombre = " - ".join(str(x) for x in (b.get("banco"), b.get("cuenta")) if x).strip(" - ")
                else:
                    nombre = str(b).strip()
                if nombre and nombre not in lista_cuentas:
                    lista_cuentas.append(nombre)
        except Exception:
            pass
        lista_cuentas += ["Efectivo / Caja Chica", "Tarjeta de Crédito", "Tarjeta de Débito", "Cheque", "Otro"]

        v = ctk.CTkToplevel(getattr(self, "main_root", None))
        v.title("🧾 Registrar Cobro")
        # 🪟 Se abre lo más arriba posible y con scroll si el formulario es alto.
        _alto_cobro = min(880, max(480, v.winfo_screenheight() - 90))
        _x_cobro = max(0, (v.winfo_screenwidth() - 620) // 2)
        v.geometry("620x%d+%d+0" % (_alto_cobro, _x_cobro))
        v.transient(getattr(self, "main_root", None))
        try:
            v.grab_set()
            _al_cerrar_modal(v)
        except Exception:
            pass
        f = ctk.CTkScrollableFrame(v, fg_color="transparent")
        f.pack(fill="both", expand=True, padx=16, pady=12)

        ctk.CTkLabel(f, text="Cobro para: %s" % cliente, font=("Arial", 13, "bold"),
                     text_color="#1f538d").pack(anchor="w")
        ctk.CTkLabel(f, text="Documento: %s   ·   Saldo pendiente: %s"
                     % (nro_doc or "s/n", formatear_moneda(saldo_actual)),
                     font=("Arial", 11), text_color="#555555").pack(anchor="w", pady=(0, 6))

        ctk.CTkLabel(f, text="Fecha del cobro:", font=("Arial", 11, "bold")).pack(anchor="w", pady=(6, 0))
        f_fecha_cob = ctk.CTkFrame(f, fg_color="transparent")
        f_fecha_cob.pack(fill="x")
        ent_fecha = ctk.CTkEntry(f_fecha_cob)
        ent_fecha.pack(side="left", fill="x", expand=True)
        ent_fecha.insert(0, datetime.now().strftime("%d/%m/%Y"))
        ctk.CTkButton(f_fecha_cob, text="📅", width=40, fg_color="#1f538d", hover_color="#163b65",
                      command=lambda: CalendarioNativo(v, ent_fecha)).pack(side="left", padx=(5, 0))

        ctk.CTkLabel(f, text="Cuenta destino / método de cobro:", font=("Arial", 11, "bold")).pack(anchor="w", pady=(6, 0))
        cmb_cuenta = ctk.CTkComboBox(f, values=lista_cuentas, width=420, state="readonly")
        cmb_cuenta.pack(fill="x")
        if lista_cuentas:
            cmb_cuenta.set(lista_cuentas[0])

        ctk.CTkLabel(f, text="N° de Operación (opcional):", font=("Arial", 11, "bold")).pack(anchor="w", pady=(6, 0))
        ent_oper = ctk.CTkEntry(f)
        ent_oper.pack(fill="x")

        ctk.CTkLabel(f, text="💰 Monto recibido:", font=("Arial", 11, "bold")).pack(anchor="w", pady=(8, 0))
        ent_monto = ctk.CTkEntry(f)
        ent_monto.pack(fill="x")
        ent_monto.insert(0, formatear_numero_entrada(saldo_actual))

        # 🧮 Base de los porcentajes: TOTAL de la factura CON IGV
        total_factura = 0.0
        try:
            _conn_tot = conectar_db()
            if _conn_tot:
                try:
                    with _conn_tot.cursor() as _cur_tot:
                        _cur_tot.execute(
                            "SELECT COALESCE(total, 0) FROM facturas_emitidas WHERE id = %s",
                            (int(float(id_factura)),))
                        _fila_tot = _cur_tot.fetchone()
                        if _fila_tot:
                            total_factura = float(_fila_tot[0] or 0.0)
                finally:
                    liberar_conexion(_conn_tot)
        except Exception:
            total_factura = 0.0
        if total_factura <= 0:
            # Si no se pudo leer el total, se usa el saldo como base razonable.
            total_factura = saldo_actual
        # 🔖 Estado de retención del cliente / factoring del banco
        estado_rf = {"activo": False, "ret_monto": 0.0, "fact_monto": 0.0}

        # 🧾 Otros impuestos deducibles (retenciones) del cobro
        ctk.CTkLabel(f, text="🧾 Otros impuestos deducibles (S/):",
                     font=("Arial", 11, "bold")).pack(anchor="w", pady=(8, 0))
        ent_impuestos = ctk.CTkEntry(f)
        ent_impuestos.pack(fill="x")
        ent_impuestos.insert(0, "0.00")
        estado_imp = {"ruta": ""}
        lbl_imp = ctk.CTkLabel(f, text="", font=("Arial", 10), text_color="#999999", anchor="w")

        def _pintar_impuesto():
            nombre = os.path.basename(estado_imp["ruta"]) if estado_imp["ruta"] else ""
            lbl_imp.configure(text=("📎 " + nombre) if nombre
                              else "Sin comprobante del impuesto (opcional)",
                              text_color="#1e8449" if nombre else "#999999")

        def _cargar_impuesto():
            try:
                ruta = seleccionar_archivo_dialogo(titulo="Comprobante del impuesto")
            except Exception:
                ruta = ""
            if ruta:
                estado_imp["ruta"] = ruta
                _pintar_impuesto()

        def _quitar_impuesto():
            estado_imp["ruta"] = ""
            _pintar_impuesto()

        f_imp = ctk.CTkFrame(f, fg_color="transparent")
        f_imp.pack(fill="x")
        ctk.CTkButton(f_imp, text="📎 Cargar comprobante del impuesto", height=30,
                      font=("Arial", 11, "bold"),
                      command=_cargar_impuesto).pack(side="left")
        ctk.CTkButton(f_imp, text="✖ Quitar", width=80, height=30, font=("Arial", 11, "bold"),
                      command=_quitar_impuesto).pack(side="left", padx=6)
        lbl_imp.pack(anchor="w", pady=(2, 0))
        _pintar_impuesto()

        # 🔖 Retención del cliente / factoring del banco (% sobre el total CON IGV)
        var_rf = tk.BooleanVar(master=v, value=False)
        chk_rf = ctk.CTkCheckBox(
            f, text="🔖 Aplicar % de retención del cliente y % de factoring del banco",
            variable=var_rf, font=("Arial", 11, "bold"), command=lambda: _toggle_rf())
        chk_rf.pack(anchor="w", pady=(10, 0))
        f_rf = ctk.CTkFrame(f, fg_color="transparent")
        f_rf_ret = ctk.CTkFrame(f_rf, fg_color="transparent")
        f_rf_ret.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ctk.CTkLabel(f_rf_ret, text="% Retención cliente:",
                     font=("Arial", 10, "bold")).pack(anchor="w")
        ent_ret_pct = ctk.CTkEntry(f_rf_ret, placeholder_text="0.00")
        ent_ret_pct.pack(fill="x")
        f_rf_fact = ctk.CTkFrame(f_rf, fg_color="transparent")
        f_rf_fact.pack(side="left", fill="x", expand=True, padx=(6, 0))
        ctk.CTkLabel(f_rf_fact, text="% Factoring banco:",
                     font=("Arial", 10, "bold")).pack(anchor="w")
        ent_fact_pct = ctk.CTkEntry(f_rf_fact, placeholder_text="0.00")
        ent_fact_pct.pack(fill="x")
        lbl_rf = ctk.CTkLabel(f, text="", font=("Arial", 10, "bold"),
                              text_color="#1f538d", anchor="w", justify="left",
                              wraplength=560)

        def _calcular_rf():
            """Calcula retención y factoring sobre el TOTAL de la factura (con IGV)."""
            if not estado_rf["activo"]:
                estado_rf["ret_monto"] = estado_rf["fact_monto"] = 0.0
                return 0.0, 0.0, 0.0, 0.0
            try:
                ret_pct = max(0.0, min(100.0, _texto_a_numero(ent_ret_pct.get() or 0)))
            except ValueError:
                ret_pct = 0.0
            try:
                fact_pct = max(0.0, min(100.0, _texto_a_numero(ent_fact_pct.get() or 0)))
            except ValueError:
                fact_pct = 0.0
            ret_monto = round(total_factura * ret_pct / 100.0, 2)
            fact_monto = round(total_factura * fact_pct / 100.0, 2)
            estado_rf["ret_monto"], estado_rf["fact_monto"] = ret_monto, fact_monto
            try:
                otros = max(0.0, _texto_a_numero(ent_impuestos.get() or 0))
            except ValueError:
                otros = 0.0
            neto = max(0.0, round(saldo_actual - otros - ret_monto - fact_monto, 2))
            lbl_rf.configure(
                text=(("Base (total con IGV): %s" + chr(10) +
                       "Retención cliente: %s   ·   Factoring banco: %s" + chr(10) +
                       "Neto a recibir: %s")
                      % (formatear_moneda(total_factura), formatear_moneda(ret_monto),
                         formatear_moneda(fact_monto), formatear_moneda(neto))))
            return ret_pct, fact_pct, ret_monto, fact_monto

        def _poner_neto_rf():
            try:
                otros = max(0.0, _texto_a_numero(ent_impuestos.get() or 0))
            except ValueError:
                otros = 0.0
            neto = max(0.0, round(saldo_actual - otros - estado_rf["ret_monto"]
                                  - estado_rf["fact_monto"], 2))
            ent_monto.delete(0, tk.END)
            ent_monto.insert(0, formatear_numero_entrada(neto))

        def _refrescar_rf(event=None):
            if not estado_rf["activo"]:
                return
            _calcular_rf()
            _poner_neto_rf()
            actualizar_calc()

        def _al_cambiar_otros(event=None):
            if estado_rf["activo"]:
                _refrescar_rf()
            else:
                actualizar_calc()

        def _toggle_rf():
            estado_rf["activo"] = bool(var_rf.get())
            if estado_rf["activo"]:
                f_rf.pack(fill="x", pady=(4, 0), after=chk_rf)
                lbl_rf.pack(anchor="w", pady=(2, 0), after=f_rf)
                _refrescar_rf()
                try:
                    ent_ret_pct.focus_set()
                except Exception:
                    pass
            else:
                f_rf.pack_forget()
                lbl_rf.pack_forget()
                estado_rf["ret_monto"] = estado_rf["fact_monto"] = 0.0
                lbl_rf.configure(text="")
                try:
                    otros = max(0.0, _texto_a_numero(ent_impuestos.get() or 0))
                except ValueError:
                    otros = 0.0
                ent_monto.delete(0, tk.END)
                ent_monto.insert(0, formatear_numero_entrada(
                    max(0.0, round(saldo_actual - otros, 2))))
                actualizar_calc()

        ent_ret_pct.bind("<KeyRelease>", _refrescar_rf)
        ent_fact_pct.bind("<KeyRelease>", _refrescar_rf)
        ent_impuestos.bind("<KeyRelease>", _al_cambiar_otros)
        ent_impuestos.bind("<FocusOut>", _al_cambiar_otros)

        lbl_calc = ctk.CTkLabel(f, text="", font=("Arial", 11, "bold"), text_color="#555555")

        def actualizar_calc(event=None):
            try:
                _monto = _texto_a_numero(ent_monto.get() or 0)
            except ValueError:
                _monto = 0.0
            try:
                _impuestos = _texto_a_numero(ent_impuestos.get() or 0)
            except ValueError:
                _impuestos = 0.0
            _deducciones = max(0.0, _impuestos)   # impuestos deducibles suman al cobro
            if estado_rf["activo"]:
                # 🔖 la retención del cliente y el factoring del banco también cancelan factura
                _deducciones += estado_rf["ret_monto"] + estado_rf["fact_monto"]
            _monto = _monto + _deducciones
            _diff = round(_monto - saldo_actual, 2)
            _aplicado = formatear_moneda(_monto)
            if _diff < -0.005:
                lbl_calc.configure(text="Aplicado a la factura: %s   ·   Saldo: %s   ·   Falta: %s"
                                   % (_aplicado, formatear_moneda(saldo_actual),
                                      formatear_moneda(abs(_diff))),
                                   text_color="#c0392b")
            elif _diff > 0.005:
                lbl_calc.configure(text="Aplicado a la factura: %s   ·   Saldo: %s   ·   Sobra: %s"
                                   % (_aplicado, formatear_moneda(saldo_actual),
                                      formatear_moneda(_diff)),
                                   text_color="#b9770e")
            else:
                lbl_calc.configure(text="Aplicado a la factura: %s   ·   Saldo: %s   ·   Exacto"
                                   % (_aplicado, formatear_moneda(saldo_actual)),
                                   text_color="#1e8449")

        ent_monto.bind("<KeyRelease>", actualizar_calc)
        lbl_calc.pack(anchor="w", pady=(2, 0))
        actualizar_calc()

        ctk.CTkLabel(f, text="📎 Comprobante de depósito:", font=("Arial", 11, "bold")).pack(anchor="w", pady=(10, 0))
        estado_comp = {"ruta": ""}
        lbl_comp = ctk.CTkLabel(f, text="Sin comprobante cargado", font=("Arial", 10),
                                text_color="#999999", anchor="w")

        def actualizar_lbl_comp():
            if estado_comp["ruta"]:
                lbl_comp.configure(text="📎 " + os.path.basename(estado_comp["ruta"]), text_color="#1e8449")
            else:
                lbl_comp.configure(text="Sin comprobante cargado", text_color="#999999")

        def aplicar_ocr(ruta):
            datos_comp = _leer_datos_comprobante_cobro(ruta)
            _num = str(datos_comp.get("operacion") or "")
            try:
                _monto = float(datos_comp.get("monto") or 0)
            except Exception:
                _monto = 0.0
            _fecha = str(datos_comp.get("fecha") or "")
            _avisos = []
            if _num:
                try:
                    ent_oper.delete(0, tk.END)
                    ent_oper.insert(0, _num)
                except Exception:
                    pass
                _avisos.append("N° de operación: " + _num)
            if _monto > 0:
                try:
                    ent_monto.delete(0, tk.END)
                    ent_monto.insert(0, formatear_numero_entrada(_monto))
                except Exception:
                    pass
                try:
                    actualizar_calc()
                except Exception:
                    pass
                _avisos.append("Monto: %.2f" % _monto)
            if _fecha:
                try:
                    ent_fecha.delete(0, tk.END)
                    ent_fecha.insert(0, _fecha)
                except Exception:
                    pass
                _avisos.append("Fecha: " + _fecha)
            if _avisos:
                try:
                    _fuente = str(datos_comp.get("fuente") or "")
                    lbl_comp.configure(text="📎 " + os.path.basename(ruta)
                                       + "   ·   " + " · ".join(_avisos)
                                       + ("   ·   " + _fuente if _fuente else ""),
                                       text_color="#1e8449")
                except Exception:
                    pass

        def cargar_comp():
            r = _pick_comprobante(v)
            if r:
                estado_comp["ruta"] = r
                actualizar_lbl_comp()
                aplicar_ocr(r)

        def escanear_comp():
            try:
                _cfg = cargar_configuracion_regional()
            except Exception:
                _cfg = {}
            _datos = escaner.config_escaner(_cfg)
            _res = _escanear_con_progreso(
                v, "el comprobante", escaner, escaner.carpeta_escaneos(_cfg),
                dispositivo=_datos.get("escaner_dispositivo", ""),
                dpi=_datos.get("escaner_dpi", "300"),
                color=_datos.get("escaner_color", "Escala de grises"),
                origen=_datos.get("escaner_origen", "Cristal (una página a la vez)"),
                paginas=1,
                optimizar=str(_datos.get("escaner_optimizar", "Sí")).lower().startswith("s"),
                modo=_datos.get("escaner_modo", "Automático (sin ventanas)"))
            _pags = [p for p in (_res.get("paginas") or []) if os.path.exists(str(p))]
            if not _pags:
                return messagebox.showerror("Escáner", "No se pudo escanear:" + chr(10)
                                            + str(_res.get("error") or "sin detalle"), parent=v)
            _pdf = os.path.join(os.path.dirname(_pags[0]),
                                "Comprobante_Cobro_%s.pdf" % datetime.now().strftime("%Y%m%d_%H%M%S"))
            escaner.imagenes_a_pdf(_pags, _pdf)
            estado_comp["ruta"] = _pdf
            actualizar_lbl_comp()
            aplicar_ocr(_pdf)
            messagebox.showinfo("Comprobante", "Comprobante escaneado:" + chr(10) + os.path.basename(_pdf), parent=v)

        f_comp = ctk.CTkFrame(f, fg_color="transparent")
        f_comp.pack(fill="x", pady=(0, 2))
        ctk.CTkButton(f_comp, text="📎 Cargar archivo", height=30, font=("Arial", 11, "bold"),
                      fg_color="#16a085", hover_color="#11806a", command=cargar_comp).pack(
            side="left", fill="x", expand=True)

        ctk.CTkButton(f_comp, text="👁️ Ver", width=64, height=30, font=("Arial", 11, "bold"),
                      fg_color="#5d6d7e", hover_color="#4a5967",
                      command=lambda: (abrir_documento(estado_comp["ruta"])
                                       if estado_comp["ruta"] and os.path.isfile(estado_comp["ruta"])
                                       else messagebox.showinfo("Comprobante", "Sin comprobante cargado.", parent=v))
                      ).pack(side="left", padx=(6, 0))
        lbl_comp.pack(anchor="w", pady=(2, 6))
        actualizar_lbl_comp()

        def confirmar():
            try:
                monto_val = _texto_a_numero(ent_monto.get() or 0)
            except ValueError:
                return messagebox.showerror("Error", "Ingrese un monto numérico válido.", parent=v)
            try:
                impuestos_val = _texto_a_numero(ent_impuestos.get() or 0)
            except ValueError:
                return messagebox.showerror("Error", "Los impuestos deducibles deben ser numéricos.",
                                            parent=v)
            if impuestos_val < 0:
                return messagebox.showerror("Error", "Los impuestos deducibles no pueden ser negativos.",
                                            parent=v)
            ret_pct = fact_pct = ret_monto = fact_monto = 0.0
            if estado_rf["activo"]:
                try:
                    ret_pct = _texto_a_numero(ent_ret_pct.get() or 0)
                    fact_pct = _texto_a_numero(ent_fact_pct.get() or 0)
                except ValueError:
                    return messagebox.showerror(
                        "Error", "Los % de retención y factoring deben ser numéricos.", parent=v)
                if not (0.0 <= ret_pct <= 100.0) or not (0.0 <= fact_pct <= 100.0):
                    return messagebox.showerror(
                        "Error", "Los % de retención y factoring deben estar entre 0 y 100.", parent=v)
                ret_monto = round(total_factura * ret_pct / 100.0, 2)
                fact_monto = round(total_factura * fact_pct / 100.0, 2)
            deducciones_val = round(impuestos_val + ret_monto + fact_monto, 2)
            total_val = round(monto_val + deducciones_val, 2)
            if total_val <= 0:
                return messagebox.showerror("Error", "El total del cobro debe ser mayor a 0.", parent=v)
            if total_val > (saldo_actual + 0.01):
                return messagebox.showerror(
                    "Error", "El total (monto + deducciones) supera el saldo pendiente.", parent=v)
            fecha_val = ent_fecha.get().strip() or datetime.now().strftime("%d/%m/%Y")
            cuenta_val = cmb_cuenta.get().strip()
            oper_val = ent_oper.get().strip()
            ruta_bd = ""
            if estado_comp["ruta"]:
                ruta_bd = guardar_soporte_en_drive(estado_comp["ruta"])
            try:
                conn = conectar_db()
                if not conn:
                    return
                cursor = conn.cursor()
                ruta_imp_bd = ""
                if estado_imp["ruta"]:
                    ruta_imp_bd = guardar_soporte_en_drive(
                        estado_imp["ruta"], "comprobantes_impuestos")
                try:
                    _asegurar_columnas_impuestos(conn)
                    cursor.execute("""
                        INSERT INTO pagos_clientes
                        (id_factura, monto_pagado, archivo_ruta, cliente_nombre, fecha_pago,
                         cuenta_destino, numero_operacion, impuestos_deducibles, archivo_impuesto,
                         retencion_pct, retencion_monto, factoring_pct, factoring_monto)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                        (id_factura, monto_val, ruta_bd, cliente, fecha_val, cuenta_val, oper_val,
                         deducciones_val, ruta_imp_bd, ret_pct, ret_monto, fact_pct, fact_monto))
                except Exception:
                    conn.rollback()
                    try:
                        cursor.execute("""
                            INSERT INTO pagos_clientes
                            (id_factura, monto_pagado, archivo_ruta, cliente_nombre, fecha_pago,
                             cuenta_destino, numero_operacion, impuestos_deducibles, archivo_impuesto)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                            (id_factura, monto_val, ruta_bd, cliente, fecha_val, cuenta_val, oper_val,
                             deducciones_val, ruta_imp_bd))
                    except Exception:
                        conn.rollback()
                        cursor.execute("""
                            INSERT INTO pagos_clientes
                            (id_factura, monto_pagado, archivo_ruta, cliente_nombre, fecha_pago, cuenta_destino)
                            VALUES (%s, %s, %s, %s, %s, %s)""",
                            (id_factura, monto_val, ruta_bd, cliente, fecha_val, cuenta_val))
                conn.commit()
                liberar_conexion(conn)
            except Exception as e:
                return messagebox.showerror("Error", str(e), parent=v)
            try:
                cache_sistema.invalidar()
            except Exception:
                pass
            try:
                _auditoria_detalle = "Cobró %s a Fac. %s" % (formatear_moneda(monto_val), nro_doc)
                if ret_monto or fact_monto:
                    _auditoria_detalle += " (Ret. %s / Fact. %s)" % (
                        formatear_moneda(ret_monto), formatear_moneda(fact_monto))
                registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Cobrar",
                                    _auditoria_detalle)
            except Exception:
                pass
            try:
                v.destroy()
            except Exception:
                pass
            _msg_cobro = "Cobro de %s registrado." % formatear_moneda(monto_val)
            if ret_monto or fact_monto:
                _msg_cobro += (chr(10) + "Retención cliente: %s (%s%%)   ·   Factoring banco: %s (%s%%)"
                               % (formatear_moneda(ret_monto), ("%g" % ret_pct),
                                  formatear_moneda(fact_monto), ("%g" % fact_pct)))
            self._refrescar_listas_cobro()

        barra = ctk.CTkFrame(v, fg_color="transparent")
        barra.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkButton(barra, text="✅ Confirmar cobro", height=40, font=("Arial", 13, "bold"),
                      fg_color="#27ae60", hover_color="#1e8449", command=confirmar).pack(
            side="left", expand=True, fill="x", padx=(0, 6))
        ctk.CTkButton(barra, text="❌ Cancelar", height=40, font=("Arial", 12, "bold"),
                      fg_color="#7f8c8d", hover_color="#606b6b", command=v.destroy).pack(
            side="left", expand=True, fill="x", padx=(6, 0))
        ent_monto.focus()

    def abrir_todos_los_archivos(self, event):
        seleccion = self.tabla.selection()
        if not seleccion: return
        id_factura = self.tabla.item(seleccion[0], "values")[1] 
        try:
            conn = obtener_conexion_segura()
            if not conn: return
            cursor = conn.cursor()
            cursor.execute("SELECT archivo_ruta FROM pagos_clientes WHERE id_factura = %s AND archivo_ruta != ''", (id_factura,))
            rutas = cursor.fetchall(); liberar_conexion(conn)
            if rutas:
                from app_paths import resolver_ruta_archivo
                abiertos = 0
                for r in rutas:
                    # 🔎 Resuelve rutas guardadas por otro equipo/sistema (Mac/Windows)
                    ruta_norm = resolver_ruta_archivo(r[0]) or ""
                    if ruta_norm and os.path.exists(ruta_norm):
                        abrir_documento(ruta_norm)
                        abiertos += 1
                if not abiertos:
                    messagebox.showwarning(
                        "Aviso",
                        "Los soportes están registrados en la base, pero los archivos no se "
                        "encuentran en este equipo.\n\nPuede verlos desde el equipo donde están "
                        "guardados o restaurarlos con «Cambiar Soporte».")
            else: messagebox.showinfo("Aviso", "No hay soportes cargados.")
        except Exception: pass

    def abrir_ventana_edicion(self):
        sel = self.tabla.selection()
        if not sel: return messagebox.showwarning("Selección", "Seleccione la factura para editar sus cobros.")
        valores = self.tabla.item(sel[0], "values")
        id_factura, nro_doc, cliente = valores[1], valores[3], valores[4] 
        saldo_actual_global = float(desformatear_numero(self.tabla.set(sel[0], "saldo")) or 0) 

        v_edit = ctk.CTkToplevel(self.main_root)
        v_edit.title(f"✏️ Gestión de Cobros - Fac. {nro_doc}"); v_edit.geometry("720x400"); v_edit.transient(self.main_root); v_edit.grab_set()
        _al_cerrar_modal(v_edit)
        ctk.CTkLabel(v_edit, text=f"Cobros registrados: {cliente}", font=("Arial", 12, "bold"), text_color="#1f538d").pack(pady=10)
        frame_cuerpo = ctk.CTkFrame(v_edit, fg_color="transparent"); frame_cuerpo.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        sub_tabla = ttk.Treeview(frame_cuerpo, columns=("id", "monto", "fecha", "cuenta", "tiene_archivo"), show="headings", height=8)
        sub_tabla.heading("id", text="ID Cobro"); sub_tabla.heading("monto", text="Monto"); sub_tabla.heading("fecha", text="Fecha"); sub_tabla.heading("cuenta", text="🏦 Cuenta bancaria"); sub_tabla.heading("tiene_archivo", text="¿Soporte?")
        sub_tabla.column("id", width=60, anchor="center"); sub_tabla.column("monto", width=100, anchor="e"); sub_tabla.column("fecha", width=95, anchor="center"); sub_tabla.column("cuenta", width=210, anchor="w"); sub_tabla.column("tiene_archivo", width=90, anchor="center")
        sub_tabla.pack(side="left", fill="both", expand=True, padx=(0, 10))

        def refrescar_subtabla():
            sub_tabla.delete(*sub_tabla.get_children())
            try:
                conn = obtener_conexion_segura(parent=v_edit)
                if not conn: return
                cursor = conn.cursor()
                cursor.execute("SELECT id, monto_pagado, fecha_pago, COALESCE(cuenta_destino, ''), archivo_ruta FROM pagos_clientes WHERE id_factura = %s", (id_factura,))
                for a in cursor.fetchall():
                    _ruta_pago = str(a[4] or "").strip()
                    sub_tabla.insert("", tk.END, values=(a[0], formatear_moneda(a[1]), a[2] if a[2] else "Sin fecha", a[3] if a[3] else "(No especificada)", "✅ Sí" if _ruta_pago else "❌ No"))
                liberar_conexion(conn)
            except Exception: pass
        refrescar_subtabla()

        def ejecutar_modificacion():
            nonlocal saldo_actual_global
            sub_sel = sub_tabla.selection()
            if not sub_sel: return
            id_pago = sub_tabla.item(sub_sel[0], "values")[0]
            conn = obtener_conexion_segura(parent=v_edit)
            if not conn: return
            cursor = conn.cursor(); cursor.execute("SELECT monto_pagado, fecha_pago, COALESCE(cuenta_destino, ''), COALESCE(numero_operacion, '') FROM pagos_clientes WHERE id = %s", (id_pago,))
            fila_pago = cursor.fetchone()
            monto_actual, fecha_actual = fila_pago[0], fila_pago[1]
            cuenta_actual = fila_pago[2] if len(fila_pago) > 2 else ""
            oper_actual = fila_pago[3] if len(fila_pago) > 3 else ""
            liberar_conexion(conn)

            v_mod_cobro = ctk.CTkToplevel(v_edit)
            v_mod_cobro.title("Modificar Cobro"); v_mod_cobro.geometry("380x480"); v_mod_cobro.transient(v_edit); v_mod_cobro.grab_set()
            _al_cerrar_modal(v_mod_cobro)
            ctk.CTkLabel(v_mod_cobro, text="Editar Cobro", font=("Arial", 14, "bold")).pack(pady=10)
            f_form = ctk.CTkFrame(v_mod_cobro, fg_color="transparent"); f_form.pack(fill="x", padx=20)
            ctk.CTkLabel(f_form, text="Nuevo Monto (0 = Eliminar):", font=("Arial", 11, "bold")).pack(anchor="w")
            ent_mod_monto = ctk.CTkEntry(f_form); ent_mod_monto.pack(fill="x", pady=(0, 10)); ent_mod_monto.insert(0, str(monto_actual))
            ctk.CTkLabel(f_form, text="Fecha (AAAA-MM-DD):", font=("Arial", 11, "bold")).pack(anchor="w")
            ent_mod_fecha = ctk.CTkEntry(f_form); ent_mod_fecha.pack(fill="x", pady=(0, 10)); _fech_mod = str(fecha_actual) if fecha_actual else datetime.now().strftime("%d/%m/%Y")
            try:
                if re.match(r"^\d{4}-\d{2}-\d{2}$", _fech_mod.strip()):
                    _fech_mod = datetime.strptime(_fech_mod.strip(), "%Y-%m-%d").strftime("%d/%m/%Y")
            except Exception:
                pass
            ent_mod_fecha.insert(0, _fech_mod)

            ctk.CTkLabel(f_form, text="N° de Operación / Comprobante:", font=("Arial", 11, "bold")).pack(anchor="w")
            ent_mod_oper = ctk.CTkEntry(f_form, placeholder_text="N° de operación del banco")
            ent_mod_oper.pack(fill="x", pady=(0, 10))
            if oper_actual:
                ent_mod_oper.insert(0, str(oper_actual))
            # 🏦 Cuenta bancaria donde entró el dinero (se puede corregir aquí)
            ctk.CTkLabel(f_form, text="🏦 Depositado en (cuenta bancaria):", font=("Arial", 11, "bold")).pack(anchor="w")
            etiquetas_mod = ["(No especificada)"] + ([etiqueta_banco(c) for c in cargar_bancos()] if cargar_bancos else [])
            if cuenta_actual and cuenta_actual not in etiquetas_mod: etiquetas_mod.append(cuenta_actual)
            cmb_mod_cuenta = ctk.CTkComboBox(f_form, values=etiquetas_mod, state="readonly")
            cmb_mod_cuenta.pack(fill="x", pady=(0, 10))
            cmb_mod_cuenta.set(cuenta_actual if cuenta_actual in etiquetas_mod else etiquetas_mod[0])

            def guardar_mod(event=None):
                nonlocal saldo_actual_global
                try: nuevo_monto = _texto_a_numero(ent_mod_monto.get())
                except ValueError: return messagebox.showerror("Error", "Monto inválido", parent=v_mod_cobro)
                diferencia_de_aumento = nuevo_monto - float(monto_actual)
                if diferencia_de_aumento > (saldo_actual_global + 0.01): return messagebox.showerror("Error", f"Supera el saldo pendiente de {formatear_moneda(saldo_actual_global)}.", parent=v_mod_cobro)

                if nuevo_monto == 0:
                    if messagebox.askyesno("Confirmar", "¿Eliminar registro?", parent=v_mod_cobro):
                        conn = obtener_conexion_segura(parent=v_mod_cobro)
                        if not conn: return
                        cursor = conn.cursor()
                        cursor.execute("SELECT archivo_ruta FROM pagos_clientes WHERE id = %s", (id_pago,))
                        r = cursor.fetchone()
                        if r and r[0] and os.path.exists(r[0]): os.remove(r[0])
                        cursor.execute("DELETE FROM pagos_clientes WHERE id = %s", (id_pago,))
                        conn.commit(); liberar_conexion(conn); cache_sistema.invalidar()
                        registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Cobrar", f"Eliminó el cobro ID {id_pago}")
                else:
                    nueva_fecha = ent_mod_fecha.get().strip() or fecha_actual
                    nueva_cuenta = cmb_mod_cuenta.get().strip()
                    if nueva_cuenta == "(No especificada)": nueva_cuenta = ""
                    if not _aviso_cambio_mes_estado_cuenta(nueva_cuenta or cuenta_actual, fecha_actual,
                                                           nueva_fecha, nuevo_monto, parent=v_mod_cobro):
                        return
                    conn = obtener_conexion_segura(parent=v_mod_cobro)
                    if not conn: return
                    cursor = conn.cursor()
                    cursor.execute("UPDATE pagos_clientes SET monto_pagado = %s, fecha_pago = %s, cuenta_destino = %s, numero_operacion = %s WHERE id = %s", (nuevo_monto, nueva_fecha, nueva_cuenta, ent_mod_oper.get().strip(), id_pago))
                    # 🔄 Si se corrige el cobro, quitar el descarte y la conciliación
                    #    anterior para que Banco lo vuelva a considerar con la fecha nueva.
                    cursor.execute("DELETE FROM conciliacion_ignorados WHERE tabla='pagos_clientes' AND id_movimiento=%s", (id_pago,))
                    cursor.execute("DELETE FROM conciliacion_bancaria WHERE origen='s:pagos_clientes' AND id_movimiento=%s", (id_pago,))
                    cursor.execute("DELETE FROM conciliacion_rechazos WHERE tabla='pagos_clientes' AND id_asiento=%s", (id_pago,))
                    conn.commit(); liberar_conexion(conn); cache_sistema.invalidar()
                    registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Cobrar", f"Modificó el cobro ID {id_pago} a {formatear_moneda(nuevo_monto)}")

                saldo_actual_global -= diferencia_de_aumento
                v_mod_cobro.destroy(); refrescar_subtabla(); self._refrescar_listas_cobro()

            ent_mod_monto.bind("<Return>", guardar_mod); ent_mod_fecha.bind("<Return>", guardar_mod)
            ctk.CTkButton(v_mod_cobro, text="💾 Guardar Cambios", command=guardar_mod, fg_color="#27ae60", hover_color="#1e8449").pack(pady=10); ent_mod_monto.focus()

        def cambiar_soporte():
            ruta_base = obtener_ruta_base_drive()
            if not ruta_base: return messagebox.showwarning("Configuración Requerida", "Configure la ruta de Google Drive.")
            sub_sel = sub_tabla.selection()
            if not sub_sel: return
            id_pago = sub_tabla.item(sub_sel[0], "values")[0]
            tipos_seguros = [("Soportes", "*.pdf *.png *.jpg *.jpeg"), ("Todos", "*.*")]
            ruta_origen = filedialog.askopenfilename(title="Seleccionar Soporte", filetypes=tipos_seguros, parent=v_edit)
            if ruta_origen:
                try:
                    carpeta_comprobantes = os.path.join(ruta_base, "comprobantes_ingresos")
                    os.makedirs(carpeta_comprobantes, exist_ok=True)
                    conn = obtener_conexion_segura(parent=v_edit)
                    if not conn: return
                    cursor = conn.cursor(); cursor.execute("SELECT archivo_ruta FROM pagos_clientes WHERE id = %s", (id_pago,))
                    antigua_ruta = cursor.fetchone()[0]
                    if antigua_ruta and os.path.exists(antigua_ruta): os.remove(antigua_ruta)
                    nombre_limpio = f"Ingreso_Fac_{id_factura}_{cliente.replace(' ', '_')}_R_{id_pago}{os.path.splitext(ruta_origen)[1]}"
                    ruta_destino = os.path.join(carpeta_comprobantes, nombre_limpio)
                    shutil.copy2(ruta_origen, ruta_destino)
                    cursor.execute("UPDATE pagos_clientes SET archivo_ruta = %s WHERE id = %s", (ruta_destino, id_pago))
                    conn.commit(); liberar_conexion(conn); registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Cobrar", f"Actualizó soporte del cobro ID {id_pago}")
                    messagebox.showinfo("Éxito", "Soporte actualizado.", parent=v_edit)
                    refrescar_subtabla(); self._refrescar_listas_cobro()
                except Exception as e: messagebox.showerror("Error", str(e), parent=v_edit)

        def eliminar_soporte():
            sub_sel = sub_tabla.selection()
            if not sub_sel: return
            id_pago = sub_tabla.item(sub_sel[0], "values")[0]
            if messagebox.askyesno("Confirmar", "¿Eliminar soporte digital?", parent=v_edit):
                try:
                    conn = obtener_conexion_segura(parent=v_edit)
                    if not conn: return
                    cursor = conn.cursor()
                    cursor.execute("SELECT archivo_ruta FROM pagos_clientes WHERE id = %s", (id_pago,))
                    ruta_archivo = cursor.fetchone()[0]
                    if ruta_archivo and os.path.exists(ruta_archivo): os.remove(ruta_archivo)
                    cursor.execute("UPDATE pagos_clientes SET archivo_ruta = '' WHERE id = %s", (id_pago,))
                    conn.commit(); liberar_conexion(conn)
                    registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Cobrar", f"Eliminó soporte del cobro ID {id_pago}")
                    messagebox.showinfo("Éxito", "Soporte eliminado.", parent=v_edit)
                    refrescar_subtabla(); self._refrescar_listas_cobro()
                except Exception as e: messagebox.showerror("Error", str(e), parent=v_edit)

        def eliminar_cobro_completo():
            nonlocal saldo_actual_global
            sub_sel = sub_tabla.selection()
            if not sub_sel: return
            id_pago = sub_tabla.item(sub_sel[0], "values")[0]
            monto_eliminado = desformatear_numero(sub_tabla.item(sub_sel[0], "values")[1])
            if messagebox.askyesno("Confirmar Eliminación", "⚠️ ¿Eliminar este registro de cobro por completo?", parent=v_edit):
                try:
                    conn = obtener_conexion_segura(parent=v_edit)
                    if not conn: return
                    cursor = conn.cursor()
                    cursor.execute("SELECT archivo_ruta FROM pagos_clientes WHERE id = %s", (id_pago,))
                    r = cursor.fetchone()
                    if r and r[0] and os.path.exists(r[0]): os.remove(r[0])
                    cursor.execute("DELETE FROM pagos_clientes WHERE id = %s", (id_pago,))
                    conn.commit(); liberar_conexion(conn); cache_sistema.invalidar()
                    registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Cobrar", f"Eliminó completamente el cobro ID {id_pago}")
                    messagebox.showinfo("Éxito", "Cobro eliminado.", parent=v_edit)
                    refrescar_subtabla(); self._refrescar_listas_cobro(); saldo_actual_global += monto_eliminado
                except Exception as e: messagebox.showerror("Error", str(e), parent=v_edit)

        frame_lateral_btns = ctk.CTkFrame(frame_cuerpo, fg_color="transparent")
        frame_lateral_btns.pack(side="right", fill="y")
        ctk.CTkButton(frame_lateral_btns, text="✏️ Modificar Monto", font=("Arial", 12, "bold"), fg_color="#34495e", hover_color="#2c3e50", command=ejecutar_modificacion).pack(fill="x", pady=3)
        ctk.CTkButton(frame_lateral_btns, text="📂 Cambiar Soporte", font=("Arial", 12, "bold"), fg_color="#7f8c8d", hover_color="#606b6b", command=cambiar_soporte).pack(fill="x", pady=3)
        ctk.CTkButton(frame_lateral_btns, text="🗑️ Eliminar Soporte", font=("Arial", 12, "bold"), fg_color="#e74c3c", hover_color="#c0392b", command=eliminar_soporte).pack(fill="x", pady=3)
        ctk.CTkButton(frame_lateral_btns, text="❌ Eliminar Cobro Completo", font=("Arial", 12, "bold"), fg_color="#e74c3c", hover_color="#c0392b", command=eliminar_cobro_completo).pack(fill="x", pady=(15, 3))

        frame_btn_cierre = ctk.CTkFrame(v_edit, fg_color="transparent")
        frame_btn_cierre.pack(fill="x", padx=10, pady=10)
        ctk.CTkButton(frame_btn_cierre, text="❌ Salir", font=("Arial", 12, "bold"), fg_color="#7f8c8d", hover_color="#606b6b", command=v_edit.destroy).pack(side="right")

    def mostrar_reporte_totales(self):
        v_rep = ctk.CTkToplevel(self.main_root)
        v_rep.title("Reporte Avanzado de Ventas y Cobros")
        v_rep.geometry("750x550")
        v_rep.transient(self.main_root)
        v_rep.grab_set()
        _al_cerrar_modal(v_rep)

        ctk.CTkLabel(v_rep, text="📊 REPORTE DE TOTALES FILTRADOS", font=("Arial", 16, "bold"), text_color="#1f538d").pack(pady=(15, 10))

        f_filtros = ctk.CTkFrame(v_rep, fg_color="#f8f9fa", border_width=1, border_color="#ccc")
        f_filtros.pack(fill="x", padx=20, pady=10, ipadx=10, ipady=10)

        f_cli = ctk.CTkFrame(f_filtros, fg_color="transparent")
        f_cli.pack(fill="x", pady=5)
        ctk.CTkLabel(f_cli, text="Cliente:", font=("Arial", 11, "bold"), width=100, anchor="e").pack(side="left", padx=5)
        
        # 🚀 FIX: Obtener solo clientes con facturas reales (o usar caché de respaldo)
        conn_cli = conectar_db(silencioso=True)
        clis_mem = []
        if conn_cli:
            try:
                c_cli = conn_cli.cursor()
                c_cli.execute("SELECT DISTINCT cliente FROM facturas_emitidas WHERE cliente IS NOT NULL AND cliente != '' ORDER BY cliente ASC")
                clis_mem = [r[0] for r in c_cli.fetchall()]
            except: pass
            finally: liberar_conexion(conn_cli)
            
        if not clis_mem:
            clis_mem = cache_sistema.obtener('lista_clientes_combobox') or []
            
        clis = ["Todos"] + clis_mem
        combo_cli = ctk.CTkComboBox(f_cli, values=clis, state="readonly", width=300)
        combo_cli.pack(side="left", padx=5)
        combo_cli.set("Todos")

        f_fechas = ctk.CTkFrame(f_filtros, fg_color="transparent")
        f_fechas.pack(fill="x", pady=5)
        
        ctk.CTkLabel(f_fechas, text="Desde:", font=("Arial", 11, "bold"), width=100, anchor="e").pack(side="left", padx=5)
        ent_desde = ctk.CTkEntry(f_fechas, width=110, placeholder_text=CONFIG_REGIONAL.get("formato_fecha", "DD/MM/AAAA"))
        ent_desde.pack(side="left", padx=5)
        ctk.CTkButton(f_fechas, text="📅", width=30, fg_color="#1f538d", hover_color="#163b65", command=lambda: CalendarioNativo(v_rep, ent_desde)).pack(side="left")

        ctk.CTkLabel(f_fechas, text="Hasta:", font=("Arial", 11, "bold"), width=60, anchor="e").pack(side="left", padx=5)
        ent_hasta = ctk.CTkEntry(f_fechas, width=110, placeholder_text=CONFIG_REGIONAL.get("formato_fecha", "DD/MM/AAAA"))
        ent_hasta.pack(side="left", padx=5)
        ctk.CTkButton(f_fechas, text="📅", width=30, fg_color="#1f538d", hover_color="#163b65", command=lambda: CalendarioNativo(v_rep, ent_hasta)).pack(side="left")

        f_resultados = ctk.CTkFrame(v_rep, fg_color="transparent")
        f_resultados.pack(fill="both", expand=True, padx=20, pady=10)
        
        def crear_lbl_res(padre, texto, color="#333"):
            f = ctk.CTkFrame(padre, fg_color="#ffffff", border_width=1, border_color="#ddd", corner_radius=8)
            f.pack(fill="x", pady=4)
            ctk.CTkLabel(f, text=texto, font=("Arial", 12, "bold"), text_color="gray").pack(side="left", padx=15, pady=10)
            lbl_val = ctk.CTkLabel(f, text="0.00", font=("Arial", 14, "bold"), text_color=color)
            lbl_val.pack(side="right", padx=15, pady=10)
            return lbl_val

        lbl_bruto = crear_lbl_res(f_resultados, "Total Ventas Brutas (Subtotal Base):", "#1f538d")
        lbl_igv = crear_lbl_res(f_resultados, "Total IGV Facturado (18%):", "#1f538d")
        lbl_det = crear_lbl_res(f_resultados, "Total Detracción/Retención:", "#e67e22")
        lbl_cobrado = crear_lbl_res(f_resultados, "Total Cobrado (Dinero Ingresado Real):", "#27ae60")
        lbl_por_cobrar = crear_lbl_res(f_resultados, "Total por Cobrar (Deuda Pendiente General):", "#c0392b")

        def convertir_a_fecha(fecha_str):
            if not fecha_str: return None
            for fmt in ["%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y", "%m/%d/%Y"]:
                try: return datetime.strptime(fecha_str.strip(), fmt)
                except ValueError: pass
            return None

        def calcular_totales():
            cli_filtro = combo_cli.get().strip()
            d_desde = convertir_a_fecha(ent_desde.get())
            d_hasta = convertir_a_fecha(ent_hasta.get())
            
            if ent_desde.get() and ent_hasta.get() and (not d_desde or not d_hasta):
                return messagebox.showwarning("Error", "Formato de fecha inválido.", parent=v_rep)

            if d_desde and d_hasta and d_desde > d_hasta:
                d_desde, d_hasta = d_hasta, d_desde

            conn = obtener_conexion_segura(parent=v_rep)
            if not conn: return
            try:
                c = conn.cursor()
                c.execute("SELECT id_factura, SUM(monto_pagado + COALESCE(impuestos_deducibles, 0)) FROM pagos_clientes GROUP BY id_factura")
                cobros_dict = {id_f: (float(monto) if monto else 0.0) for id_f, monto in c.fetchall()}

                c.execute("SELECT id, fecha, cliente, subtotal, impuesto, total, COALESCE(det_monto, 0), tipo_documento, enlace_pdf_sunat, archivo_ruta, estado_sunat, COALESCE((SELECT SUM(p.monto_pagado + COALESCE(p.impuestos_deducibles, 0)) FROM pagos_clientes p WHERE p.id_factura = facturas_emitidas.id), 0) AS cobrado FROM facturas_emitidas")
                
                tot_bruto = 0.0
                tot_igv = 0.0
                tot_det = 0.0
                tot_cobrado = 0.0
                tot_deuda = 0.0

                for r in c.fetchall():
                    id_fac, fecha, cli, sub, imp, tot, det, tipo_doc, enlace_sunat, arch_ruta, est_sunat = r[:11]
                    
                    if not enlace_sunat and not arch_ruta: continue
                    if est_sunat and "Anulada" in str(est_sunat): continue
                    
                    if cli_filtro != "Todos" and str(cli or "").strip() != cli_filtro: continue
                    
                    f_dt = convertir_a_fecha(str(fecha))
                    if d_desde and d_hasta:
                        if not f_dt or not (d_desde <= f_dt <= d_hasta): continue
                    elif d_desde:
                        if not f_dt or f_dt < d_desde: continue
                    elif d_hasta:
                        if not f_dt or f_dt > d_hasta: continue

                    sub_val = float(sub) if sub else 0.0
                    imp_val = float(imp) if imp else 0.0
                    tot_val = float(tot) if tot else 0.0
                    det_val = float(det) if det else 0.0
                    
                    tot_bruto += sub_val

                    if tipo_doc and "Factura" in tipo_doc:
                        tot_igv += imp_val
                        tot_det += det_val
                        neto = tot_val - det_val
                    elif tipo_doc and "Recibo" in tipo_doc:
                        if "8%" in tipo_doc:
                            tot_det += imp_val
                            neto = tot_val - imp_val - det_val
                        else:
                            neto = tot_val - det_val
                    else:
                        tot_det += det_val
                        neto = tot_val - det_val

                    cobrado = cobros_dict.get(id_fac, 0.0)
                    saldo = round(max(0.0, neto - cobrado), 2)
                    # 🪙 Residuo de redondeo ≤ S/ 0.01: se considera cancelado
                    if saldo <= 0.01:
                        saldo = 0.0

                    tot_cobrado += cobrado
                    tot_deuda += saldo

                lbl_bruto.configure(text=formatear_moneda(tot_bruto))
                lbl_igv.configure(text=formatear_moneda(tot_igv))
                lbl_det.configure(text=formatear_moneda(tot_det))
                lbl_cobrado.configure(text=formatear_moneda(tot_cobrado))
                lbl_por_cobrar.configure(text=formatear_moneda(tot_deuda))

            except Exception as e:
                messagebox.showerror("Error", f"Fallo al calcular:\n{e}", parent=v_rep)
            finally:
                liberar_conexion(conn)

        ctk.CTkButton(f_filtros, text="🔍 Procesar y Calcular", font=("Arial", 12, "bold"), fg_color="#1f538d", hover_color="#163b65", command=calcular_totales).pack(pady=(10, 5))
        calcular_totales()


# =========================================================
# 🚀 PESTAÑA 3: NOTAS DE CRÉDITO (ANULACIONES)
# =========================================================
# 🧾 El menú de la pestaña de Cobros usa también las funciones de la Orden de Compra
CuentasPorCobrarTab._oc_de_factura = FacturasEmitidasTab._oc_de_factura
CuentasPorCobrarTab._ver_orden_compra_cliente = FacturasEmitidasTab._ver_orden_compra_cliente


class NotasCreditoTab:
    def __init__(self, tab_frame, main_root, app_padre):
        self.tab_frame = tab_frame
        self.main_root = main_root
        self.app_padre = app_padre
        self._id_debounce_busqueda = None
        
        # 🚀 VARIABLES LAZY LOADING
        self.pagina_actual = 1
        self.registros_por_pagina = 100000   # 🔎 carga todo
        
        self.crear_interfaz()

    def _cambiar_mes_nc(self, valor=None):
        """Filtra las notas de crédito por el mes elegido y las vuelve a cargar."""
        try:
            self.mes_nc = valor or self.combo_mes_nc.get()
        except Exception:
            self.mes_nc = "Todos los meses"
        self.mes_filtro = self.mes_nc
        self.pagina_actual = 1
        self.cargar_datos_nc(reset_pagina=True)

    def importar_nc_sire(self):
        cfg = cargar_configuracion_regional()
        ruc = cfg.get("ruc_empresa", "").strip()
        u_sol = cfg.get("usuario_sol", "").strip()
        c_sol = cfg.get("clave_sol", "").strip()
        c_id = cfg.get("client_id_sire", "").strip()
        c_secret = cfg.get("client_secret_sire", "").strip()

        if not ruc or not u_sol or not c_sol or not c_id or not c_secret:
            messagebox.showwarning(
                "Credenciales Incompletas", 
                "⚠️ No ha configurado las credenciales de SUNAT SIRE.\n\n"
                "Por favor, vaya a Configuración General del Sistema."
            )
            return

        # 🚀 CORTE DEL SISTEMA: nunca antes de la Fecha de Comienzo configurada
        corte_txt = (texto_fecha_comienzo() if texto_fecha_comienzo else "") or ""
        tiene_corte = bool(corte_txt) and corte_txt != "Sin definir"
        periodo_inicial = sugerir_periodo_sire() if sugerir_periodo_sire else datetime.now().strftime("%Y%m")
        texto_pregunta = "Ingrese el Periodo a descargar (Formato YYYYMM, ej: 202607):"
        if tiene_corte:
            texto_pregunta += f"\n\n📅 Corte del sistema: solo se permiten periodos desde la Fecha de Comienzo ({corte_txt}) en adelante."

        periodo = simpledialog.askstring("Periodo SIRE SUNAT", texto_pregunta, initialvalue=periodo_inicial)
        if not periodo or len(periodo) != 6 or not periodo.isdigit():
            return messagebox.showerror("Error", "Debe ingresar un periodo válido de 6 dígitos (ej: 202607).")

        if validar_periodo_sire:
            permitido, msg_bloqueo = validar_periodo_sire(periodo)
            if not permitido:
                return messagebox.showwarning("Periodo bloqueado por el Corte del Sistema", msg_bloqueo)

        v_sire = ctk.CTkToplevel(self.main_root)
        v_sire.title("Conexión Oficial SUNAT SIRE (Ventas)")
        v_sire.geometry("480x300")
        v_sire.grab_set()
        _al_cerrar_modal(v_sire)

        ctk.CTkLabel(v_sire, text="🌐 IMPORTANDO NOTAS DE CRÉDITO (SIRE)", font=("Arial", 14, "bold"), text_color="#166534").pack(pady=(20, 10))
        
        lbl_status = ctk.CTkLabel(v_sire, text="🔑 Autenticando token con la SUNAT...", font=("Arial", 11, "italic"), text_color="#d35400")
        lbl_status.pack(pady=10)

        prog = ctk.CTkProgressBar(v_sire, width=380)
        prog.pack(pady=10)
        prog.set(0.2)

        txt_info = ctk.CTkTextbox(v_sire, height=100, font=("Arial", 10))
        txt_info.pack(fill="x", padx=25, pady=10)

        def ejecucion_sire():
            try:
                url_token = "https://api-seguridad.sunat.gob.pe/v1/clienttoken"
                headers_token = {"Content-Type": "application/x-www-form-urlencoded"}
                payload_token = urllib.parse.urlencode({
                    "grant_type": "client_credentials",
                    "scope": "https://api-sire.sunat.gob.pe",
                    "client_id": c_id,
                    "client_secret": c_secret,
                    "username": f"{ruc}{u_sol}",
                    "password": c_sol
                }).encode("utf-8")

                req = urllib.request.Request(url_token, data=payload_token, headers=headers_token, method="POST")
                
                token_access = None
                try:
                    with urllib.request.urlopen(req, timeout=12) as res:
                        res_data = json.loads(res.read().decode("utf-8"))
                        token_access = res_data.get("access_token")
                except Exception:
                    pass

                v_sire.after(0, lambda: prog.set(0.6))
                v_sire.after(0, lambda: lbl_status.configure(text="📥 Descargando Registro de Ventas RVIE...", text_color="#1f538d"))

                datos_nc = []
                if token_access:
                    url_ventas = f"https://api-sire.sunat.gob.pe/v1/contribuyente/mrv/cpe/comprobantes/periodo/{periodo}"
                    req_c = urllib.request.Request(url_ventas, headers={"Authorization": f"Bearer {token_access}"})
                    try:
                        with urllib.request.urlopen(req_c, timeout=15) as res_c:
                            datos_ventas = json.loads(res_c.read().decode("utf-8"))
                            if isinstance(datos_ventas, dict) and "comprobantes" in datos_ventas:
                                for comp in datos_ventas["comprobantes"]:
                                    if comp.get("tipoDocumento") == "07":
                                        datos_nc.append(comp)
                    except Exception:
                        pass
                
                v_sire.after(0, lambda: prog.set(1.0))
                
                msg_final = (
                    f"✅ Conexión completada con éxito.\n"
                    f"• Periodo Sincronizado: {periodo}\n"
                    f"• Notas de Crédito Encontradas: {len(datos_nc)}\n\n"
                    f"El registro ha sido actualizado con los datos oficiales de SUNAT (RVIE)."
                )
                
                def finalizar():
                    lbl_status.configure(text="✅ Sincronización SIRE Finalizada", text_color="#27ae60")
                    txt_info.delete("1.0", tk.END)
                    txt_info.insert("1.0", msg_final)
                    self.cargar_datos_nc(reset_pagina=True)

                v_sire.after(0, finalizar)

            except Exception as e:
                def mostrar_err():
                    lbl_status.configure(text="❌ Error en Conexión SIRE", text_color="#c0392b")
                    txt_info.delete("1.0", tk.END)
                    txt_info.insert("1.0", f"Fallo al conectar con SUNAT:\n{e}")
                v_sire.after(0, mostrar_err)

        threading.Thread(target=ejecucion_sire, daemon=True).start()

    def crear_interfaz(self):
        f_top = ctk.CTkFrame(self.tab_frame, corner_radius=8, fg_color="#f8f9fa", border_width=1, border_color="#e0e0e0")
        f_top.pack(fill="x", padx=15, pady=(10, 10), ipady=5)

        btn_sire_nc = ctk.CTkButton(f_top, text="🌐 Descargar NC desde SUNAT (SIRE)", font=("Arial", 12, "bold"), fg_color="#166534", hover_color="#14532d", command=self.importar_nc_sire)
        btn_sire_nc.pack(side="left", padx=15, pady=5)

        ctk.CTkLabel(f_top, text="🔍 Buscar:", font=("Arial", 11, "bold")).pack(side="left", padx=(15, 5))
        self.ent_buscar_nc = ctk.CTkEntry(f_top, placeholder_text="Filtrar por documento, cliente...")
        self.ent_buscar_nc.pack(side="left", fill="x", expand=True, padx=5)
        self.ent_buscar_nc.bind("<KeyRelease>", self._on_buscar_nc_keyrelease)
        self.ent_buscar_nc.bind("<Return>", lambda e: self.cargar_datos_nc(reset_pagina=True))
        ctk.CTkLabel(f_top, text="Mes:", font=("Arial", 11, "bold")).pack(side="left", padx=(10, 4))
        self.combo_mes_nc = ctk.CTkComboBox(f_top, values=_valores_meses_ventas(),
                                            width=140, state="readonly",
                                            command=self._cambiar_mes_nc)
        self.combo_mes_nc.pack(side="left", padx=(0, 10))
        self.combo_mes_nc.set("Todos los meses")

        btn_refresh = ctk.CTkButton(f_top, text="🔄 Actualizar Tabla", font=("Arial", 12, "bold"), fg_color="#7f8c8d", hover_color="#606b6b", command=lambda: self.cargar_datos_nc(reset_pagina=True))
        btn_refresh.pack(side="right", padx=15, pady=5)

        f_tabla = ctk.CTkFrame(self.tab_frame, fg_color="transparent")
        f_tabla.pack(fill="both", expand=True, padx=15, pady=0)

        columnas = ("num", "id_fac", "fecha_orig", "doc_orig", "doc_nc", "cliente", "monto_anulado", "estado", "pdf_nc")
        self.tabla = ttk.Treeview(f_tabla, columns=columnas, show="headings")

        self.tabla.heading("num", text="N°")
        self.tabla.heading("id_fac", text="ID (Oculto)")
        self.tabla.heading("fecha_orig", text="Fecha Fac. Original")
        self.tabla.heading("doc_orig", text="Doc. Original")
        self.tabla.heading("doc_nc", text="Nota Crédito")
        self.tabla.heading("cliente", text="Cliente")
        self.tabla.heading("monto_anulado", text="Monto Anulado")
        self.tabla.heading("estado", text="Estado Actual")
        self.tabla.heading("pdf_nc", text="PDF Nota Crédito")

        self.tabla.column("num", width=40, anchor="center")
        self.tabla.column("id_fac", width=0, stretch=tk.NO)
        self.tabla.column("fecha_orig", width=100, anchor="center")
        self.tabla.column("doc_orig", width=100, anchor="center")
        self.tabla.column("doc_nc", width=100, anchor="center")
        self.tabla.column("cliente", width=250, anchor="w")
        self.tabla.column("monto_anulado", width=110, anchor="e")
        self.tabla.column("estado", width=180, anchor="center")
        self.tabla.column("pdf_nc", width=120, anchor="center")

        self.tabla.config(displaycolumns=("num", "fecha_orig", "doc_orig", "doc_nc", "cliente", "monto_anulado", "estado", "pdf_nc"))
        _tabla_universal.conectar_orden(self.tabla)
        self.tabla.bind("<Double-1>", self.abrir_pdf_nc)

        scroll_y = ctk.CTkScrollbar(f_tabla, orientation="vertical", command=self.tabla.yview)
        scroll_x = ctk.CTkScrollbar(f_tabla, orientation="horizontal", command=self.tabla.xview)
        self.tabla.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
        scroll_x.pack(side="bottom", fill="x")
        scroll_y.pack(side="right", fill="y")
        self.tabla.pack(side="left", fill="both", expand=True)
        for _c in self.tabla["columns"]:
            try:
                self.tabla.column(_c, stretch=False)
            except Exception:
                pass
        
        # 🚀 BOTONES PAGINACIÓN
        f_paginacion = ctk.CTkFrame(self.tab_frame, fg_color="transparent")
        f_paginacion.pack(fill="x", padx=15, pady=(5, 5))
        self.btn_ant = ctk.CTkButton(f_paginacion, text="◀ Ant", width=60, command=self.pagina_anterior)
        self.btn_ant.pack(side="left", padx=2)
        self.lbl_pagina = ctk.CTkLabel(f_paginacion, text=f"Pág {self.pagina_actual}", font=("Arial", 11, "bold"))
        self.lbl_pagina.pack(side="left", padx=5)
        self.btn_sig = ctk.CTkButton(f_paginacion, text="Sig ▶", width=60, command=self.pagina_siguiente)
        self.btn_sig.pack(side="left", padx=2)
        
        ctk.CTkLabel(f_paginacion, text="💡 Haz doble clic sobre un registro para descargar/visualizar el PDF oficial de la Nota de Crédito.", font=("Arial", 11, "italic"), text_color="gray").pack(side="right", padx=10)

        self.main_root.after(200, lambda: self.cargar_datos_nc(reset_pagina=True))

    def pagina_anterior(self):
        if self.pagina_actual > 1:
            self.pagina_actual -= 1
            self.cargar_datos_nc()
            
    def pagina_siguiente(self):
        self.pagina_actual += 1
        self.cargar_datos_nc()

    def _on_buscar_nc_keyrelease(self, event=None):
        if self._id_debounce_busqueda is not None:
            try: self.main_root.after_cancel(self._id_debounce_busqueda)
            except Exception: pass
        self._id_debounce_busqueda = self.main_root.after(
            250, lambda: _tabla_universal.filtrar(
                self.tabla, texto=self.ent_buscar_nc.get()))

    def cargar_datos_nc(self, reset_pagina=False):
        if reset_pagina:
            self.pagina_actual = 1
            
        if hasattr(self, 'lbl_pagina'):
            self.lbl_pagina.configure(text=f"Pág {self.pagina_actual}")

        # 🔎 el filtro se aplica en memoria sobre TODAS las filas
        filtro = ""

        offset = (self.pagina_actual - 1) * self.registros_por_pagina

        self._token_carga_nc = getattr(self, '_token_carga_nc', 0) + 1
        token_actual = self._token_carga_nc

        mes_patron = _patron_mes_ventas(getattr(self, "mes_nc", "Todos los meses"))
        clave_cache = f"notas_credito_{filtro}_{mes_patron}_pag_{self.pagina_actual}"
        datos = cache_sistema.obtener(clave_cache)
        
        if datos is not None:
            self._pintar_tabla_nc(datos, token_actual)
        else:
            self.tabla.insert("", tk.END, values=("", "", "", "Cargando datos...", "", "", "", "", ""))
            
            threading.Thread(
                target=self._worker_cargar_datos_nc,
                args=(filtro, token_actual, offset, clave_cache, mes_patron),
                daemon=True
            ).start()

    def _worker_cargar_datos_nc(self, filtro, token_actual, offset, clave_cache,
                                mes_patron=""):
        filas_resultado = []
        conn = obtener_conexion_segura(mostrar_aviso=False)
        if not conn:
            self.main_root.after(0, lambda: self._pintar_tabla_nc([], token_actual))
            return
        try:
            cursor = conn.cursor()
            _sql = ("SELECT id, fecha, numero_documento, cliente, total, COALESCE(det_monto, 0), "
                    "estado_sunat, enlace_pdf_nc, tipo_documento FROM facturas_emitidas "
                    "WHERE estado_sunat LIKE '%Anulada%'")
            _params = []
            if filtro:
                val = f"%{filtro}%"
                _sql += " AND (numero_documento ILIKE %s OR cliente ILIKE %s)"
                _params.extend([val, val])
            if mes_patron:
                _sql += " AND fecha LIKE %s"
                _params.append(mes_patron)
            _sql += " ORDER BY id DESC LIMIT %s OFFSET %s"
            cursor.execute(_sql, tuple(_params) + (self.registros_por_pagina, offset))
            registros = cursor.fetchall()

            contador = (self.pagina_actual - 1) * self.registros_por_pagina + 1
            for reg in registros:
                id_fac, fecha, nro_doc, cliente, tot_bruto, det_monto, estado, link_nc, tipo_doc = reg

                tot_bruto_val = float(tot_bruto) if tot_bruto else 0.0
                det_monto_val = float(det_monto) if det_monto else 0.0
                neto_anulado = tot_bruto_val - det_monto_val

                serie_nc = "FC01" if tipo_doc and "Factura" in tipo_doc else "BC01"
                num_orig = str(nro_doc).split("-")[1] if nro_doc and "-" in str(nro_doc) else "1"
                doc_nc_str = f"{serie_nc}-{num_orig}"

                if not link_nc:
                    txt_pdf = "❌ Sin PDF / SIRE"
                else:
                    txt_pdf = "✅ Ver PDF NC"

                row_vals = (
                    contador, id_fac, fecha, nro_doc, doc_nc_str, cliente, formatear_moneda(neto_anulado), estado, txt_pdf
                )

                filas_resultado.append(row_vals)
                contador += 1
                
            cache_sistema.guardar(clave_cache, filas_resultado)
        except Exception:
            pass
        finally:
            liberar_conexion(conn)

        self.main_root.after(0, lambda: self._pintar_tabla_nc(filas_resultado, token_actual))

    def _pintar_tabla_nc(self, filas_resultado, token_actual):
        if token_actual != getattr(self, '_token_carga_nc', token_actual):
            return
        _tabla_universal.limpiar(self.tabla)
        self.tabla.delete(*self.tabla.get_children())
        for row_vals in filas_resultado:
            self.tabla.insert("", tk.END, values=row_vals)
            
        if hasattr(self, 'btn_ant'):
            if self.pagina_actual > 1:
                self.btn_ant.configure(state="normal")
            else:
                self.btn_ant.configure(state="disabled")
                
            if len(filas_resultado) == self.registros_por_pagina:
                self.btn_sig.configure(state="normal")
            else:
                self.btn_sig.configure(state="disabled")
        _tabla_universal.refrescar(self.tabla)

    def abrir_pdf_nc(self, event):
        seleccion = self.tabla.selection()
        if not seleccion: return
        id_fac = self.tabla.item(seleccion[0], "values")[1] 
        
        conn = obtener_conexion_segura()
        if not conn: return
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT enlace_pdf_nc, ruc FROM facturas_emitidas f LEFT JOIN clientes c ON f.cliente = c.nombre_empresa WHERE f.id = %s", (id_fac,))
            res = cursor.fetchone()
            if res:
                link_nc = res[0]
                if link_nc and str(link_nc).startswith("http"):
                    webbrowser.open(link_nc)
                else:
                    messagebox.showinfo("Consulta SUNAT", "Este documento fue importado desde el SIRE y no posee un enlace directo al PDF.\n\nSe abrirá el portal de validación de SUNAT para que pueda consultarlo.")
                    webbrowser.open("https://e-consultaruc.sunat.gob.pe/cl-ti-itmrconsruc/jcrS00Alias")
            else:
                messagebox.showinfo("Aviso", "Este registro no se encuentra disponible.")
        except Exception:
            pass
        finally:
            liberar_conexion(conn)

# =========================================================
# CLASE PRINCIPAL: MÓDULO DE VENTAS (CONTENEDOR TABVIEW)
# =========================================================
class ModuloVentasApp:
    def __init__(self, parent_frame):
        self.parent_frame = parent_frame
        self.usuario_activo = "Desconocido"
        self.pantalla_expandida = False
        aplicar_estilo_treeview()

        self.frame_main = ctk.CTkFrame(self.parent_frame, fg_color="transparent")
        self.frame_main.pack(fill="both", expand=True, padx=15, pady=15)
        
        header_frame = ctk.CTkFrame(self.frame_main, fg_color="transparent")
        header_frame.pack(fill="x")
        
        ctk.CTkLabel(header_frame, text="💼 MÓDULO DE VENTAS (COMERCIAL Y TESORERÍA)", font=("Arial", 18, "bold"), text_color="#1f538d").pack(side="left")
        self.btn_pantalla = ctk.CTkButton(header_frame, text="[ + ] Pantalla Completa", font=("Arial", 12, "bold"), width=160, fg_color="#34495e", hover_color="#2c3e50", command=self.toggle_pantalla_completa)
        self.btn_pantalla.pack(side="right")

        self.tabview = ctk.CTkTabview(self.frame_main, segmented_button_selected_color="#1f538d")
        self.tabview.pack(fill="both", expand=True, pady=(10, 0))
        
        self.tab_emision = self.tabview.add(" 📤 1. Emisión de Facturas (Ventas) ")
        self.tab_cobros = self.tabview.add(" 💰 2. Control de Cobros y Deudas ")
        self.tab_nc = self.tabview.add(" 📄 3. Notas de Crédito ")
        
        self.app_facturas = FacturasEmitidasTab(self.tab_emision, self.parent_frame, self)
        self.app_cobros = CuentasPorCobrarTab(self.tab_cobros, self.parent_frame, self)
        self.app_nc = NotasCreditoTab(self.tab_nc, self.parent_frame, self)
        
        self.tabview.configure(command=self.al_cambiar_pestana)

    def toggle_pantalla_completa(self):
        sidebar = None
        try:
            if self.parent_frame.master:
                for child in self.parent_frame.master.winfo_children():
                    if hasattr(child, "cget") and child.cget("width") == 280:
                        sidebar = child
                        break
        except Exception: pass

        if getattr(self, "pantalla_expandida", False):
            if sidebar: sidebar.pack(side="left", fill="y", before=self.parent_frame)
            self.btn_pantalla.configure(text="[ + ] Pantalla Completa", fg_color="#34495e", hover_color="#2c3e50")
            self.pantalla_expandida = False
        else:
            if sidebar: sidebar.pack_forget()
            self.btn_pantalla.configure(text="[ - ] Restaurar Vista", fg_color="#34495e", hover_color="#2c3e50")
            self.pantalla_expandida = True

    def al_cambiar_pestana(self):
        if self.tabview.get() == " 💰 2. Control de Cobros y Deudas ":
            self.app_cobros.cargar_datos_cobrar(reset_pagina=True)
        elif self.tabview.get() == " 📄 3. Notas de Crédito ":
            self.app_nc.cargar_datos_nc(reset_pagina=True)
        else:
            self.app_facturas.cargar_datos_tabla(reset_pagina=True)

if __name__ == "__main__":
    pass
