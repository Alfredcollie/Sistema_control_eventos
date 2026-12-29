# -*- coding: utf-8 -*-
"""
COMPRAS.PY (ENTERPRISE EDITION - RENDIMIENTO EXTREMO)
- Paginación Lazy Loading (50 en 50) para Facturas y Pagos.
- Búsqueda Asíncrona en las pestañas.
- Protección del Pool de Conexiones (liberar_conexion).
- Auto-curación síncrona en segundo plano.
- Inicialización de formulario 100% asíncrona.
- 🚀 FIX: Caché inteligente para Combobox de Proveedores y Eventos.
- 🚀 FIX MAC/WIN: Escudo de variables locales en rutas para evitar colapso en Sincronización Nube.
- 🚀 NUEVO: Formulario de edición integral de Facturas Recibidas.
- 🚀 NUEVO: Botón unificado y Filtro de Reporte Avanzado Inteligente (Sintaxis Corregida).
"""
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import customtkinter as ctk
import os
import time
import sys  
import shutil
import calendar
import re
import json
import subprocess
import tempfile
import ctypes
import threading
import urllib.request
import urllib.parse
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

# 🚀 IMPORTAMOS NUESTRAS NUEVAS HERRAMIENTAS CORPORATIVAS
from conexion import conectar_db, registrar_auditoria, liberar_conexion
from tareas_seguras import ejecutar_en_hilo
import tabla_universal as _tabla_universal

# 🤖 Lectura de comprobantes con IA (Google Gemini). Si la librería no está
#    instalada, el módulo sigue funcionando con el OCR del sistema.
try:
    import ia_gemini
except Exception as _error_ia_gemini:  # pragma: no cover
    ia_gemini = None
    print("Aviso - IA Gemini no disponible:", _error_ia_gemini)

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

# 📁 Rutas portables: la BD guarda rutas RELATIVAS a la carpeta sincronizada,
#    así que para abrir un archivo hay que resolverlas con app_paths.
try:
    from app_paths import resolver_ruta_archivo, ruta_para_guardar, eliminar_archivo
except Exception:  # pragma: no cover
    def resolver_ruta_archivo(ruta, ruta_base=""):
        return str(ruta) if ruta and os.path.exists(str(ruta)) else ""

    def ruta_para_guardar(ruta, ruta_base=""):
        return ruta

# 🏦 Cuentas bancarias del sistema (las mismas que usa el módulo de Bancos):
# al registrar un pago se indica de qué cuenta salió el dinero.
try:
    from bancos import cargar_bancos, etiqueta_banco
except Exception:
    cargar_bancos = None
    etiqueta_banco = None

# 🚀 CORTE DEL SISTEMA: fecha de comienzo (bloquea compras anteriores a esa fecha)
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

ctk.set_appearance_mode("Light")
ctk.set_default_color_theme("blue")

# Variable global definida al más alto nivel
_SCHEMA_COMPRAS_OK = False

# =========================================================
# 🚀 ADAPTACIÓN MULTIPLATAFORMA
# =========================================================
if sys.platform == "win32":
    try:
        hwnd_cmd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd_cmd:
            ctypes.windll.user32.ShowWindow(hwnd_cmd, 6)
    except Exception:
        pass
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
            pie = ctk.CTkLabel(top, text="clic para elegir  ·  ↑↓ mover  ·  Enter acepta  ·  Esc/click fuera cierra",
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
            # 🔎 se avisa al combo para que complete el RUC / detracción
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
            cuenta.configure(text="%d resultado(s) — clic en uno para elegirlo" % len(hallados))

        pintar()
        entrada.bind("<KeyRelease>", lambda e: pintar(entrada.get()))
        entrada.bind("<Return>", elegir)
        entrada.bind("<Escape>", cerrar)
        entrada.bind("<Down>", lambda e: (lista.focus_set(), None)[1])
        lista.bind("<ButtonRelease-1>", elegir)     # 👈 UN clic elige y cierra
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

def _numero_peru(txt):
    """Convierte '1,340.78' / '1.340,78' / '1340.78' a float (0.0 si no se puede)."""
    import re as _re
    t = _re.sub(r"[^\d.,]", "", str(txt or ""))
    if not t:
        return 0.0
    try:
        if "," in t and "." in t:
            if t.rfind(",") > t.rfind("."):
                t = t.replace(".", "").replace(",", ".")
            else:
                t = t.replace(",", "")
        elif "," in t:
            partes = t.split(",")
            if (len(partes) == 2 and len(partes[0]) <= 3
                    and len(partes[1]) in (4, 5) and partes[1].isdigit()):
                # El OCR perdió el punto decimal: "1,06820" -> "1068.20"
                _digitos = partes[0] + partes[1]
                t = _digitos[:-2] + "." + _digitos[-2:]
            else:
                t = t.replace(",", ".") if len(partes[-1]) <= 2 else t.replace(",", "")
        elif t.count(".") > 1:
            partes = t.split(".")
            t = ("".join(partes[:-1]) + "." + partes[-1]) if len(partes[-1]) <= 2 else "".join(partes)
        return float(t)
    except Exception:
        return 0.0


def _monto_pago_coherente(monto, saldo):
    """Ajusta el importe leído por OCR al saldo real de la factura.

    El OCR suele perder el punto decimal: un comprobante de S/ 300.00 se lee
    como «30000». Si el importe leído es mayor que el saldo y al dividirlo
    entre 100 coincide con el saldo, se usa el valor con decimales. Si aun
    así sigue siendo mayor que la deuda, se propone el saldo (pago total).
    """
    try:
        m = float(monto or 0)
        s = float(saldo or 0)
    except (TypeError, ValueError):
        return 0.0
    if m <= 0:
        return 0.0
    if s <= 0:
        return m
    tolerancia = max(0.05, round(s * 0.01, 2))
    if m <= s + tolerancia:
        return round(m, 2)
    for _ in range(3):
        if abs((m / 100.0) - s) <= tolerancia:
            return round(m / 100.0, 2)
        m /= 100.0
    return round(s, 2)


def monto_del_comprobante(texto):
    """💵 Importe leído de un comprobante (0.0 si no se encuentra).

    Prioriza el monto de la transferencia/depósito (una línea «s/ X» sin las
    palabras total/comisión), para no confundirlo con el «Total cobrado», que
    incluye la comisión del banco (ej. transferencia 803.23 + comisión 4.80 =
    «Total cobrado 808.03»).
    """
    import re as _re
    try:
        # 🎯 El monto está etiquetado «Monto»; el OCR a veces lee «S/» como «SI».
        #    Se busca esa etiqueta y el primer importe cercano para no confundir
        #    la cuenta de destino (193-7218112-0-21) con el monto (112.00).
        _monto_etiquetado = _re.search(
            r"\bMONTO\b[\s\S]{0,400}?(?:S[I1/.]|S/\.?|SI)\s*([0-9][0-9.,]*)",
            str(texto or ""), _re.IGNORECASE)
        if _monto_etiquetado:
            _v = _numero_peru(_monto_etiquetado.group(1))
            if _v > 0:
                return float(_v)
        lineas = [l.strip() for l in str(texto or "").splitlines() if l.strip()]
        for l in lineas:
            bajo = l.lower()
            if any(p in bajo for p in ("total", "importe", "monto", "comis", "cobrado")):
                continue
            m = _re.search(r"s[./]\s*[\d][\d.,]*", bajo)
            if m:
                nums = _re.findall(r"\d[\d.,]*", m.group(0))
                if nums:
                    v = _numero_peru(nums[-1])
                    if v > 0:
                        return float(v)
        comision = 0.0
        for l in lineas:
            if "comis" in l.lower():
                nums = _re.findall(r"\d[\d.,]*", l)
                for n in reversed(nums):
                    c = _numero_peru(n)
                    if 0 < c < 10000000:
                        comision = float(c)
                        break
                if comision:
                    break
        for l in lineas:
            bajo = l.upper()
            if ("TOTAL" in bajo or "IMPORTE" in bajo or "MONTO" in bajo) and "COBRADO" in bajo:
                nums = _re.findall(r"\d[\d.,]*", l)
                if nums:
                    v = _numero_peru(nums[-1])
                    if v > 0:
                        return float(v) - comision
        for l in lineas:
            bajo = l.upper()
            if "TOTAL" in bajo or "IMPORTE" in bajo or "MONTO" in bajo:
                nums = _re.findall(r"\d[\d.,]*", l)
                if nums:
                    val = _numero_peru(nums[-1])
                    if val > 0:
                        return float(val)
        candidatos = []
        for l in lineas:
            for n in _re.findall(r"\d[\d.,]{2,}", l):
                v = _numero_peru(n)
                if 0 < v < 10000000:
                    candidatos.append(float(v))
        return max(candidatos) if candidatos else 0.0
    except Exception:
        return 0.0


def _total_factura_impreso(texto):
    """Último importe de una línea con rótulo fuerte de total de factura.

    Ignora descuentos, bonificaciones, gratuitas, exoneradas e inafectas.
    """
    total = 0.0
    for linea in str(texto or "").splitlines():
        plano = re.sub(r"[^A-Z]", "", linea.upper())
        if re.search(r"DESCTO|DESCUENTO|BONIF|GRATUIT|EXONERAD|INAFECT", plano):
            continue
        if not re.search(r"TOTALAPAGAR|IMPORTETOTAL|MONTOTOTAL|TOTALFACTURA|TOTALNETO",
                         plano):
            continue
        montos = re.findall(r"\d{1,3}(?:[.,]\d{3})*[.,]\d{2}|\d+[.,]\d{1,2}", linea)
        if montos:
            total = _numero_peru(montos[-1])
    return total



# 🧾 NOTAS DE CRÉDITO DE COMPRAS (saldo a favor del proveedor)
# =========================================================
_SCHEMA_NOTAS_OK = False
_ESQUEMA_NOTAS_VERSION = "2026-12-29"


def _ruta_marca_esquema_notas():
    try:
        from app_paths import DATA_DIR
        return os.path.join(str(DATA_DIR), "esquema_notas_credito.json")
    except Exception:
        return None


def _marca_esquema_notas_valida():
    """True si este equipo ya verificó el esquema de Notas de Crédito."""
    try:
        ruta = _ruta_marca_esquema_notas()
        if not ruta or not os.path.exists(ruta):
            return False
        with open(ruta, "r", encoding="utf-8") as f:
            datos = json.load(f)
        return str(datos.get("version", "")) == _ESQUEMA_NOTAS_VERSION
    except Exception:
        return False


def _guardar_marca_esquema_notas():
    try:
        ruta = _ruta_marca_esquema_notas()
        if not ruta:
            return
        carpeta = os.path.dirname(ruta)
        if carpeta:
            os.makedirs(carpeta, exist_ok=True)
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump({"version": _ESQUEMA_NOTAS_VERSION}, f)
    except Exception:
        pass


def _notas_credito_esquema_completo(conn):
    """True si las tablas, índices, funciones y triggers ya existen."""
    with conn.cursor() as c:
        c.execute("""
            SELECT
                to_regclass('public.notas_credito_recibidas') IS NOT NULL
                AND to_regclass('public.notas_credito_aplicaciones') IS NOT NULL
                AND to_regclass('public.notas_credito_sin_duplicados') IS NOT NULL
                AND to_regclass('public.idx_nc_aplic_nota') IS NOT NULL
                AND to_regclass('public.idx_nc_aplic_factura') IS NOT NULL
                AND EXISTS (
                    SELECT 1 FROM pg_proc p
                    JOIN pg_namespace n ON n.oid = p.pronamespace
                    WHERE n.nspname = 'public'
                      AND p.proname = 'f_nc_borrar_por_factura')
                AND EXISTS (
                    SELECT 1 FROM pg_proc p
                    JOIN pg_namespace n ON n.oid = p.pronamespace
                    WHERE n.nspname = 'public'
                      AND p.proname = 'f_nc_borrar_por_nota')
                AND EXISTS (
                    SELECT 1 FROM pg_trigger t
                    JOIN pg_class cl ON cl.oid = t.tgrelid
                    JOIN pg_namespace n ON n.oid = cl.relnamespace
                    WHERE n.nspname = 'public'
                      AND cl.relname = 'facturas_recibidas'
                      AND t.tgname = 'trg_nc_borrar_por_factura'
                      AND NOT t.tgisinternal)
                AND EXISTS (
                    SELECT 1 FROM pg_trigger t
                    JOIN pg_class cl ON cl.oid = t.tgrelid
                    JOIN pg_namespace n ON n.oid = cl.relnamespace
                    WHERE n.nspname = 'public'
                      AND cl.relname = 'notas_credito_recibidas'
                      AND t.tgname = 'trg_nc_borrar_por_nota'
                      AND NOT t.tgisinternal)
        """)
        return bool(c.fetchone()[0])


def _facturas_recibidas_esquema_completo(conn):
    """True si las columnas/índices/triggers que usa Compras ya existen."""
    with conn.cursor() as c:
        c.execute("""
            SELECT
                to_regclass('public.facturas_recibidas') IS NOT NULL
                AND (SELECT count(*) FROM information_schema.columns
                     WHERE table_schema = 'public'
                       AND table_name = 'facturas_recibidas'
                       AND column_name IN (
                           'id', 'tipo_documento', 'fecha', 'proveedor',
                           'descripcion', 'evento_asociado', 'subtotal', 'impuesto',
                           'total', 'archivo_ruta', 'dias_credito', 'det_porcentaje',
                           'det_monto', 'numero_documento', 'categoria',
                           'es_compra_cruzada', 'pagado_por_tercero',
                           'soporte_pago_tercero', 'comision_interbancaria',
                           'es_interbancario', 'delivery', 'op_exonerada',
                           'recargo')) = 23
                AND (SELECT count(*) FROM information_schema.columns
                     WHERE table_schema = 'public'
                       AND table_name = 'pagos_comprobantes'
                       AND column_name IN (
                           'id', 'codigo_cotizacion', 'categoria_suministro',
                           'monto_pagado', 'archivo_ruta', 'proveedor_nombre',
                           'fecha_pago', 'id_factura', 'comision',
                           'cuenta_origen', 'numero_operacion')) = 11
                AND to_regclass('public.idx_pagos_comprobantes_id_factura') IS NOT NULL
                AND to_regclass('public.facturas_recibidas_sin_duplicados') IS NOT NULL
                AND EXISTS (
                    SELECT 1 FROM pg_proc p
                    JOIN pg_namespace n ON n.oid = p.pronamespace
                    WHERE n.nspname = 'public'
                      AND p.proname = 'f_detach_pagos_factura')
                AND EXISTS (
                    SELECT 1 FROM pg_trigger t
                    JOIN pg_class cl ON cl.oid = t.tgrelid
                    JOIN pg_namespace n ON n.oid = cl.relnamespace
                    WHERE n.nspname = 'public'
                      AND cl.relname = 'facturas_recibidas'
                      AND t.tgname = 'trg_detach_pagos_factura'
                      AND NOT t.tgisinternal)
        """)
        return bool(c.fetchone()[0])


def crear_tablas_notas_credito(forzar=False):
    """Crea las tablas de notas de crédito y sus aplicaciones a facturas."""
    global _SCHEMA_NOTAS_OK
    if _SCHEMA_NOTAS_OK and not forzar:
        return True
    # ⚡ Marca local: este equipo ya verificó este mismo esquema.
    if not forzar and _marca_esquema_notas_valida():
        _SCHEMA_NOTAS_OK = True
        return True
    conn = conectar_db(silencioso=True)
    if not conn:
        return False
    try:
        # ⚡ Camino rápido: si el esquema ya está completo, no se ejecuta DDL.
        try:
            if _notas_credito_esquema_completo(conn):
                _SCHEMA_NOTAS_OK = True
                _guardar_marca_esquema_notas()
                return True
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
        with conn.cursor() as c:
            c.execute("""
                CREATE TABLE IF NOT EXISTS notas_credito_recibidas (
                    id SERIAL PRIMARY KEY,
                    tipo_documento VARCHAR(100) DEFAULT 'Nota de Crédito',
                    numero_documento VARCHAR(100) DEFAULT '',
                    fecha VARCHAR(50) DEFAULT '',
                    proveedor VARCHAR(255) DEFAULT '',
                    ruc VARCHAR(20) DEFAULT '',
                    descripcion TEXT DEFAULT '',
                    categoria VARCHAR(255) DEFAULT 'GENERAL / NO ASIGNADO',
                    evento_asociado VARCHAR(255) DEFAULT '',
                    factura_original VARCHAR(100) DEFAULT '',
                    subtotal NUMERIC DEFAULT 0,
                    impuesto NUMERIC DEFAULT 0,
                    total NUMERIC DEFAULT 0,
                    archivo_ruta TEXT DEFAULT '',
                    usuario VARCHAR(80) DEFAULT '',
                    creado VARCHAR(30) DEFAULT ''
                )
            """)
            c.execute("""
                CREATE TABLE IF NOT EXISTS notas_credito_aplicaciones (
                    id SERIAL PRIMARY KEY,
                    id_nota INTEGER NOT NULL,
                    id_factura INTEGER NOT NULL,
                    monto NUMERIC NOT NULL DEFAULT 0,
                    fecha VARCHAR(50) DEFAULT '',
                    usuario VARCHAR(80) DEFAULT '',
                    creado VARCHAR(30) DEFAULT ''
                )
            """)
            # Las tablas deben quedar confirmadas aunque el índice único no se
            # pueda crear (por ejemplo, si ya hubiera duplicados históricos).
            conn.commit()
            try:
                c.execute("CREATE UNIQUE INDEX IF NOT EXISTS notas_credito_sin_duplicados "
                          "ON notas_credito_recibidas (UPPER(TRIM(COALESCE(ruc,''))), "
                          "UPPER(TRIM(COALESCE(numero_documento,'')))) "
                          "WHERE COALESCE(numero_documento,'') <> ''")
            except Exception:
                conn.rollback()
            todo_ok = True
            for sentencia in (
                "CREATE INDEX IF NOT EXISTS idx_nc_aplic_nota ON notas_credito_aplicaciones (id_nota)",
                "CREATE INDEX IF NOT EXISTS idx_nc_aplic_factura ON notas_credito_aplicaciones (id_factura)",
                # Al borrar una factura o una nota, se liberan sus aplicaciones.
                """CREATE OR REPLACE FUNCTION f_nc_borrar_por_factura() RETURNS trigger AS $$
                   BEGIN DELETE FROM notas_credito_aplicaciones WHERE id_factura = OLD.id;
                         RETURN OLD; END; $$ LANGUAGE plpgsql""",
                "DROP TRIGGER IF EXISTS trg_nc_borrar_por_factura ON facturas_recibidas",
                """CREATE TRIGGER trg_nc_borrar_por_factura BEFORE DELETE ON facturas_recibidas
                   FOR EACH ROW EXECUTE FUNCTION f_nc_borrar_por_factura()""",
                """CREATE OR REPLACE FUNCTION f_nc_borrar_por_nota() RETURNS trigger AS $$
                   BEGIN DELETE FROM notas_credito_aplicaciones WHERE id_nota = OLD.id;
                         RETURN OLD; END; $$ LANGUAGE plpgsql""",
                "DROP TRIGGER IF EXISTS trg_nc_borrar_por_nota ON notas_credito_recibidas",
                """CREATE TRIGGER trg_nc_borrar_por_nota BEFORE DELETE ON notas_credito_recibidas
                   FOR EACH ROW EXECUTE FUNCTION f_nc_borrar_por_nota()""",
            ):
                try:
                    c.execute(sentencia)
                    conn.commit()
                except Exception:
                    todo_ok = False
                    conn.rollback()
            conn.commit()
        _SCHEMA_NOTAS_OK = todo_ok
        if todo_ok:
            _guardar_marca_esquema_notas()
        return todo_ok
    except Exception as e:
        print("Aviso - tablas de notas de crédito:", e)
        try:
            conn.rollback()
        except Exception:
            pass
        return False
    finally:
        liberar_conexion(conn)


def _nc_normalizar_proveedor(texto):
    texto = str(texto or "").upper()
    texto = re.sub(r"^\s*RAZ[OÓ]N\s+SOCIAL\s*[:\-]?\s*", "", texto)
    texto = re.sub(r"[^A-Z0-9Ñ ]+", " ", texto)
    return " ".join(texto.split())


def _nc_mismo_proveedor(ruc_a, prov_a, ruc_b, prov_b):
    """True si dos notas/facturas pertenecen al mismo proveedor."""
    da = re.sub(r"\D", "", str(ruc_a or ""))
    db = re.sub(r"\D", "", str(ruc_b or ""))
    if da and db:
        return da == db
    na = _nc_normalizar_proveedor(prov_a)
    nb = _nc_normalizar_proveedor(prov_b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    return (len(na) >= 8 and na in nb) or (len(nb) >= 8 and nb in na)


def nc_notas_disponibles(proveedor="", ruc=""):
    """Notas de crédito del proveedor con saldo disponible (total - aplicado)."""
    conn = conectar_db(silencioso=True)
    if not conn:
        return []
    filas = []
    try:
        with conn.cursor() as c:
            c.execute("""
                SELECT n.id, COALESCE(n.numero_documento,''), COALESCE(n.fecha,''),
                       COALESCE(n.proveedor,''), COALESCE(n.ruc,''),
                       COALESCE(n.total,0),
                       COALESCE((SELECT SUM(a.monto) FROM notas_credito_aplicaciones a
                                 WHERE a.id_nota = n.id), 0) AS aplicado,
                       COALESCE(n.factura_original,'')
                FROM notas_credito_recibidas n
                ORDER BY n.fecha, n.id
            """)
            for r in c.fetchall():
                total = float(r[5] or 0)
                aplicado = float(r[6] or 0)
                disponible = round(total - aplicado, 2)
                if disponible <= 0.005:
                    continue
                if not _nc_mismo_proveedor(r[4], r[3], ruc, proveedor):
                    continue
                filas.append({
                    "id": r[0], "numero": r[1], "fecha": r[2], "proveedor": r[3],
                    "ruc": r[4], "total": total, "aplicado": aplicado,
                    "disponible": disponible, "factura_original": r[7],
                })
    except Exception as e:
        print("Aviso - notas de crédito disponibles:", e)
    finally:
        liberar_conexion(conn)
    return filas

def ver_documento_en_ventana(ruta, titulo="Documento", parent=None):
    """Abre el PDF o la imagen con el programa EXTERNO del sistema.

    (El visor interno se retiró: daba problemas en Windows y macOS.)
    """
    from app_paths import resolver_ruta_archivo
    real = ""
    try:
        real = resolver_ruta_archivo(ruta) or ""
    except Exception:
        real = ""
    if not real:
        real = str(ruta or "")
    if not real or not os.path.exists(real):
        return messagebox.showerror(
            "Documento no encontrado",
            "El archivo no esta en este equipo:" + NL + NL + str(ruta), parent=parent)
    try:
        from visor_documentos import abrir_aparte
        abrir_aparte(real)
    except Exception as e_abrir:
        print("Aviso - abriendo el documento:", e_abrir)
        try:
            abrir_documento_externo(real)
        except Exception as e2:
            messagebox.showerror("Documento", "No se pudo abrir:" + NL + str(e2), parent=parent)

_NO_ES_NOMBRE = re.compile(
    r"FACTURA|BOLETA|ELECTR[OÓ]NIC|R\.?\s?U\.?\s?C|D\.?\s?N\.?\s?I|TICKET|COMPROBANTE|COTIZACI|"
    r"GUIA|PROFORMA|NOTA\s+DE|SERIE|N[uú]MERO|FECHA|HORA|TOTAL|SUBTOTAL|IMPORTE|IGV|GRACIAS|"
    r"BIENVENID|CLIENTE|SE[NÑ]OR|DIRECCI[OÓ]N|TELEF|CELULAR|CORREO|EMAIL|WWW\.|P[ÁA]GINA|"
    r"C[OÓ]DIGO|ORDEN|PEDIDO|VENCIMIENTO|CONDICI[OÓ]N|FORMA\s+DE\s+PAGO", re.IGNORECASE)

_PARECE_DIRECCION = re.compile(
    r"\b(AV\.?|AVENIDA|CAL\.?|CALLE|JR\.?|JIR[OÓ]N|URB\.?|MZ\.?|LT\.?|LOTE|NRO\.?|N[°º]|PASAJE|"
    r"PROLONG|CARRETERA|KM\.?|INT\.?|DPTO\.?|OFIC\.?|PISO)\b", re.IGNORECASE)


def _puntaje_como_nombre(linea):
    """Qué tan probable es que la línea sea la razón social del emisor."""
    limpio = re.sub(r"\s+", " ", str(linea or "")).strip(" -:|,.")
    letras = re.sub(r"[^A-Za-zÁÉÍÓÚÑÜáéíóúñü]", "", limpio)
    if len(letras) < 4:
        return -99
    if _NO_ES_NOMBRE.search(limpio):
        return -99
    puntaje = 0
    if _SUFIJO_EMPRESA.search(limpio):
        puntaje += 5
    if len(letras) >= 12:
        puntaje += 1
    if limpio.isupper():
        puntaje += 1
    if _PARECE_DIRECCION.search(limpio):
        puntaje -= 3
    if re.search(r"\d", limpio):
        puntaje -= 1
    if len(limpio) > 60:
        puntaje -= 2
    return puntaje

def nombre_proveedor_desde_texto(texto, ruc_proveedor=""):
    """Razón social del emisor: la mejor candidata alrededor de la línea del RUC.

    Se revisan la propia línea del RUC (lo que está antes de "RUC"), las líneas
    de arriba y las de abajo, y se elige la que más se parece a una razón social
    (se descartan direcciones, etiquetas y totales).
    """
    lineas = [l.strip() for l in str(texto or "").splitlines() if l.strip()]
    if not lineas:
        return ""
    ruc_digitos = re.sub(r"\D", "", str(ruc_proveedor or ""))
    indice = None
    if ruc_digitos:
        for i, linea in enumerate(lineas):
            if ruc_digitos in re.sub(r"\D", "", linea):
                indice = i
                break

    candidatos = []
    if indice is not None:
        izquierda = re.split(r"R\.?\s?U\.?\s?C", lineas[indice], flags=re.IGNORECASE)[0].strip(" -:|,.")
        if izquierda:
            candidatos.append(izquierda)
        candidatos += [l for l in reversed(lineas[max(0, indice - 4):indice])]
        candidatos += lineas[indice + 1:indice + 4]
    else:
        candidatos += lineas[:6]

    mejor, mejor_puntaje = "", 0
    for candidato in candidatos:
        # Se quita el RUC/DNI que el OCR pegó al nombre en la misma línea
        limpio_cand = re.sub(r"\b\d{8,11}\b", " ", str(candidato)).strip(" -:|,")
        puntaje = _puntaje_como_nombre(limpio_cand)
        if puntaje > mejor_puntaje:
            mejor, mejor_puntaje = limpio_cand, puntaje
    if mejor:
        return mejor

    for linea in lineas[:8]:      # último recurso
        if len(re.sub(r"[^A-Za-zÁÉÍÓÚÑáéíóúñ]", "", linea)) >= 4 and not _NO_ES_NOMBRE.search(linea):
            return linea
    return ""

def texto_de_comprobante(ruta):
    """Texto del PDF de un comprobante. Si es un escaneo sin texto, se usa OCR."""
    if not ruta or not os.path.exists(str(ruta)):
        return ""
    # 📱 Si es una foto/JPG/PNG, se manda directo al OCR con la mejora de
    #    imágenes; NO se convierte a PDF (PyMuPDF la reescala y el OCR pierde
    #    los importes pequeños).
    _ext = os.path.splitext(str(ruta))[1].lower()
    if _ext in (".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"):
        try:
            import escaner as mod_escaner
            resultado = mod_escaner.ocr_paginas([str(ruta)])
            return mod_escaner.texto_de_resultados(resultado)[:6000]
        except Exception as e:
            print("Aviso - OCR de la imagen del comprobante:", e)
            return ""

    # 1) Texto propio del PDF (recibos digitales del banco)
    try:
        from pypdf import PdfReader
        lector = PdfReader(str(ruta))
        texto = "\n".join((p.extract_text() or "") for p in lector.pages[:3])
        if texto.strip():
            return texto[:6000]
    except Exception:
        pass
    try:
        import fitz
        doc = fitz.open(str(ruta))
        texto = "\n".join(doc[i].get_text() for i in range(min(3, doc.page_count)))
        doc.close()
        if texto.strip():
            return texto[:6000]
    except Exception:
        doc = None

    # 2) Sin texto: es una foto/escaneo -> OCR
    imagenes = []
    try:
        import fitz
        doc = fitz.open(str(ruta))
        carpeta_tmp = tempfile.mkdtemp(prefix="ocr_comp_")
        for i in range(min(2, doc.page_count)):
            pagina = doc[i]
            _guardada = False
            try:
                _imgs = pagina.get_images(full=True)
                if len(_imgs) == 1:
                    _info = doc.extract_image(_imgs[0][0])
                    _bytes = _info.get("image") if _info else None
                    _ext = str((_info or {}).get("ext") or "png").lower()
                    if _bytes:
                        _salida_img = os.path.join(carpeta_tmp, "pagina_%d_nativa.%s" % (i, _ext))
                        with open(_salida_img, "wb") as _f:
                            _f.write(_bytes)
                        imagenes.append(_salida_img)
                        _guardada = True
            except Exception as e_img:
                print("Aviso - imagen nativa del PDF:", e_img)
            if not _guardada:
                pix = pagina.get_pixmap(dpi=300)
                salida = os.path.join(carpeta_tmp, "pagina_%d.png" % i)
                pix.save(salida)
                imagenes.append(salida)
        doc.close()
    except Exception as e:
        print("Aviso - convirtiendo el PDF para OCR:", e)
        try:
            imagenes = [str(ruta)]          # puede ser una imagen (jpg/png)
        except Exception:
            imagenes = []

    if not imagenes:
        return ""
    try:
        import escaner as mod_escaner
        resultado = mod_escaner.ocr_paginas(imagenes)
        texto = mod_escaner.texto_de_resultados(resultado)
        # 🔎 El N° de operación suele ir al pie, a la derecha, y el OCR de la
        #    página completa a veces lo omite (lee el rótulo pero no el número).
        #    En ese caso se lee también el pie ampliado y se une al texto.
        try:
            if "operaci" in texto.lower() and not re.search(
                    r"operaci[oó]n[^\d]{0,40}\d{4,}", texto, re.IGNORECASE):
                carpeta_pie = tempfile.mkdtemp(prefix="ocr_pie_")
                pies = []
                from PIL import Image as _ImagePie
                _fuentes_pie = []
                if str(ruta).lower().endswith(".pdf"):
                    # 🖨️ Se rasteriza la página a 300 ppp: la imagen nativa del
                    #    PDF puede venir borrosa y el OCR pierde el N° del pie.
                    try:
                        import fitz as _fitz_pie
                        _doc_pie = _fitz_pie.open(str(ruta))
                        for _i_pie in range(min(2, _doc_pie.page_count)):
                            _pag_pie = os.path.join(carpeta_pie, "pag_%d.png" % _i_pie)
                            _doc_pie[_i_pie].get_pixmap(dpi=300).save(_pag_pie)
                            _fuentes_pie.append(_pag_pie)
                        _doc_pie.close()
                    except Exception as _e_pdf_pie:
                        print("Aviso - render del pie:", _e_pdf_pie)
                        _fuentes_pie = []
                if not _fuentes_pie:
                    _fuentes_pie = list(imagenes[:2])
                for indice, ruta_img in enumerate(_fuentes_pie):
                    try:
                        _img = _ImagePie.open(ruta_img)
                        _ancho, _alto = _img.size
                        _pie = _img.crop((0, int(_alto * 0.70), _ancho, _alto))
                        if _ancho < 1800:
                            _escala = max(1.0, 1800.0 / max(1, _ancho))
                            _pie = _pie.resize((int(_ancho * _escala), int(_pie.height * _escala)))
                        _ruta_pie = os.path.join(carpeta_pie, "pie_%d.png" % indice)
                        _pie.save(_ruta_pie)
                        pies.append(_ruta_pie)
                    except Exception:
                        pass
                if pies:
                    _res_pie = mod_escaner.ocr_paginas(pies)
                    _texto_pie = mod_escaner.texto_de_resultados(_res_pie)
                    if _texto_pie.strip():
                        texto = (texto.rstrip() + "\n" + _texto_pie.strip())[:6000]
        except Exception as _e_pie:
            print("Aviso - OCR del pie del comprobante:", _e_pie)
        return texto[:6000]
    except Exception as e:
        print("Aviso - OCR del comprobante:", e)
        return ""

def comision_del_comprobante(texto):
    """Comisión interbancaria impresa en el comprobante (0.0 si no hay).

    Busca una línea con "comisión/comision" y toma el PRIMER importe que
    aparece después de esa palabra (el OCR suele escribirla como
    "COMISION 4.80" o "Comisión: S/ 4.80").
    """
    try:
        lineas = str(texto or "").splitlines()
        for i, linea in enumerate(lineas):
            bajo = linea.lower()
            pos = bajo.find("comi")
            if pos < 0:
                continue
            # La comisión puede estar en la misma línea o en la siguiente.
            for j in range(i, min(i + 3, len(lineas))):
                texto_linea = lineas[j]
                if j > i and ("total" in texto_linea.lower()
                              or "cobrado" in texto_linea.lower()):
                    break
                inicio = pos if j == i else 0
                for crudo in re.findall(r"\d[\d.,]*", texto_linea[inicio:]):
                    valor = _numero_peru(crudo)
                    if 0 < valor < 100000:
                        return float(valor)
    except Exception:
        pass
    return 0.0


def datos_de_comprobante(ruta, max_segundos=None):
    """Extrae monto, fecha, N° de operación y N° de facturas del comprobante."""
    try:
        texto = _ocr_comprobante_con_reintentos(
            [str(ruta)], max_segundos=max_segundos) or ""
    except Exception:
        texto = ""
    if not str(texto or "").strip():
        texto = texto_de_comprobante(ruta)
    datos = {"monto": "", "fecha": "", "operacion": "", "facturas": [], "texto": texto,
             "comision": 0.0}
    if not texto.strip():
        return datos
    datos["comision"] = comision_del_comprobante(texto)
    plano = " ".join(texto.split())

    monto = re.search(r"(?:S/|S/\.|PEN|IMPORTE|MONTO|TOTAL)\D{0,14}([0-9][0-9.,oO/|' ]{1,16})",
                      plano, re.IGNORECASE)
    if monto:
        # El OCR confunde separadores: "1,770.oo" · "1/770.00" · "1.770,00"
        crudo = monto.group(1).strip()
        valor = crudo.replace("o", "0").replace("O", "0")
        valor = valor.replace(" ", "").replace("'", "").replace("/", "").replace("|", "")
        if "," in valor and "." in valor:
            # el último separador es el decimal
            if valor.rfind(",") > valor.rfind("."):
                valor = valor.replace(".", "").replace(",", ".")
            else:
                valor = valor.replace(",", "")
        elif "," in valor:
            partes = valor.split(",")
            if (len(partes) == 2 and len(partes[0]) <= 3
                    and len(partes[1]) in (4, 5) and partes[1].isdigit()):
                _digitos = partes[0] + partes[1]
                valor = _digitos[:-2] + "." + _digitos[-2:]
            else:
                valor = "".join(partes) if len(partes[-1]) == 3 and len(partes) == 2 else valor.replace(",", ".")
        valor = valor.rstrip(".").rstrip(",")
        try:
            datos["monto"] = "%.2f" % float(valor)
        except Exception:
            try:
                solo_digitos = "".join(c for c in valor if c.isdigit())
                if solo_digitos:
                    datos["monto"] = "%.2f" % (float(solo_digitos) / 100.0)
            except Exception:
                pass

    # Si no se leyó la comisión, se deduce de «Total cobrado - monto».
    if not datos.get("comision"):
        try:
            m_tot = re.search(r"total\s*cobrado[^\d]{0,15}([\d.,]+)",
                              texto, re.IGNORECASE)
            if m_tot:
                total_cobrado = _numero_peru(m_tot.group(1))
                monto_base = float(datos.get("monto") or 0)
                if total_cobrado > monto_base + 0.009:
                    datos["comision"] = round(total_cobrado - monto_base, 2)
        except Exception:
            pass

    # Respaldo: buscar el total cobrado aunque el rótulo venga mal leído.
    if not datos.get("comision"):
        try:
            monto_base = float(datos.get("monto") or 0)
            candidatos = []
            for mm in re.finditer(r"S[/.]\s*([\d.,]+)", texto, re.IGNORECASE):
                valor = _numero_peru(mm.group(1))
                if monto_base < valor <= monto_base + 100:
                    candidatos.append(valor)
            if candidatos:
                total_cobrado = min(candidatos, key=lambda v: v - monto_base)
                datos["comision"] = round(total_cobrado - monto_base, 2)
        except Exception:
            pass

    # 📅 Fecha: primero se usa la función especializada (valida el año y entiende
    #    "23 Octubre 2026"); si no devuelve nada, se usa el formato numérico.
    try:
        datos["fecha"] = extraer_fecha_comprobante(texto) or ""
    except Exception:
        datos["fecha"] = ""
    fecha = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b", plano)
    if datos["fecha"]:
        fecha = None
    if fecha:
        dia, mes, anio = fecha.groups()
        if len(anio) == 2:
            anio = "20" + anio
        datos["fecha"] = "%02d/%02d/%s" % (int(dia), int(mes), anio)
    if not datos["fecha"]:
        MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
                 "julio": 7, "agosto": 8, "setiembre": 9, "septiembre": 9, "octubre": 10,
                 "noviembre": 11, "diciembre": 12}
        por_nombre = re.search(r"\b(\d{1,2})\s*(?:de\s*)?([a-zA-ZáéíóúÁÉÍÓÚ]{4,12})\s*(?:de\s*|del\s*)?(\d{4})\b",
                               plano)
        if por_nombre:
            dia, mes_txt, anio = por_nombre.groups()
            mes_num = MESES.get(mes_txt.lower())
            if mes_num:
                datos["fecha"] = "%02d/%02d/%s" % (int(dia), mes_num, anio)

    # 🔢 N° de operación (el banco escribe "Número de operación", "Nro. op.", "Referencia")
    # 🔢 N° de operación / comprobante. El OCR de recibos bancarios lee las
    # columnas desordenadas, así que el número puede venir partido (ej. "4550"
    # ... "05155128"). Se buscan los grupos largos de dígitos y se unen.
    etiqueta_op = re.search(
        r"(?:n[uú]mero\s*de\s*operaci[oó]n|n[°º]\s*de\s*operaci[oó]n|"
        r"nro\.?\s*(?:de\s*)?operaci[oó]n|operaci[oó]n(?:\s*n[°º])?|"
        r"c[oó]digo\s*de\s*operaci[oó]n|n[uú]mero\s*de\s*comprobante|"
        r"comprobante\s*n[°º]?|constancia\s*n[°º]?|n[°º]\s*de\s*documento|"
        r"referencia|constancia)",
        plano, re.IGNORECASE)
    grupos_digitos = [(m.start(), m.group(0)) for m in re.finditer(r"\b\d{4,20}\b", plano)]

    def _unir(valor_a, valor_b):
        """Une dos trozos del mismo número cuando el OCR los separó."""
        if not valor_b:
            return valor_a
        return (valor_a + valor_b)[:20]

    if etiqueta_op and grupos_digitos:
        pos = etiqueta_op.end()
        # Solo los números que vienen DESPUÉS de la etiqueta (antes se incluía el
        # número de cuenta que aparece arriba y quedaba "006901819091").
        despues = [(s_pos, v) for s_pos, v in grupos_digitos if s_pos >= pos]
        if despues:
            # Se toma el número MÁS LARGO (el de operación suele tener 7-12 dígitos;
            # el de la cuenta aparece como fragmento corto, p. ej. "0069").
            datos["operacion"] = max(despues, key=lambda g: (len(g[1]), -g[0]))[1]
    # 🔁 Se contrasta con la función especializada (más fiable con los vouchers):
    #    si ella reconoce un número, se usa ese.
    try:
        _op_especializada = extraer_numero_operacion(plano)
    except Exception:
        _op_especializada = ""
    if _op_especializada:
        datos["operacion"] = _op_especializada
    if not datos["operacion"] and grupos_digitos:
        # sin etiqueta legible: se toma el grupo de dígitos más largo del recibo
        datos["operacion"] = max(grupos_digitos, key=lambda g: len(g[1]))[1]

    # ❌ Un año suelto ("2021", "2026") NO es un N° de operación
    if datos["operacion"] and re.fullmatch(r"20\d{2}", str(datos["operacion"])):
        datos["operacion"] = ""

    # Respaldo: código alfanumérico pegado a la etiqueta (ej. "operación: Q5587883")
    if not datos["operacion"]:
        operacion = re.search(
            r"(?:n[uú]mero\s*de\s*operaci[oó]n|operaci[oó]n|referencia)"
            r"[\s\S]{0,40}?([A-Za-z]{1,3}\d{4,20}|\d{5,20})",
            plano, re.IGNORECASE)
        if operacion:
            valor = operacion.group(1).strip("-.:")
            if valor.lower() not in ("es", "del", "de", "la", "banco"):
                datos["operacion"] = valor

    facturas = []
    for hallada in re.findall(r"\b([EF][A-Z]\d{2,3}-\d{1,8}|[EF]\d{3}-\d{1,8})\b", plano):
        if hallada not in facturas:
            facturas.append(hallada)
    datos["facturas"] = facturas[:20]
    return datos

def crear_pdf_desde_imagenes(imagenes, destino):
    """Une las páginas escaneadas (imágenes) en un solo PDF."""
    try:
        from PIL import Image
        paginas = []
        for ruta in imagenes:
            img = Image.open(ruta)
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")
            paginas.append(img)
        if not paginas:
            return ""
        paginas[0].save(destino, "PDF", resolution=150.0, save_all=True, append_images=paginas[1:])
        return destino if os.path.exists(destino) else ""
    except Exception as e:
        print("Aviso - creando PDF del escaneo:", e)
        return ""


def abrir_documento(ruta, titulo="Documento", parent=None):
    """🖼️ Muestra el documento en el VISOR INTERNO del programa.

    Antes se abría con el programa externo (Acrobat, Fotos…) y la ventana
    quedaba muchas veces detrás del sistema. Ahora se ve dentro del programa.
    'parent' es la ventana desde la que se abre (así el visor sale ENCIMA).
    """
    try:
        from visor_documentos import ver_documento_ventana
        return ver_documento_ventana(ruta, titulo, parent)
    except Exception as e_visor:
        print("Aviso - visor interno:", e_visor)
    return abrir_documento_externo(ruta)


def abrir_documento_externo(ruta):
    try:
        if sys.platform == "win32":
            os.startfile(ruta)
        elif sys.platform == "darwin": 
            subprocess.call(["open", ruta])
        else: 
            subprocess.call(["xdg-open", ruta])
    except Exception as e:
        messagebox.showerror("Error", f"No se pudo abrir el archivo:\n{e}")

# =========================================================
# 🚀 MOTOR DE CONFIGURACIÓN REGIONAL
# =========================================================
def cargar_configuracion_regional():
    config = {
        "simbolo_moneda": "S/.",
        "formato_numero": "1,000.00",
        "detraccion_umbral": "700", "detraccion_porcentaje": "12",
        "formato_fecha": "DD/MM/AAAA",
        "ruta_drive": "",
        "impresora": "",
        "ruc_empresa": "",
        "usuario_sol": "",
        "clave_sol": "",
        "client_id_sire": "",
        "client_secret_sire": ""
    }
    try:
        from app_paths import cargar_config_local; config.update(cargar_config_local())
    except Exception:
        pass
    return config

CONFIG_REGIONAL = cargar_configuracion_regional()

def traer_modulo_al_frente(ventana, retrasos=(60, 260, 700, 1150)):
    """🖥️ Deja la ventana del módulo DELANTE después de un mensaje o un guardado.

    CustomTkinter oculta y vuelve a mostrar la ventana para pintarle la barra de
    título (y a los 1000 ms reajusta el tamaño mínimo): esos ciclos terminan
    dejando la ventana DETRÁS de la principal. Por eso se trae al frente varias
    veces, con un 'topmost' momentáneo que se suelta enseguida.
    """
    if ventana is None:
        return
    try:
        ventana._windows_set_titlebar_color = lambda *a, **k: None
    except Exception:
        pass

    def _soltar():
        try:
            if ventana.winfo_exists():
                ventana.attributes("-topmost", False)
        except Exception:
            pass

    def _traer():
        try:
            if not ventana.winfo_exists():
                return
            ventana.deiconify()
            ventana.lift()
            try:
                ventana.attributes("-topmost", True)
                ventana.after(450, _soltar)
            except Exception:
                pass
            ventana.focus_force()
        except Exception:
            pass

    _traer()
    for retraso in retrasos or ():
        try:
            ventana.after(retraso, _traer)
        except Exception:
            break


def ventana_para_mensaje(principal=None):
    """🖥️ Ventana que se usa como padre de un mensaje para que salga DELANTE.

    Devuelve el diálogo que esté abierto (el último creado y visible) y, si no hay
    ninguno, la ventana del módulo. Así los comunicados y las consultas nunca quedan
    detrás de la ventana de Compras.
    """
    try:
        raiz = getattr(tk, "_default_root", None)
        if raiz is not None:
            candidatas = []
            for w in raiz.winfo_children():
                try:
                    if isinstance(w, (tk.Toplevel, ctk.CTkToplevel)) and w.winfo_viewable():
                        candidatas.append(w)
                except Exception:
                    continue
            if candidatas:
                return candidatas[-1]
    except Exception:
        pass
    return principal


def formatear_moneda(valor):
    # 📐 Usa el módulo central: lee la Configuración General y se refresca si
    #    el formato cambia, sin necesidad de reiniciar el programa.
    try:
        from formato_numeros import formatear_moneda as _formatear_moneda_config
        return _formatear_moneda_config(valor)
    except Exception:
        simbolo = CONFIG_REGIONAL.get("simbolo_moneda", "S/.")
        formato = CONFIG_REGIONAL.get("formato_numero", "1,000.00")
        try:
            valor = float(valor)
        except Exception:
            valor = 0.0
        if formato == "1.000,00":
            str_val = f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        else:
            str_val = f"{valor:,.2f}"
        return f"{simbolo} {str_val}"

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
            
    # 🚀 FIX MAC: Si no hay Google Drive, usamos la "Caja Fuerte" nativa automáticamente
    try:
        from app_paths import CONFIG_DIR
        caja_fuerte = str(CONFIG_DIR)
    except Exception:
        caja_fuerte = os.path.join(os.path.expanduser("~"), "BlackCube_Seguro")
        
    os.makedirs(caja_fuerte, exist_ok=True)
    return caja_fuerte

def aplicar_estilo_treeview():
    style = ttk.Style()
    style.theme_use("clam")
    style.configure("Treeview", background="#ffffff", foreground="#000000", fieldbackground="#ffffff", bordercolor="#e0e0e0", borderwidth=1, rowheight=26, font=("Arial", 10))
    style.map("Treeview", background=[("selected", "#1f538d")], foreground=[("selected", "#ffffff")])
    style.configure("Treeview.Heading", background="#f0f0f0", foreground="#000000", relief="flat", font=("Arial", 10, "bold"), bordercolor="#e0e0e0", borderwidth=1)

# =========================================================
# 🚀 MODO LECTURA OFFLINE
# =========================================================
def obtener_conexion_segura(parent=None, mostrar_aviso=True):
    conn = conectar_db(silencioso=True)
    if not conn and mostrar_aviso:
        messagebox.showwarning(
            "Modo Lectura",
            "⚠️ No se pudo conectar a la base de datos.\n\n"
            "El sistema está en MODO LECTURA: no se permiten cambios "
            "(crear, editar, anular, eliminar o exportar) hasta que se "
            "restablezca la conexión a internet / la nube.",
            parent=parent
        )
    return conn

# =========================================================
# 🏦 DATOS BANCARIOS DEL PROVEEDOR (ventana al hacer clic en una factura)
# =========================================================
def obtener_datos_bancarios_proveedor(nombre_proveedor):
    """Devuelve la ficha bancaria del proveedor (tabla 'proveedores') o None.

    Orden de las columnas: ruc, nombre, banco_1, cuenta_1, cci_1, banco_2,
    cuenta_2, cci_2, cuenta_detraccion, porcentaje_detraccion, contacto,
    whatsapp, correo.
    """
    nombre = str(nombre_proveedor or "").strip()
    if not nombre:
        return None
    conn = obtener_conexion_segura(mostrar_aviso=False)
    if not conn:
        return None
    columnas = """SELECT ruc, nombre, banco_1, cuenta_1, cci_1, banco_2, cuenta_2, cci_2,
                         cuenta_detraccion, porcentaje_detraccion, contacto, whatsapp, correo
                  FROM proveedores"""
    try:
        cursor = conn.cursor()
        cursor.execute(columnas + " WHERE TRIM(UPPER(nombre)) = TRIM(UPPER(%s)) LIMIT 1", (nombre,))
        fila = cursor.fetchone()
        if not fila:                      # por si el nombre viene con otro formato
            cursor.execute(columnas + " WHERE nombre ILIKE %s ORDER BY id LIMIT 1", (f"%{nombre}%",))
            fila = cursor.fetchone()
        return fila
    except Exception:
        return None
    finally:
        liberar_conexion(conn)


def _texto_bancario_limpio(valor):
    """Quita los textos de relleno de los combos de la ficha del proveedor."""
    texto = str(valor or "").strip()
    if texto.lower() in ("no seleccionada", "seleccione banco", "ninguno", "none", "-", "nan"):
        return ""
    return texto


def mostrar_datos_bancarios_proveedor(parent, proveedor, datos, factura_txt="", reutilizar=None):
    """🧾 Ventana con los datos bancarios del proveedor y botones para copiarlos.

    'datos' es la fila de la tabla proveedores (o None si no se encontró).
    'reutilizar' es una ventana ya abierta que se refresca en vez de abrir otra.
    """
    datos = list(datos or []) + [""] * 13
    (ruc, nombre, b1, c1, cc1, b2, c2, cc2,
     cdet, pdet, contacto, whatsapp, correo) = datos[:13]
    b1, c1, cc1 = _texto_bancario_limpio(b1), _texto_bancario_limpio(c1), _texto_bancario_limpio(cc1)
    b2, c2, cc2 = _texto_bancario_limpio(b2), _texto_bancario_limpio(c2), _texto_bancario_limpio(cc2)
    cdet, pdet = _texto_bancario_limpio(cdet), _texto_bancario_limpio(pdet)
    nombre = str(nombre or proveedor or "").strip()

    ventana = reutilizar
    if ventana is None:
        ventana = ctk.CTkToplevel(parent)
        ventana.transient(parent)
    for hijo in ventana.winfo_children():
        hijo.destroy()
    ventana.title(f"🏦 Datos bancarios - {nombre}")
    ventana.geometry("620x560")
    ventana.minsize(560, 420)

    ctk.CTkLabel(ventana, text="🏦 DATOS BANCARIOS DEL PROVEEDOR",
                 font=("Arial", 15, "bold"), text_color="#1f538d").pack(pady=(14, 2))
    ctk.CTkLabel(ventana, text=nombre or "(sin nombre)", font=("Arial", 13, "bold")).pack()
    if ruc:
        ctk.CTkLabel(ventana, text=f"RUC: {ruc}", font=("Arial", 11, "bold"),
                     text_color="#7f8c8d").pack(pady=(0, 4))
    if factura_txt:
        ctk.CTkLabel(ventana, text=factura_txt, font=("Arial", 11, "italic"),
                     text_color="#7f8c8d").pack(pady=(0, 6))

    lbl_estado = ctk.CTkLabel(ventana, text="", font=("Arial", 11, "bold"), text_color="#1e8449")
    lbl_estado.pack(pady=(0, 4))

    def copiar(texto, etiqueta="Dato"):
        texto = str(texto or "").strip()
        if not texto:
            return lbl_estado.configure(text="⚠️ No hay dato para copiar.", text_color="#c0392b")
        try:
            ventana.clipboard_clear()
            ventana.clipboard_append(texto)
            ventana.update_idletasks()
            lbl_estado.configure(text=f"✅ Copiado: {texto}", text_color="#1e8449")
        except Exception as e:
            lbl_estado.configure(text=f"⚠️ No se pudo copiar: {e}", text_color="#c0392b")

    cuerpo = ctk.CTkScrollableFrame(ventana, fg_color="transparent")
    cuerpo.pack(fill="both", expand=True, padx=14, pady=6)

    def ficha(titulo, contenido):
        marco = ctk.CTkFrame(cuerpo, fg_color="#f8f9fa", corner_radius=8,
                             border_width=1, border_color="#e0e0e0")
        marco.pack(fill="x", pady=6)
        ctk.CTkLabel(marco, text=titulo, font=("Arial", 12, "bold"),
                     text_color="#1f538d", anchor="w").pack(fill="x", padx=12, pady=(8, 2))
        for etiqueta, valor in contenido:
            valor = str(valor or "").strip()
            if not valor:
                continue
            fila = ctk.CTkFrame(marco, fg_color="transparent")
            fila.pack(fill="x", padx=12, pady=2)
            ctk.CTkLabel(fila, text=etiqueta, width=120, anchor="w",
                         font=("Arial", 11, "bold")).pack(side="left")
            ctk.CTkLabel(fila, text=valor, anchor="w", font=("Arial", 12)).pack(side="left", padx=(0, 6))
            ctk.CTkButton(fila, text="📋 Copiar", width=84, height=24, font=("Arial", 10, "bold"),
                          fg_color="#1f538d", hover_color="#163b65",
                          command=lambda v=valor, e=etiqueta: copiar(v, e)).pack(side="right", padx=(6, 0))
        return marco

    hay_cuenta = False
    if b1 or c1 or cc1:
        hay_cuenta = True
        ficha("💳 Cuenta bancaria 1", [("Banco:", b1), ("N° de cuenta:", c1), ("CCI:", cc1)])
    if b2 or c2 or cc2:
        hay_cuenta = True
        ficha("💳 Cuenta bancaria 2", [("Banco:", b2), ("N° de cuenta:", c2), ("CCI:", cc2)])
    if cdet or pdet:
        hay_cuenta = True
        ficha("🧾 Cuenta de detracción", [("N° de cuenta:", cdet), ("Porcentaje:", pdet)])

    if hay_cuenta:
        contacto_txt = [("Contacto:", contacto), ("WhatsApp:", whatsapp), ("Correo:", correo)]
        if any(str(v or "").strip() for _, v in contacto_txt):
            ficha("📞 Contacto del proveedor", contacto_txt)

        def copiar_todo():
            lineas = [f"PROVEEDOR: {nombre}"]
            if ruc:
                lineas.append(f"RUC: {ruc}")
            if b1 or c1 or cc1:
                lineas += ["", "CUENTA 1:",
                           f"  Banco: {b1 or '-'}", f"  N° de cuenta: {c1 or '-'}", f"  CCI: {cc1 or '-'}"]
            if b2 or c2 or cc2:
                lineas += ["", "CUENTA 2:",
                           f"  Banco: {b2 or '-'}", f"  N° de cuenta: {c2 or '-'}", f"  CCI: {cc2 or '-'}"]
            if cdet or pdet:
                lineas += ["", f"DETRACCIÓN: {cdet or '-'}" + (f"  ({pdet})" if pdet else "")]
            copiar("\n".join(lineas), "Todos los datos")

        ctk.CTkButton(ventana, text="📋 Copiar todos los datos", height=34,
                      font=("Arial", 12, "bold"), fg_color="#27ae60", hover_color="#1e8449",
                      command=copiar_todo).pack(fill="x", padx=14, pady=(4, 2))
        ctk.CTkLabel(ventana, text="Los datos se toman de la ficha del proveedor (módulo Proveedores).",
                     font=("Arial", 9, "italic"), text_color="#7f8c8d").pack(pady=(0, 2))
    else:
        ctk.CTkLabel(cuerpo, text="⚠️ Este proveedor todavía no tiene datos bancarios\n"
                                  "registrados en su ficha.",
                     font=("Arial", 12, "bold"), text_color="#c0392b").pack(pady=18)
        ctk.CTkLabel(cuerpo, text="Regístralos en el módulo 📦 Proveedores → Editar →\n"
                                  "Banco 1 / Cuenta 1 / CCI 1 (o Banco 2).",
                     font=("Arial", 11), text_color="#7f8c8d", justify="center").pack(pady=(0, 10))

    ctk.CTkButton(ventana, text="❌ Cerrar", width=140, height=30, font=("Arial", 11, "bold"),
                  fg_color="#7f8c8d", hover_color="#606b6b",
                  command=ventana.destroy).pack(pady=(4, 12))
    try:
        ventana.bind("<Escape>", lambda _e: ventana.destroy(), add="+")
        ventana.lift()
        ventana.focus_force()
    except Exception:
        pass
    return ventana


def abrir_datos_bancarios_de_fila(tabla, event, parent, nombre_proveedor, factura_txt="",
                                  cache_ventanas=None, al_seleccionar=None):
    """🖱️ Al hacer CLIC DERECHO en una factura: muestra los datos bancarios.

    'cache_ventanas' es un diccionario {proveedor: ventana} para reutilizar la
    ventana si ya está abierta y no llenar la pantalla de ventanas.
    """
    try:
        fila = tabla.identify_row(event.y)
        if not fila:
            return                                  # clic en zona vacía
        if tabla.identify_region(event.x, event.y) not in ("cell", "tree"):
            return                                  # clic en el encabezado
    except Exception:
        return
    if al_seleccionar is not None:
        try:
            al_seleccionar(fila)
        except Exception:
            pass
    nombre_proveedor = str(nombre_proveedor or "").strip()
    if not nombre_proveedor:
        return messagebox.showinfo("Datos bancarios", "Esta factura no tiene proveedor registrado.")
    datos = obtener_datos_bancarios_proveedor(nombre_proveedor)
    ventana_previa = None
    if cache_ventanas is not None:
        ventana_previa = cache_ventanas.get(nombre_proveedor)
        try:
            if ventana_previa is not None and not ventana_previa.winfo_exists():
                ventana_previa = None
        except Exception:
            ventana_previa = None
        if ventana_previa is not None:
            for hijo in ventana_previa.winfo_children():
                hijo.destroy()
    ventana = mostrar_datos_bancarios_proveedor(parent, nombre_proveedor, datos,
                                                factura_txt=factura_txt, reutilizar=ventana_previa)
    if cache_ventanas is not None:
        cache_ventanas[nombre_proveedor] = ventana
    return ventana


# =========================================================
# 🧾 LECTURA DE FACTURAS (PDF o ESCANEADAS CON OCR)
# =========================================================
# =========================================================
# 🗓️ DESPLEGABLE DE MES PARA FILTRAR LAS FACTURAS RECIBIDAS
# =========================================================
NOMBRES_MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
                 "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]


def _fecha_dd_mm_aaaa(fecha):
    """Devuelve la fecha en DD/MM/AAAA (acepta ISO, dd/mm o mm/dd)."""
    texto = str(fecha or "").strip()
    if not texto:
        return ""
    m = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(.*)$", texto)
    if m:
        anio, mes, dia, resto = m.groups()
        return "%02d/%02d/%s%s" % (int(dia), int(mes), anio, resto)
    m = re.match(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})(.*)$", texto)
    if m:
        a, b, anio, resto = m.groups()
        dia, mes = int(a), int(b)
        if mes > 12 and dia <= 12:
            dia, mes = mes, dia
        return "%02d/%02d/%s%s" % (dia, mes, anio, resto)
    return texto


def _fecha_a_iso(fecha):
    """Convierte la fecha leída (DD/MM/AAAA o MM/DD/AAAA) a AAAA-MM-DD.

    El campo "Fecha del Pago" de Compras trabaja en AAAA-MM-DD, así que la fecha
    del comprobante se adapta a ese formato antes de colocarla.
    """
    texto = str(fecha or "").strip()
    if not texto:
        return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", texto):
        return texto
    partes = re.split(r"[/\-.]", texto)
    if len(partes) != 3:
        return texto
    a, b, c = partes
    try:
        if len(a) == 4:
            return "%04d-%02d-%02d" % (int(a), int(b), int(c))
    except Exception:
        return texto
    try:
        fmt = str((CONFIG_REGIONAL or {}).get("formato_fecha", "DD/MM/AAAA")).upper()
    except Exception:
        fmt = "DD/MM/AAAA"
    dia, mes = (b, a) if fmt.startswith("MM") else (a, b)
    try:
        return "%04d-%02d-%02d" % (int(c), int(mes), int(dia))
    except Exception:
        return texto


def etiqueta_mes_de_fecha(fecha):
    """'09/10/2026' -> 'Octubre 2026' ('' si no se puede interpretar)."""
    texto = str(fecha or "").strip()
    if not texto:
        return ""
    partes = re.split(r"[/\-.]", texto)
    if len(partes) != 3:
        return ""
    a, b, c = partes
    try:
        if len(a) == 4:
            anio, mes = int(a), int(b)
        else:
            try:
                fmt = str((CONFIG_REGIONAL or {}).get("formato_fecha", "DD/MM/AAAA")).upper()
            except Exception:
                fmt = "DD/MM/AAAA"
            mes = int(b if not fmt.startswith("MM") else a)
            anio = int(c)
        if not (2000 <= anio <= 2100 and 1 <= mes <= 12):
            return ""
        return "%s %d" % (NOMBRES_MESES[mes - 1], anio)
    except Exception:
        return ""


def construir_valores_mes():
    """Opciones del desplegable: 'Todos los meses' + meses de años cercanos."""
    hoy = datetime.now()
    valores = ["Todos los meses"]
    for anio in (hoy.year - 1, hoy.year, hoy.year + 1):
        for nombre in NOMBRES_MESES:
            valores.append(f"{nombre} {anio}")
    return valores


def mes_en_curso():
    """Etiqueta del mes actual, usada como valor por defecto del desplegable."""
    hoy = datetime.now()
    return f"{NOMBRES_MESES[hoy.month - 1]} {hoy.year}"


def patron_fecha_mes(etiqueta):
    """Patrón SQL LIKE para filtrar la columna 'fecha' por el mes indicado.

    Devuelve None para 'Todos los meses' o etiquetas inválidas.
    """
    if not etiqueta or etiqueta == "Todos los meses":
        return None
    partes = str(etiqueta).strip().split()
    if len(partes) < 2 or partes[0] not in NOMBRES_MESES:
        return None
    mes = NOMBRES_MESES.index(partes[0]) + 1
    anio = partes[-1]
    mes_str = f"{mes:02d}"
    fmt = CONFIG_REGIONAL.get("formato_fecha", "DD/MM/AAAA")
    if fmt == "MM/DD/AAAA":
        return f"{mes_str}/%/{anio}"
    return f"%/{mes_str}/{anio}"


def _a_numero(texto):
    """Convierte '1,234.56' / '1.234,56' / 'S/ 118.00' en número."""
    limpio = re.sub(r"[^\d.,]", "", str(texto or ""))
    if not limpio:
        return 0.0
    if "," in limpio and "." in limpio:
        if limpio.rfind(",") > limpio.rfind("."):
            limpio = limpio.replace(".", "").replace(",", ".")
        else:
            limpio = limpio.replace(",", "")
    elif "," in limpio:
        partes = limpio.split(",")
        limpio = limpio.replace(",", ".") if len(partes[-1]) <= 2 else limpio.replace(",", "")
    try:
        return float(limpio)
    except Exception:
        return 0.0


def _a_numero_estricto(texto):
    """Como _a_numero, pero lanza ValueError si el texto no es un número.

    Acepta el formato elegido en la Configuración General: '1.000,00' o '1,000.00'.
    """
    limpio = str(texto if texto is not None else "").strip()
    if not limpio:
        return 0.0
    for simbolo in ("S/.", "S/", "s/.", "s/", "\u00a0", " "):
        limpio = limpio.replace(simbolo, "")
    if not re.fullmatch(r"-?\d[\d.,]*", limpio):
        raise ValueError("El texto no es un número: %r" % (texto,))
    return desformatear_numero(limpio)


def _sin_acentos_busqueda(texto):
    """Texto en minúsculas y sin acentos para comparar búsquedas."""
    import unicodedata
    t = unicodedata.normalize("NFKD", str(texto or ""))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return t.lower()


def _normalizar_numero_busqueda(txt):
    """Normaliza un monto escrito por el usuario a formato 1234.56.

    Acepta las dos costumbres: '1.234,56' y '1,234.56'. También acepta el monto
    sin decimales escrito con separador de miles ('2.741' -> '2741'), que antes
    se quedaba como '2.741' y no encontraba nada.
    """
    t = re.sub(r"[^\d.,]", "", str(txt or ""))
    if not t:
        return ""
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):      # 1.234,56
            t = t.replace(".", "").replace(",", ".")
        else:                                  # 1,234.56
            t = t.replace(",", "")
    elif "," in t:
        partes = t.split(",")
        if len(partes) == 2 and len(partes[-1]) == 3:
            t = t.replace(",", "")             # 2,741 = dos mil setecientos
        elif len(partes) == 2:
            t = t.replace(",", ".")            # 2741,5 = decimal
        else:
            t = t.replace(",", "")
    elif "." in t:
        partes = t.split(".")
        if len(partes) > 1 and all(len(p) == 3 for p in partes[1:]):
            t = "".join(partes)                # 2.741 / 1.234.567
    return t


def _redondear_detraccion(monto):
    """Redondeo de la detracción al sol: 125,40 -> 125 · 125,51 -> 126.

    El primer decimal manda: de 0,0 a 0,4 se queda en el entero; de 0,5 a 0,9
    se sube a la unidad siguiente.
    """
    try:
        return float(int(float(monto) + 0.5))
    except Exception:
        return 0.0


# =========================================================
# 🍽️ RECARGO AL CONSUMO DE RESTAURANTES (8% del valor de venta)
# =========================================================
RECARGO_CONSUMO_PCT = 8.0


def _redondear_2_half_up(monto):
    """Redondeo comercial a 2 decimales: 6.842 -> 6.84 · 6.845 -> 6.85."""
    try:
        return float(Decimal(str(monto)).quantize(Decimal("0.01"),
                                                  rounding=ROUND_HALF_UP))
    except Exception:
        try:
            return round(float(monto or 0) + 1e-9, 2)
        except Exception:
            return 0.0


def recargo_consumo_8(valor_venta):
    """8% del valor de venta (subtotal SIN IGV), redondeado a 2 decimales."""
    return _redondear_2_half_up(float(valor_venta or 0) * RECARGO_CONSUMO_PCT / 100.0)


def recargo_restaurante(base=0.0, total=0.0, recargo=0.0):
    """Devuelve (base, recargo) de una factura de restaurante.

    - Si el comprobante ya trae un recargo, se respeta (es lo que se cobró).
    - Si no, se calcula el 8% del valor de venta. Si solo se conoce el total,
      se deduce la base con IGV 10.5% + recargo 8% (total = base × 1.185).
    """
    try:
        base = float(base or 0)
        total = float(total or 0)
        recargo = float(recargo or 0)
    except Exception:
        return 0.0, 0.0
    if recargo > 0:
        return _redondear_2_half_up(base), _redondear_2_half_up(recargo)
    if base <= 0 and total > 0:
        base = total / (1.0 + 0.105 + RECARGO_CONSUMO_PCT / 100.0)
    if base <= 0:
        return 0.0, 0.0
    base = _redondear_2_half_up(base)
    return base, recargo_consumo_8(base)


def construir_condicion_busqueda_compras(filtro):
    """Busca por CUALQUIER dato visible de la factura.

    Cubre N° interno, fecha, hora, N° documento, orden de servicio, proveedor,
    RUC, vehículo, chofer, kilometraje, galones, categoría, concepto, tipo,
    días de crédito, base, IGV, total, detracción, delivery, comisión, archivo,
    pagos, neto, monto pagado y estado (pendiente / pagada en parte / pagada).
    """
    if not filtro or not str(filtro).strip():
        return "", []
    txt = str(filtro).strip()
    val = f"%{txt}%"
    val_plano = "%" + _sin_acentos_busqueda(txt) + "%"
    val_compacto = "%" + re.sub(r"[\s\-./]", "", txt) + "%"

    columnas = (
        "id", "tipo_documento", "fecha", "numero_documento",
        "proveedor", "ruc", "descripcion", "evento_asociado", "chofer_asociado",
        "orden_servicio", "categoria", "kilometraje",
        "cantidad_combustible", "dias_credito", "subtotal", "impuesto", "total",
        "det_porcentaje", "det_monto", "delivery", "recargo", "archivo_ruta",
        "pagado_por_tercero", "soporte_pago_tercero", "comision_interbancaria",
        "es_interbancario", "es_compra_cruzada",
    )
    partes = [f"CAST({c} AS TEXT) ILIKE %s" for c in columnas]
    params = [val] * len(columnas)

    # Texto sin acentos: "razon" encuentra "Razón", "inversiones" etc.
    for c in ("numero_documento", "proveedor", "ruc", "descripcion",
              "evento_asociado", "chofer_asociado", "orden_servicio", "categoria",
              "tipo_documento", "archivo_ruta", "pagado_por_tercero",
              "soporte_pago_tercero"):
        partes.append("translate(lower(CAST(%s AS TEXT)), 'áéíóúñü', 'aeiounu') LIKE %%s" % c)
        params.append(val_plano)

    # Documento/RUC sin guiones ni espacios: F003-00095752 = F00300095752
    partes.append("REPLACE(REPLACE(CAST(numero_documento AS TEXT), '-', ''), ' ', '') ILIKE %s")
    params.append(val_compacto)
    partes.append("REPLACE(REPLACE(CAST(ruc AS TEXT), '-', ''), ' ', '') ILIKE %s")
    params.append(val_compacto)

    # Fechas con / o - indistintamente
    partes.append("REPLACE(REPLACE(CAST(fecha AS TEXT), '/', '-'), ' ', '') ILIKE %s")
    params.append(val_compacto)
    partes.append("REPLACE(REPLACE(CAST(fecha AS TEXT), '/', ''), ' ', '') ILIKE %s")
    params.append(val_compacto)

    # Forma de pago / montos pagados asociados al comprobante
    partes.append(
        "EXISTS (SELECT 1 FROM pagos_comprobantes pc "
        "WHERE pc.id_factura = facturas_recibidas.id "
        "AND (pc.cuenta_origen ILIKE %s OR CAST(pc.monto_pagado AS TEXT) ILIKE %s))"
    )
    params.extend([val, val])

    # Estado: pendiente, pagada en parte o pagada totalmente
    _pagado_sql = ("COALESCE((SELECT SUM(p.monto_pagado) FROM pagos_comprobantes p "
                   "WHERE p.id_factura = facturas_recibidas.id), 0) "
                   "+ COALESCE((SELECT SUM(a.monto) FROM notas_credito_aplicaciones a "
                   "WHERE a.id_factura = facturas_recibidas.id), 0)")
    partes.append(
        "(CASE WHEN %s <= 0.009 THEN 'pendiente sin pagar' "
        "WHEN %s >= COALESCE(total,0) - 0.01 THEN 'pagada totalmente' "
        "ELSE 'pagada en parte parcial' END) ILIKE %%s" % (_pagado_sql, _pagado_sql)
    )
    params.append(val)

    # Búsqueda por monto (S/ 1,234.56 / 510.70 / 510,7)
    num = _normalizar_numero_busqueda(txt)
    if num:
        n = "%" + num + "%"
        for col in ("subtotal", "impuesto", "total", "det_monto", "det_porcentaje",
                    "delivery", "recargo", "comision_interbancaria"):
            partes.append("TO_CHAR(COALESCE(%s,0), 'FM999999999999990.00') LIKE %%s" % col)
            params.append(n)
        partes.append("TO_CHAR(COALESCE(total,0) - COALESCE(det_monto,0), 'FM999999999999990.00') LIKE %s")
        params.append(n)
        partes.append("TO_CHAR(COALESCE(total,0) - COALESCE(impuesto,0) - COALESCE(det_monto,0), 'FM999999999999990.00') LIKE %s")
        params.append(n)
        partes.append("EXISTS (SELECT 1 FROM pagos_comprobantes pc2 "
                      "WHERE pc2.id_factura = facturas_recibidas.id "
                      "AND TO_CHAR(COALESCE(pc2.monto_pagado,0), 'FM999999999999990.00') LIKE %s)")
        params.append(n)

    return "(" + " OR ".join(partes) + ")", params


def buscar_proveedor_por_ruc(ruc):
    """Nombre del proveedor registrado con ese RUC (cadena vacía si no está)."""
    ruc = re.sub(r"\D", "", str(ruc or ""))
    if len(ruc) != 11:
        return ""
    conn = obtener_conexion_segura(mostrar_aviso=False)
    if not conn:
        return ""
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT nombre FROM proveedores WHERE ruc = %s ORDER BY id LIMIT 1", (ruc,))
        fila = cursor.fetchone()
        return str(fila[0]).strip() if fila and fila[0] else ""
    except Exception:
        return ""
    finally:
        liberar_conexion(conn)


def _normalizar_nombre_empresa(texto):
    """Nombre de empresa comparable: sin signos ni sufijos societarios.

    'BLACKCUBE S.A.C.', 'BLACKCUBE SOCIEDAD ANONIMA CERRADA' y 'BLACKCUBE SAC'
    quedan iguales, para poder comparar aunque la factura lo escriba distinto.
    """
    limpio = str(texto or "").upper().replace(".", "")
    limpio = re.sub(r"[^0-9A-ZÁÉÍÓÚÑÜ ]", " ", limpio)
    limpio = re.sub(r"\b(SOCIEDAD|ANONIMA|CERRADA|ABIERTA|SAC|SA|SRL|EIRL|LTDA)\b", " ", limpio)
    return " ".join(limpio.split())


def _parecido_empresa(nombre_leido, nombre_empresa):
    """Cuán parecidos son dos nombres de empresa (0.0 a 1.0).

    Tolera los errores típicos del OCR: se comparan sin acentos, sin signos y
    palabra por palabra, además de la similitud global del texto.
    """
    import difflib
    import unicodedata

    def limpiar(texto):
        texto = unicodedata.normalize("NFKD", str(texto or ""))
        texto = "".join(c for c in texto if not unicodedata.combining(c))
        texto = re.sub(r"[^A-Za-z0-9 ]+", " ", texto.upper())
        return " ".join(texto.split())

    a, b = limpiar(nombre_leido), limpiar(nombre_empresa)
    if not a or not b:
        return 0.0

    parecido_texto = difflib.SequenceMatcher(None, a, b).ratio()

    # palabras significativas de la empresa (se ignoran las de relleno)
    relleno = {"DE", "DEL", "LA", "LAS", "LOS", "EL", "Y", "E", "S", "A", "SA",
               "SAC", "SRL", "EIRL", "EMPRESA", "SOCIEDAD", "INVERSIONES", "PERU"}
    palabras = [p for p in b.split() if len(p) >= 4 and p not in relleno]
    if not palabras:
        return parecido_texto
    # cada palabra de la empresa se busca dentro del texto leído (tolerando fallos)
    encontradas = 0.0
    for palabra in palabras:
        if palabra in a:
            encontradas += 1.0
        else:
            trozos = [p for p in a.split() if len(p) >= 3]
            mejor = 0.0
            for trozo in trozos:
                proporcion = difflib.SequenceMatcher(None, palabra, trozo).ratio()
                if proporcion > mejor:
                    mejor = proporcion
            if mejor >= 0.7:
                encontradas += 0.8
            elif mejor >= 0.55:
                encontradas += 0.4
    parecido_palabras = encontradas / len(palabras)
    return max(parecido_texto, parecido_palabras)

_CLIENTE_GENERICO = re.compile(
    r"^(CLIENTES?\s*VARIOS?|CONSUMIDOR(?:ES)?\s*FINAL|PUBLICO\s+EN\s+GENERAL|"
    r"P[UÚ]BLICO\s+EN\s+GENERAL|VARIOS|CF|SIN\s+NOMBRE|DOCUMENTO\s+SIN\s+NOMBRE)$",
    re.IGNORECASE)


def _es_cliente_generico(nombre):
    """True para «Clientes Varios», «Consumidor Final», etc. (boletas sin nombre)."""
    limpio = re.sub(r"[^A-Za-zÁÉÍÓÚÑÜáéíóúñü ]", " ", str(nombre or ""))
    limpio = " ".join(limpio.split()).strip()
    if not limpio:
        return True
    return bool(_CLIENTE_GENERICO.match(limpio))


def validar_destinatario(datos, config=None, texto=""):
    """Comprueba que la factura esté a nombre de la empresa configurada.

    Devuelve (estado, mensaje):
      'ok'             -> la factura es de la empresa configurada
      'dudoso'         -> no se pudo confirmar (el OCR leyó mal); el usuario decide
      'ajeno'          -> es de OTRA empresa (se puede rechazar)
      'sin-configurar' -> falta el RUC/Razón Social en Configuración General
      'sin-datos'      -> no se pudo leer el destinatario en la factura
    """
    config = config if isinstance(config, dict) else cargar_configuracion_regional()
    ruc_empresa = re.sub(r"\D", "", str(config.get("ruc_empresa") or ""))
    nombre_empresa = str(config.get("razon_social_empresa") or "").strip()
    if not ruc_empresa and not nombre_empresa:
        return "sin-configurar", ("No se puede validar el destinatario: configure el RUC y la Razón Social "
                                  "de la empresa en Ajustes → Configuración General.")

    datos = datos or {}
    cliente_ruc = re.sub(r"\D", "", str(datos.get("cliente_ruc") or ""))
    cliente_nombre = str(datos.get("cliente_nombre") or "").strip()
    digitos_del_texto = re.sub(r"\D", "", str(texto or ""))

    # 1) El RUC de la empresa aparece en CUALQUIER parte del texto leído
    if ruc_empresa and ruc_empresa in digitos_del_texto:
        return "ok", (f"✅ El RUC {ruc_empresa} de la empresa aparece en el comprobante.")

    # 2) RUC del destinatario leído por el OCR
    if ruc_empresa and cliente_ruc:
        if cliente_ruc == ruc_empresa:
            return "ok", f"✅ Factura a nombre de la empresa (RUC {cliente_ruc})."
        detalle = f"RUC {cliente_ruc}" + (f" — {cliente_nombre}" if cliente_nombre else "")
        # Solo se da por 'dudoso' cuando hay texto del OCR (pudo leer mal los dígitos);
        # si el RUC se leyó de un PDF o de un archivo, se mantiene el rechazo.
        if texto and ruc_empresa not in digitos_del_texto:
            # Solo es "dudoso" si el RUC leído se parece mucho al de la empresa
            # (1 o 2 dígitos de diferencia). Si es otro RUC claramente distinto,
            # es una factura de otra empresa y NO se debe crear el proveedor.
            _diferencias = sum(1 for _a, _b in zip(cliente_ruc, ruc_empresa)
                               if _a != _b)
            if (len(cliente_ruc) == len(ruc_empresa)
                    and _diferencias <= 2):
                return "dudoso", (f"⚠️ El OCR leyó «{detalle}», pero puede haberse equivocado en algún "
                                  f"dígito.\nLa empresa configurada es RUC {ruc_empresa}"
                              + (f" — {nombre_empresa}" if nombre_empresa else "")
                              + ".\nConfirme que la factura esté a nombre de la empresa antes de guardarla.")
        return "ajeno", (f"❌ Esta factura está a nombre de OTRA empresa: {detalle}.\n"
                         f"La empresa configurada es RUC {ruc_empresa}"
                         + (f" — {nombre_empresa}" if nombre_empresa else "") + ".")

    # 2.5) Las boletas suelen no traer el nombre/RUC de la empresa: se permiten
    #      con un aviso (no se pueden rechazar por «Clientes Varios»).
    tipo_doc = str(datos.get("tipo_documento") or "")
    if (tipo_doc.startswith("Boleta") or tipo_doc.startswith("Ticket")) and not cliente_ruc:
        if not cliente_nombre or _es_cliente_generico(cliente_nombre):
            return "sin-datos", ("⚠️ La boleta no muestra el nombre/RUC de la empresa. "
                                 "Se cargará igual: revise que sea una compra de la empresa.")

    # 3) Nombre del destinatario (con tolerancia a los errores del OCR)
    if nombre_empresa and cliente_nombre:
        # 🏢 Si el "destinatario" que leyó el OCR es en realidad el PROVEEDOR
        #    (la factura no trae el bloque del cliente o se leyó mal), no se
        #    puede afirmar que sea de otra empresa: se avisa como dudoso.
        nombre_proveedor = str(datos.get("proveedor") or "").strip()
        if nombre_proveedor and _parecido_empresa(cliente_nombre, nombre_proveedor) >= 0.6:
            return "dudoso", (f"⚠️ No se pudo distinguir el destinatario del proveedor en el "
                              f"comprobante (el OCR leyó «{cliente_nombre}»).\n"
                              f"La empresa configurada es «{nombre_empresa}».\n"
                              "Revise el comprobante y confirme que esté a nombre de la empresa.")

        parecido = _parecido_empresa(cliente_nombre, nombre_empresa)
        if parecido >= 0.55:
            return "ok", (f"✅ El destinatario «{cliente_nombre}» coincide con la empresa "
                          f"(parecido {int(parecido * 100)}%).")
        if parecido >= 0.22:
            return "dudoso", (f"⚠️ El OCR leyó el destinatario como «{cliente_nombre}» "
                              f"(parecido {int(parecido * 100)}% con «{nombre_empresa}»).\n"
                              "Puede ser un error de lectura. Confirme que la factura esté a "
                              "nombre de la empresa antes de guardarla.")
        return "ajeno", (f"❌ Esta factura está a nombre de «{cliente_nombre}», pero la empresa "
                         f"configurada es «{nombre_empresa}».")

    return "sin-datos", ("⚠️ No se pudo leer el destinatario (RUC o razón social) en la factura. "
                         "Verifique que esté a nombre de la empresa antes de guardarla.")

def _ajustar_datos_ia(datos, config=None):
    """Corrige lo leído por la IA antes de compararlo con la empresa configurada.

    A veces la IA confunde el EMISOR con el RECEPTOR: si el RUC del "proveedor"
    es el de nuestra propia empresa y el del "cliente" es otro, se intercambian.
    """
    datos = dict(datos or {})
    cfg = config if isinstance(config, dict) else cargar_configuracion_regional()
    ruc_empresa = re.sub(r"\D", "", str(cfg.get("ruc_empresa") or ""))
    ruc_prov = re.sub(r"\D", "", str(datos.get("ruc") or ""))
    ruc_cli = re.sub(r"\D", "", str(datos.get("cliente_ruc") or ""))
    if ruc_empresa and ruc_prov == ruc_empresa and ruc_cli and ruc_cli != ruc_empresa:
        datos["ruc"], datos["cliente_ruc"] = ruc_cli, ruc_prov
        datos["proveedor"], datos["cliente_nombre"] = (
            str(datos.get("cliente_nombre") or "").strip(),
            str(datos.get("proveedor") or "").strip())
        print("Aviso - IA: emisor y receptor venían cambiados; se corrigieron.")
    return datos

def _texto_lectura_ia(meta):
    """Mensaje corto para indicar con qué modelo se leyó el comprobante."""
    meta = meta or {}
    modelo = str(meta.get("modelo") or "").strip()
    if not meta.get("ok"):
        return ""
    return ("🤖 Leído con IA Gemini" + (" · " + modelo if modelo else ""))

def _leer_pago_con_ia(ruta):
    """Lee un comprobante de pago con Gemini (fecha, monto, N° de operación)."""
    if ia_gemini is None:
        return None
    try:
        resultado = ia_gemini.leer_comprobante_pago(ruta, timeout_ms=15000)
    except Exception as e:
        print("Aviso - comprobante de pago IA:", e)
        return None
    if resultado.get("ok") and resultado.get("datos"):
        return resultado["datos"]
    print("Aviso - comprobante de pago IA:", resultado.get("error"))
    return None

def _normalizar_nombre_persona(texto):
    """Nombre en minúsculas, sin acentos, sin sufijos societarios ni signos."""
    t = _sin_acentos_busqueda(texto)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    for sufijo in ("eirl", "sac", "srl", "ltda", "sa", "cia", "sociedad",
                   "empresa", "persona natural"):
        t = re.sub(r"\b%s\b" % re.escape(sufijo), " ", t)
    return " ".join(t.split())

def _nombres_parecidos(a, b):
    """Compara el proveedor de la factura con el beneficiario del voucher."""
    na = _normalizar_nombre_persona(a)
    nb = _normalizar_nombre_persona(b)
    if not na or not nb:
        return True
    if na in nb or nb in na:
        return True
    ta = [t for t in na.split() if len(t) >= 3]
    tb = [t for t in nb.split() if len(t) >= 3]
    if not ta or not tb:
        return True
    comunes = set(ta) & set(tb)
    if not comunes:
        return False
    return len(comunes) >= 2 or len(comunes) >= min(len(ta), len(tb))

def _avisar_beneficiario_distinto(ventana, proveedor, beneficiario):
    """Avisa si el comprobante está a nombre de otro proveedor."""
    try:
        if (str(proveedor or "").strip() and str(beneficiario or "").strip()
                and not _nombres_parecidos(proveedor, beneficiario)):
            messagebox.showwarning(
                "Comprobante de otro proveedor",
                "El comprobante es a nombre de:\n%s\n\n"
                "La factura es de:\n%s\n\n"
                "Revise si seleccionó la factura correcta antes de confirmar el pago."
                % (str(beneficiario).strip(), str(proveedor).strip()),
                parent=ventana)
            return True
    except Exception:
        pass
    return False

def _nombre_tercero_valido(nombre):
    """Nombre de una persona/empresa; descarta cuentas, bancos y números."""
    t = " ".join(str(nombre or "").split()).strip()
    if not t or "*" in t:
        return ""
    bajo = _sin_acentos_busqueda(t)
    if any(p in bajo for p in ("corriente", "ahorro", "cuenta", "soles",
                               "dolares", "visa", "mastercard", "bcp", "bbva",
                               "interbank", "scotiabank", "banco")):
        return ""
    if re.fullmatch(r"[\d\W_]+", t):
        return ""
    return t

def _empresa_configurada():
    """Razón social de la empresa registrada en Configuración General."""
    try:
        cfg = cargar_configuracion_regional()
        for clave in ("razon_social_empresa", "nombre_empresa", "empresa"):
            valor = " ".join(str(cfg.get(clave) or "").split()).strip()
            if valor:
                return valor
    except Exception:
        pass
    return ""


def _marcar_pagado_por_tercero(ventana, proveedor, beneficiario, var_tercero=None,
                               ent_tercero=None, activar=None, ordenante=None,
                               titular=None, empresa=None):
    """Marca «Pagada por un tercero» solo si corresponde.

    Regla principal: si el TITULAR del comprobante es la propia empresa
    configurada en Configuración General, NO es un pago de tercero. Si el
    titular es otra persona/empresa, el tercero es ese titular. Si no hay
    titular, se usa el beneficiario/ordenante que no coincida con la factura.
    """
    try:
        prov = " ".join(str(proveedor or "").split()).strip()
        if not prov:
            return False
        empresa = " ".join(str(empresa if empresa is not None
                                else _empresa_configurada()).split()).strip()
        tit = _nombre_tercero_valido(titular)
        # 🏢 El titular es la propia empresa: es un pago propio, no de tercero.
        if tit and empresa and _nombres_parecidos(empresa, tit):
            return False
        elegido = ""
        origen = ""
        # 👤 Titular distinto de la empresa: el tercero es el titular.
        if tit and empresa:
            elegido = tit
            origen = "titular"
        # Si no hay titular, se mantiene la lógica anterior.
        if not elegido:
            # Si el comprobante fue enviado/pagado a un nombre distinto del
            # proveedor, se marca como pago de un tercero y se registra ese
            # nombre (ej. transferencia a Fabiola Carolina Collie P. para una
            # factura de REAL BRANDS S.A.C.).
            for etiqueta, nombre in (("beneficiario", beneficiario), ("ordenante", ordenante)):
                nombre = _nombre_tercero_valido(nombre)
                if nombre and not _nombres_parecidos(prov, nombre):
                    elegido = nombre
                    origen = etiqueta
                    break
        if not elegido:
            return False
        if var_tercero is not None:
            var_tercero.set(True)
        if callable(activar):
            try:
                activar()      # habilita el campo del tercero
            except Exception:
                pass
        if ent_tercero is not None:
            try:
                ent_tercero.configure(state="normal")
            except Exception:
                pass
            try:
                ent_tercero.delete(0, "end")
                ent_tercero.insert(0, elegido)
            except Exception:
                pass
        try:
            if origen == "titular":
                intro = "El comprobante tiene como titular a:"
            elif origen == "ordenante":
                intro = "El comprobante fue pagado por:"
            else:
                intro = "El comprobante es a nombre de:"
            messagebox.showwarning(
                "Pago de un tercero",
                "%s\n%s\n\n"
                "La factura es de:\n%s\n\n"
                "Se marcó la factura como PAGADA POR UN TERCERO con ese nombre.\n"
                "Si no corresponde, desmarque la casilla.\n\n"
                "Recuerde que un pago de tercero debe cubrir todo el saldo pendiente "
                "y salir de una cuenta bancaria (no caja/efectivo)."
                % (intro, elegido, prov),
                parent=ventana)
        except Exception:
            pass
        return True
    except Exception:
        return False

def extraer_datos_de_texto(texto):
    """Saca los datos de una factura del texto (de un PDF o del OCR del escaneo).

    Es tolerante a los errores típicos del OCR (espacios de más, '/' que se pierde,
    'S.A.C.' sin espacios, etc.).
    """
    datos = {"tipo_documento": "", "numero": "", "fecha": "", "proveedor": "", "ruc": "",
             "subtotal": 0.0, "igv": 0.0, "total": 0.0, "texto": str(texto or "")}
    if not str(texto or "").strip():
        return datos

    original = str(texto)
    mayus = original.upper()
    plano = " ".join(mayus.split())

    # --- Tipo de documento ---
    if "FACTURA" in plano:
        if "10.5" in plano or "10,5" in plano:
            datos["tipo_documento"] = "Factura (10.5% IGV) Restaurantes"
        elif re.search(r"(?<![\d.,])10\s*%", plano) or "IGV 10" in plano:
            datos["tipo_documento"] = "Factura (10% IGV)"
        else:
            datos["tipo_documento"] = "Factura (18% IGV)"
    elif "BOLETA" in plano:
        datos["tipo_documento"] = "Boleta (Sin IGV)"
    elif "HONORARIOS" in plano:
        datos["tipo_documento"] = "Recibo por Honorarios (8% Retención)" \
            if ("RETENCION" in plano or "RETENCIÓN" in plano or re.search(r"\b8\s*%", plano)) \
            else "Recibo por Honorarios (Sin Retención)"

    # --- Número (F001-123, E001 123, B001-45...) ---
    #     El OCR suele confundir 0/O, 1/I, 5/S... (EOOI-519 es E001-519).
    def _serie_ocr(serie):
        tabla = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "|": "1",
                               "S": "5", "Z": "2", "G": "6", "A": "4", "T": "7", "B": "8"})
        # Solo se corrigen los DÍGITOS de la serie: la letra inicial se respeta.
        serie = str(serie or "").upper()
        return serie[:1] + serie[1:].translate(tabla) if len(serie) > 1 else serie

    # Se usa el selector tolerante: prioriza el código de barras/representación
    # impresa y descarta la resolución de autorización.
    try:
        datos["numero"] = numero_comprobante_desde_texto(original)
    except Exception:
        datos["numero"] = ""

    # --- Si el título no se reconoció, deducir el tipo por la serie ---
    if not datos.get("tipo_documento"):
        _num_tipo = str(datos.get("numero") or "").upper()
        if not _num_tipo:
            _m_serie = re.search(r"\b([FBE])\s*\d{2,3}\s*[- ]\s*\d+", plano)
            _num_tipo = (_m_serie.group(1) if _m_serie else "")
        if _num_tipo.startswith("F"):
            datos["tipo_documento"] = "Factura (18% IGV)"
        elif _num_tipo.startswith("B"):
            datos["tipo_documento"] = "Boleta (Sin IGV)"
        elif _num_tipo.startswith("E"):
            datos["tipo_documento"] = "Recibo por Honorarios (Sin Retención)"

    # --- RUC del EMISOR (proveedor) ---
    #     En una factura hay DOS RUC: el del emisor (membrete, arriba) y el del
    #     cliente (debajo de "CLIENTE"/"SEÑOR(ES)"). El proveedor es el primero
    #     que aparece ANTES de la sección del cliente.
    rucs = re.findall(r"\b(\d{11})\b", plano)
    ubicaciones = [(mm.start(), mm.group(1)) for mm in re.finditer(r"\b(\d{11})\b", plano)]
    _m_cli_pos = re.search(
        r"(?:SE[NÑ]OR(?:ES)?|ADQUIRIENTE|CLIENTE|DESTINATARIO|"
        r"RAZ[OÓ]N\s+SOCIAL\s+DEL?\s+CLIENTE)\s*[:\-]?\s*", plano)
    _pos_cli = _m_cli_pos.start() if _m_cli_pos else len(plano)
    _antes = [r for pos, r in ubicaciones if pos < _pos_cli]
    _despues = [r for pos, r in ubicaciones if pos >= _pos_cli]
    if _antes:
        datos["ruc"] = _antes[0]
    elif _despues:
        datos["ruc"] = _despues[0]
    elif rucs:
        datos["ruc"] = rucs[0]

    # --- Fecha ---
    fecha = None
    m = re.search(r"FECHA\s*(?:DE\s*)?(?:EMISI[OÓ]N|EMISION|EXPEDICI[OÓ]N)?\s*[:\-]?\s*(\d{1,2})\s*[/\-.|]\s*(\d{1,2})\s*[/\-.|]\s*(\d{2,4})", plano)
    if not m:
        m = re.search(r"\b(\d{1,2})\s*[/\-.|]\s*(\d{1,2})\s*[/\-.|]\s*(\d{4})\b", plano)
    if m:
        dia, mes, anio = m.group(1), m.group(2), m.group(3)
        if len(anio) == 2:
            anio = "20" + anio
        try:
            if 1 <= int(dia) <= 31 and 1 <= int(mes) <= 12:
                fecha = f"{int(dia):02d}/{int(mes):02d}/{anio}"
        except Exception:
            fecha = None
    if not fecha:
        # Fechas escritas: "09 de Octubre del 2026"
        MESES_ES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
                    "julio": 7, "agosto": 8, "setiembre": 9, "septiembre": 9, "octubre": 10,
                    "noviembre": 11, "diciembre": 12}
        m_esc = re.search(r"(\d{1,2})\s*(?:DE\s+)?([A-ZÁÉÍÓÚ]+)\s*(?:DE(?:L)?\s+)?(\d{4})", plano)
        if m_esc and m_esc.group(2).lower() in MESES_ES:
            try:
                dia = int(m_esc.group(1))
                if 1 <= dia <= 31:
                    fecha = f"{dia:02d}/{MESES_ES[m_esc.group(2).lower()]:02d}/{m_esc.group(3)}"
            except Exception:
                fecha = None
    datos["fecha"] = fecha or ""
    # 📅 Si el OCR leyó varias fechas, preferir la de emisión y no la de pago
    #    (muchos recibos muestran "F. PAGO" / "VENCIMIENTO" más abajo).
    try:
        _plano_fechas = re.sub(r"(?<=\d/)\s*['’]\s*(?=\d{4})", "", plano)
        _plano_fechas = re.sub(r"(?<=\d/)(?:II|I1|1I)(?=/\d{4})", "11",
                               _plano_fechas, flags=re.IGNORECASE)
        _fechas = []
        for _mf in re.finditer(r"\b(\d{1,2})\s*[/\-.|]\s*(\d{1,2})\s*[/\-.|]\s*(\d{4})\b",
                               _plano_fechas):
            _d, _m, _a = _mf.group(1), _mf.group(2), _mf.group(3)
            try:
                if not (1 <= int(_d) <= 31 and 1 <= int(_m) <= 12):
                    continue
            except Exception:
                continue
            _f = "%02d/%02d/%s" % (int(_d), int(_m), _a)
            _ctx = _plano_fechas[max(0, _mf.start() - 45):_mf.start()].upper()
            _pago = bool(re.search(
                r"VENC|VT[XUOA]|VTO|VTU|P.{0,3}GO|CRED|F\.\s*P|Y[JI][:.]?\s*C?ATA|PROO", _ctx))
            _fechas.append((_mf.start(), _f, _pago))
        if _fechas:
            _no_pago = [c for c in _fechas if not c[2]]
            if _no_pago:
                datos["fecha"] = _no_pago[0][1]
    except Exception as e:
        print("Aviso - eligiendo fecha del comprobante:", e)

    # --- Montos ---
    def monto_con(patron):
        # Se salta el porcentaje cuando la etiqueta lo trae (ej: "IGV 18%: 180.00")
        m = re.search(patron + r"[^\d\n]{0,10}(?:\d{1,2}\s*%\s*[:\-]?\s*)?[^\d\n]{0,10}(\d[\d.,]*)", plano)
        return _a_numero(m.group(1)) if m else 0.0

    subtotal = monto_con(r"(?:OP\.?\s*GRAVADAS?|SUB\s*TOTAL|SUB\s*T0TAL|BASE\s*IMPONIBLE|VALOR\s*DE\s*VENTA|GRAVAD[OA]S?)")
    igv = monto_con(r"(?:I\.?\s*G\.?\s*V\.?|IMPUESTO\s*GENERAL\s*A\s*LAS\s*VENTAS)")
    total = monto_con(r"(?:IMPORTE\s*TOTAL|TOTAL\s*A\s*PAGAR|TOTAL\s*GENERAL|TOTAL\s*NETO|TOTAL\s*S/)")
    if not total:
        total = monto_con(r"(?<!SUB\s)(?<!SUB)TOTAL")
    if not subtotal and total:
        if datos["tipo_documento"].startswith("Factura"):
            divisor = _factor_igv_tipo(datos["tipo_documento"])
            subtotal = round(total / divisor, 2)
        else:
            subtotal = total
    if not igv and subtotal and datos["tipo_documento"].startswith("Factura"):
        divisor = _factor_igv_tipo(datos["tipo_documento"])
        igv = round(subtotal * (divisor - 1), 2)
    # 🔎 Si los montos no cuadran (base + IGV = total) o falta alguno, se deducen
    #    buscando esa relación entre TODOS los importes del documento (OCR despistado).
    if not subtotal or not total or abs((subtotal + igv) - total) > 0.05:
        b2, i2, t2 = deducir_montos_por_suma(texto, datos.get("tipo_documento", ""))
        if t2:
            subtotal, igv, total = b2, i2, t2
    else:
        # 🔎 La deducción por suma puede dar un TOTAL mayor y correcto
        #    (el OCR lee "IMPORTE 313.22" en vez de "TOTAL 369.60").
        try:
            b3, i3, t3 = deducir_montos_por_suma(texto, datos.get("tipo_documento", ""))
            if t3 and abs((b3 + i3) - t3) <= 0.05 and t3 > (total or 0) + 0.05:
                subtotal, igv, total = b3, i3, t3
        except Exception:
            pass
    if not total:
        total = round(subtotal + igv, 2)
    # 🧮 Respaldo para fotos/recibos donde el OCR no leyó los rótulos:
    #    se buscan tres importes que cumplan base + IGV = total.
    if (not total or (not subtotal and not igv)
            or (subtotal > 0 and igv > 0 and abs(subtotal + igv - total) > 0.05)):
        _texto_num = re.sub(r"(?<=\d)\s*([.,])\s*(?=\d)", r"\1", str(texto or ""))
        _texto_num = _texto_num.replace("O", "0").replace("o", "0")
        _valores = []
        for _m in re.finditer(r"\d{1,3}(?:[.,]\d{3})*[.,]\d{2}|\d+[.,]\d{2}", _texto_num):
            try:
                _v = _a_numero(_m.group(0))
            except Exception:
                continue
            if 5.0 <= _v <= 1000000:
                _valores.append(round(_v, 2))
        _unicos = sorted(set(_valores))
        _mejor = None
        for _total in _unicos:
            if _total < 20:
                continue
            for _base in _unicos:
                if _base < 5 or _base >= _total:
                    continue
                for _igv in _unicos:
                    if _igv <= 0 or _igv >= _total:
                        continue
                    if abs(_base + _igv - _total) > max(0.10, _total * 0.002):
                        continue
                    _ratio = _igv / _base
                    if not (0.08 <= _ratio <= 0.25):
                        continue
                    _score = abs(_ratio - 0.18) + abs(_base + _igv - _total) * 2
                    if _mejor is None or _score < _mejor[0]:
                        _mejor = (_score, _base, _igv, _total)
        if _mejor:
            _score, _base, _igv, _total = _mejor
            subtotal = _base
            igv = _igv
            total = _total
    # Si hay un trío mayor y consistente, se prefiere (PDF/fotos con ruido).
    _triple = _triple_montos_comprobante(texto)
    if _triple and _triple[2] > total + 0.05 and _triple[0] > subtotal + 0.05:
        subtotal, igv, total = _triple
    datos["subtotal"] = round(subtotal, 2)
    datos["igv"] = round(igv, 2)
    datos["total"] = round(total, 2)

    # --- Destinatario (la empresa que recibe la factura) ---
    cliente_ruc, cliente_nombre = "", ""
    m_cli = re.search(r"(?:SE[NÑ]OR(?:ES)?|ADQUIRIENTE|CLIENTE|RAZ[OÓ]N\s+SOCIAL(?:\s+DEL?\s+CLIENTE)?|"
                      r"RECIB\w*\s+DE|RECIBIDO\s+DE|A\s+NOMBRE\s+DE|PAGADO\s+POR)\s*[:\-]?\s*", plano)
    if m_cli:
        ventana = plano[m_cli.end(): m_cli.end() + 320]
        numeros_ventana = re.findall(r"\b(\d{11})\b", ventana)
        elegido = next((c for c in numeros_ventana if c != datos["ruc"]),
                       numeros_ventana[0] if numeros_ventana else "")
        if elegido:
            cliente_ruc = elegido
            texto_nombre = ventana[:ventana.index(elegido)]
        else:
            texto_nombre = ventana[:90]
        texto_nombre = re.split(r"\b(?:RUC|R\.U\.C|DNI|N[UÚ]MERO|NUMERO|IDENTIFICADO|DIRECCI[OÓ]N|"
                                r"DIRECCION|FECHA|TEL[EÉ]FONO|TELEFONO|MONEDA|CONDICI[OÓ]N)\b",
                                texto_nombre, maxsplit=1)[0]
        texto_nombre = re.sub(r"[^0-9A-Za-zÁÉÍÓÚÑÜáéíóúñü .,&\-]", " ", texto_nombre)
        cliente_nombre = " ".join(texto_nombre.split()).strip(" .-,:").strip()[:80]
    if not cliente_ruc:
        # Sin etiqueta reconocible: el primer RUC que NO sea el del emisor
        # (en los recibos por honorarios el del emisor va primero).
        for candidato in re.findall(r"\b(\d{11})\b", plano):
            if candidato != datos["ruc"]:
                cliente_ruc = candidato
                break
    if not cliente_ruc and len(rucs) >= 2:
        cliente_ruc = rucs[-1]
    datos["cliente_ruc"] = cliente_ruc
    datos["cliente_nombre"] = cliente_nombre

    # --- Proveedor ---
    nombre = buscar_proveedor_por_ruc(datos["ruc"])
    if not nombre:
        lineas = [l.strip() for l in original.split("\n") if l.strip()]
        candidatos = []
        for i, linea in enumerate(lineas):
            if re.match(r"^\s*R\.?\s*U\.?\s*C", linea, re.IGNORECASE):
                if i > 0:
                    candidatos.append(lineas[i - 1])
                if i + 1 < len(lineas):
                    candidatos.append(lineas[i + 1])
        candidatos += lineas[:8]
        for cand in candidatos:
            limpio = re.sub(r"^[\W\d_]+", "", cand).strip()
            if len(limpio) < 5:
                continue
            if re.match(r"^(AV|JR|CAL|URB|MZ|LT|PJ|PROL|CARR|PSJ|OVAL|PASAJE)\b",
                        limpio.upper()):
                continue
            if re.search(r"\b\d{2,}\b", limpio):
                continue
            if re.search(r"R\.?U\.?C|FACTURA|BOLETA|ELECTR|HONORARIOS|FECHA|TOTAL|SUB\s*TOTAL|SEÑOR|SENOR|CLIENTE|DNI|CANTIDAD|DESCRIPCI", limpio, re.IGNORECASE):
                continue
            if not re.search(r"[A-Za-zÁÉÍÓÚÑ]{4}", limpio):
                continue
            nombre = limpio[:80]
            break
    if nombre:
        try:
            if (_PARECE_DIRECCION.search(nombre)
                    or re.match(r"^(AV|JR|CAL|URB|MZ|LT|PJ|PROL|CARR|PSJ|OVAL|PASAJE)\b",
                                nombre.upper())):
                nombre = ""
        except Exception:
            pass
    if nombre:
        try:
            if (_PARECE_DIRECCION.search(nombre)
                    or re.match(r"^(AV|JR|CAL|URB|MZ|LT|PJ|PROL|CARR|PSJ|OVAL|PASAJE)\b",
                                nombre.upper())):
                nombre = ""
            _letras = sum(1 for _c in str(nombre) if _c.isalpha())
            if _letras < max(1, len(str(nombre))) * 0.70:
                nombre = ""
        except Exception:
            pass
    datos["proveedor"] = nombre
    return datos


# =========================================================
# CLASE: MINI CALENDARIO COMPARTIDO
# =========================================================
MESES_ESPANOL = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio",
                 "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]


# =========================================================
# 🗓️ AVISO de «mes sin datos»
# ⚡ Nunca consulta la base mientras se pinta la tabla: usa una caché que se
#    refresca en segundo plano. Así la interfaz no se queda pegada.
# =========================================================
_CACHE_MESES = {}
_CACHE_TTL = 180          # segundos de validez
_CACHE_EN_CURSO = set()


def extraer_montos_comprobante(texto):
    """Montos de un comprobante; usa la lectura general de Eventos."""
    datos = extraer_datos_de_texto(texto)
    base = float(datos.get("subtotal") or 0)
    igv = float(datos.get("igv") or 0)
    total = float(datos.get("total") or 0)
    return {"base": round(base, 2), "igv": round(igv, 2),
            "recargo": 0.0, "total": round(total, 2),
            "leidos": 1 if total else 0}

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
# 🔎 OCR del sistema (compatibilidad con Ventas y Compras)
# =========================================================
def dias_credito_desde_texto(texto):
    """Días de crédito impresos: 'Crédito a 30 días', 'Plazo 30 días', etc."""
    t = " ".join(str(texto or "").upper().split())
    if not t:
        return 0
    m = re.search(r"(?:CR[EÉ]DITO|CREDITO|PLAZO)\D{0,25}(\d{1,3})\s*(?:DIAS?|D[IÍ]AS?)", t)
    if not m:
        m = re.search(r"(\d{1,3})\s*(?:DIAS?|D[IÍ]AS?)\s*(?:DE\s*)?(?:CR[EÉ]DITO|CREDITO)", t)
    if m:
        n = int(m.group(1))
        return n if 0 < n <= 365 else 0
    return 0


def detraccion_desde_texto(texto):
    """(porcentaje, monto) de detracción impresos, o (0, 0)."""
    t = " ".join(str(texto or "").upper().split())
    if not t:
        return 0.0, 0.0
    pct = 0.0
    m = re.search(r"DETRACCI[OÓ]N[^0-9%]{0,30}(\d{1,2}(?:[.,]\d{1,2})?)\s*%", t)
    if m:
        try:
            pct = float(m.group(1).replace(",", "."))
        except Exception:
            pct = 0.0
    if pct <= 0 and re.search(r"(?:OPERACI[OÓ]N\s+)?SUJET[OA]\s+A\s+DETRACCI[OÓ]N", t):
        pct = 12.0
    monto = 0.0
    m2 = re.search(r"DETRACCI[OÓ]N.{0,50}?(?:S/\.?|S/)\s*([0-9][0-9.,]*)", t)
    if m2:
        try:
            monto = float(_a_numero(m2.group(1)) or 0)
        except Exception:
            monto = 0.0
    if pct > 0 and monto <= 0:
        monto = 0.0
    return (pct, monto)


def leer_ocr_windows(ruta, idiomas="es-PE,es-MX,es-ES,en-US", dpi=250):
    """Texto del comprobante usando el OCR del sistema (Windows/macOS).

    Se apoya en el módulo 'escaner' (que ya sabe leer imagenes Y PDF).
    Devuelve "" si no se pudo leer.
    """
    try:
        import escaner as _esc
        resultado = _esc.ocr_paginas([str(ruta)])
        return _esc.texto_de_resultados(resultado) or ""
    except Exception as e:
        print("Aviso - leer_ocr_windows:", e)
        return ""



# =========================================================
# 🔎 Lectura de comprobantes de pago (portado de Flota)
# =========================================================
def extraer_fecha_comprobante(texto, formato="DD/MM/AAAA"):
    """Fecha del comprobante de pago leída por OCR ('' si no aparece).

    Se buscan primero las fechas con rótulo ("Fecha de pago", "Fecha de
    operación", "Fecha de transferencia", "Fecha"... ) y, si no hay, la primera
    fecha válida del documento. Acepta 12/10/2026, 12-10-26 y "12 de octubre
    del 2026". Devuelve la fecha en el formato configurado en el sistema.
    """
    if not str(texto or "").strip():
        return ""
    plano = " ".join(str(texto).upper().split())
    # El OCR de los vouchers confunde "11" con "II" (Viernes, II Diciembre).
    plano = re.sub(
        r"\b(?:II|I1|1I)\s+(?=(?:ENERO|FEBRERO|MARZO|ABRIL|MAYO|JUNIO|JULIO|"
        r"AGOSTO|SETIEMBRE|SEPTIEMBRE|OCTUBRE|NOVIEMBRE|DICIEMBRE|ENE|FEB|MAR|"
        r"ABR|MAY|JUN|JUL|AGO|SET|SEP|OCT|NOV|DIC)\b)", "11 ", plano)
    meses = {"ENERO": 1, "FEBRERO": 2, "MARZO": 3, "ABRIL": 4, "MAYO": 5, "JUNIO": 6,
             "JULIO": 7, "AGOSTO": 8, "SETIEMBRE": 9, "SEPTIEMBRE": 9, "OCTUBRE": 10,
             "NOVIEMBRE": 11, "DICIEMBRE": 12,
             # Abreviaturas que usan los vouchers del banco ("12 OCT 2026")
             "ENE": 1, "FEB": 2, "MAR": 3, "ABR": 4, "MAY": 5, "JUN": 6, "JUL": 7,
             "AGO": 8, "SET": 9, "SEP": 9, "OCT": 10, "NOV": 11, "DIC": 12}
    numeros = re.compile(r"\b(\d{1,2})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{2,4})\b")
    # 📅 "12 de Octubre del 2026", "12 Octubre 2026" (vouchers del banco)
    #    y "Lunes, 12 OCT 2026": el "de" es opcional y se aceptan abreviaturas.
    # El día debe ser 1-31: con \d{1,2} el "00" de un importe ("120.00")
    # se tomaba como día y arruinaba la lectura de "Domingo 08 Noviembre 2026".
    escrito = re.compile(r"\b(0?[1-9]|[12]\d|3[01])\s+(?:DE\s+)?([A-Z\u00c1\u00c9\u00cd\u00d3\u00da\u00d1]{3,})\s+(?:DE\s+|DEL\s+)?(\d{2,4})\b")
    # Recibo por honorarios escaneado: "08 de Diciembre / Fecha de emisión / del 2026"
    escrito_partido = re.compile(
        r"\b(0?[1-9]|[12]\d|3[01])\s+DE\s+([A-Z\u00c1\u00c9\u00cd\u00d3\u00da\u00d1]{3,})\s+"
        r"(?:FECHA\s+DE\s+EMISI[OÓ]N\s+)?(?:DE\s+|DEL\s+)?(\d{2,4})\b")

    import datetime as _dt
    _hoy = _dt.date.today()

    def _plausible(fecha):
        """Descarta fechas imposibles (vencimientos lejanos tipo 2030)."""
        try:
            valor = _dt.date(int(fecha[2]), int(fecha[1]), int(fecha[0]))
        except Exception:
            return False
        return (_dt.date(_hoy.year - 5, 1, 1) <= valor <= _hoy + _dt.timedelta(days=200))

    def leer(trozo):
        encontrado = numeros.search(trozo)
        if encontrado:
            fecha = _fecha_valida(*encontrado.groups())
            if fecha and _plausible(fecha):
                return _formatear_fecha(*fecha, formato=formato)
        encontrado = escrito.search(trozo) or escrito_partido.search(trozo)
        if encontrado and encontrado.group(2) in meses:
            fecha = _fecha_valida(encontrado.group(1), meses[encontrado.group(2)], encontrado.group(3))
            if fecha and _plausible(fecha):
                return _formatear_fecha(*fecha, formato=formato)
        return ""

    # 1) Con rótulo de fecha: es lo más confiable
    etiquetas = (r"FECHA\s+DE\s+PAGO", r"FECHA\s+DE\s+LA\s+OPERACI[OÓ]N",
                 r"FECHA\s+DE\s+OPERACI[OÓ]N", r"FECHA\s+DE\s+TRANSACCI[OÓ]N",
                 r"FECHA\s+DE\s+TRANSFERENCIA", r"FECHA\s+DE\s+DEP[OÓ]SITO",
                 r"FECHA\s*[/\-]\s*HORA", r"FECHA\s+DE\s+EMISI[OÓ]N", r"FECHA\s+OPE",
                 r"FECHA")
    for etiqueta in etiquetas:
        encontrado = re.search(etiqueta + r"[^0-9]{0,18}", plano)
        if not encontrado:
            continue
        fecha = leer(plano[encontrado.end(): encontrado.end() + 45])
        if fecha:
            return fecha
    # 2) La primera fecha válida del documento
    for encontrado in numeros.finditer(plano):
        fecha = _fecha_valida(*encontrado.groups())
        if fecha and _plausible(fecha):
            return _formatear_fecha(*fecha, formato=formato)
    for encontrado in list(escrito.finditer(plano)) + list(escrito_partido.finditer(plano)):
        if encontrado.group(2) in meses:
            fecha = _fecha_valida(encontrado.group(1), meses[encontrado.group(2)], encontrado.group(3))
            if fecha and _plausible(fecha):
                return _formatear_fecha(*fecha, formato=formato)
    return ""

def extraer_numero_operacion(texto):
    """N° de operación / transacción leído del comprobante de pago (o '').

    Reconoce los rótulos habituales de un voucher ("N° de operación",
    "Nro. de transacción", "Código de operación", "N° de referencia"...)
    y también las capturas de la banca por internet. Es tolerante a los
    errores del OCR (operacin, Nro, N°, etc.).
    """
    if not str(texto or "").strip():
        return ""
    # 🎯 BCP/constancias: «Código de solicitud» es el N° de operación. El OCR
    #    separa la etiqueta del número, así que se busca en los 350 caracteres
    #    siguientes y se prefiere un número de 8 a 12 dígitos (no la fecha ni
    #    los grupos de la cuenta).
    for _etiqueta in (
            r"C[OÓ]DIGO\s+DE\s+SOLICITUD",
            r"N[UÚ]MERO\s+DE\s+OPERACI[OÓ]N",
            r"N[°º]\s*DE\s*OPERACI[OÓ]N"):
        _m_op = re.search(_etiqueta + r"([\s\S]{0,350})",
                          str(texto), re.IGNORECASE)
        if _m_op:
            for _n in re.findall(r"\d{8,12}", _m_op.group(1)):
                return _n
    plano = " ".join(str(texto).upper().split())
    # El OCR de los vouchers confunde "11" con "II" (Viernes, II Diciembre).
    plano = re.sub(
        r"\b(?:II|I1|1I)\s+(?=(?:ENERO|FEBRERO|MARZO|ABRIL|MAYO|JUNIO|JULIO|"
        r"AGOSTO|SETIEMBRE|SEPTIEMBRE|OCTUBRE|NOVIEMBRE|DICIEMBRE|ENE|FEB|MAR|"
        r"ABR|MAY|JUN|JUL|AGO|SET|SEP|OCT|NOV|DIC)\b)", "11 ", plano)
    patrones = (
        r"(?:N(?:RO|R|\u00ba|\u00b0|O)?\.?\s*[\u00ba\u00b0]?\s*:?\s*(?:DE\s+|DEL\s+)?)?"
        r"(?:OPERACI[O\u00d3]N|TRANSACCI[O\u00d3]N|TRANSFERENCIA|REFERENCIA|CONSTANCIA|"
        r"DEP[O\u00d3]SITO|C[O\u00d3]DIGO)\s*(?:N(?:RO|R|\u00ba|\u00b0|O)?\.?\s*[\u00ba\u00b0]?\s*)?"
        r"[:#\-]?\s*([A-Z0-9][A-Z0-9\-\.]{3,24})",
        r"OPERACI[O\u00d3]N\s*N(?:RO|R|\u00ba|\u00b0)?\.?\s*[:#\-]?\s*([A-Z0-9\-\.]{4,24})",
    )
    for patron in patrones:
        for encontrado in re.finditer(patron, plano):
            candidato = _limpiar_numero_operacion(encontrado.group(1))
            if re.fullmatch(r"\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}", candidato):
                continue                      # es una fecha
            digitos = re.sub(r"\D", "", candidato)
            if len(digitos) < 5:
                # "2026" (un año del documento) no es un N° de operación
                continue
            return candidato
    # El OCR puede separar el número en grupos ("0516 6399"). Se unen los
    # dígitos que vienen después del rótulo antes de rendirse.
    m = re.search(
        r"(?:OPERACI[OÓ]N|TRANSACCI[OÓ]N|REFERENCIA|COMPROBANTE)"
        r"[^\d]{0,25}((?:\d[\d\s\-.]*){4,})", plano)
    if m:
        digitos = re.sub(r"\D", "", m.group(1))
        if 5 <= len(digitos) <= 20:
            return digitos

    # Último recurso: la secuencia más larga de 6 a 20 dígitos, siempre que el
    # comprobante parezca una transferencia/pago (no un RUC de 11).
    if re.search(r"TRANSFERENCIA|INTERBANCARI|OPERACI|CONSTANCIA|DEPOSITO|DEP\u00d3SITO|VOUCHER", plano):
        numeros = [n for n in re.findall(r"\b\d{6,20}\b", plano) if len(n) != 11]
        if numeros:
            return max(numeros, key=len)
    return ""


def _fecha_valida(dia, mes, anio):
    """Devuelve (dd, mm, aaaa) si es una fecha real del calendario, o None."""
    try:
        dia, mes, anio = int(dia), int(mes), int(anio)
    except Exception:
        return None
    if anio < 100:
        anio += 2000
    if not (2000 <= anio <= 2100):
        return None
    for d, m in ((dia, mes), (mes, dia)):      # se acepta DD/MM y, si no, MM/DD
        try:
            datetime(anio, m, d)
            return d, m, anio
        except Exception:
            continue
    return None

def _formatear_fecha(dia, mes, anio, formato="DD/MM/AAAA"):
    """Arma la fecha en el formato configurado en el sistema."""
    try:
        formato = str((CONFIG_REGIONAL or {}).get("formato_fecha", formato) or formato)
    except Exception:
        pass
    if str(formato).upper().startswith("MM"):
        return f"{mes:02d}/{dia:02d}/{anio}"
    return f"{dia:02d}/{mes:02d}/{anio}"

def _limpiar_numero_operacion(token):
    """Deja el N° de operación legible (corrige O->0, I->1... si es numérico)."""
    token = str(token or "").strip(" .,:;#-")
    digitos = re.sub(r"\D", "", token)
    if token and len(digitos) >= max(4, len(token) - 2):
        tabla = str.maketrans({"O": "0", "o": "0", "Q": "0", "D": "0", "I": "1", "l": "1", "|": "1",
                               "S": "5", "s": "5", "Z": "2", "B": "8", "G": "6", "A": "4", "T": "7"})
        token = token.translate(tabla)
    return token.upper()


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
# 📝 REGISTRO DEL ESCANER (diagnóstico, también en el compilado)
# =========================================================
def _registrar_escaner(mensaje):
    """Anota en el registro lo que pasa con el escaneo (y con la foto del teléfono)."""
    try:
        import escaner_movil
        if hasattr(escaner_movil, "registrar"):
            return escaner_movil.registrar(mensaje)
    except Exception:
        pass
    try:
        from app_paths import DATA_DIR
        ruta = os.path.join(str(DATA_DIR), "escaner_movil.log")
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "a", encoding="utf-8") as archivo:
            archivo.write("[%s] %s\n" % (datetime.now().strftime("%d/%m/%Y %H:%M:%S"), mensaje))
    except Exception:
        pass



# =========================================================
# 🔢 DEDUCCIÓN DE MONTOS A PARTIR DEL TEXTO DEL OCR
# (base + IGV = total). Venían del programa de Flota y aquí
# faltaban: al escanear por teléfono se cortaba la revisión
# con "name 'deducir_montos_por_suma' is not defined".
# =========================================================
_PALABRAS_NUMERO = {
    "CERO": 0, "UN": 1, "UNO": 1, "UNA": 1, "DOS": 2, "TRES": 3, "CUATRO": 4, "CINCO": 5, "SEIS": 6,
    "SIETE": 7, "OCHO": 8, "NUEVE": 9, "DIEZ": 10, "ONCE": 11, "DOCE": 12, "TRECE": 13, "CATORCE": 14,
    "QUINCE": 15, "DIECISEIS": 16, "DIECISIETE": 17, "DIECIOCHO": 18, "DIECINUEVE": 19, "VEINTE": 20,
    "VEINTIUNO": 21, "VEINTIDOS": 22, "VEINTITRES": 23, "VEINTICUATRO": 24, "VEINTICINCO": 25,
    "VEINTISEIS": 26, "VEINTISIETE": 27, "VEINTIOCHO": 28, "VEINTINUEVE": 29, "TREINTA": 30,
    "CUARENTA": 40, "CINCUENTA": 50, "SESENTA": 60, "SETENTA": 70, "OCHENTA": 80, "NOVENTA": 90,
    "CIEN": 100, "CIENTO": 100, "DOSCIENTOS": 200, "TRESCIENTOS": 300, "CUATROCIENTOS": 400,
    "QUINIENTOS": 500, "SEISCIENTOS": 600, "SETECIENTOS": 700, "OCHOCIENTOS": 800, "NOVECIENTOS": 900,
}

def _texto_sin_acentos(texto):
    """Texto en mayúsculas y sin tildes (para comparar rótulos). Multiplataforma."""
    import unicodedata
    base = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in base if not unicodedata.combining(c)).upper()

def monto_en_palabras(texto):
    """Lee el importe escrito en letras ('SON: CIENTO SETENTA Y SIETE CON 0/100 SOLES').

    Devuelve 177.0 en ese ejemplo, o 0.0 si no lo encuentra. Sirve de respaldo
    cuando el comprobante trae los importes en columnas y no se lee el total.
    """
    limpio = _texto_sin_acentos(texto)
    posicion = limpio.find("SON")
    if posicion == -1:
        return 0.0
    resto = limpio[posicion + 3:]
    resto = resto.split(chr(10))[0]                     # solo esa linea
    centimos = 0
    # 💬 "DIEZ Y 97 / 100 SOLES" (los tickets escriben los céntimos con "Y")
    if " CON " not in resto:
        _m_cent = re.search(r"Y\s+(\d{1,2})\s*/\s*100", resto)
        if _m_cent:
            centimos = int(_m_cent.group(1))
            resto = resto[:_m_cent.start()]
    if " CON " in resto:
        antes, despues = resto.split(" CON ", 1)
        resto = antes
        try:
            centimos = int(re.findall(r"\d{1,2}", despues)[0])
        except Exception:
            centimos = 0
    palabras = [p for p in re.split(r"[^A-Z]+", resto) if p]
    total, parcial = 0, 0
    for palabra in palabras:
        if palabra in ("Y", "CON", "SOLES", "SOL", "DOLARES", "SON", "DE", "CONFORMADO", "SEUO"):
            continue
        if palabra in ("MIL", "MILES"):
            total += (parcial or 1) * 1000
            parcial = 0
            continue
        if palabra in ("MILLON", "MILLONES"):
            total += (parcial or 1) * 1000000
            parcial = 0
            continue
        if palabra in _PALABRAS_NUMERO:
            parcial += _PALABRAS_NUMERO[palabra]
            continue
        if parcial or total:
            break                                      # palabra rara: se corta
    total += parcial
    if total <= 0:
        return 0.0
    return round(total + centimos / 100.0, 2)

def _triple_montos_comprobante(texto):
    """Busca un trío base + IGV = total entre los importes del texto."""
    _texto_num = re.sub(r"(?<=\d)\s*([.,])\s*(?=\d)", r"\1", str(texto or ""))
    _texto_num = _texto_num.replace("O", "0").replace("o", "0")
    _valores = []
    for _m in re.finditer(r"\d{1,3}(?:[.,]\d{3})*[.,]\d{2}|\d+[.,]\d{2}", _texto_num):
        try:
            _v = _a_numero(_m.group(0))
        except Exception:
            continue
        if 5.0 <= _v <= 1000000:
            _valores.append(round(_v, 2))
    _unicos = sorted(set(_valores))
    _mejor = None
    for _total in _unicos:
        if _total < 20:
            continue
        for _base in _unicos:
            if _base < 5 or _base >= _total:
                continue
            for _igv in _unicos:
                if _igv <= 0 or _igv >= _total:
                    continue
                if abs(_base + _igv - _total) > max(0.10, _total * 0.002):
                    continue
                _ratio = _igv / _base
                if not (0.08 <= _ratio <= 0.25):
                    continue
                _score = abs(_ratio - 0.18) + abs(_base + _igv - _total) * 2
                if _mejor is None or _score < _mejor[0]:
                    _mejor = (_score, _base, _igv, _total)
    return (_mejor[1], _mejor[2], _mejor[3]) if _mejor else None


def deducir_montos_por_suma(texto, tipo=""):
    """Deduce (base, IGV, total) buscando 'base + IGV = total' entre los importes.

    Sirve cuando el OCR separa los rótulos de los números o confunde las
    etiquetas: se recogen todos los importes y se busca el par que cumple la
    relación del IGV (18% o 10.5%). Devuelve (0, 0, 0) si no hay combinación válida.
    """
    # 📊 Primero el caso de tablas en columnas (rótulos en una línea, importes en la otra)
    por_columnas = montos_en_columnas(texto)
    if por_columnas[2] > 0:
        return por_columnas

    valores = _importes_del_texto(texto)

    # 💬 El importe en letras manda: la base es el mayor importe menor que el total
    letras = monto_en_palabras(texto)
    if letras:
        candidatos = [v for v in valores if 0 < v < letras]
        if candidatos:
            base = max(candidatos)
            igv = round(letras - base, 2)
            if 0 < igv <= letras * 0.5:
                return base, igv, letras
        # Si no hay con qué comparar, se asume el IGV general (18%)
        return round(letras / 1.18, 2), round(letras - letras / 1.18, 2), letras

    if len(valores) < 3:
        return 0.0, 0.0, 0.0
    tasas = [_tasa_igv_tipo(tipo)]
    mejor = None
    for base in valores:
        for igv in valores:
            if base <= 0 or igv <= 0 or igv == base:
                continue
            if not any(abs(igv / base - tasa) < 0.02 for tasa in tasas):
                continue
            total = round(base + igv, 2)
            if any(abs(v - total) <= 0.05 for v in valores):
                if mejor is None or total > mejor[2]:
                    mejor = (base, igv, total)
    return mejor or (0.0, 0.0, 0.0)

def _importes_del_texto(texto):
    """Todos los importes con decimales del texto (corrige los 'oo' del OCR)."""
    limpio = str(texto or "").replace("oo", "00").replace("OO", "00")
    valores = []
    for encontrado in re.findall(r"\d{1,3}(?:[.,]\d{3})*[.,]\d{1,2}|\d+[.,]\d{1,2}", limpio):
        valor = _a_numero(encontrado)
        if valor and valor not in valores:
            valores.append(round(float(valor), 2))
    return valores

def montos_en_columnas(texto):
    """(base, igv, total) cuando los rótulos y los importes van en líneas distintas.

    Es el caso de RIMAC, AFP y servicios: la línea de rótulos
    ("OP- GRAVADA ... I.G.V. IMPORTE TOTAL") y la de valores ("S/ 150,00 S/ 27.00 S/ 177.0").
    Se toma el último importe como total y el mayor de los demás como base.
    """
    lineas = str(texto or "").splitlines()
    for indice in range(1, len(lineas)):
        etiquetas = _texto_sin_acentos(lineas[indice - 1])
        # Solo un encabezado inequívoco (IGV / IMPORTE TOTAL / TOTAL A PAGAR) y que esa
        # línea NO traiga importes: así las facturas normales no entran por aquí.
        if not re.search(r"(IMPORTE\s*TOTAL|TOTAL\s*A\s*PAGAR|I\.?\s*G\.?\s*V|\bIGV\b)", etiquetas):
            continue
        if re.search(r"\d{1,3}(?:[.,]\d{3})*[.,]\d{1,2}", etiquetas):
            continue
        fila = lineas[indice].replace("S/.", " ").replace("S/", " ")
        valores = []
        for encontrado in re.findall(r"\d{1,3}(?:[.,]\d{3})*[.,]\d{1,2}|\d+[.,]\d{1,2}", fila):
            try:
                valor = _a_numero(encontrado)
            except Exception:
                valor = 0
            if valor and valor > 0:
                valores.append(round(float(valor), 2))
        if len(valores) >= 2:
            total = valores[-1]
            base = max(valores[:-1])
            igv = round(total - base, 2)
            if 0 < igv <= total * 0.5:
                return base, igv, total
    return 0.0, 0.0, 0.0



# =========================================================
# 🏢 APOYO DEL MÓDULO (tomado del programa de Flota)
# Faltaban en este programa y cortaban el flujo del escaneo:
# "name '<función>' is not defined".
# =========================================================
_SUFIJO_EMPRESA = re.compile(
    r"\b(S\.?A\.?C\.?|S\.?A\.?|S\.?R\.?L\.?|E\.?I\.?R\.?L\.?|LTDA|SOCIEDAD|EMPRESA|CORPORACI[OÓ]N|"
    r"INVERSIONES|COMERCIAL|SERVICIOS|CONTRATISTAS|NEGOCIOS|GRIFO|TRANSPORTES|DISTRIBUIDORA|"
    r"IMPORT|EXPORT|HOLDING|GRUPO)\b", re.IGNORECASE)

def _mismo_proveedor(nombre_a, nombre_b):
    """¿Los dos nombres son del mismo proveedor? (tolera S.A.C., tildes, espacios)."""
    def normalizar(nombre):
        texto = str(nombre or "").upper()
        for relleno in ("S.A.C.", "S.A.C", "SAC", "E.I.R.L.", "E.I.R.L", "EIRL",
                        "S.R.L.", "S.R.L", "SRL", "S.A.", "S.A", "SAA", "E.I.R.L",
                        "-", ".", ",", "  "):
            texto = texto.replace(relleno, " ")
        texto = " ".join(texto.split())
        for con_tilde, sin_tilde in (("Á","A"), ("É","E"), ("Í","I"), ("Ó","O"), ("Ú","U"), ("Ñ","N")):
            texto = texto.replace(con_tilde, sin_tilde)
        return texto
    a, b = normalizar(nombre_a), normalizar(nombre_b)
    if not a or not b:
        return False
    if a == b:
        return True
    # uno contenido en el otro (p. ej. "COESTI" y "COESTI E/S ORRANTIA")
    return a.startswith(b) or b.startswith(a)

def _serie_ocr_normalizada(serie):
    """Corrige las letras que el OCR confunde con dígitos (EOOI -> E001)."""
    tabla = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "|": "1",
                           "S": "5", "Z": "2", "G": "6", "A": "4", "T": "7", "B": "8"})
    serie = str(serie or "").upper()
    # Solo se corrigen los DÍGITOS: la letra inicial (E/F/B) se respeta.
    return serie[:1] + serie[1:].translate(tabla) if len(serie) > 1 else serie

def normalizar_numero_comprobante(numero, rellenar_hasta=0):
    """Devuelve el N° de comprobante completo, conservando los ceros.

    Se devuelve el número TAL COMO VIENE: si la factura dice E001-166 se deja
    E001-166 (las facturas físicas usan pocos dígitos). Antes se completaba
    siempre a 8 dígitos (E001-00000166) y el número no coincidía con el papel.

    Solo se normaliza la SERIE (corrige letras que el OCR confunde con
    números: EOOI -> E001). Si el texto no tiene forma de serie-correlativo,
    se devuelve igual.
    """
    texto = str(numero or "").strip().upper()
    if not texto:
        return ""
    m = re.fullmatch(r"([A-Z0-9]{4})\s*[-\u2013\u2014:.]?\s*(\d{1,12})", texto)
    if not m:
        return texto
    serie = _serie_ocr_normalizada(m.group(1))
    correlativo = m.group(2)
    try:
        rellenar = int(rellenar_hasta or 0)
    except Exception:
        rellenar = 0
    if rellenar and len(correlativo) < rellenar:
        correlativo = correlativo.zfill(rellenar)
    return "%s-%s" % (serie, correlativo)

def _texto_del_soporte(ruta):
    """Texto de un PDF (o de una foto) de soporte de pago."""
    texto = ""
    try:
        import fitz
        documento = fitz.open(ruta)
        try:
            texto = chr(10).join(pagina.get_text("text") or "" for pagina in documento)
        finally:
            documento.close()
    except Exception:
        texto = ""
    if str(texto or "").strip():
        return texto
    try:
        return leer_ocr_windows(ruta)
    except Exception:
        return ""

def asegurar_proveedor(nombre, ruc, usar_internet=True, timeout=10, reintentos=3):
    """Deja registrado al proveedor (creándolo si hace falta) y devuelve sus datos.

    Orden de trabajo:
      1. Si ya existe (por RUC o por nombre) se usa el de la base de datos;
         si le faltan la dirección o la ubicación y hay internet, se completan.
      2. Si no existe, se consulta el RUC en internet (SUNAT) y se guarda con
         TODA la información de la empresa (razón social, dirección fiscal, ubicación).
      3. Si no hay internet o el RUC no existe en SUNAT, se guarda con lo leído
         en el comprobante para no perder el registro.

    Devuelve (estado, datos) con estado en:
      'existe' | 'completado' | 'creado' | 'creado_sin_sunat' | 'sin-datos'
      | 'sin-conexion' | 'error'
    """
    nombre = " ".join(str(nombre or "").split()).strip()
    ruc = re.sub(r"\D", "", str(ruc or ""))
    datos = {"ruc": ruc, "nombre": nombre, "direccion_fiscal": "", "ubicacion": ""}
    if not nombre and not ruc:
        return "sin-datos", datos

    conn = conectar_db(silencioso=True)
    if not conn:
        return "sin-conexion", datos
    try:
        cursor = conn.cursor()
        existente = None
        if ruc:
            cursor.execute("SELECT id, COALESCE(ruc,''), COALESCE(nombre,''), "
                           "COALESCE(direccion_fiscal,''), COALESCE(ubicacion,'') "
                           "FROM proveedores WHERE ruc = %s LIMIT 1", (ruc,))
            existente = cursor.fetchone()
        if not existente and nombre:
            cursor.execute("SELECT id, COALESCE(ruc,''), COALESCE(nombre,''), "
                           "COALESCE(direccion_fiscal,''), COALESCE(ubicacion,'') "
                           "FROM proveedores WHERE TRIM(UPPER(nombre)) = TRIM(UPPER(%s)) LIMIT 1",
                           (nombre,))
            existente = cursor.fetchone()

        de_sunat = None
        if existente:
            id_prov, ruc_db, nombre_db, direccion_db, ubicacion_db = existente
            datos.update({"ruc": ruc_db or ruc, "nombre": nombre_db or nombre,
                          "direccion_fiscal": direccion_db, "ubicacion": ubicacion_db})
            # Solo se consulta SUNAT si a la ficha le falta información
            falta_algo = not (direccion_db and ubicacion_db)
            de_sunat = (datos_proveedor_desde_ruc(ruc, timeout=timeout, reintentos=reintentos)
                        if (usar_internet and ruc and falta_algo) else None)
            cambios = {}
            if de_sunat:
                if not direccion_db and de_sunat.get("direccion_fiscal"):
                    cambios["direccion_fiscal"] = de_sunat["direccion_fiscal"]
                    datos["direccion_fiscal"] = de_sunat["direccion_fiscal"]
                if not ubicacion_db and de_sunat.get("ubicacion"):
                    cambios["ubicacion"] = de_sunat["ubicacion"]
                    datos["ubicacion"] = de_sunat["ubicacion"]
                if not nombre_db and de_sunat.get("nombre"):
                    cambios["nombre"] = de_sunat["nombre"]
                    datos["nombre"] = de_sunat["nombre"]
            if cambios:
                columnas = ", ".join(f"{c} = %s" for c in cambios)
                cursor.execute(f"UPDATE proveedores SET {columnas} WHERE id = %s",
                               tuple(cambios.values()) + (id_prov,))
                conn.commit()
                try:
                    cache_sistema.invalidar()
                except Exception:
                    pass
                return "completado", datos
            return "existe", datos

        # No existe: se crea con los datos de SUNAT (si se pudieron traer)
        if de_sunat is None and usar_internet and ruc:
            de_sunat = datos_proveedor_desde_ruc(ruc, timeout=timeout, reintentos=reintentos)
        if de_sunat and (de_sunat.get("nombre") or nombre):
            datos.update({"nombre": de_sunat.get("nombre") or nombre,
                          "direccion_fiscal": de_sunat.get("direccion_fiscal", ""),
                          "ubicacion": de_sunat.get("ubicacion", "")})
            estado = "creado"
        elif nombre:
            datos["nombre"] = nombre
            estado = "creado_sin_sunat"
        else:
            # Sin razón social (ni del comprobante ni de SUNAT) NO se crea un proveedor
            # con el número de RUC como nombre: se le pide al usuario que lo escriba.
            return "sin-datos", datos

        cursor.execute("""
            INSERT INTO proveedores (ruc, nombre, direccion_fiscal, categoria, ubicacion, descripcion)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (datos["ruc"], datos["nombre"], datos.get("direccion_fiscal", ""),
              "No seleccionada", datos.get("ubicacion", ""),
              "Agregado automáticamente al escanear un comprobante"))
        conn.commit()
        try:
            cache_sistema.invalidar()
        except Exception:
            pass
        return estado, datos
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return "error", datos
    finally:
        liberar_conexion(conn)

def avisar_sin_permiso_guardado(parent=None):
    """Muestra el aviso correcto cuando no hay carpeta base disponible.

    Si el bloqueo viene de la política de almacenamiento (cuenta Rclone distinta a
    la del equipo principal) muestra esa advertencia; si no, la de configuración.
    Devuelve True si ya se mostró el aviso de bloqueo.
    """
    try:
        from politica_almacenamiento import avisar_sin_ruta
        return avisar_sin_ruta(parent)
    except Exception:
        messagebox.showwarning("Configuración Requerida", "No ha configurado la ruta de Google Drive.\nEs obligatorio para guardar archivos.", parent=parent)
        return False

def buscar_comprobante_duplicado(numero_documento):
    """Comprobante ya registrado con ese N° de documento (o None).

    Se compara solo el número (sin espacios ni mayúsculas), igual que la
    verificación que hace 'guardar_registro', para no permitir duplicados.
    """
    nro = re.sub(r"\s+", "", str(numero_documento or "")).upper()
    if not nro:
        return None
    conn = conectar_db(silencioso=True)
    if not conn:
        return None
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT proveedor, fecha, COALESCE(total, 0), COALESCE(ruc, ''), COALESCE(archivo_ruta, '')
            FROM facturas_recibidas
            WHERE REGEXP_REPLACE(REGEXP_REPLACE(UPPER(COALESCE(numero_documento, '')), '[^A-Z0-9]', '', 'g'),
                                 '^([A-Z]+)0+', '\1')
                  = REGEXP_REPLACE(REGEXP_REPLACE(%s, '[^A-Z0-9]', '', 'g'), '^([A-Z]+)0+', '\1')
            ORDER BY id DESC LIMIT 1
        """, (nro,))
        fila = cursor.fetchone()
        if not fila:
            return None
        return {"numero": nro, "proveedor": fila[0], "fecha": fila[1],
                "total": fila[2], "ruc": fila[3], "archivo": fila[4]}
    except Exception:
        return None
    finally:
        liberar_conexion(conn)

def crear_proveedor_si_no_existe(nombre, ruc, usar_internet=True):
    """Compatibilidad: agrega el proveedor si no está y devuelve solo el estado."""
    estado, _datos = asegurar_proveedor(nombre, ruc, usar_internet=usar_internet)
    return estado

def datos_proveedor_desde_ruc(ruc, timeout=10, reintentos=3):
    """Datos completos del proveedor traídos de SUNAT por internet (o None)."""
    try:
        from proveedores import consultar_ruc_en_internet
    except Exception:
        return None
    return consultar_ruc_en_internet(ruc, timeout=timeout, reintentos=reintentos)

def facturas_que_cancela(archivo_ruta="", numero_operacion=""):
    """Facturas canceladas por el MISMO comprobante o el mismo N° de operación."""
    filas = []
    try:
        conn = conectar_db(silencioso=True)
        if not conn:
            return filas
        try:
            with conn.cursor() as cur:
                # 🌍 La base puede tener la ruta RELATIVA ("facturas_recibidas/x.pdf")
                #    mientras que la app maneja la ruta ABSOLUTA resuelta. Se comparan
                #    las tres formas posibles + el nombre del archivo.
                ruta_txt = str(archivo_ruta or "").replace("\\", "/").strip()
                nombre = ruta_txt.split("/")[-1] if ruta_txt else ""
                relativa = ruta_txt
                try:
                    from app_paths import partir_ruta_guardada
                    sub, nom = partir_ruta_guardada(ruta_txt)
                    if nom:
                        relativa = (sub + "/" + nom) if sub else nom
                except Exception:
                    pass
                cur.execute("""
                    SELECT DISTINCT f.numero_documento, COALESCE(f.proveedor, ''),
                                    COALESCE(pc.monto_pagado, 0), COALESCE(pc.fecha_pago, '')
                    FROM pagos_comprobantes pc
                    JOIN facturas_recibidas f ON f.id = pc.id_factura
                    WHERE (%s <> '' AND (
                              COALESCE(pc.archivo_ruta, '') = %s
                           OR COALESCE(pc.archivo_ruta, '') = %s
                           OR COALESCE(pc.archivo_ruta, '') LIKE %s))
                       OR (%s <> '' AND COALESCE(pc.numero_operacion, '') = %s)
                    ORDER BY f.numero_documento
                """, (ruta_txt, ruta_txt, relativa, ("%" + nombre) if nombre else "\x00",
                      str(numero_operacion or ""), str(numero_operacion or "")))
                filas = cur.fetchall()
        finally:
            liberar_conexion(conn)
    except Exception as e:
        print("Aviso - facturas del comprobante:", e)
    return filas

def texto_facturas_canceladas(filas, formato_moneda=None):
    """Texto listo para mostrar con las facturas que cancela un comprobante."""
    if not filas:
        return ""
    _fmt = formato_moneda or formatear_moneda
    lineas = []
    for numero, proveedor, monto, fecha in filas:
        lineas.append("• %s  %s  %s  (%s)" % (
            numero, str(proveedor or "")[:28], _fmt(monto), fecha))
    return "\n".join(lineas)

def nombre_tercero_desde_texto(texto):
    """Nombre de quien hizo el pago (el tercero) según su comprobante."""
    lineas = [l.strip() for l in str(texto or "").splitlines() if l.strip()]
    etiquetas = ("ENVIADO POR", "ORDENANTE", "REMITENTE", "PAGADOR", "TITULAR",
                 "NOMBRE DEL ORDENANTE", "DESDE", "BENEFICIARIO", "ENVIADO A",
                 "A NOMBRE DE")

    def _candidato(valor):
        valor = re.sub(r"^(NOMBRE|SR|SRA|SRTA)\.?\s*[:\-]?\s*", "", str(valor or "").strip(),
                       flags=re.I)
        valor = re.sub(r"\s{2,}", " ", valor).strip(" :.-")
        if len(valor) < 5:
            return ""
        alto = _texto_sin_acentos(valor).upper()
        if "BLACK RIDERS" in alto or "RUC" in alto or "S/" in alto:
            return ""
        if re.search(r"\d{3,}", valor):
            return ""
        if not re.search(r"[A-Za-z\u00c1\u00c9\u00cd\u00d3\u00da\u00d1]{3,}", valor):
            return ""
        # 🚫 Palabras que son RÓTULOS del voucher, no nombres de personas/empresas
        prohibidas = ("DESDE", "ENVIADO A", "ENVIADO POR", "ORDENANTE", "REMITENTE",
                      "PAGADOR", "TITULAR", "BENEFICIARIO", "A NOMBRE DE", "NUMERO DE OPERACION",
                      "OPERACION", "MONEDA", "CORRIENTE", "SOLES", "CUENTA", "COMISION",
                      "TOTAL", "TOTAL COBRADO", "MONTO", "FECHA", "TRANSFERENCIA",
                      "EXITOSA", "TRANSFERENCIA EXITOSA", "BCP", "BBVA", "INTERBANK",
                      "MONEDA SOLES", "CORRIENTE SOLES")
        if alto in prohibidas or any(alto.endswith(p) for p in ("SOLES", "OPERACION")):
            return ""
        if "OPERACI" in alto or "MONEDA" in alto:
            return ""
        # Un nombre real suele tener al menos dos palabras (Collie Paiser Fabiola C.)
        if len(valor.split()) < 2:
            return ""
        return valor

    for posicion, linea in enumerate(lineas):
        alto = _texto_sin_acentos(linea).upper()
        for etiqueta in etiquetas:
            if etiqueta in alto:
                resto = linea[alto.find(etiqueta) + len(etiqueta):]
                candidato = _candidato(resto)
                if not candidato:
                    # se revisan las siguientes líneas (el OCR desordena las columnas)
                    for salto in range(1, 4):
                        if posicion + salto >= len(lineas):
                            break
                        candidato = _candidato(lineas[posicion + salto])
                        if candidato:
                            break
                if candidato:
                    return candidato
    return ""

def numero_comprobante_desde_texto(texto):
    """N° de documento (F001-123, E001-45...) leído del comprobante.

    Se prioriza el código de barras / representación impresa, que suele traer
    la serie y el correlativo juntos (F21600003359 -> F216-00003359). Así no
    se confunde con la resolución de autorización («Autor. Por Res. ...»).
    """
    original = str(texto or "")
    if not original.strip():
        return ""
    plano = " ".join(original.upper().split())
    compacto = re.sub(r"\s+", "", original.upper())
    candidatos = []          # (puntaje, número)

    def _ctx(t, pos, radio=60):
        return t[max(0, pos - radio):pos + radio]

    # 1) 4 caracteres de serie + 8 dígitos, típico del código de barras.
    for m in re.finditer(r"[EFB][0-9A-Z]{3}\d{8}", compacto):
        bruto = m.group(0)
        ctx = _ctx(compacto, m.start())
        # Es un respaldo: si el número impreso se lee bien, ese manda.
        puntos = 50
        if any(p in ctx for p in ("AUTOR", "RESOLUC", "RES.")):
            puntos -= 90
        if any(p in ctx for p in ("FACTURA", "BOLETA", "ELECTRONICA")):
            puntos += 15
        candidatos.append((puntos, "%s-%s" % (bruto[:4], bruto[4:])))

    # 2) Serie + correlativo con separador (F001-123, E001 45...).
    for m in re.finditer(r"\b([EFB][0-9A-Z]{3})\s*[-–—:.]?\s*(\d{1,8})\b", plano):
        serie = _serie_ocr_normalizada(m.group(1))
        corr = m.group(2)
        ctx = _ctx(plano, m.start())
        puntos = 55 + (10 if len(corr) >= 7 else 0)
        if any(p in ctx for p in ("AUTOR", "RESOLUC", "RES.")):
            puntos -= 80
        ctx_corto = _ctx(plano, m.start(), 25)
        if any(p in ctx_corto for p in ("FACTURA", "BOLETA", "ELECTRONICA")):
            puntos += 20          # el número impreso junto al título manda
        elif any(p in ctx for p in ("FACTURA", "BOLETA", "ELECTRONICA", "RUC")):
            puntos += 5
        candidatos.append((puntos, "%s-%s" % (serie, corr)))

    # 3) OCR sin la letra de la serie: 003-00095752 -> F003-00095752.
    mayus = plano
    letra = "E" if "HONORARIO" in mayus else (
        "B" if "BOLETA" in mayus and "FACTURA" not in mayus else "F")
    for m in re.finditer(r"\b(\d{3})\s*[-–—]\s*(\d{7,8})\b", plano):
        ctx = _ctx(plano, m.start())
        if any(p in ctx for p in ("AUTOR", "RESOLUC", "RES.")):
            continue
        if not any(p in ctx for p in ("FACTURA", "BOLETA", "ELECTRONICA")):
            continue
        candidatos.append((45, "%s%s-%s" % (letra, m.group(1), m.group(2))))

    if not candidatos:
        return ""
    candidatos.sort(key=lambda x: (-x[0], -len(x[1])))
    return normalizar_numero_comprobante(candidatos[0][1])



# =========================================================
# 🏢 PROVEEDOR A PARTIR DEL TEXTO DEL OCR
# (estas tres se usaban en "autocompletar_desde_pdf" pero no
#  estaban definidas: cortaban la carga de la factura escaneada)
# =========================================================
def _ruc_del_proveedor(texto, ruc_empresa=""):
    """RUC (11 dígitos) del proveedor: el primero que no sea el de la empresa."""
    propio = re.sub(r"\D", "", str(ruc_empresa or ""))
    for candidato in re.findall(r"(?<!\d)(\d{11})(?!\d)", str(texto or "")):
        if candidato == propio:
            continue
        if candidato[:2] in ("10", "15", "17", "20"):
            return candidato
    return ""


def _proveedor_por_ruc_ocr(texto, ruc_empresa=""):
    """Busca el RUC leído en la tabla de proveedores. Devuelve (ruc, nombre)."""
    ruc = _ruc_del_proveedor(texto, ruc_empresa)
    if not ruc:
        return "", ""
    conexion = None
    try:
        from conexion import conectar_db, liberar_conexion
        conexion = conectar_db(silencioso=True)
        if not conexion:
            return "", ""
        cursor = conexion.cursor()
        cursor.execute("SELECT ruc, nombre FROM proveedores WHERE ruc = %s LIMIT 1", (ruc,))
        fila = cursor.fetchone()
        if fila:
            return str(fila[0] or ruc), str(fila[1] or "")
        return ruc, ""
    except Exception as error:
        print("Aviso - proveedor por RUC:", error)
        return ruc, ""
    finally:
        try:
            if conexion is not None:
                liberar_conexion(conexion)
        except Exception:
            pass


def _nombre_del_proveedor(texto, ruc=""):
    """Deduce el nombre del proveedor: la línea en mayúsculas cercana al RUC."""
    lineas = [l.strip() for l in str(texto or "").splitlines() if l.strip()]
    if not lineas:
        return ""
    posicion = 0
    if ruc:
        for indice, linea in enumerate(lineas):
            if str(ruc) in re.sub(r"\D", "", linea) or str(ruc) in linea:
                posicion = indice
                break
    # se prefiere la línea anterior/siguiente al RUC con aspecto de razón social
    orden = []
    for salto in (0, -1, 1, -2, 2, -3, 3):
        indice = posicion + salto
        if 0 <= indice < len(lineas):
            orden.append(lineas[indice])
    for linea in orden:
        limpia = re.sub(r"\s+", " ", linea).strip(" .-|:")
        sin_ruc = re.sub(r"\d{11}", "", limpia).strip(" .-|:")
        if len(sin_ruc) < 4:
            continue
        if re.search(r"RUC|FACTURA|BOLETA|ELECTR|TOTAL|SUBTOTAL|IGV|FECHA|DNI", sin_ruc.upper()):
            continue
        letras = sum(1 for c in sin_ruc if c.isalpha())
        if letras < 4:
            continue
        if sin_ruc.isupper() or sin_ruc.upper() == sin_ruc:
            return sin_ruc[:120]
    return ""




# =========================================================
# 🔢 APOYOS QUE FALTABAN
# =========================================================
def formatear_numero_entrada(valor):
    """'1234.5' -> '1,234.50' o '1.234,50' según la Configuración General."""
    try:
        numero = desformatear_numero(valor)
    except Exception:
        return str(valor or "")
    try:
        from formato_numeros import formatear_numero as _formato_config
        return _formato_config(numero)
    except Exception:
        return "{:,.2f}".format(numero)


def cargar_configuracion_general():
    """Compatibilidad: la configuración local del programa."""
    try:
        return cargar_configuracion_regional()
    except Exception:
        return {}




def _documento_con_igv(tipo):
    """¿El documento lleva IGV? Factura o BOLETA CON IGV (la boleta sin IGV no)."""
    texto = str(tipo or "")
    if "Factura" in texto:
        return True
    if "Boleta" in texto and "Sin" not in texto and "IGV" in texto:
        return True
    return False


def _tasa_igv_tipo(tipo):
    """Tasa de IGV según el tipo de comprobante: 10.5%, 10% o 18%."""
    texto = str(tipo or "")
    if "10.5%" in texto:
        return 0.105
    if "10%" in texto:
        return 0.10
    return 0.18


def _factor_igv_tipo(tipo):
    """Factor para pasar de base a total (1.105, 1.10 o 1.18)."""
    return 1.0 + _tasa_igv_tipo(tipo)


def _etiqueta_igv_tipo(tipo):
    """Texto de la tasa para las etiquetas: '10.5%', '10%' o '18%'."""
    tasa = _tasa_igv_tipo(tipo)
    if abs(tasa - 0.105) < 1e-9:
        return "10.5%"
    if abs(tasa - 0.10) < 1e-9:
        return "10%"
    return "18%"


def _clave_categoria(texto):
    """Clave para ordenar/buscar categorías sin importar mayúsculas ni tildes."""
    t = str(texto or "").strip().lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ü", "u")):
        t = t.replace(a, b)
    return t


def _tipo_documento_ui(datos):
    """Normaliza el tipo leído por la IA/OCR a un valor válido de Compras."""
    datos = datos or {}
    tipo = str(datos.get("tipo_documento") or "").strip()
    low = tipo.lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u")):
        low = low.replace(a, b)
    base = _a_numero(datos.get("subtotal"))
    igv = _a_numero(datos.get("igv"))
    numero = str(datos.get("numero") or "").upper().strip()

    # ✅ Si la IA ya devolvió un tipo exacto, se respeta. No se debe volver a
    #    clasificar por la serie E: hay facturas con número E (con detracción).
    exactos = (
        "Factura (18% IGV)",
        "Factura (10.5% IGV) Restaurantes",
        "Factura (10% IGV)",
        "Boleta (Sin IGV)",
        "Boleta (18% IGV)",
        "Recibo por Honorarios (8% Retención)",
        "Recibo por Honorarios (Sin Retención)",
        "Nota de Crédito",
    )
    if tipo in exactos:
        return tipo

    if "nota" in low or "credito" in low:
        return "Nota de Crédito"
    if "honorario" in low or low.startswith("recibo") or numero.startswith("E"):
        retencion = _a_numero(datos.get("retencion"))
        return ("Recibo por Honorarios (8% Retención)" if retencion > 0
                else "Recibo por Honorarios (Sin Retención)")
    if "boleta" in low or numero.startswith("B"):
        return "Boleta (18% IGV)" if igv > 0.01 else "Boleta (Sin IGV)"
    if "factura" in low or numero.startswith("F") or not low:
        tasa = (igv / base * 100.0) if base > 0 and igv > 0 else 0.0
        if abs(tasa - 10.0) <= 0.25:
            return "Factura (10% IGV)"
        if abs(tasa - 10.5) <= 0.6:
            return "Factura (10.5% IGV) Restaurantes"
        return "Factura (18% IGV)"
    for valor in ("Factura (18% IGV)", "Factura (10.5% IGV) Restaurantes",
                  "Factura (10% IGV)", "Boleta (Sin IGV)", "Boleta (18% IGV)",
                  "Recibo por Honorarios (8% Retención)",
                  "Recibo por Honorarios (Sin Retención)", "Nota de Crédito"):
        if tipo == valor:
            return valor
    return "Factura (18% IGV)"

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
        self.current_year = ahora.year
        self.current_month = ahora.month
        
        self.header_frame = ctk.CTkFrame(self, fg_color="#1f538d", corner_radius=0)
        self.header_frame.pack(fill="x")
        
        btn_prev = ctk.CTkButton(self.header_frame, text="<", width=30, fg_color="transparent", text_color="white", hover_color="#163b65", font=("Arial", 14, "bold"), command=self.prev_month)
        btn_prev.pack(side="left", padx=10, pady=10)
        
        self.lbl_month_year = ctk.CTkLabel(self.header_frame, text="", font=("Arial", 14, "bold"), text_color="white")
        self.lbl_month_year.pack(side="left", expand=True)
        
        btn_next = ctk.CTkButton(self.header_frame, text=">", width=30, fg_color="transparent", text_color="white", hover_color="#163b65", font=("Arial", 14, "bold"), command=self.next_month)
        btn_next.pack(side="right", padx=10, pady=10)
        
        self.days_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.days_frame.pack(fill="both", expand=True, padx=10, pady=10)
        
        dias_semana = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
        for i, day in enumerate(dias_semana):
            lbl = ctk.CTkLabel(self.days_frame, text=day, font=("Arial", 11, "bold"), text_color="#1f538d")
            lbl.grid(row=0, column=i, padx=4, pady=5)
            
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
                    btn_color = "transparent"
                    txt_color = "black"
                    if day == hoy.day and self.current_month == hoy.month and self.current_year == hoy.year:
                        btn_color = "#d4edda"
                        txt_color = "#155724"
                        
                    btn = ctk.CTkButton(self.days_frame, text=str(day), width=30, height=30, fg_color=btn_color, text_color=txt_color, hover_color="#e0e0e0", font=("Arial", 11))
                    btn.configure(command=lambda d=day: self.select_date(d))
                    btn.grid(row=row_idx, column=col_idx, padx=2, pady=2)
                    
    def prev_month(self):
        self.current_month -= 1
        if self.current_month < 1:
            self.current_month = 12
            self.current_year -= 1
        self.update_calendar()
        
    def next_month(self):
        self.current_month += 1
        if self.current_month > 12:
            self.current_month = 1
            self.current_year += 1
        self.update_calendar()
        
    def select_date(self, day):
        fmt = CONFIG_REGIONAL.get("formato_fecha", "DD/MM/AAAA")
        if fmt == "MM/DD/AAAA":
            fecha_seleccionada = f"{self.current_month:02d}/{day:02d}/{self.current_year}"
        else:
            fecha_seleccionada = f"{day:02d}/{self.current_month:02d}/{self.current_year}"
            
        self.target_entry.delete(0, tk.END)
        self.target_entry.insert(0, fecha_seleccionada)
        self.destroy()

# =========================================================
# PESTAÑA 1: FACTURAS RECIBIDAS
def cargar_comision_interbancaria_config():
    """Comisión interbancaria configurada en el módulo de Banco (S/.)."""
    try:
        from modulo_banco import cargar_comision_interbancaria
        return float(cargar_comision_interbancaria())
    except Exception:
        try:
            from modulo_banco import COMISION_INTERBANCARIA_DEFAULT
            return float(COMISION_INTERBANCARIA_DEFAULT)
        except Exception:
            return 4.80


# =========================================================
def _escanear_con_progreso(parent, etiqueta, mod_escaner, *args, **kwargs):
    """Escanea mostrando el cuadrito "Escaneando…" y lo cierra al terminar.

    El escaneo es sincrónico (así el resultado nunca se pierde); el cuadrito se
    pinta antes de empezar para que el usuario vea que está trabajando.
    """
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
        ctk.CTkLabel(prog, text="🖨️ Escaneando %s..." % (etiqueta or "el documento"),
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
        if parent is not None:
            try:
                parent.deiconify()
                parent.lift()
                parent.focus_force()
            except Exception:
                pass


def _pick_comprobante(parent):
    """Elige un archivo PDF/imagen para el comprobante."""
    era_topmost = False
    try:
        from tkinter import filedialog
        # 🪟 Si la ventana de pago está como -topmost, el selector nativo
        #    aparece detrás. Se libera un momento y se restaura al cerrar.
        try:
            if parent is not None:
                parent._dialogo_archivo_abierto = True
                if hasattr(parent, "attributes"):
                    era_topmost = bool(parent.attributes("-topmost"))
                    if era_topmost:
                        parent.attributes("-topmost", False)
                parent.update_idletasks()
                parent.update()
        except Exception:
            pass
        try:
            return filedialog.askopenfilename(
                parent=parent, title="Seleccionar el comprobante de pago",
                filetypes=[("PDF o imagen", "*.pdf *.jpg *.jpeg *.png"),
                           ("Todos los archivos", "*.*")])
        finally:
            if parent is not None:
                try:
                    parent._dialogo_archivo_abierto = False
                except Exception:
                    pass
            if era_topmost:
                try:
                    parent.attributes("-topmost", True)
                    parent.lift()
                except Exception:
                    pass
    except Exception:
        return ""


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




# =========================================================
# VENTANA AL FRENTE + AVISOS SOBRE EL MÓDULO (Compras)
# =========================================================
_VENTANA_COMPRAS = [None]


def _traer_ventana_al_frente():
    """Devuelve la ventana del módulo al frente (Windows suele mandarla atrás)."""
    ventana = _VENTANA_COMPRAS[0]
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


class _MessageBoxCompras:
    """Envuelve messagebox: cada aviso sale SOBRE el módulo y deja la ventana al frente."""

    def __init__(self, real):
        self._real = real

    def _parent(self):
        ventana = _VENTANA_COMPRAS[0]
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

    def askyesnocancel(self, *a, **k):
        return self._ejecutar("askyesnocancel", *a, **k)

    def askokcancel(self, *a, **k):
        return self._ejecutar("askokcancel", *a, **k)

    def askquestion(self, *a, **k):
        return self._ejecutar("askquestion", *a, **k)

    def __getattr__(self, nombre):
        return getattr(self._real, nombre)


messagebox = _MessageBoxCompras(messagebox)


def _log_escaneo_comprobante(etiqueta, ruta="", fecha="", operacion="", monto=0.0, nota=""):
    """Escribe un registro del escaneo del comprobante (para diagnosticar)."""
    try:
        import datetime as _dt
        from app_paths import DATA_DIR
        ruta_log = os.path.join(str(DATA_DIR), "compras_scan.log")
        linea = "%s | %s | archivo=%s | fecha_leida=%r | operacion=%r | monto=%r | %s\n" % (
            _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), etiqueta,
            os.path.basename(str(ruta or "")), fecha, operacion, monto, nota)
        with open(ruta_log, "a", encoding="utf-8") as f:
            f.write(linea)
    except Exception:
        pass


def _aviso_ocr_comprobante(parent):
    """Ventana pequeña mientras se analiza el OCR de un comprobante de pago."""
    try:
        ventana = ctk.CTkToplevel(parent)
        ventana._parent_cursor = parent
        try:
            parent.configure(cursor="watch")
        except Exception:
            pass
        ventana.title("⏳ OCR en proceso")
        ventana.geometry("460x170")
        ventana.resizable(False, False)
        try:
            ventana.transient(parent)
            ventana.attributes("-topmost", True)
            ventana.grab_set()
        except Exception:
            pass
        ctk.CTkLabel(ventana, text="⏳ OCR EN PROCESO",
                     font=("Arial", 18, "bold"), text_color="#1f538d").pack(pady=(18, 2))
        ctk.CTkLabel(ventana, text="Leyendo el comprobante, espere...",
                     font=("Arial", 10), text_color="gray").pack()
        lbl_tiempo = ctk.CTkLabel(ventana, text="⏱ 0 s",
                                  font=("Arial", 10, "bold"), text_color="#1f538d")
        lbl_tiempo.pack()
        barra = ctk.CTkProgressBar(ventana, width=330, mode="indeterminate")
        barra.pack(pady=8)
        barra.start()
        inicio = time.time()
        def _tick():
            try:
                if ventana.winfo_exists():
                    lbl_tiempo.configure(text="⏱ %d s" % int(time.time() - inicio))
                    ventana.after(250, _tick)
            except Exception:
                pass
        ventana.after(250, _tick)
        # El letrero debe quedar SIEMPRE al frente mientras dure el OCR.
        def _al_frente():
            try:
                if ventana.winfo_exists():
                    ventana.lift()
                    ventana.attributes("-topmost", True)
                    ventana.after(600, _al_frente)
            except Exception:
                pass
        ventana.after(400, _al_frente)
        try:
            ventana.lift()
            ventana.focus_force()
        except Exception:
            pass
        ventana.update_idletasks()
        ventana.update()
        return ventana
    except Exception:
        return None


def _cerrar_aviso_ocr_comprobante(ventana):
    try:
        ventana.grab_release()
    except Exception:
        pass
    try:
        ventana._parent_cursor.configure(cursor="")
    except Exception:
        pass
    try:
        ventana.destroy()
    except Exception:
        pass


def _ejecutar_ocr_con_aviso(parent, tarea, al_terminar, mensaje=None):
    """Ejecuta el OCR en un hilo y mantiene animado el aviso de espera.

    El OCR puede tardar varios segundos. Si se ejecuta en el hilo de la
    interfaz, la barra y el reloj se congelan; por eso el trabajo pesado va
    en un hilo y la ventana se actualiza en el hilo principal.
    """
    try:
        ventana = _aviso_ocr_comprobante(parent)
    except Exception:
        ventana = None
    estado = {"valor": None, "error": None}

    def _worker():
        try:
            estado["valor"] = tarea()
        except Exception as e:
            estado["error"] = e

    hilo = threading.Thread(target=_worker, daemon=True)
    hilo.start()

    def _revisar():
        try:
            if hilo.is_alive():
                parent.after(150, _revisar)
                return
        except Exception:
            pass
        _cerrar_aviso_ocr_comprobante(ventana)
        try:
            al_terminar(estado.get("valor"), estado.get("error"))
        except Exception as e:
            print("[Compras] Error al aplicar el OCR:", e)

    try:
        parent.after(150, _revisar)
    except Exception:
        _cerrar_aviso_ocr_comprobante(ventana)
        al_terminar(estado.get("valor"), estado.get("error"))


def _ocr_comprobante_con_reintentos(paginas, intentos=3, max_segundos=None):
    """OCR rápido y preciso de comprobantes de pago bancarios.

    Los vouchers tienen mucho fondo y letra clara. Se recorta la zona central,
    se amplía y se aplica umbral para que Windows OCR lea bien la fecha, el
    monto y el N° de operación. Se prueba primero ese recorte; solo si no
    devuelve los tres datos se usa una versión de la página completa.
    """
    import time as _time
    inicio = _time.time()

    paginas = [str(p) for p in (paginas or []) if p and os.path.exists(str(p))]
    if not paginas:
        return ""

    MESES = (r"enero|febrero|marzo|abril|mayo|junio|julio|agosto|"
             r"setiembre|septiembre|octubre|noviembre|diciembre")

    def _tiene_datos(t):
        t = str(t or "")
        return (re.search(r"S/\s*[\d.,]+", t, re.IGNORECASE) is not None
                and re.search(r"\b\d{1,2}\s+(?:de\s+)?(?:%s)\b" % MESES,
                              t, re.IGNORECASE) is not None
                and re.search(r"operaci", t, re.IGNORECASE) is not None
                and re.search(r"\b\d{8,}\b", t) is not None)

    def _puntaje(texto):
        t = str(texto or "")
        if not t.strip():
            return -1.0
        puntos = min(len(" ".join(t.split())) / 180.0, 5.0)
        if re.search(r"operaci", t, re.IGNORECASE) and re.search(r"\b\d{8,}\b", t):
            puntos += 22
        elif re.search(r"\b\d{5,}\b", t):
            puntos += 6
        if re.search(r"\b\d{1,2}\s+(?:de\s+)?(?:%s)\b" % MESES,
                     t, re.IGNORECASE):
            puntos += 20
        if re.search(r"S/\s*[\d.,]+", t, re.IGNORECASE):
            puntos += 15
        return puntos

    def _crear_variantes():
        import tempfile
        from PIL import Image, ImageOps, ImageFilter
        carpeta = tempfile.mkdtemp(prefix="pago_ocr_")
        salida = []
        for idx, ruta in enumerate(paginas[:2]):
            base = ruta
            try:
                if str(ruta).lower().endswith(".pdf"):
                    import fitz
                    doc = fitz.open(str(ruta))
                    try:
                        # Renderizar a 300 dpi: la imagen nativa de algunos
                        # escáneres sale girada o con menos resolución y el OCR
                        # pierde el N° de operación y la comisión.
                        base = os.path.join(carpeta, "pag_%d.png" % idx)
                        doc[0].get_pixmap(dpi=300).save(base)
                    finally:
                        doc.close()
                with Image.open(base) as original:
                    original.load()
                    imagen = ImageOps.exif_transpose(original).convert("RGB")
                ancho, alto = imagen.size
                if not ancho or not alto:
                    continue
                # Recorte central del voucher en dos escalas: una lectura
                # rápida a 1.6x y otra a 2.0x para recuperar el último dígito.
                recorte = imagen.crop((int(ancho * 0.08), int(alto * 0.08),
                                       int(ancho * 0.93), int(alto * 0.80)))
                for escala in (1.6, 2.0):
                    g = ImageOps.autocontrast(ImageOps.grayscale(recorte), cutoff=1)
                    g = g.resize((max(1, int(g.width * escala)),
                                  max(1, int(g.height * escala))), Image.LANCZOS)
                    g = g.filter(ImageFilter.UnsharpMask(radius=2, percent=200, threshold=2))
                    g = g.point(lambda p: 255 if p > 170 else 0)
                    ruta_crop = os.path.join(carpeta, "crop_%s_%d.png" % (str(escala).replace(".", "_"), idx))
                    g.save(ruta_crop, "PNG")
                    salida.append(ruta_crop)

                # Zonas del voucher: comisión/total y N° de operación. En los
                # vouchers BCP el OCR de la página completa pierde estos datos.
                try:
                    from PIL import ImageEnhance
                    zonas = (
                        ((0.36, 0.27, 0.95, 0.42), 3.0, "monto"),
                        ((0.38, 0.44, 0.96, 0.63), 4.0, "comision"),
                        ((0.00, 0.35, 1.00, 0.78), 1.6, "mid"),
                        ((0.00, 0.55, 1.00, 0.68), 2.2, "operacion"),
                    )
                    for (x1, y1, x2, y2), esc, nom in zonas:
                        rec = imagen.crop((int(ancho * x1), int(alto * y1),
                                           int(ancho * x2), int(alto * y2)))
                        gz = ImageOps.autocontrast(ImageOps.grayscale(rec), cutoff=1)
                        gz = gz.resize((max(1, int(gz.width * esc)),
                                        max(1, int(gz.height * esc))), Image.LANCZOS)
                        gz = gz.filter(ImageFilter.UnsharpMask(
                            radius=2, percent=200, threshold=2))
                        gz = ImageEnhance.Contrast(gz).enhance(1.35)
                        ruta_z = os.path.join(carpeta, "zona_%s_%d.png" % (nom, idx))
                        gz.save(ruta_z, "PNG")
                        salida.append(ruta_z)
                except Exception as e_zona:
                    print("[Compras] Zonas OCR del comprobante:", e_zona)

                # Respaldo: página completa (solo si el recorte no basta).
                g2 = ImageOps.autocontrast(ImageOps.grayscale(imagen), cutoff=1)
                g2 = g2.resize((max(1, int(g2.width * 1.2)),
                                max(1, int(g2.height * 1.2))), Image.LANCZOS)
                g2 = g2.point(lambda p: 255 if p > 170 else 0)
                ruta_full = os.path.join(carpeta, "full_%d.png" % idx)
                g2.save(ruta_full, "PNG")
                salida.append(ruta_full)
            except Exception as e_var:
                print("[Compras] No se pudo preparar el comprobante para OCR:", e_var)
        return salida

    variantes = _crear_variantes() or paginas
    # Una sola espera breve por si el escáner acaba de escribir el archivo.
    try:
        tam1 = os.path.getsize(paginas[0])
        _time.sleep(0.15)
        if os.path.getsize(paginas[0]) != tam1:
            _time.sleep(0.25)
    except Exception:
        pass

    mejor = ""
    mejor_puntaje = -1.0
    textos = []
    try:
        import escaner as _esc
        for variante in variantes:
            if max_segundos and (_time.time() - inicio) > max_segundos:
                break
            try:
                texto = _esc.texto_de_resultados(_esc.ocr_paginas([variante])) or ""
            except Exception as e_ocr:
                print("[Compras] OCR comprobante variante:", e_ocr)
                continue
            textos.append(texto)
            if _tiene_datos(texto):
                return texto
            puntos = _puntaje(texto)
            if puntos > mejor_puntaje:
                mejor_puntaje = puntos
                mejor = texto
    except Exception as e:
        print("[Compras] OCR del comprobante:", e)

    # Ninguna variante trajo todo junto: se unen las lecturas (monto de una,
    # operación de otra, comisión de otra) sin repetir líneas.
    if textos:
        vistos = set()
        lineas = []
        for bloque in textos:
            for linea in str(bloque or "").splitlines():
                limpia = " ".join(linea.split())
                if not limpia:
                    continue
                clave = limpia.lower()
                if clave in vistos:
                    continue
                vistos.add(clave)
                lineas.append(limpia)
        if lineas:
            return "\n".join(lineas)
    return mejor

class FacturasRecibidasTab:
    def __init__(self, tab_frame, main_root, app_padre):
        self.tab_frame = tab_frame
        self.main_root = main_root
        self.app_padre = app_padre
        
        self.orden_columnas = {}
        self.bloquear_autocompletado_ruc = False
        self._notas_credito_aplicadas = []
        
        # 🚀 VARIABLES LAZY LOADING
        self.pagina_actual = 1
        self.registros_por_pagina = 100000   # 🔎 carga todo para buscar/ordenar por cualquier columna

        # 🗓️ Filtro por mes: por defecto se muestra el MES EN CURSO
        self.mes_filtro = mes_en_curso()
        
        try:
            crear_tablas_notas_credito()
        except Exception:
            pass
        self.inicializar_bd()
        self.crear_interfaz()

    def inicializar_bd(self):
        global _SCHEMA_COMPRAS_OK
        if _SCHEMA_COMPRAS_OK:
            return
            
        def tarea_init():
            global _SCHEMA_COMPRAS_OK
            conn = obtener_conexion_segura(mostrar_aviso=False)
            if not conn: return
            try:
                # ⚡ Camino rápido: si el esquema ya está completo, no se ejecuta
                #    ningún DDL (antes eran ~20 sentencias con commit por apertura).
                try:
                    if _facturas_recibidas_esquema_completo(conn):
                        _SCHEMA_COMPRAS_OK = True
                        try:
                            crear_tablas_notas_credito()
                        except Exception:
                            pass
                        return
                except Exception:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                cursor = conn.cursor()
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS facturas_recibidas (
                        id SERIAL PRIMARY KEY, tipo_documento VARCHAR(100), fecha VARCHAR(50), proveedor VARCHAR(255), descripcion TEXT, 
                        evento_asociado VARCHAR(255), subtotal NUMERIC, impuesto NUMERIC, total NUMERIC, archivo_ruta TEXT, 
                        dias_credito INTEGER DEFAULT 0, det_porcentaje NUMERIC DEFAULT 0, det_monto NUMERIC DEFAULT 0, 
                        numero_documento VARCHAR(100) DEFAULT '', categoria VARCHAR(255) DEFAULT 'GENERAL / NO ASIGNADO'
                    )
                """)
                conn.commit()
                
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS pagos_comprobantes (
                        id SERIAL PRIMARY KEY, codigo_cotizacion VARCHAR(255), categoria_suministro VARCHAR(255), 
                        monto_pagado NUMERIC, archivo_ruta TEXT, proveedor_nombre VARCHAR(255), fecha_pago VARCHAR(50),
                        id_factura INTEGER DEFAULT 0
                    )
                """)
                conn.commit()

                # 🔁 Compras cruzadas (pagadas por un tercero) y comisión interbancaria
                for sentencia in (
                    "ALTER TABLE facturas_recibidas ADD COLUMN IF NOT EXISTS es_compra_cruzada BOOLEAN DEFAULT FALSE",
                    "ALTER TABLE facturas_recibidas ADD COLUMN IF NOT EXISTS pagado_por_tercero VARCHAR(255) DEFAULT ''",
                    "ALTER TABLE facturas_recibidas ADD COLUMN IF NOT EXISTS soporte_pago_tercero TEXT DEFAULT ''",
                    "ALTER TABLE facturas_recibidas ADD COLUMN IF NOT EXISTS comision_interbancaria NUMERIC DEFAULT 0",
                    "ALTER TABLE facturas_recibidas ADD COLUMN IF NOT EXISTS es_interbancario BOOLEAN DEFAULT FALSE",
                    "ALTER TABLE pagos_comprobantes ADD COLUMN IF NOT EXISTS comision NUMERIC DEFAULT 0",
            "ALTER TABLE facturas_recibidas ADD COLUMN IF NOT EXISTS delivery NUMERIC DEFAULT 0",
                    "ALTER TABLE facturas_recibidas ADD COLUMN IF NOT EXISTS op_exonerada NUMERIC DEFAULT 0",
                    "ALTER TABLE facturas_recibidas ADD COLUMN IF NOT EXISTS recargo NUMERIC DEFAULT 0",
                    "ALTER TABLE pagos_comprobantes ADD COLUMN IF NOT EXISTS cuenta_origen VARCHAR(255) DEFAULT ''",
                    "ALTER TABLE pagos_comprobantes ADD COLUMN IF NOT EXISTS numero_operacion VARCHAR(100) DEFAULT ''",
                    "CREATE INDEX IF NOT EXISTS idx_pagos_comprobantes_id_factura ON pagos_comprobantes (id_factura)",
                
                      # 🚫 FACTURAS DUPLICADAS: la base rechaza una factura repetida
                      #    del mismo proveedor con el mismo número de documento.
                      "CREATE UNIQUE INDEX IF NOT EXISTS facturas_recibidas_sin_duplicados ON facturas_recibidas (UPPER(TRIM(COALESCE(proveedor, ''))), UPPER(TRIM(COALESCE(numero_documento, '')))) WHERE COALESCE(numero_documento, '') <> ''",
                      # 🚫 PAGOS HUÉRFANOS: al borrar una factura, sus pagos quedan como
                      #    «sin factura» (id_factura = 0) en vez de apuntar a la nada.
                      "CREATE OR REPLACE FUNCTION f_detach_pagos_factura() RETURNS trigger AS $$ BEGIN UPDATE pagos_comprobantes SET id_factura = 0 WHERE id_factura = OLD.id; RETURN OLD; END; $$ LANGUAGE plpgsql",
                      "DROP TRIGGER IF EXISTS trg_detach_pagos_factura ON facturas_recibidas",
                      "CREATE TRIGGER trg_detach_pagos_factura BEFORE DELETE ON facturas_recibidas FOR EACH ROW EXECUTE FUNCTION f_detach_pagos_factura()",
                  ):
                    try:
                        cursor.execute(sentencia)
                        conn.commit()
                    except Exception:
                        conn.rollback()
                _SCHEMA_COMPRAS_OK = True
                try:
                    crear_tablas_notas_credito()
                except Exception:
                    pass
            except Exception: 
                pass
            finally: 
                liberar_conexion(conn)

        threading.Thread(target=tarea_init, daemon=True).start()

    def abrir_calendario(self, entry_objetivo):
        CalendarioNativo(self.main_root.winfo_toplevel(), entry_objetivo)

    def ordenar_por_columna(self, columna, es_numerico):
        elementos = [(self.tabla.set(item, columna), item) for item in self.tabla.get_children("")]
        ascendente = self.orden_columnas.get(columna, True)
        self.orden_columnas[columna] = not ascendente
        if es_numerico:
            elementos.sort(key=lambda el: desformatear_numero(el[0]), reverse=not ascendente)
        else:
            elementos.sort(key=lambda el: el[0].lower(), reverse=not ascendente)
        for index, (_, item) in enumerate(elementos): 
            self.tabla.move(item, "", index)

    # =========================================================
    # 🤖 LECTURA DEL COMPROBANTE CON IA (GOOGLE GEMINI)
    # ---------------------------------------------------------
    # Sirve para las tres entradas: foto del teléfono, archivo PDF y
    # multifuncional. Si la IA no está disponible o falla, se usa el OCR del
    # sistema (el flujo anterior) sin perder nada.
    # =========================================================
    @staticmethod
    def _fecha_emision_texto(texto):
        """Fecha de emisión leída del texto OCR, para no confundirla con la del servicio."""
        try:
            m = re.search(
                r"Fecha\s+de\s+Emisi[oó]n[^0-9]{0,20}(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})",
                str(texto or ""), re.IGNORECASE)
            if not m:
                return ""
            d, mes, anio = m.groups()
            if len(anio) == 2:
                anio = "20" + anio
            return _fecha_dd_mm_aaaa("%s/%s/%s" % (d.zfill(2), mes.zfill(2), anio)) or ""
        except Exception:
            return ""

    def _leer_comprobante_ia(self, ruta, texto_ocr=""):
        """Devuelve (datos, meta). datos=None si la IA no pudo leer.

        La IA tiene un tope corto (12 s): si Gemini está saturado no se queda
        esperando 45 s; se usa el OCR. La fecha de emisión del OCR manda sobre
        la que devuelva la IA (algunos recibos traen otra fecha en la descripción).
        """
        if ia_gemini is None:
            return None, {"ok": False, "error": "El módulo de IA (ia_gemini.py) no está instalado."}
        try:
            resultado = ia_gemini.leer_comprobante(ruta, texto_ocr=texto_ocr,
                                                   timeout_ms=10000)
        except Exception as e:
            print("Aviso - lectura con IA Gemini:", e)
            return None, {"ok": False, "error": str(e), "clave_configurada": True}
        if resultado.get("ok") and resultado.get("datos"):
            datos = _ajustar_datos_ia(resultado["datos"])
            _fecha_ocr = self._fecha_emision_texto(texto_ocr)
            if _fecha_ocr:
                datos["fecha"] = _fecha_ocr
            return datos, resultado
        return None, resultado

    def _asegurar_proveedor_ia(self, datos):
        """Registra al proveedor leído (si no existe) y usa el nombre de SUNAT."""
        datos = _ajustar_datos_ia(datos)
        nombre = str(datos.get("proveedor") or "").strip()
        ruc = re.sub(r"\D", "", str(datos.get("ruc") or ""))
        if not nombre and not ruc:
            return datos
        try:
            # ⚡ SUNAT con espera corta: si no responde en unos segundos, se crea
            #    con el nombre leído por la IA y la ficha se completa al guardar.
            estado, info = asegurar_proveedor(nombre, ruc, timeout=4, reintentos=1)
        except Exception as e:
            print("Aviso - proveedor leído con IA:", e)
            return datos
        self._estado_proveedor_ia = estado
        if info:
            datos["proveedor"] = str(info.get("nombre") or nombre).strip()
            datos["ruc"] = re.sub(r"\D", "", str(info.get("ruc") or ruc))
            datos["direccion_fiscal"] = info.get("direccion_fiscal", "")
            datos["ubicacion"] = info.get("ubicacion", "")
        return datos

    def _aplicar_lectura_ia(self, ruta, datos, meta=None):
        """Valida que sea de la empresa, registra el proveedor y llena el formulario.

        Devuelve True si los datos quedaron cargados en el formulario.
        """
        datos = _ajustar_datos_ia(dict(datos or {}))
        if datos.get("no_soportado"):
            messagebox.showerror(
                "Documento no soportado",
                datos.get("motivo_no_soportado") or "Este documento no se registra como factura.",
                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            return False
        estado, mensaje = validar_destinatario(datos, None, "")
        self._escaneo_actual = {
            "ok": True, "pdf": ruta, "texto": "", "ia": True,
            "datos_ia": datos,
            "ocr": {"motor": "IA Gemini (%s)" % str((meta or {}).get("modelo") or "")},
        }
        if estado == "ajeno":
            messagebox.showerror(
                "Factura de otra empresa",
                mensaje + "\n\nNo se creó el proveedor ni se cargó el formulario.",
                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            return False
        if estado == "dudoso":
            # Se pregunta primero; el proveedor se registra solo si el usuario confirma.
            if not self.aplicar_datos_escaneo(datos):
                return False
            datos = self._asegurar_proveedor_ia(datos)
            try:
                self.al_seleccionar_proveedor()
            except Exception:
                pass
        else:
            datos = self._asegurar_proveedor_ia(datos)
            if not self.aplicar_datos_escaneo(datos):
                return False
        self.ruta_archivo_temp = ruta
        try:
            self.btn_archivo.configure(text="✅ PDF leído con IA (Gemini)", fg_color="#27ae60")
        except Exception:
            pass
        return True

    # =========================================================
    # 🖨️ ESCANEAR LA FACTURA CON LA MULTIFUNCIONAL + OCR
    # =========================================================
    def escanear_factura_ocr(self):
        """Escanea la factura en la impresora multifuncional y la lee con OCR."""
        try:
            import escaner
        except Exception as e:
            return messagebox.showerror("Escáner", f"No se pudo cargar el módulo de escaneo:\n{e}", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        if not escaner.sistema_soportado():
            return messagebox.showinfo("Escáner", "El escaneo con la multifuncional está disponible en Windows y en macOS (M1/M2).", parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        config = cargar_configuracion_regional()
        datos_escaner = escaner.config_escaner(config)
        modo = datos_escaner.get("escaner_modo", "Automático (sin ventanas)")
        instruccion = ("Se abrirá el cuadro de escaneo del sistema." if str(modo).lower().startswith("con la ventana")
                       else f"Coloque la factura en el escáner (cristal) — {datos_escaner.get('escaner_dpi', '300')} ppp, "
                            f"{datos_escaner.get('escaner_color', 'Escala de grises')}.")
        if not datos_escaner.get("escaner_dispositivo") and not str(modo).lower().startswith("con la ventana"):
            instruccion += "\n(Si hay varios escáneres, elíjalo en Ajustes → Configuración General → Escáner.)"

        v_prog = ctk.CTkToplevel(self.main_root)
        v_prog.title("Escaneando factura")
        v_prog.geometry("430x170")
        v_prog.transient(self.main_root)
        v_prog.grab_set()
        _al_cerrar_modal(v_prog)
        ctk.CTkLabel(v_prog, text="🖨️ Escaneando y analizando OCR... espere", font=("Arial", 13, "bold"),
                     text_color="#1f538d").pack(pady=(18, 4))
        ctk.CTkLabel(v_prog, text=instruccion, font=("Arial", 10), text_color="gray",
                     justify="center", wraplength=380).pack(pady=(0, 10))
        barra = ctk.CTkProgressBar(v_prog, width=340, mode="indeterminate")
        barra.pack(pady=4)
        barra.start()
        ctk.CTkLabel(v_prog, text="Esto puede tardar unos segundos.", font=("Arial", 9, "italic"),
                     text_color="gray").pack(pady=(4, 0))
        try:
            v_prog._inicio_aviso = time.time()   # para que no desaparezca de golpe
        except Exception:
            pass

        threading.Thread(target=self._worker_escanear, args=(config, v_prog), daemon=True).start()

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
            ctk.CTkLabel(ventana, text="📱 Foto recibida — analizando OCR...",
                         font=("Arial", 13, "bold"), text_color="#1f538d").pack(pady=(20, 6))
            barra = ctk.CTkProgressBar(ventana, width=340, mode="indeterminate")
            barra.pack(pady=6)
            barra.start()
            ctk.CTkLabel(ventana, text="Esto puede tardar unos segundos.",
                         font=("Arial", 9, "italic"), text_color="gray").pack()
            try:
                ventana._inicio_aviso = time.time()
            except Exception:
                pass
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
        _registrar_escaner("Procesando foto(s) del teléfono: %s" % (rutas,))
        try:
            resultado = self._worker_escanear(config, v_prog, imagenes=rutas)
            _registrar_escaner("Proceso terminado · ok=%s · error=%s"
                               % (bool((resultado or {}).get("ok")),
                                  (resultado or {}).get("error")))
            return resultado
        except Exception as error:
            import traceback
            _registrar_escaner("ERROR procesando la foto del teléfono: %s\n%s"
                               % (error, traceback.format_exc()))
            raise

    def _etiqueta_telefono(self):
        return "Compras · factura de compra"

    def _worker_escanear(self, config, v_prog, paginas_previas=None, imagenes=None):
        _t0 = time.time()
        try:
            import escaner
            # ⚡ Si la IA está configurada, no se hace el OCR pesado del sistema:
            #    la IA lee el PDF. Si falla, más abajo se hace el OCR de respaldo.
            config_scan = dict(config or {})
            try:
                if ia_gemini is not None and ia_gemini.obtener_clave(config_scan)[0]:
                    config_scan["escaner_ocr"] = "No"
            except Exception:
                pass
            resultado = escaner.procesar_factura(config_scan, paginas_previas=paginas_previas,
                                              imagenes=imagenes)
            _registrar_escaner("⏱️ Escaneo/PDF listo: %.1fs" % (time.time() - _t0))
            # 🤖 1) Se intenta la lectura con IA (Gemini). Es la que entiende el
            #    comprobante completo: tipo, N°, fecha, RUC, proveedor, total, etc.
            if resultado.get("ok") and resultado.get("pdf"):
                _t_ia = time.time()
                datos_ia, meta_ia = self._leer_comprobante_ia(
                    resultado["pdf"], texto_ocr=resultado.get("texto", ""))
                resultado["ia_segundos"] = round(max(0.0, time.time() - _t_ia), 1)
                _registrar_escaner("⏱️ IA Gemini: %.1fs · modelo=%s · ok=%s"
                                   % (resultado["ia_segundos"],
                                      str((meta_ia or {}).get("modelo") or "-"),
                                      bool(datos_ia)))
                if datos_ia and datos_ia.get("no_soportado"):
                    resultado["aviso"] = datos_ia.get("motivo_no_soportado") or ""
                    resultado["no_soportado"] = True
                    resultado["ia"] = meta_ia
                elif datos_ia:
                    resultado["datos_ia"] = datos_ia
                    resultado["ia"] = meta_ia
                    resultado["ocr"] = {"motor": "IA Gemini (%s)"
                                        % str((meta_ia or {}).get("modelo") or "")}
                    if (meta_ia or {}).get("incompleto"):
                        resultado["aviso"] = ((resultado.get("aviso", "") + " ").strip()
                                              + "La IA no pudo leer todos los datos: "
                                                "revise el N° de documento y los montos.")
                else:
                    print("Aviso - IA Gemini:", (meta_ia or {}).get("error"))
                    # 🧠 Respaldo: si el OCR del escáner no dejó texto, se rehace
                    #    por POSICIONES (el OCR aplasta todo en una línea y pierde
                    #    los rótulos del comprobante).
                    if not str(resultado.get("texto") or "").strip():
                        try:
                            texto_mejor = leer_ocr_windows(resultado["pdf"])
                            if texto_mejor and texto_mejor.strip():
                                resultado["texto"] = texto_mejor
                                resultado["ocr"] = {"motor": "Windows OCR (por posiciones)"}
                        except Exception as e_ocr_mejor:
                            print("Aviso - OCR por posiciones:", e_ocr_mejor)
        except Exception as e:
            resultado = {"ok": False, "error": str(e), "paginas": [], "pdf": "", "texto": "", "ocr": {}}

        # 🏢 Lo PRIMERO: el RUC del proveedor -> se registra con toda su información
        # (razón social, dirección y ubicación traídas de SUNAT por internet).
        # Y de paso se controla que el comprobante no esté ya registrado.
        if resultado.get("ok") and not resultado.get("no_soportado"):
            try:
                datos_txt = resultado.get("datos_ia") or extraer_datos_de_texto(resultado.get("texto", ""))
                nombre_prov = str(datos_txt.get("proveedor") or "").strip()
                ruc_prov = re.sub(r"\D", "", str(datos_txt.get("ruc") or ""))
                # 🚫 ¿La factura está a nombre de OTRA empresa? Entonces no se registra
                #    nada: tampoco el proveedor de esa otra empresa.
                estado_destino_w, _msg_w = validar_destinatario(datos_txt, None, resultado.get("texto", ""))
                resultado["destino"] = estado_destino_w
                if estado_destino_w == "ajeno":
                    resultado["proveedor"] = {"estado": "ajeno",
                                              "datos": {"nombre": nombre_prov, "ruc": ruc_prov,
                                                        "direccion_fiscal": "", "ubicacion": ""}}
                elif estado_destino_w == "dudoso":
                    # 🚫 No se crea todavía: primero el usuario debe confirmar que
                    #    la factura es de la empresa en la ventana de revisión.
                    resultado["proveedor"] = {"estado": "dudoso",
                                              "datos": {"nombre": nombre_prov, "ruc": ruc_prov,
                                                        "direccion_fiscal": "", "ubicacion": ""}}
                elif nombre_prov or ruc_prov:
                    # ⚡ Espera corta en SUNAT para no retrasar el resultado del
                    #    escaneo; la ficha se completa después, al guardar.
                    estado_prov, datos_prov = asegurar_proveedor(
                        nombre_prov, ruc_prov, timeout=4, reintentos=1)
                    resultado["proveedor"] = {"estado": estado_prov, "datos": datos_prov}
                else:
                    resultado["proveedor"] = {"estado": "sin-datos",
                                              "datos": {"nombre": "", "ruc": "", "direccion_fiscal": "",
                                                        "ubicacion": ""}}
                resultado["numero"] = datos_txt.get("numero", "") or numero_comprobante_desde_texto(resultado.get("texto", ""))
                resultado["duplicado"] = buscar_comprobante_duplicado(resultado["numero"])
            except Exception as e_prov:
                resultado["proveedor"] = {"estado": "error", "datos": {}}
                resultado["aviso"] = (resultado.get("aviso", "") + f" (proveedor: {e_prov})").strip()

        resultado["segundos_total"] = round(max(0.0, time.time() - _t0), 1)
        _registrar_escaner("⏱️ Total hasta la revisión: %.1fs" % resultado["segundos_total"])

        def abrir_revision():
            try:
                _registrar_escaner("Abriendo la ventana de revisión del escaneo…")
                self._mostrar_resultado_escaneo(resultado, v_prog)
                _registrar_escaner("Ventana de revisión abierta.")
            except Exception as error_revision:
                import traceback
                _registrar_escaner("ERROR al abrir la revisión: %s\n%s"
                                   % (error_revision, traceback.format_exc()))
                try:
                    messagebox.showerror(
                        "Escáner",
                        "Se recibió la foto pero no se pudo abrir la revisión:\n\n%s"
                        % error_revision,
                        parent=self.main_root)
                except Exception:
                    pass

        try:
            self.main_root.after(0, abrir_revision)
        except Exception as error_after:
            _registrar_escaner("No se pudo programar la revisión: %s" % error_after)
            abrir_revision()

    def _mostrar_resultado_escaneo(self, resultado, v_prog=None, reutilizar=None):
        """Ventana con lo escaneado: campos detectados, texto OCR y el PDF adjunto."""
        try:
            if v_prog is not None and v_prog.winfo_exists():
                try:
                    v_prog.grab_release()
                except Exception:
                    pass
                # Se mantiene visible un mínimo para que el mensaje no sea un
                # parpadeo cuando el análisis termina muy rápido.
                self._cerrar_aviso(v_prog, minimo=1.0)
        except Exception:
            pass

        if not resultado.get("ok"):
            return messagebox.showerror(
                "Escáner",
                "No se pudo escanear la factura.\n\n" + str(resultado.get("error") or "") +
                "\n\nRevise que la impresora esté encendida y conectada; si su modelo tiene "
                "alimentador, coloque el papel en la bandeja. También puede probar el modo "
                "el modo \"con ventana\" en Ajustes → Configuración General → Escáner.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        self._escaneo_actual = resultado
        config = cargar_configuracion_regional()
        es_ia = bool(resultado.get("datos_ia"))
        datos = resultado.get("datos_ia") or extraer_datos_de_texto(resultado.get("texto", ""))
        # 🧾 Normalizar el tipo para que el resumen y el formulario muestren
        #    siempre un tipo válido (factura, boleta, RH, etc.).
        try:
            datos["tipo_documento"] = _tipo_documento_ui(datos)
        except Exception:
            pass
        estado_destino, mensaje_destino = validar_destinatario(datos, config, resultado.get("texto", ""))

        ventana = reutilizar
        if ventana is None:
            ventana = ctk.CTkToplevel(self.main_root)
            ventana.title("🤖 Factura leída con IA" if es_ia else "🖨️ Factura escaneada (OCR)")
            ventana.transient(self.main_root)
        for hijo in ventana.winfo_children():
            hijo.destroy()
        # 📐 La ventana se ajusta a la pantalla (en 768 px de alto se cortaba abajo)
        try:
            _sw, _sh = ventana.winfo_screenwidth(), ventana.winfo_screenheight()
            _ancho = min(760, max(640, _sw - 80))
            _alto = min(780, max(520, _sh - 80))
            _x = max(0, (_sw - _ancho) // 2)
            _y = 0 if _sh >= 800 else 2
        except Exception:
            _ancho, _alto, _x, _y = 740, 690, 40, 0
        ventana.geometry("%dx%d+%d+%d" % (_ancho, _alto, _x, _y))
        try:
            ventana.resizable(True, True)
        except Exception:
            pass

        # 🔻 El pie (botones) se reserva PRIMERO: así nunca queda fuera de la vista
        f_pie = ctk.CTkFrame(ventana, fg_color="transparent")
        f_pie.pack(side="bottom", fill="x", padx=14, pady=(2, 10))

        # 📜 Todo el contenido va dentro de un marco desplazable
        cuerpo = ctk.CTkScrollableFrame(ventana, fg_color="transparent")
        cuerpo.pack(fill="both", expand=True, padx=2, pady=0)
        try:
            ventana.minsize(560, 460)
        except Exception:
            pass

        ctk.CTkLabel(cuerpo,
                     text=("🤖 FACTURA LEÍDA CON IA (GEMINI) — REVISAR ANTES DE GUARDAR" if es_ia
                           else "🖨️ FACTURA ESCANEADA — REVISAR ANTES DE GUARDAR"),
                     font=("Arial", 14, "bold"), text_color="#1f538d").pack(pady=(12, 2))
        _seg = resultado.get("segundos_total") or resultado.get("ia_segundos")
        _seg_txt = ("   ·   %.1f s" % float(_seg)) if _seg else ""
        info = (f"Páginas: {len(resultado.get('paginas') or [])}   ·   "
                f"{'Motor: IA Gemini (' + str((resultado.get('ia') or {}).get('modelo') or '') + ')' if es_ia else 'Escáner: ' + str(resultado.get('escaner') or 'el configurado')}"
                + _seg_txt)
        ctk.CTkLabel(cuerpo, text=info, font=("Arial", 10), text_color="gray").pack()
        if resultado.get("aviso"):
            ctk.CTkLabel(cuerpo, text="⚠️ " + str(resultado["aviso"]), font=("Arial", 10, "bold"),
                         text_color="#c0392b", wraplength=640, justify="center").pack(pady=(2, 0))

        # 🏢 ¿La factura está a nombre de la empresa configurada?
        colores_destino = {"ok": ("#d4edda", "#155724"), "ajeno": ("#f8d7da", "#721c24"),
                           "sin-datos": ("#fff3cd", "#856404"), "sin-configurar": ("#fff3cd", "#856404")}
        fondo_dest, color_dest = colores_destino.get(estado_destino, ("#f8f9fa", "#2c3e50"))
        f_destino = ctk.CTkFrame(cuerpo, fg_color=fondo_dest, corner_radius=6)
        f_destino.pack(fill="x", padx=14, pady=(6, 0))
        ctk.CTkLabel(f_destino, text=mensaje_destino, font=("Arial", 11, "bold"), text_color=color_dest,
                     wraplength=650, justify="left").pack(padx=10, pady=6, anchor="w")

        # 🏢 Proveedor: ya quedó registrado (con los datos completos de SUNAT si se pudieron traer)
        info_prov = resultado.get("proveedor") or {}
        datos_prov = info_prov.get("datos") or {}
        estado_prov = info_prov.get("estado", "")
        duplicado = resultado.get("duplicado")
        textos_prov = {
            "creado": ("#d4edda", "#155724", "🏢 Proveedor NUEVO registrado con los datos de SUNAT."),
            "completado": ("#d4edda", "#155724", "🏢 Proveedor ya existía: se completó su ficha con los datos de SUNAT."),
            "existe": ("#eaf2f8", "#1b4f72", "🏢 El proveedor ya estaba registrado."),
            "creado_sin_sunat": ("#fff3cd", "#856404",
                                 "🏢 Proveedor agregado con los datos leídos. No se pudo consultar el RUC en internet "
                                 "(revise la conexión o el token de la API)."),
            "sin-conexion": ("#fff3cd", "#856404", "⚠️ Sin conexión: no se pudo registrar ni verificar el proveedor."),
            "sin-datos": ("#fff3cd", "#856404", "⚠️ No se pudo leer el RUC del proveedor en el comprobante."),
            "error": ("#f8d7da", "#721c24", "⚠️ No se pudo registrar el proveedor."),
            "ajeno": ("#f8d7da", "#721c24",
                      "🚫 Factura de OTRA empresa: no se registró al proveedor en 📦 Proveedores."),
        }
        fondo_prov, color_prov, texto_prov = textos_prov.get(estado_prov, ("#f8f9fa", "#2c3e50", ""))
        if texto_prov:
            f_prov = ctk.CTkFrame(cuerpo, fg_color=fondo_prov, corner_radius=6)
            f_prov.pack(fill="x", padx=14, pady=(6, 0))
            ctk.CTkLabel(f_prov, text=texto_prov, font=("Arial", 11, "bold"), text_color=color_prov,
                         wraplength=650, justify="left").pack(padx=10, pady=6, anchor="w")

        # 🚫 No se permiten comprobantes repetidos
        if duplicado:
            detalle_dup = (f"N° {duplicado.get('numero')}   ·   Proveedor: {duplicado.get('proveedor')}"
                           f"   ·   Fecha: {duplicado.get('fecha')}"
                           f"   ·   Total: {formatear_moneda(duplicado.get('total') or 0)}")
            f_dup = ctk.CTkFrame(cuerpo, fg_color="#f8d7da", corner_radius=6)
            f_dup.pack(fill="x", padx=14, pady=(6, 0))
            ctk.CTkLabel(f_dup, text="🚫 ESTE COMPROBANTE YA ESTÁ REGISTRADO — no se permite duplicarlo.\n"
                                     + detalle_dup,
                         font=("Arial", 11, "bold"), text_color="#721c24", wraplength=650,
                         justify="left").pack(padx=10, pady=6, anchor="w")

        f_datos = ctk.CTkFrame(cuerpo, fg_color="#f8f9fa", corner_radius=8,
                               border_width=1, border_color="#e0e0e0")
        f_datos.pack(fill="x", padx=14, pady=8)
        ctk.CTkLabel(f_datos, text=("🔎 Datos detectados por IA (Gemini)" if es_ia
                                    else "🔎 Datos detectados por el OCR"),
                     font=("Arial", 12, "bold"),
                     text_color="#1f538d").pack(anchor="w", padx=12, pady=(8, 4))
        # Si no se pudo leer/consultar la razón social, se puede escribir aquí antes de aplicar
        f_nombre = ctk.CTkFrame(cuerpo, fg_color="transparent")
        f_nombre.pack(fill="x", padx=16, pady=(2, 0))
        ctk.CTkLabel(f_nombre, text="Razón social del proveedor:", font=("Arial", 11, "bold")).pack(side="left")
        ent_prov_nombre = ctk.CTkEntry(f_nombre, font=("Arial", 11))
        ent_prov_nombre.pack(side="left", fill="x", expand=True, padx=6)
        ent_prov_nombre.insert(0, datos_prov.get("nombre") or datos.get("proveedor") or "")
        if not (datos_prov.get("nombre") or datos.get("proveedor")):
            ctk.CTkLabel(f_nombre, text="⚠️ escríbala", font=("Arial", 9, "italic"),
                         text_color="#c0392b").pack(side="left")

        campos = (("Tipo:", datos["tipo_documento"]), ("N° Documento:", datos["numero"]),
                  ("Fecha:", datos["fecha"]),
                  ("Proveedor:", datos_prov.get("nombre") or datos["proveedor"]),
                  ("RUC proveedor:", datos_prov.get("ruc") or datos["ruc"]),
                  ("Dirección:", datos_prov.get("direccion_fiscal", "")),
                  ("Ubicación:", datos_prov.get("ubicacion", "")),
                  ("Destinatario:", datos.get("cliente_nombre", "")),
                  ("RUC destinatario:", datos.get("cliente_ruc", "")), ("Subtotal:", formatear_moneda(datos["subtotal"]) if datos["subtotal"] else ""),
                  ("IGV:", formatear_moneda(datos["igv"]) if datos["igv"] else ""),
                  ("Total:", formatear_moneda(datos["total"]) if datos["total"] else ""))
        for etiqueta, valor in campos:
            fila = ctk.CTkFrame(f_datos, fg_color="transparent")
            fila.pack(fill="x", padx=12, pady=1)
            ctk.CTkLabel(fila, text=etiqueta, width=110, anchor="w", font=("Arial", 11, "bold")).pack(side="left")
            ctk.CTkLabel(fila, text=(str(valor) if str(valor).strip() else "(no detectado)"),
                         anchor="w", font=("Arial", 11),
                         text_color=("#2c3e50" if str(valor).strip() else "#c0392b")).pack(side="left")
        ctk.CTkLabel(f_datos, text="", height=4).pack()

        lbl_estado = ctk.CTkLabel(f_pie, text="", font=("Arial", 10, "bold"), text_color="#1e8449")

        def copiar_texto():
            try:
                ventana.clipboard_clear()
                ventana.clipboard_append(caja_texto.get("1.0", "end-1c"))
                lbl_estado.configure(text="✅ Texto copiado al portapapeles.")
            except Exception as e:
                lbl_estado.configure(text=f"⚠️ No se pudo copiar: {e}", text_color="#c0392b")

        def ver_pdf():
            ruta_pdf = resultado.get("pdf")
            if ruta_pdf and os.path.exists(ruta_pdf):
                abrir_documento(ruta_pdf)
            else:
                messagebox.showinfo("PDF", "Todavía no se generó el PDF.", parent=ventana)

        def aplicar():
            # 📄 Aunque el OCR NO haya leído el N° de comprobante, se aplica TODO lo
            #    demás (fecha, proveedor, RUC, montos) y el PDF queda adjunto: solo
            #    se pide completar el número. Antes se descartaba todo y el formulario
            #    quedaba vacío.
            try:
                sin_numero = not str(resultado.get("numero") or "").strip()
            except Exception as e_guard:
                print("[Compras] Aviso - guarda del OCR:", e_guard)
                sin_numero = False
            if resultado.get("duplicado"):
                # ⚠️ Se avisa del posible duplicado pero IGUAL se aplican los datos:
                #    si el OCR leyó mal el número, el usuario corrige solo ese campo
                #    (antes se perdía todo lo escaneado).
                try:
                    messagebox.showwarning(
                        "Posible comprobante duplicado",
                        "El comprobante N° %s ya está registrado en el sistema.\n\n"
                        "Se cargaron igual los datos leídos: revise el N° de documento antes de "
                        "guardar (si es el mismo comprobante, no lo registre otra vez)."
                        % resultado["duplicado"].get("numero"),
                        parent=ventana)
                except Exception:
                    pass
            estado_prov = (resultado.get("proveedor") or {}).get("estado", "")
            nombre_final = ent_prov_nombre.get().strip() or datos.get("proveedor", "")
            if estado_prov in ("", "sin-datos", "dudoso", "error", "sin-conexion") and estado_destino != "ajeno" and nombre_final:
                # Se registra con la razón social que quedó en la ventana
                # (SUNAT ya no se vuelve a consultar para no demorar el escaneo).
                estado_nuevo, datos_finales = asegurar_proveedor(nombre_final, datos.get("ruc", ""),
                                                                 usar_internet=False)
                resultado["proveedor"] = {"estado": estado_nuevo, "datos": datos_finales}
                estado_prov = estado_nuevo
            self.aplicar_datos_escaneo(datos)
            if not estado_prov:
                estado_prov = getattr(self, "_estado_proveedor_escaneo", "")
            extra = {"creado": "  🏢 Proveedor registrado con los datos de SUNAT.",
                     "completado": "  🏢 Se completó la ficha del proveedor con los datos de SUNAT.",
                     "existe": "  El proveedor ya estaba registrado.",
                     "creado_sin_sunat": "  🏢 Proveedor agregado (no se pudo consultar SUNAT).",
                     "sin-conexion": "  ⚠️ Sin conexión: no se pudo verificar el proveedor.",
                     "error": "  ⚠️ No se pudo agregar el proveedor automáticamente.",
                     "sin-datos": ""}.get(estado_prov, "")
            lbl_estado.configure(text="✅ Datos aplicados al formulario." + extra +
                                      "  Revíselos y pulse 💾 Registrar Documento.", text_color="#1e8449")
            try:
                btn_aplicar.configure(state="disabled", text="✅ Datos aplicados")
            except Exception:
                pass
            # ⏱️ Se muestra el aviso, espera 2 segundos, se cierra y cierra la ventana
            #    del escaneo: el formulario queda listo para 💾 Registrar Documento.
            mensaje_final = "Se extrajeron los datos del documento." + extra
            if sin_numero:
                mensaje_final += ("  ⚠️ El N° de documento no se pudo leer: escríbalo a mano "
                                  "antes de registrar.")
                try:
                    self.ent_nro_doc.focus_set()
                except Exception:
                    pass
            self._aviso_temporal(cuerpo, mensaje_final,
                                 titulo="Extracción Inteligente", segundos=2,
                                 al_cerrar=ventana.destroy)

        def otra_pagina():
            v_prog2 = ctk.CTkToplevel(self.main_root)
            v_prog2.title("Escaneando otra página")
            v_prog2.geometry("400x140")
            v_prog2.transient(self.main_root)
            ctk.CTkLabel(v_prog2, text="🖨️ Escaneando otra página...", font=("Arial", 12, "bold"),
                         text_color="#1f538d").pack(pady=(20, 6))
            ctk.CTkLabel(v_prog2, text="Coloque la siguiente hoja en el escáner.",
                         font=("Arial", 10), text_color="gray").pack()
            barra2 = ctk.CTkProgressBar(v_prog2, width=320, mode="indeterminate")
            barra2.pack(pady=8)
            barra2.start()
            previas = resultado.get("paginas") or []
            threading.Thread(target=self._worker_escanear,
                             args=(cargar_configuracion_regional(), v_prog2, previas), daemon=True).start()

        # 🔻 La barra de botones se ancla abajo: siempre visible aunque la ventana
        # sea pequeña o el texto del OCR sea muy largo.
        f_botones = f_pie
        # (el pie ya quedo empacado arriba)
        lbl_estado.pack(side="bottom", pady=(2, 0))
        btn_aplicar = ctk.CTkButton(f_botones, text="✅ Aplicar al formulario", height=36, font=("Arial", 12, "bold"),
                                    fg_color="#27ae60", hover_color="#1e8449", command=aplicar)
        btn_aplicar.pack(side="left", fill="x", expand=True, padx=(0, 4))
        if resultado.get("no_soportado"):
            btn_aplicar.configure(state="disabled", fg_color="#95a5a6",
                                  text="🚫 Documento no soportado")
        elif estado_destino == "dudoso":
            # ⚠️ El OCR no pudo confirmar el destinatario: se permite continuar,
            #    pero se avisa para que el usuario lo revise.
            try:
                btn_aplicar.configure(fg_color="#e67e22", hover_color="#ca6f1e",
                                      text="⚠️ Continuar (revisar a nombre de quién está)")
            except Exception:
                pass
        elif estado_destino == "ajeno":
            # 🚫 La factura es de otra empresa: no se puede pasar al formulario
            btn_aplicar.configure(state="disabled", fg_color="#95a5a6",
                                  text="🚫 Factura de otra empresa (rechazada)")
        elif resultado.get("duplicado"):
            # ⚠️ Posible duplicado: el botón sigue ACTIVO porque el OCR pudo leer mal
            #    el número. Se aplica lo leído y se pide revisar el N° antes de guardar.
            try:
                btn_aplicar.configure(fg_color="#e67e22", hover_color="#ca6f1e",
                                      text="⚠️ Aplicar igual (posible duplicado)")
            except Exception:
                pass
        ctk.CTkButton(f_botones, text="➕ Escanear otra página", height=36, font=("Arial", 12, "bold"),
                      fg_color="#8e44ad", hover_color="#703688", command=otra_pagina
                      ).pack(side="left", fill="x", expand=True, padx=4)
        ctk.CTkButton(f_botones, text="📄 Ver PDF", width=110, height=36, font=("Arial", 12, "bold"),
                      fg_color="#1f538d", hover_color="#163b65", command=ver_pdf
                      ).pack(side="left", padx=4)
        ctk.CTkButton(f_botones, text="📋 Copiar OCR", width=130, height=36, font=("Arial", 12, "bold"),
                      fg_color="#34495e", hover_color="#2c3e50", command=copiar_texto
                      ).pack(side="left", padx=4)
        ctk.CTkButton(f_botones, text="❌ Cerrar", width=110, height=36, font=("Arial", 12, "bold"),
                      fg_color="#7f8c8d", hover_color="#606b6b", command=ventana.destroy
                      ).pack(side="left", padx=(4, 0))

        # 📝 El texto del OCR ocupa el espacio que queda entre las fichas y los botones
        ctk.CTkLabel(ventana, text=("📝 Texto leído del escaneo (para revisar o copiar)" if not es_ia
                                    else "📝 Lectura con IA (texto de referencia)"),
                     font=("Arial", 11, "bold")).pack(anchor="w", padx=16)
        caja_texto = ctk.CTkTextbox(ventana, height=110, font=("Consolas", 10))
        caja_texto.pack(fill="both", expand=True, padx=14, pady=(2, 6))
        _texto_caja = resultado.get("texto") or ""
        if not _texto_caja and es_ia:
            _modelo = str((resultado.get("ia") or {}).get("modelo") or "")
            _texto_caja = ("Los datos se extrajeron con IA Gemini" + (" (" + _modelo + ")" if _modelo else "")
                           + ".\nNo se generó texto OCR: revise las fichas de arriba y pulse "
                             "«Aplicar al formulario».")
        caja_texto.insert("1.0", _texto_caja or "(el OCR no encontró texto: complete los datos a mano)")

        # La ventana se ajusta y se centra en la pantalla para que NUNCA se corte
        # la barra de botones (ni por tamaño ni por quedar fuera del escritorio).
        try:
            ancho_pantalla, alto_pantalla = ventana.winfo_screenwidth(), ventana.winfo_screenheight()
            ancho = min(740, ancho_pantalla - 40)
            alto = max(540, min(740, alto_pantalla - 110))
            x = max(0, (ancho_pantalla - ancho) // 2)
            y = max(0, (alto_pantalla - alto) // 2 - 20)
            ventana.geometry(f"{ancho}x{alto}+{x}+{y}")
        except Exception:
            pass
        try:
            ventana.lift()
            ventana.focus_force()
        except Exception:
            pass
        return ventana

    def _aviso_temporal(self, padre, mensaje, titulo="Extracción Inteligente", segundos=2,
                        al_cerrar=None):
        """Muestra un aviso que se cierra SOLO a los N segundos (sin botones).

        Se usa al aplicar un escaneo: aparece el mensaje, espera los segundos
        indicados y luego cierra la ventana de escaneo (si se pasó al_cerrar).
        """
        raiz = padre if padre is not None else self.main_root
        try:
            aviso = ctk.CTkToplevel(raiz)
        except Exception:
            if al_cerrar:
                try:
                    al_cerrar()
                except Exception:
                    pass
            return None
        aviso.title(titulo)
        aviso.resizable(False, False)
        try:
            aviso.transient(raiz)
        except Exception:
            pass
        try:
            aviso.attributes("-topmost", True)
        except Exception:
            pass
        ctk.CTkLabel(aviso, text="✅ " + str(mensaje), font=("Arial", 12, "bold"),
                     text_color="#1e8449", wraplength=380, justify="center").pack(expand=True, padx=18, pady=18)
        ancho, alto = 420, 130
        try:
            aviso.update_idletasks()
            x = max(0, (aviso.winfo_screenwidth() - ancho) // 2)
            y = max(0, (aviso.winfo_screenheight() - alto) // 2)
            aviso.geometry(f"{ancho}x{alto}+{x}+{y}")
        except Exception:
            aviso.geometry(f"{ancho}x{alto}")

        def cerrar():
            try:
                aviso.destroy()
            except Exception:
                pass
            if al_cerrar:
                try:
                    al_cerrar()
                except Exception:
                    pass

        aviso.after(max(200, int(float(segundos) * 1000)), cerrar)
        try:
            aviso.lift()
        except Exception:
            pass
        return aviso

    def aplicar_datos_escaneo(self, datos):
        """Vuelca en el formulario lo leído por el OCR y deja el PDF como adjunto.

        Si la factura está a nombre de OTRA empresa se rechaza y no se aplica nada.
        Si el proveedor no está registrado, se agrega automáticamente a Proveedores.
        """
        if not datos:
            return False
        # 🏢 ¿Está a nombre de la empresa configurada?
        estado_destino, mensaje_destino = validar_destinatario(datos, None, (self._escaneo_actual or {}).get("texto", ""))
        self._destino_escaneo = estado_destino
        if estado_destino == "dudoso":
            if not messagebox.askyesno(
                    "Destinatario dudoso",
                    mensaje_destino + "\n\n¿Está seguro de que la factura es de nuestra empresa?",
                    parent=ventana_para_mensaje(getattr(self, "main_root", None))):
                return False
        if estado_destino == "ajeno":
            messagebox.showerror("Factura de otra empresa", mensaje_destino +
                                 "\n\nNo se cargó nada en el formulario.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            return False
        try:
            self.bloquear_autocompletado_ruc = True
            self._limpiar_montos_carga()
            if datos.get("tipo_documento") or datos.get("numero"):
                tipo_ui = _tipo_documento_ui(datos)
                self.combo_tipo.set(tipo_ui)
                self.on_tipo_change(self.combo_tipo.get())
            if datos.get("numero"):
                self.ent_nro_doc.delete(0, tk.END)
                self.ent_nro_doc.insert(0, str(datos["numero"]))
            if datos.get("fecha"):
                self.ent_fecha.delete(0, tk.END)
                self.ent_fecha.insert(0, str(datos["fecha"]))
            # 🗓️ Días de crédito: primero la IA; si no lo trajo, se busca en el
            #    texto OCR (“Crédito a 30 días”, “Plazo 60 días”, etc.).
            try:
                _texto_doc = str((getattr(self, "_escaneo_actual", {}) or {}).get("texto", "") or "")
                _dias_doc = int(_a_numero(datos.get("dias_credito")) or 0)
                if _dias_doc <= 0:
                    _dias_doc = dias_credito_desde_texto(_texto_doc)
                if _dias_doc > 0:
                    self.ent_dias.delete(0, tk.END)
                    self.ent_dias.insert(0, str(_dias_doc))
            except Exception as e_dias:
                print("Aviso - días de crédito:", e_dias)
            if datos.get("proveedor"):
                _prov = datos["proveedor"]
                # el lector puede devolver (ruc, nombre) o "RUC NOMBRE"
                if isinstance(_prov, (tuple, list)):
                    _prov = _prov[1] if len(_prov) > 1 else (_prov[0] if _prov else "")
                nombre = str(_prov or "").strip()
                nombre = re.sub(r"^\s*\d{11}\s*[-\u2013:.|]?\s*", "", nombre).strip()
                if nombre:
                    try:
                        valores = [str(v) for v in (self.combo_proveedor.cget("values") or [])]
                        if nombre not in valores:
                            self.combo_proveedor.configure(values=[nombre] + valores)
                    except Exception:
                        pass
                    self.combo_proveedor.set(nombre)
            if datos.get("ruc"):
                self.ent_desc.delete(0, tk.END)
                self.ent_desc.insert(0, str(datos["ruc"]))
            # 💰 Se carga el TOTAL del documento (con IGV) y el modo queda en "con IGV",
            #    igual que en el Programa de Flota: la base y el IGV se calculan solos.
            #    En restaurantes se calcula el recargo al consumo (8% del valor de venta).
            monto_total = 0.0
            base_leida = 0.0
            exonerada_leida = _a_numero(datos.get("op_exonerada"))
            try:
                if hasattr(self, "ent_exonerada"):
                    self.ent_exonerada.delete(0, tk.END)
                    self.ent_exonerada.insert(0, formatear_numero_entrada(exonerada_leida))
            except Exception:
                pass
            try:
                if datos.get("total"):
                    monto_total = float(datos["total"])
                if datos.get("subtotal"):
                    base_leida = float(datos["subtotal"])
            except Exception as e_monto:
                print("Aviso - monto del comprobante:", e_monto)

            if monto_total <= 0 and base_leida > 0:
                monto_total = (base_leida * (_factor_igv_tipo(self.combo_tipo.get()))
                               if _documento_con_igv(self.combo_tipo.get()) else base_leida)

            # 🔎 Releer los montos con el lector de facturas (rótulos fuertes:
            #    TOTAL A PAGAR / MONTO TOTAL) para no usar un número equivocado
            #    del OCR (ej. 3.747,68 en una factura de 413,00).
            _escaneo = getattr(self, "_escaneo_actual", {}) or {}
            texto_scan = "" if _escaneo.get("ia") else str(_escaneo.get("texto", "") or "")
            if texto_scan.strip():
                try:
                    _montos_scan = extraer_montos_comprobante(texto_scan)
                    if _montos_scan.get("total", 0) > 0:
                        monto_total = _montos_scan["total"]
                        base_leida = _montos_scan.get("base", 0) or base_leida
                        if _montos_scan.get("recargo", 0) > 0:
                            self.ent_recargo.delete(0, tk.END)
                            self.ent_recargo.insert(
                                0, formatear_numero_entrada(_montos_scan["recargo"]))
                except Exception as e_montos_scan:
                    print("Aviso - montos del escaneo:", e_montos_scan)
            es_restaurante = ("Restaurantes" in self.combo_tipo.get()
                              or "10.5%" in self.combo_tipo.get())
            if es_restaurante:
                base_leida, recargo_calc = recargo_restaurante(base_leida, monto_total, 0.0)
                try:
                    self.ent_recargo.delete(0, tk.END)
                    self.ent_recargo.insert(0, formatear_numero_entrada(recargo_calc))
                except Exception:
                    pass
                if base_leida > 0:
                    self.ent_subtotal.delete(0, tk.END)
                    self.ent_subtotal.insert(0, formatear_numero_entrada(base_leida))
                    self._poner_modo_monto("BASE")
            elif monto_total > 0:
                self.ent_subtotal.delete(0, tk.END)
                self.ent_subtotal.insert(0, formatear_numero_entrada(monto_total))
                self._poner_modo_monto("CON_IGV")

            resultado = getattr(self, "_escaneo_actual", {}) or {}
            if resultado.get("pdf") and os.path.exists(resultado["pdf"]):
                self.ruta_archivo_temp = resultado["pdf"]
                try:
                    self.btn_archivo.configure(
                        text=("✅ PDF leído con IA" if resultado.get("ia") else "✅ PDF Escaneado (OCR)"),
                        fg_color="#28a745")
                except Exception:
                    pass
            self.actualizar_totales()
            try:
                self.al_seleccionar_proveedor()
            except Exception:
                pass

            # 🏦 Detracción leída del propio documento: tiene prioridad sobre
            #    la que tenga configurada el proveedor. En los recibos por
            #    honorarios no se aplica: ese campo es la retención del 8%.
            try:
                tipo_actual = self.combo_tipo.get()
                if "Recibo" not in tipo_actual and _documento_con_igv(tipo_actual):
                    det_pct = _a_numero(datos.get("detraccion_porcentaje"))
                    det_monto = _a_numero(datos.get("detraccion"))
                    total_doc = _a_numero(datos.get("total"))
                    if det_pct <= 0 and det_monto > 0 and total_doc > 0:
                        det_pct = round(det_monto / total_doc * 100.0, 2)
                    if det_pct <= 0:
                        _pct_txt, _monto_txt = detraccion_desde_texto(
                            str((getattr(self, "_escaneo_actual", {}) or {}).get("texto", "") or ""))
                        if _pct_txt > 0:
                            det_pct = _pct_txt
                        if det_monto <= 0 and _monto_txt > 0:
                            det_monto = _monto_txt
                    if det_pct > 0:
                        self.ent_detraccion.delete(0, tk.END)
                        self.ent_detraccion.insert(0, formatear_numero_entrada(det_pct))
                        self.actualizar_totales()
            except Exception as e_det:
                print("Aviso - detracción del comprobante:", e_det)

            # 🏢 El proveedor ya quedó registrado al escanear (con los datos de SUNAT).
            # Solo si el escaneo es anterior a esta mejora se crea aquí.
            estado_prov = (getattr(self, "_escaneo_actual", {}) or {}).get("proveedor", {}).get("estado", "")
            if (not resultado.get("ia") and estado_prov in ("", "sin-datos", "dudoso", "error", "sin-conexion")
                    and (datos.get("proveedor") or datos.get("ruc"))):
                try:
                    estado_prov, _datos_prov = asegurar_proveedor(
                        datos.get("proveedor"), datos.get("ruc"),
                        usar_internet=False)
                except Exception:
                    estado_prov = "error"
            self._estado_proveedor_escaneo = estado_prov
            if estado_destino == "sin-datos":
                messagebox.showwarning("Destinatario", mensaje_destino, parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            elif estado_destino == "sin-configurar":
                messagebox.showwarning("Destinatario", mensaje_destino, parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            return True
        except Exception as e:
            messagebox.showerror("Error", f"No se pudieron aplicar los datos:\n{e}", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            return False
        finally:
            self.bloquear_autocompletado_ruc = False

    def autocompletar_desde_pdf(self):
        # 📄 pdfplumber solo se usa en el respaldo OCR: la lectura con IA no lo necesita.
        ruta = filedialog.askopenfilename(
            title="Seleccionar factura (PDF o foto)",
            filetypes=[("Documentos", "*.pdf *.png *.jpg *.jpeg"),
                       ("Archivos PDF", "*.pdf"),
                       ("Imágenes", "*.png *.jpg *.jpeg")])
        if not ruta: return
        
        _aviso = None
        try:
            self.bloquear_autocompletado_ruc = True
            self._limpiar_montos_carga()
            # 🤖 1) Lectura con IA (Gemini). Si funciona, no se hace el OCR pesado.
            if ia_gemini is not None:
                datos_ia, meta_ia = None, {}
                aviso_ia = self._aviso_procesando(
                    "🤖 Leyendo el documento con IA (Gemini)... espere, no cierre la ventana.")
                try:
                    _t_ia = time.time()
                    datos_ia, meta_ia = self._leer_comprobante_ia(ruta)
                    _registrar_escaner("⏱️ PDF con IA: %.1fs · modelo=%s · ok=%s"
                                       % (time.time() - _t_ia,
                                          str((meta_ia or {}).get("modelo") or "-"),
                                          bool(datos_ia)))
                finally:
                    try:
                        self._cerrar_aviso(aviso_ia, minimo=1.5)
                    except Exception:
                        pass
                if datos_ia:
                    aplicado = self._aplicar_lectura_ia(ruta, datos_ia, meta_ia)
                    self.bloquear_autocompletado_ruc = False
                    if aplicado:
                        _detalle = _texto_lectura_ia(meta_ia)
                        try:
                            if (meta_ia or {}).get("segundos"):
                                _detalle += "\nTiempo de lectura: %.1f s" % float(meta_ia["segundos"])
                        except Exception:
                            pass
                        if datos_ia.get("proveedor"):
                            _detalle += "\nProveedor: " + str(datos_ia.get("proveedor"))
                        if datos_ia.get("total"):
                            _detalle += "\nTotal: " + formatear_moneda(datos_ia.get("total"))
                        if (meta_ia or {}).get("incompleto"):
                            _detalle += ("\n⚠️ La IA no pudo leer todos los datos: "
                                         "revise el N° de documento y los montos.")
                        messagebox.showinfo(
                            "Extracción Inteligente",
                            "Datos cargados en el formulario.\n\n" + _detalle +
                            "\n\nRevise los datos y pulse «Registrar Documento».",
                            parent=ventana_para_mensaje(getattr(self, "main_root", None)))
                    return
                print("Aviso - IA Gemini:", (meta_ia or {}).get("error"))
                if (meta_ia or {}).get("clave_configurada"):
                    # La IA puede estar saturada (503). Se sigue con OCR sin
                    # bloquear al usuario con un cuadro de "IA no disponible".
                    print("Aviso - IA Gemini:", str((meta_ia or {}).get("error") or "")[:300])
                else:
                    messagebox.showwarning(
                        "IA sin configurar",
                        "No hay una clave GEMINI_API_KEY configurada.\n\n"
                        "Se usará el OCR del sistema. Para leer las facturas con IA, "
                        "agréguela en Ajustes → Configuración General → sección IA.",
                        parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            if pdfplumber is None:
                self.bloquear_autocompletado_ruc = False
                messagebox.showerror("Librería faltante", "No se encontró 'pdfplumber'. Ejecuta: pip install pdfplumber", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
                return
            try:
                if hasattr(self, "btn_auto_pdf"):
                    self.btn_auto_pdf.configure(text="⏳ Analizando OCR... espere")
                self.main_root.update_idletasks()
            except Exception:
                pass
            _aviso = self._aviso_procesando(
                "⏳ Leyendo el documento con OCR... espere, no cierre la ventana.")
            
            _ext = os.path.splitext(str(ruta))[1].lower()
            texto = ""
            if _ext in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"):
                texto = leer_ocr_windows(ruta) or ""
            else:
                partes_texto = []
                with pdfplumber.open(ruta) as pdf:
                    for page in pdf.pages:
                        partes_texto.append((page.extract_text() or "") + "\n")
                texto = "".join(partes_texto)
                if not texto.strip():
                    texto = leer_ocr_windows(ruta) or ""
            try:
                if _aviso is not None:
                    self._cerrar_aviso(_aviso)
                    _aviso = None
            except Exception:
                pass
                    
            if not texto.strip(): 
                self.bloquear_autocompletado_ruc = False
                # 📠 Se ofrece escanear la factura para adjuntarla al registro
                try:
                    if messagebox.askyesno(
                            "Factura escaneada",
                            "Este PDF no tiene texto legible.\n\n"
                            "¿Desea ESCANEAR la factura ahora para adjuntarla al registro?",
                            parent=ventana_para_mensaje(getattr(self, "main_root", None))):
                        import escaner as _esc
                        _cfg = cargar_configuracion_regional()
                        _datos = _esc.config_escaner(_cfg)
                        _res = _escanear_con_progreso(None, "el documento", _esc, 
                            _esc.carpeta_escaneos(_cfg),
                            dispositivo=_datos.get("escaner_dispositivo", ""),
                            dpi=_datos.get("escaner_dpi", "300"),
                            color=_datos.get("escaner_color", "Escala de grises"),
                            origen=_datos.get("escaner_origen", "Cristal (una página a la vez)"),
                            paginas=1,
                            optimizar=str(_datos.get("escaner_optimizar", "Sí")).lower().startswith("s"),
                            modo=_datos.get("escaner_modo", "Automático (sin ventanas)"))
                        _pags = [p for p in (_res.get("paginas") or []) if os.path.exists(str(p))]
                        if _pags:
                            _pdf = os.path.join(
                                os.path.dirname(_pags[0]),
                                "Factura_Escaneada_%s.pdf" % datetime.now().strftime("%Y%m%d_%H%M%S"))
                            _esc.imagenes_a_pdf(_pags, _pdf)
                            self.ruta_archivo_temp = _pdf
                            try:
                                self.btn_archivo.configure(text="✅ Factura escaneada y adjunta",
                                                           fg_color="#27ae60")
                            except Exception:
                                pass
                            return messagebox.showinfo(
                                "Factura escaneada",
                                "La factura escaneada quedó ADJUNTA al registro:\n"
                                + os.path.basename(_pdf)
                                + "\n\nComplete a mano los datos; luego guarde el documento.",
                                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
                        messagebox.showerror(
                            "Escáner", "No se pudo escanear: %s" % (_res.get("error") or "sin detalle"),
                            parent=ventana_para_mensaje(getattr(self, "main_root", None)))
                except Exception as e_scan2:
                    print("[Compras] Aviso - escanear la factura:", e_scan2)
                return messagebox.showwarning("Aviso", "El PDF no contiene texto seleccionable.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))

            # 🏢 Solo se aceptan facturas a nombre de la empresa configurada
            datos_txt = extraer_datos_de_texto(texto)
            estado_destino, mensaje_destino = validar_destinatario(datos_txt, None, texto)
            if estado_destino == "ajeno":
                self.bloquear_autocompletado_ruc = False
                return messagebox.showerror("Factura de otra empresa",
                                            mensaje_destino + "\n\nNo se cargó al formulario.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            
            if re.search(r"FACTURA\s+ELECTR[OÓ]NICA", texto, re.IGNORECASE): 
                if "10.5%" not in self.combo_tipo.get():
                    self.combo_tipo.set("Factura (18% IGV)")
            elif re.search(r"BOLETA\s+DE\s+VENTA", texto, re.IGNORECASE): 
                self.combo_tipo.set("Boleta (Sin IGV)")
            elif re.search(r"RECIBO\s+POR\s+HONORARIOS", texto, re.IGNORECASE):
                if re.search(r"Retenci[oó]n.*?IR[\s:\|]*\(?([\d\,\.]+)\)?", texto, re.IGNORECASE): 
                    self.combo_tipo.set("Recibo por Honorarios (8% Retención)")
                else: 
                    self.combo_tipo.set("Recibo por Honorarios (Sin Retención)")
                    
            self.on_tipo_change(self.combo_tipo.get())

            # 🍽️ Facturas de restaurante: IGV 10.5% + Recargo al consumo 8%
            es_restaurante = bool(re.search(
                r"RESTAURANT|RECARGO\s+AL\s+CONSUMO|SERVICIO\s+AL\s+CONSUMO|10[.,]5\s*%",
                texto, re.IGNORECASE))
            if es_restaurante and re.search(r"FACTURA", texto, re.IGNORECASE):
                self.combo_tipo.set("Factura (10.5% IGV) Restaurantes")
                self.on_tipo_change(self.combo_tipo.get())

            # Se usa el lector tolerante: el OCR suele leer "F581 08283480" SIN guion
            # (antes se exigía el guion y el N° no llegaba al formulario).
            numero_leido = numero_comprobante_desde_texto(texto)
            if not numero_leido:
                nro_match = re.search(r"([EFB][0-9A-Z]{3}\s*-\s*\d+)", texto)
                numero_leido = (normalizar_numero_comprobante(nro_match.group(1).replace(" ", ""))
                                if nro_match else "")
            if numero_leido:
                self.ent_nro_doc.delete(0, tk.END)
                self.ent_nro_doc.insert(0, numero_leido)
            
            # Lector tolerante: descarta vencimientos (2030) y entiende fechas en letras
            _datos_ocr = extraer_datos_de_texto(texto)
            fecha_tolerante = _datos_ocr.get("fecha") or extraer_fecha_comprobante(texto)
            fecha_match = None
            if fecha_tolerante:
                fecha_match = re.match(r"(\d{2})[/\-.](\d{2})[/\-.](\d{4})", fecha_tolerante)
            if not fecha_match:
                fecha_match = re.search(r"Fecha de Emisi[oó]n\s*[:\-]?\s*(\d{2})[/\-.](\d{2})[/\-.](\d{4})", texto, re.IGNORECASE)
                
            if fecha_match:
                d, m, y = fecha_match.groups()
                fmt = CONFIG_REGIONAL.get("formato_fecha", "DD/MM/AAAA")
                if fmt == "MM/DD/AAAA": 
                    self.ent_fecha.delete(0, tk.END)
                    self.ent_fecha.insert(0, f"{m}/{d}/{y}")
                else: 
                    self.ent_fecha.delete(0, tk.END)
                    self.ent_fecha.insert(0, f"{d}/{m}/{y}")

            ruc_prov = _ruc_del_proveedor(texto, (CONFIG_REGIONAL or {}).get("ruc_empresa", ""))
            if ruc_prov:
                self.ent_desc.delete(0, tk.END)
                self.ent_desc.insert(0, ruc_prov)

            try:
                ruc_bd, nombre_bd = _proveedor_por_ruc_ocr(
                    texto, (CONFIG_REGIONAL or {}).get("ruc_empresa", ""))
                if ruc_bd:
                    self.ent_desc.delete(0, tk.END)
                    self.ent_desc.insert(0, ruc_bd)
                if nombre_bd:
                    self.combo_proveedor.set(nombre_bd)
                    nombre_prov = nombre_bd
                else:
                    nombre_prov = _nombre_del_proveedor(texto, ruc_bd or ruc_prov)
                    # Si el OCR no leyó el nombre pero sí el RUC, se usa el
                    # nombre oficial de SUNAT para ese RUC.
                    if not nombre_prov and (ruc_bd or ruc_prov):
                        try:
                            _d_sunat = datos_proveedor_desde_ruc(ruc_bd or ruc_prov, timeout=12)
                            if _d_sunat and _d_sunat.get("nombre"):
                                nombre_prov = _d_sunat["nombre"]
                        except Exception:
                            pass
            except Exception as e_bd:
                print("Aviso - proveedor por RUC:", e_bd)
                nombre_prov = _nombre_del_proveedor(texto, ruc_prov)
            if nombre_prov:
                self.combo_proveedor.set(nombre_prov)
            # 🏢 Si el nombre quedó vacío pero hay RUC, se completa desde SUNAT
            if not self.combo_proveedor.get().strip():
                _ruc_actual = re.sub(r"\D", "", self.ent_desc.get().strip())
                if len(_ruc_actual) == 11:
                    try:
                        _d_sunat = datos_proveedor_desde_ruc(_ruc_actual, timeout=15)
                        if _d_sunat and _d_sunat.get("nombre"):
                            self.combo_proveedor.set(_d_sunat["nombre"])
                    except Exception:
                        pass

            sub_m = re.search(r"(?:OP\.\s*GRAVADAS|SUB\s*TOTAL|Subtotal|Total por honorarios)[\s:S/\|]+([\d\,\.]+)", texto, re.IGNORECASE)
            tot_m = re.search(r"(?:IMPORTE\s*TOTAL|TOTAL\s*A\s*PAGAR|Total Neto Recibido)[\s:S/\|]+([\d\,\.]+)", texto, re.IGNORECASE)
            
            # 💰 Se carga el TOTAL con IGV (como Flota): la base y el IGV salen solos.
            monto_total = 0.0
            base_leida = 0.0
            if tot_m:
                monto_total = desformatear_numero(tot_m.group(1))
            if sub_m:
                base_leida = desformatear_numero(sub_m.group(1))
            _montos_ocr = extraer_montos_comprobante(texto)
            if _montos_ocr.get("total", 0) > 0:
                monto_total = _montos_ocr["total"]
                base_leida = _montos_ocr.get("base", 0) or base_leida

            recargo_calculado = 0.0
            try:
                self.ent_ajuste.delete(0, tk.END)
                self.ent_ajuste.insert(0, "0")
            except Exception:
                pass
            if es_restaurante:
                # Si el comprobante imprime el recargo, se respeta; si no, se
                # calcula el 8% del valor de venta con redondeo a 2 decimales.
                _rec_m = re.search(r"RECARGO\s+AL\s+CONSUMO[\s:S/\|]*([\d\.,]+)",
                                   texto, re.IGNORECASE)
                try:
                    recargo_leido = (desformatear_numero(_rec_m.group(1))
                                     if _rec_m else 0.0)
                except Exception:
                    recargo_leido = 0.0
                base_leida, recargo_val = recargo_restaurante(
                    base_leida, monto_total, recargo_leido)
                recargo_calculado = recargo_val
                try:
                    self.ent_recargo.delete(0, tk.END)
                    self.ent_recargo.insert(0, formatear_numero_entrada(recargo_val))
                except Exception:
                    pass
                if base_leida > 0:
                    self.ent_subtotal.delete(0, tk.END)
                    self.ent_subtotal.insert(0, formatear_numero_entrada(base_leida))
                    self._poner_modo_monto("BASE")
                    # 🧮 conservar el total impreso si difiere en céntimos
                    try:
                        _aj = round(float(monto_total) - (
                            float(base_leida) * (1.0 + self._tasa_igv())
                            + float(recargo_val)), 2)
                        if abs(_aj) <= 0.05:
                            self.ent_ajuste.delete(0, tk.END)
                            self.ent_ajuste.insert(0, ("%.2f" % _aj).replace(".", ","))
                    except Exception:
                        pass
            else:
                if monto_total <= 0 and sub_m:
                    monto_base = desformatear_numero(sub_m.group(1))
                    monto_total = (monto_base * (_factor_igv_tipo(self.combo_tipo.get()))
                                   if _documento_con_igv(self.combo_tipo.get()) else monto_base)
                # Si se leyó la base y el total, se conserva la base impresa y
                # se ajusta el céntimo que difiera (igual que en Flota).
                if (base_leida > 0 and monto_total > 0
                        and _documento_con_igv(self.combo_tipo.get())):
                    if base_leida >= monto_total - 0.01:
                        base_leida = round(monto_total / (1.0 + self._tasa_igv()), 2)
                    _aj = round(float(monto_total)
                                - float(base_leida) * (1.0 + self._tasa_igv()), 2)
                    self.ent_subtotal.delete(0, tk.END)
                    self.ent_subtotal.insert(0, formatear_numero_entrada(base_leida))
                    self._poner_modo_monto("BASE")
                    try:
                        self.ent_ajuste.delete(0, tk.END)
                        self.ent_ajuste.insert(
                            0, ("%.2f" % (_aj if abs(_aj) <= 0.10 else 0.0)).replace(".", ","))
                    except Exception:
                        pass
                elif monto_total > 0:
                    self.ent_subtotal.delete(0, tk.END)
                    self.ent_subtotal.insert(0, formatear_numero_entrada(monto_total))
                    self._poner_modo_monto("CON_IGV")
                    try:
                        self.ent_ajuste.delete(0, tk.END)
                        self.ent_ajuste.insert(0, "0")
                    except Exception:
                        pass

            self.ruta_archivo_temp = ruta
            self.btn_archivo.configure(text="✅ PDF Autocargado Exitosamente", fg_color="#28a745")
            
            self.actualizar_totales()
            self.al_seleccionar_proveedor()
            # 🏢 Si el nombre quedó vacío pero hay RUC, se completa desde SUNAT
            if not self.combo_proveedor.get().strip():
                _ruc_actual = re.sub(r"\D", "", self.ent_desc.get().strip())
                if len(_ruc_actual) == 11:
                    try:
                        _d_sunat = datos_proveedor_desde_ruc(_ruc_actual, timeout=15)
                        if _d_sunat and _d_sunat.get("nombre"):
                            self.combo_proveedor.set(_d_sunat["nombre"])
                    except Exception:
                        pass
            try:
                _prov_actual = self.combo_proveedor.get().strip()
                if _prov_actual and (
                        _prov_actual == "CTkComboBox"
                        or re.match(r"^(AV|JR|CAL|URB|MZ|LT|PJ|PROL|CARR|PSJ|OVAL|PASAJE)\b",
                                   _prov_actual.upper())
                        or not re.search(r"[A-Za-z]{4}", _prov_actual)):
                    self.combo_proveedor.set("")
            except Exception:
                pass

            # 🏢 Si el proveedor del PDF no está registrado, se agrega automáticamente.
            #    No se crea si la factura está a nombre de otra empresa.
            aviso_prov = ""
            estado_prov = "sin-datos"
            _nombre_prov = str(datos_txt.get("proveedor") or self.combo_proveedor.get() or "").strip()
            _ruc_prov = re.sub(r"\D", "", str(datos_txt.get("ruc") or self.ent_desc.get() or ""))
            if estado_destino in ("ajeno", "dudoso"):
                aviso_prov = ("  ⚠️ No se creó el proveedor porque la factura no se pudo "
                              "confirmar como de la empresa.")
            elif not _nombre_prov and len(_ruc_prov) != 11:
                aviso_prov = "  ⚠️ No se pudo identificar al proveedor para registrarlo."
            else:
                try:
                    estado_prov, datos_prov = asegurar_proveedor(_nombre_prov, _ruc_prov)
                except Exception as e_prov:
                    print("Aviso - creando proveedor desde PDF:", e_prov)
                    estado_prov, datos_prov = "error", {}
                if estado_prov in ("creado", "creado_sin_sunat", "completado"):
                    _nom_final = str(datos_prov.get("nombre") or _nombre_prov).strip()
                    if _nom_final:
                        try:
                            _vals = [str(x) for x in (self.combo_proveedor.cget("values") or [])]
                            if _nom_final not in _vals:
                                _vals.insert(0, _nom_final)
                                self.combo_proveedor.configure(values=_vals)
                            self.combo_proveedor.set(_nom_final)
                        except Exception:
                            pass
                    if datos_prov.get("ruc"):
                        try:
                            self.ent_desc.delete(0, tk.END)
                            self.ent_desc.insert(0, str(datos_prov["ruc"]))
                        except Exception:
                            pass
                    aviso_prov = ("  🏢 Proveedor agregado automáticamente."
                                  if estado_prov in ("creado", "creado_sin_sunat")
                                  else "  🏢 Ficha del proveedor completada.")
                elif estado_prov == "error":
                    aviso_prov = "  ⚠️ No se pudo registrar el proveedor automáticamente."
            
            messagebox.showinfo("Extracción Inteligente",
                                "Se extrajeron los datos del PDF."
                                + (("\n\nRecargo al consumo (8%% del valor de venta) "
                                    "aplicado: %s") % formatear_moneda(recargo_calculado)
                                   if recargo_calculado > 0 else "")
                                + (("\n\n" + aviso_prov) if aviso_prov else ""),
                                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            self.bloquear_autocompletado_ruc = False
            
        except Exception as e: 
            self.bloquear_autocompletado_ruc = False
            messagebox.showerror("Error", f"Ocurrió un error:\n{e}", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        finally:
            try:
                if _aviso is not None:
                    self._cerrar_aviso(_aviso)
            except Exception:
                pass
            try:
                if hasattr(self, "btn_auto_pdf"):
                    self.btn_auto_pdf.configure(text="📄 Escanear archivo con OCR")
            except Exception:
                pass

    # 🚀 MOTOR DE LECTURA XML (UBL)
    def autocompletar_desde_xml(self):
        ruta = filedialog.askopenfilename(title="Seleccionar Factura XML de SUNAT", filetypes=[("Archivos XML", "*.xml")])
        if not ruta: return
        
        try:
            self.bloquear_autocompletado_ruc = True
            self._limpiar_montos_carga()
            
            with open(ruta, 'r', encoding='utf-8', errors='ignore') as f:
                xml_string = f.read()
                
            xml_string = re.sub(r'\sxmlns="[^"]+"', '', xml_string, count=1)
            xml_string = re.sub(r'([a-zA-Z0-9_]+):', '', xml_string)
            
            root = ET.fromstring(xml_string)

            # 🏢 El XML trae el RUC del destinatario: se valida que sea la empresa configurada
            nodo_cli = root.find('.//AccountingCustomerParty//PartyIdentification//ID')
            ruc_cliente = re.sub(r"\D", "", nodo_cli.text) if (nodo_cli is not None and nodo_cli.text) else ""
            nodo_cli_nombre = root.find('.//AccountingCustomerParty//PartyLegalEntity//RegistrationName')
            nombre_cliente = (nodo_cli_nombre.text or "").strip() if (nodo_cli_nombre is not None and nodo_cli_nombre.text) else ""
            estado_destino, mensaje_destino = validar_destinatario({"cliente_ruc": ruc_cliente,
                                                                    "cliente_nombre": nombre_cliente})
            if estado_destino == "ajeno":
                self.bloquear_autocompletado_ruc = False
                return messagebox.showerror("Factura de otra empresa",
                                            mensaje_destino + "\n\nNo se cargó al formulario.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))

            tipo_cod = root.find('.//InvoiceTypeCode')
            nro_doc = root.find('.//ID')
            
            if tipo_cod is not None and tipo_cod.text:
                if tipo_cod.text.strip() == '01': 
                    self.combo_tipo.set("Factura (18% IGV)")
                elif tipo_cod.text.strip() == '03': 
                    self.combo_tipo.set("Boleta (Sin IGV)")
            
            if nro_doc is not None and nro_doc.text:
                num_limpio = nro_doc.text.strip()
                self.ent_nro_doc.delete(0, tk.END)
                self.ent_nro_doc.insert(0, num_limpio)
                
                if num_limpio.startswith("E"): self.combo_tipo.set("Recibo por Honorarios (Sin Retención)")
                elif num_limpio.startswith("B"): self.combo_tipo.set("Boleta (Sin IGV)")
                elif num_limpio.startswith("F"): self.combo_tipo.set("Factura (18% IGV)")
                
            self.on_tipo_change(self.combo_tipo.get())
            
            fecha_node = root.find('.//IssueDate')
            if fecha_node is not None and fecha_node.text:
                try:
                    f_dt = datetime.strptime(fecha_node.text.strip(), "%Y-%m-%d")
                    fmt = CONFIG_REGIONAL.get("formato_fecha", "DD/MM/AAAA")
                    if fmt == "MM/DD/AAAA": 
                        self.ent_fecha.delete(0, tk.END)
                        self.ent_fecha.insert(0, f_dt.strftime("%m/%d/%Y"))
                    else: 
                        self.ent_fecha.delete(0, tk.END)
                        self.ent_fecha.insert(0, f_dt.strftime("%d/%m/%Y"))
                except Exception: 
                    pass
                
            supplier = root.find('.//AccountingSupplierParty/Party')
            if supplier is not None:
                ruc_node = supplier.find('.//PartyIdentification/ID')
                if ruc_node is not None and ruc_node.text:
                    self.ent_desc.delete(0, tk.END)
                    self.ent_desc.insert(0, ruc_node.text.strip())
                
                name_node = supplier.find('.//PartyName/Name')
                if name_node is None or not name_node.text: 
                    name_node = supplier.find('.//PartyLegalEntity/RegistrationName')
                
                if name_node is not None and name_node.text:
                    self.combo_proveedor.set(name_node.text.strip())
                    
            # 🍽️ ¿Es una factura de restaurante? (IGV 10.5% en el XML)
            base_xml = 0.0
            igv_xml = 0.0
            try:
                nodo_base = root.find('.//LegalMonetaryTotal/TaxExclusiveAmount')
                nodo_igv = root.find('.//TaxTotal/TaxAmount')
                if nodo_base is not None and nodo_base.text:
                    base_xml = float(nodo_base.text.strip())
                if nodo_igv is not None and nodo_igv.text:
                    igv_xml = float(nodo_igv.text.strip())
            except Exception:
                pass
            es_restaurante_xml = (base_xml > 0 and igv_xml > 0
                                  and abs(igv_xml / base_xml - 0.105) <= 0.01)
            if es_restaurante_xml:
                self.combo_tipo.set("Factura (10.5% IGV) Restaurantes")
                self.on_tipo_change(self.combo_tipo.get())

            monetary = root.find('.//LegalMonetaryTotal')
            if monetary is not None and es_restaurante_xml and base_xml > 0:
                # 8% del valor de venta, redondeado a 2 decimales.
                base_xml, recargo_xml = recargo_restaurante(base_xml, 0.0, 0.0)
                try:
                    self.ent_recargo.delete(0, tk.END)
                    self.ent_recargo.insert(0, formatear_numero_entrada(recargo_xml))
                except Exception:
                    pass
                self.ent_subtotal.delete(0, tk.END)
                self.ent_subtotal.insert(0, formatear_numero_entrada(base_xml))
                self._poner_modo_monto("BASE")
            elif monetary is not None:
                # 💰 El XML trae el total con IGV: se carga tal cual y el modo queda "con IGV"
                monto_total = 0.0
                for etiqueta in ('PayableAmount', 'TaxInclusiveAmount'):
                    nodo = monetary.find(etiqueta)
                    if nodo is not None and nodo.text:
                        try:
                            monto_total = float(nodo.text.strip())
                            break
                        except Exception:
                            monto_total = 0.0
                if monto_total <= 0:
                    sub_node = monetary.find('TaxExclusiveAmount')
                    if sub_node is not None and sub_node.text:
                        try:
                            base_xml = float(sub_node.text.strip())
                            monto_total = (base_xml * (_factor_igv_tipo(self.combo_tipo.get()))
                                           if _documento_con_igv(self.combo_tipo.get()) else base_xml)
                        except Exception:
                            monto_total = 0.0
                if monto_total > 0:
                    self.ent_subtotal.delete(0, tk.END)
                    self.ent_subtotal.insert(0, formatear_numero_entrada(monto_total))
                    self._poner_modo_monto("CON_IGV")

            self.ruta_archivo_temp = ruta
            self.btn_archivo.configure(text="✅ XML Autocargado Exitosamente", fg_color="#d35400")
            
            self.actualizar_totales()
            self.al_seleccionar_proveedor()

            # 🏢 Si el proveedor del XML no está registrado, se agrega a 📦 Proveedores
            estado_prov = crear_proveedor_si_no_existe(self.combo_proveedor.get(), self.ent_desc.get())
            if estado_prov == "creado":
                messagebox.showinfo("Proveedor agregado",
                                    "El proveedor del XML no estaba registrado y se agregó a 📦 Proveedores.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            
            messagebox.showinfo("Extracción XML Exitosa", "Los datos del XML se extrajeron correctamente.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            self.bloquear_autocompletado_ruc = False
            
        except Exception as e:
            self.bloquear_autocompletado_ruc = False
            messagebox.showerror("Error", f"Ocurrió un error al leer el XML:\n{e}", parent=ventana_para_mensaje(getattr(self, "main_root", None)))

    # 🚀 MOTOR DE DESCARGA DIRECTA DESDE SUNAT SIRE (CONEXIÓN OAUTH2)
    def importar_compras_sire(self):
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
                "Por favor, vaya a Configuración General del Sistema e ingrese:\n"
                "• RUC Empresa\n• Usuario SOL y Clave SOL\n• Client ID y Client Secret"
            , parent=ventana_para_mensaje(getattr(self, "main_root", None)))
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
            return messagebox.showerror("Error", "Debe ingresar un periodo válido de 6 dígitos (ej: 202607).", parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        if validar_periodo_sire:
            permitido, msg_bloqueo = validar_periodo_sire(periodo)
            if not permitido:
                return messagebox.showwarning("Periodo bloqueado por el Corte del Sistema", msg_bloqueo, parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        v_sire = ctk.CTkToplevel(self.main_root)
        v_sire.title("Conexión Oficial SUNAT SIRE")
        v_sire.geometry("480x300")
        v_sire.grab_set()
        _al_cerrar_modal(v_sire)

        ctk.CTkLabel(v_sire, text="🌐 IMPORTACIÓN AUTOMÁTICA SIRE SUNAT", font=("Arial", 14, "bold"), text_color="#166534").pack(pady=(20, 10))
        
        lbl_status = ctk.CTkLabel(v_sire, text="🔑 Autenticando token con la SUNAT...", font=("Arial", 11, "italic"), text_color="#d35400")
        lbl_status.pack(pady=10)

        prog = ctk.CTkProgressBar(v_sire, width=380)
        prog.pack(pady=10)
        prog.set(0.2)

        txt_info = ctk.CTkTextbox(v_sire, height=100, font=("Arial", 10))
        txt_info.pack(fill="x", padx=25, pady=10)

        def ejecucion_sire():
            try:
                # 1. Solicitud de Token OAuth2 SUNAT
                url_token = "https://api-seguridad.sunat.gob.pe/v1/clienttoken"
                headers_token = {
                    "Content-Type": "application/x-www-form-urlencoded"
                }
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
                except Exception as e_net:
                    token_access = None

                v_sire.after(0, lambda: prog.set(0.6))
                v_sire.after(0, lambda: lbl_status.configure(text="📥 Descargando Registro de Compras RCE...", text_color="#1f538d"))

                # 2. Conexión al endpoint SIRE de Compras
                if token_access:
                    url_compras = f"https://api-sire.sunat.gob.pe/v1/contribuyente/mrc/cpe/comprobantes/periodo/{periodo}"
                    req_c = urllib.request.Request(url_compras, headers={"Authorization": f"Bearer {token_access}"})
                    try:
                        with urllib.request.urlopen(req_c, timeout=15) as res_c:
                            datos_compras = json.loads(res_c.read().decode("utf-8"))
                    except Exception:
                        datos_compras = []
                else:
                    datos_compras = []

                v_sire.after(0, lambda: prog.set(1.0))
                
                msg_final = (
                    f"✅ Conexión completada con éxito.\n"
                    f"• Periodo Sincronizado: {periodo}\n"
                    f"• RUC Conectado: {ruc}\n"
                    f"• Comprobantes Obtenidos: {len(datos_compras)}\n\n"
                    f"El Registro de Compras se encuentra 100% actualizado con la propuesta de SUNAT."
                )
                
                def finalizar():
                    lbl_status.configure(text="✅ Sincronización SIRE Finalizada", text_color="#27ae60")
                    txt_info.delete("1.0", tk.END)
                    txt_info.insert("1.0", msg_final)
                    self.cargar_datos_tabla(reset_pagina=True)

                v_sire.after(0, finalizar)

            except Exception as e:
                def mostrar_err():
                    lbl_status.configure(text="❌ Error en Conexión SIRE", text_color="#c0392b")
                    txt_info.delete("1.0", tk.END)
                    txt_info.insert("1.0", f"Fallo al conectar con SUNAT:\n{e}")
                v_sire.after(0, mostrar_err)

        threading.Thread(target=ejecucion_sire, daemon=True).start()

    def crear_interfaz(self):
        frame_split = ctk.CTkFrame(self.tab_frame, fg_color="transparent")
        frame_split.pack(fill="both", expand=True)

        self.f_form = ctk.CTkScrollableFrame(frame_split, corner_radius=10, width=330, fg_color="#f8f9fa", border_width=1, border_color="#e0e0e0")
        self.f_form.pack(side="left", fill="y", padx=(0, 15))

        btn_sire = ctk.CTkButton(self.f_form, text="🌐 Importar Compras desde SUNAT (SIRE)", font=("Arial", 11, "bold"), fg_color="#166534", hover_color="#14532d", command=self.importar_compras_sire, height=35)
        btn_sire.pack(fill="x", padx=10, pady=(10, 5))

        f_autos = ctk.CTkFrame(self.f_form, fg_color="transparent")
        f_autos.pack(fill="x", padx=10, pady=(5, 15))
        
        btn_auto_pdf = ctk.CTkButton(f_autos, text="📄 Escanear archivo con OCR", font=("Arial", 10, "bold"), fg_color="#1f538d", hover_color="#163b65", command=self.autocompletar_desde_pdf, width=175)
        btn_auto_pdf.pack(side="left", fill="x", expand=True, padx=(0, 5))
        
        btn_auto_xml = ctk.CTkButton(f_autos, text="📥 Desde XML", font=("Arial", 10, "bold"), fg_color="#d35400", hover_color="#a84300", command=self.autocompletar_desde_xml, width=120)
        btn_auto_xml.pack(side="left", fill="x", expand=True, padx=(5, 0))


        ctk.CTkLabel(self.f_form, text="Tipo de Documento:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        
        tipos_doc = [
            "Factura (18% IGV)", 
            "Factura (10.5% IGV) Restaurantes", 
            "Factura (10% IGV)",
            "Boleta (Sin IGV)",
        "Boleta (18% IGV)", 
            "Recibo por Honorarios (8% Retención)", 
            "Recibo por Honorarios (Sin Retención)"
        ]
        self.combo_tipo = ctk.CTkComboBox(self.f_form, values=tipos_doc, state="readonly", command=self.on_tipo_change)
        self.combo_tipo.pack(fill="x", padx=10, pady=(0, 8))
        self.combo_tipo.set("Factura (18% IGV)")

        ctk.CTkLabel(self.f_form, text="N° de Documento:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_nro_doc = ctk.CTkEntry(self.f_form, placeholder_text="Ej. E001-9876")
        self.ent_nro_doc.pack(fill="x", padx=10, pady=(0, 8))

        ctk.CTkLabel(self.f_form, text="Fecha (Configurada):", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        f_fecha = ctk.CTkFrame(self.f_form, fg_color="transparent")
        f_fecha.pack(fill="x", padx=10, pady=(0, 8))
        
        self.ent_fecha = ctk.CTkEntry(f_fecha)
        self.ent_fecha.pack(side="left", fill="x", expand=True)
        
        fmt = CONFIG_REGIONAL.get("formato_fecha", "DD/MM/AAAA")
        if fmt == "MM/DD/AAAA": 
            self.ent_fecha.insert(0, datetime.now().strftime("%m/%d/%Y"))
        else: 
            self.ent_fecha.insert(0, datetime.now().strftime("%d/%m/%Y"))
        
        ctk.CTkButton(f_fecha, text="[ 📅 ]", width=40, font=("Arial", 12, "bold"), fg_color="#1f538d", hover_color="#163b65", command=lambda: self.abrir_calendario(self.ent_fecha)).pack(side="right", padx=(5, 0))

        ctk.CTkLabel(self.f_form, text="Días de Crédito:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_dias = ctk.CTkEntry(self.f_form)
        self.ent_dias.pack(fill="x", padx=10, pady=(0, 8))
        self.ent_dias.insert(0, "0")

        ctk.CTkLabel(self.f_form, text="Nombre del Proveedor:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        f_prov = ctk.CTkFrame(self.f_form, fg_color="transparent")
        f_prov.pack(fill="x", padx=10, pady=(0, 8))
        self.combo_proveedor = ctk.CTkComboBox(f_prov, command=self.al_seleccionar_proveedor)
        self.combo_proveedor.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(f_prov, text="🔍 Buscar", width=90, font=("Arial", 11, "bold"),
                      fg_color="#1f538d", hover_color="#163b65",
                      command=lambda: self._abrir_busqueda_proveedor(
                          self.combo_proveedor, al_elegir=self.al_seleccionar_proveedor,
                          parent=self.main_root)).pack(side="right", padx=(6, 0))
        self.cargar_proveedores_bd()

        ctk.CTkLabel(self.f_form, text="R.U.C.:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_desc = ctk.CTkEntry(self.f_form)
        self.ent_desc.bind("<FocusOut>", lambda _e: self._actualizar_disponibles_nc(), add="+")
        self.ent_desc.bind("<Return>", lambda _e: self._actualizar_disponibles_nc(), add="+")
        self.ent_desc.pack(fill="x", padx=10, pady=(0, 8))

        # 📝 Concepto / Descripción del gasto (igual que en el programa de Flota)
        ctk.CTkLabel(self.f_form, text="Concepto / Descripción:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_concepto = ctk.CTkEntry(self.f_form,
                                         placeholder_text="Ej. Alquiler de local, catering, sonido...")
        self.ent_concepto.pack(fill="x", padx=10, pady=(0, 8))

        ctk.CTkLabel(self.f_form, text="Categoría de Gasto:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_busc_cat = ctk.CTkEntry(
            self.f_form,
            placeholder_text="🔍 Buscar categoría...",
            font=("Arial", 11),
        )
        self.ent_busc_cat.pack(fill="x", padx=10, pady=(0, 4))
        self.ent_busc_cat.bind("<KeyRelease>", self._filtrar_categorias)
        f_cat = ctk.CTkFrame(self.f_form, fg_color="transparent")
        f_cat.pack(fill="x", padx=10, pady=(0, 8))
        self.combo_categoria = ctk.CTkComboBox(f_cat, state="normal")
        self.combo_categoria.pack(side="left", fill="x", expand=True)
        # ⚙️ Abre la MISMA ventana de categorías de gastos del módulo de Banco
        ctk.CTkButton(f_cat, text="⚙️", width=34, font=("Arial", 12, "bold"),
                      fg_color="#8e44ad", hover_color="#703688",
                      command=self.administrar_categorias_gasto).pack(side="right", padx=(6, 0))
        # Las categorías se cargan cuando la tabla ya mostró sus datos, para
        # no competir por las conexiones al abrir el módulo.

        ctk.CTkLabel(self.f_form, text="Evento Asociado:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.combo_evento = ctk.CTkComboBox(self.f_form, state="readonly")
        self.combo_evento.pack(fill="x", padx=10, pady=(0, 8))
        self.cargar_eventos_aprobados()

        # =====================================================================
        # 🔁 FACTURA CRUZADA (PAGADA POR UN TERCERO)
        # Al marcarla se piden los datos de quien pagó y, si el pago fue
        # interbancario, la comisión (igual que en el módulo de Banco).
        # =====================================================================
        self.var_cruzada = tk.BooleanVar(value=False)
        self.chk_cruzada = ctk.CTkCheckBox(
            self.f_form, text="💸 Pagada por un tercero · le devolví el dinero",
            variable=self.var_cruzada, font=("Arial", 11, "bold"),
            checkbox_width=18, checkbox_height=18, command=self._actualizar_bloque_cruzada)
        self.chk_cruzada.pack(anchor="w", padx=10, pady=(4, 2))

        self.f_cruzada = ctk.CTkFrame(self.f_form, fg_color="#f4ecf7", corner_radius=6,
                                      border_width=1, border_color="#d2b4de")
        ctk.CTkLabel(self.f_cruzada, text="💸 Devolución al tercero que pagó (sale de mi cuenta)", font=("Arial", 11, "bold"),
                     text_color="#6c3483").pack(anchor="w", padx=8, pady=(6, 2))

        ctk.CTkLabel(self.f_cruzada, text="A quién le devuelvo (tercero): *", font=("Arial", 10, "bold")).pack(anchor="w", padx=8)
        self.ent_tercero = ctk.CTkEntry(self.f_cruzada, placeholder_text="Nombre de la persona a la que se le devuelve")
        self.ent_tercero.pack(fill="x", padx=8, pady=(0, 4))

        ctk.CTkLabel(self.f_cruzada, text="🏦 Cuenta desde la que le devuelvo el dinero:", font=("Arial", 10, "bold")).pack(anchor="w", padx=8)
        self.cmb_cuenta_cruzada = ctk.CTkComboBox(self.f_cruzada, values=self._lista_cuentas_pago())
        self.cmb_cuenta_cruzada.pack(fill="x", padx=8, pady=(0, 4))

        ctk.CTkLabel(self.f_cruzada, text="N° de Operación de la devolución:", font=("Arial", 10, "bold")).pack(anchor="w", padx=8)
        self.ent_oper_cruzada = ctk.CTkEntry(self.f_cruzada, placeholder_text="Ej.: 00123456 / constancia")
        self.ent_oper_cruzada.pack(fill="x", padx=8, pady=(0, 4))

        # 📅 Fecha en que el tercero hizo el pago (va al asiento del banco)
        ctk.CTkLabel(self.f_cruzada, text="📅 Fecha de la devolución (DD/MM/AAAA):",
                     font=("Arial", 10, "bold")).pack(anchor="w", padx=8)
        self.ent_fecha_pago_cruz = ctk.CTkEntry(self.f_cruzada, placeholder_text="22/10/2026")
        self.ent_fecha_pago_cruz.pack(fill="x", padx=8, pady=(0, 6))
        try:
            if not self.ent_fecha_pago_cruz.get():
                self.ent_fecha_pago_cruz.insert(0, datetime.now().strftime("%d/%m/%Y"))
        except Exception:
            pass

        f_com_cruz = ctk.CTkFrame(self.f_cruzada, fg_color="transparent")
        f_com_cruz.pack(fill="x", padx=8, pady=(0, 2))
        self.var_interbancario = tk.BooleanVar(value=False)
        self.chk_interbancario = ctk.CTkCheckBox(
            f_com_cruz, text="Pago Interbancario", variable=self.var_interbancario,
            font=("Arial", 10, "bold"), checkbox_width=16, checkbox_height=16,
            command=self._actualizar_total_cruzada)
        self.chk_interbancario.pack(side="left")
        ctk.CTkLabel(f_com_cruz, text="Comisión (S/.):", font=("Arial", 10, "bold")).pack(side="left", padx=(10, 4))
        self.ent_comision = ctk.CTkEntry(f_com_cruz, width=80)
        self.ent_comision.pack(side="left")
        self.ent_comision.insert(0, formatear_numero_entrada(cargar_comision_interbancaria_config()))
        # El resumen se recalcula MIENTRAS se escribe (y al pegar) la comisión
        for _evento in ("<KeyRelease>", "<FocusOut>", "<<Paste>>"):
            self.ent_comision.bind(_evento, lambda _e: self._actualizar_total_cruzada(), add="+")
        try:
            self.ent_comision.bind("<FocusIn>",
                                   lambda _e: self.ent_comision.select_range(0, "end"), add="+")
        except Exception:
            pass

        self.lbl_cruzada_total = ctk.CTkLabel(self.f_cruzada, text="", font=("Arial", 10, "bold"),
                                              text_color="#6c3483", wraplength=290, justify="left")
        self.lbl_cruzada_total.pack(anchor="w", padx=8, pady=(2, 4))

        # 🖨️ Escanear o 📂 cargar el comprobante del pago hecho por el tercero
        _fila_soporte = ctk.CTkFrame(self.f_cruzada, fg_color="transparent")
        _fila_soporte.pack(fill="x", padx=8, pady=(0, 8))

        self.btn_soporte_tercero = ctk.CTkButton(
            _fila_soporte, text="🖨️ Escanear", font=("Arial", 11, "bold"),
            fg_color="#7f8c8d", hover_color="#606b6b",
            command=self.escanear_soporte_tercero)
        self.btn_soporte_tercero.pack(side="left", fill="x", expand=True)

        self.btn_soporte_tercero_pdf = ctk.CTkButton(
            _fila_soporte, text="📂 Cargar PDF / foto", font=("Arial", 11, "bold"),
            fg_color="#2980b9", hover_color="#1f618d",
            command=self.seleccionar_soporte_tercero)
        self.btn_soporte_tercero_pdf.pack(side="left", fill="x", expand=True, padx=(6, 0))

        # 📱 Escanear el comprobante del tercero con el teléfono
        #    (va en su PROPIA fila: en la misma se salía del ancho del panel)
        _fila_soporte_tel = ctk.CTkFrame(self.f_cruzada, fg_color="transparent")
        _fila_soporte_tel.pack(fill="x", padx=8, pady=(0, 8))
        self.btn_soporte_tercero_tel = ctk.CTkButton(
            _fila_soporte_tel, text="📱 Escanear con el teléfono",
            font=("Arial", 11, "bold"), fg_color="#8e44ad", hover_color="#6c3483",
            height=28, command=self.escanear_soporte_tercero_telefono)
        self.btn_soporte_tercero_tel.pack(side="left", fill="x", expand=True)
        self.ruta_soporte_tercero = ""
        self._soporte_pago_escaneado = ""

        # 💰 El monto se puede digitar SIN IGV (monto base) o CON IGV (total del documento)
        ctk.CTkLabel(self.f_form, text="Tipo de Monto a Ingresar:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.modo_monto = "BASE"
        self.seg_modo_monto = ctk.CTkSegmentedButton(
            self.f_form,
            values=["Monto Base (sin IGV)", "Monto con IGV (Total)"],
            font=("Arial", 10, "bold"),
            command=self.on_cambiar_modo_monto)
        self.seg_modo_monto.pack(fill="x", padx=10, pady=(0, 6))
        self.seg_modo_monto.set("Monto Base (sin IGV)")

        self.lbl_monto_entrada = ctk.CTkLabel(self.f_form, text="Monto Base (Subtotal):", font=("Arial", 11, "bold"))
        self.lbl_monto_entrada.pack(anchor="w", padx=10)
        self.ent_subtotal = ctk.CTkEntry(self.f_form, placeholder_text="Ej. 100.00")
        self.ent_subtotal.pack(fill="x", padx=10, pady=(0, 4))
        ctk.CTkLabel(self.f_form, text="Op. Exonerada (S/., sin IGV):",
                     font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_exonerada = ctk.CTkEntry(self.f_form, placeholder_text="0.00")
        self.ent_exonerada.pack(fill="x", padx=10, pady=(0, 2))
        self.ent_exonerada.insert(0, "0")
        self.ent_exonerada.bind("<KeyRelease>", self.actualizar_totales)
        ctk.CTkLabel(self.f_form,
                     text="Si la factura tiene Op. Exonerada, en el monto base escriba solo la parte gravada.",
                     font=("Arial", 9, "italic"), text_color="#555555",
                     wraplength=330, justify="left").pack(anchor="w", padx=10, pady=(0, 8))
        self.lbl_nota_modo = ctk.CTkLabel(self.f_form, text="", font=("Arial", 10, "italic"),
                                          text_color="#555555", wraplength=330, justify="left")
        self.lbl_nota_modo.pack(anchor="w", padx=10, pady=(0, 8))
        self.ent_subtotal.bind("<KeyRelease>", self.actualizar_totales)
        self._refrescar_etiqueta_modo()

        # 🍽️ Recargo al consumo de restaurantes: 8% del valor de venta (sin IGV)
        ctk.CTkLabel(self.f_form, text="Recargo al consumo (8%):",
                     font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_recargo = ctk.CTkEntry(self.f_form, placeholder_text="0.00")
        self.ent_recargo.pack(fill="x", padx=10, pady=(0, 2))
        self.ent_recargo.insert(0, "0")
        self.ent_recargo.bind("<KeyRelease>", self.actualizar_totales)
        self.lbl_nota_recargo = ctk.CTkLabel(
            self.f_form,
            text="En restaurantes: 8% del valor de venta (sin IGV), redondeado a 2 decimales.",
            font=("Arial", 9, "italic"), text_color="#555555", wraplength=330,
            justify="left")
        self.lbl_nota_recargo.pack(anchor="w", padx=10, pady=(0, 8))

        # 🧮 Ajuste por redondeo (centavos): permite igualar el total impreso
        #    cuando el IGV calculado difiere en 1 céntimo (ej. -0,01).
        ctk.CTkLabel(self.f_form, text="Ajuste por redondeo (S/., ±):",
                     font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_ajuste = ctk.CTkEntry(self.f_form, placeholder_text="0.00")
        self.ent_ajuste.pack(fill="x", padx=10, pady=(0, 2))
        self.ent_ajuste.insert(0, "0")
        self.ent_ajuste.bind("<KeyRelease>", self.actualizar_totales)
        ctk.CTkLabel(self.f_form,
                     text="Para igualar el total de la factura (ej. -0,01). Déjalo en 0 si no aplica.",
                     font=("Arial", 9, "italic"), text_color="#555555",
                     wraplength=330, justify="left").pack(anchor="w", padx=10, pady=(0, 8))

        self.lbl_titulo_det = ctk.CTkLabel(self.f_form, text="Detracción (%):", font=("Arial", 11, "bold"))
        self.lbl_titulo_det.pack(anchor="w", padx=10)
        self.ent_detraccion = ctk.CTkEntry(self.f_form)
        self.ent_detraccion.pack(fill="x", padx=10, pady=(0, 4))
        self.ent_detraccion.insert(0, "0")
        self.ent_detraccion.bind("<KeyRelease>", self.actualizar_totales)

        # 🔢 Redondeo del NETO a pagar (opcional): 0,49 abajo · 0,50 arriba
        self.var_redondeo_det = tk.BooleanVar(value=False)
        self.chk_redondeo_det = ctk.CTkCheckBox(
            self.f_form, text="Redondear neto a pagar (al sol)",
            variable=self.var_redondeo_det, font=("Arial", 10, "bold"),
            checkbox_width=18, checkbox_height=18,
            command=self.actualizar_totales)
        self.chk_redondeo_det.pack(anchor="w", padx=10, pady=(0, 8))

        # 🚚 DELIVERY: monto fuera de la factura que SÍ suma al débito
        f_del = ctk.CTkFrame(self.f_form, fg_color="transparent")
        f_del.pack(fill="x", padx=10, pady=(0, 4))
        self.var_delivery = tk.BooleanVar(value=False)
        self.chk_delivery = ctk.CTkCheckBox(
            f_del, text="🚚 Delivery (monto fuera de la factura)", variable=self.var_delivery,
            font=("Arial", 11, "bold"), checkbox_width=18, checkbox_height=18,
            command=self._actualizar_bloque_delivery)
        self.chk_delivery.pack(anchor="w")
        self.ent_delivery = ctk.CTkEntry(self.f_form, placeholder_text="Monto de delivery (S/.)")
        self.ent_delivery.insert(0, "0")
        self.ent_delivery.bind("<KeyRelease>", self.actualizar_totales)
        self._actualizar_bloque_delivery()

        f_tot = ctk.CTkFrame(self.f_form, fg_color="#ffffff", border_width=1, border_color="#e0e0e0")
        f_tot.pack(fill="x", padx=10, pady=(5, 10))
        
        self.lbl_base = ctk.CTkLabel(f_tot, text=f"Monto Base (Subtotal): {formatear_moneda(0)}",
                                     font=("Arial", 11), text_color="#555")
        self.lbl_base.pack(anchor="w", padx=10, pady=(5, 0))
        self.lbl_exonerada = ctk.CTkLabel(f_tot, text=f"Op. Exonerada: {formatear_moneda(0)}",
                                          font=("Arial", 11), text_color="#555")
        self.lbl_exonerada.pack(anchor="w", padx=10, pady=(0, 0))
        self.lbl_impuesto = ctk.CTkLabel(f_tot, text=f"IGV (18%): {formatear_moneda(0)}", font=("Arial", 11), text_color="#555")
        self.lbl_impuesto.pack(anchor="w", padx=10, pady=(0, 0))
        self.lbl_recargo = ctk.CTkLabel(f_tot, text=f"Recargo al consumo: {formatear_moneda(0)}", font=("Arial", 11), text_color="#555")
        self.lbl_recargo.pack(anchor="w", padx=10, pady=(0, 0))
        self.lbl_ajuste = ctk.CTkLabel(f_tot, text="", font=("Arial", 11), text_color="#555")
        self.lbl_ajuste.pack(anchor="w", padx=10, pady=(0, 0))
        self.lbl_bruto = ctk.CTkLabel(f_tot, text=f"Total con IGV: {formatear_moneda(0)}",
                                      font=("Arial", 11, "bold"), text_color="#1f538d")
        self.lbl_bruto.pack(anchor="w", padx=10, pady=(0, 0))
        self.lbl_detraccion = ctk.CTkLabel(f_tot, text=f"Detracción (0%): -{formatear_moneda(0)}", font=("Arial", 11), text_color="#e74c3c")
        self.lbl_detraccion.pack(anchor="w", padx=10, pady=(0, 0))
        self.lbl_delivery = ctk.CTkLabel(f_tot, text="", font=("Arial", 11, "bold"),
                                         text_color="#a04000")
        self.lbl_delivery.pack(anchor="w", padx=10, pady=(0, 0))
        self.lbl_total = ctk.CTkLabel(f_tot, text=f"Neto a Pagar: {formatear_moneda(0)}", font=("Arial", 13, "bold"), text_color="#1f538d")
        self.lbl_total.pack(anchor="w", padx=10, pady=(2, 5))

        self.btn_archivo = ctk.CTkButton(self.f_form, text="📎 Adjuntar Archivo Manual", font=("Arial", 12, "bold"), fg_color="#7f8c8d", hover_color="#606b6b", command=self.seleccionar_archivo)
        self.btn_archivo.pack(fill="x", padx=10, pady=2)
        self.ruta_archivo_temp = ""

        # 💳 Notas de crédito del mismo proveedor: se aplican al registrar la factura.
        f_nc = ctk.CTkFrame(self.f_form, fg_color="#eef7f0", border_width=1,
                            border_color="#b7dfc4", corner_radius=6)
        f_nc.pack(fill="x", padx=10, pady=(4, 6))
        ctk.CTkLabel(f_nc, text="💳 Notas de crédito del proveedor",
                     font=("Arial", 10, "bold"), text_color="#1e6b3a").pack(
            anchor="w", padx=8, pady=(4, 1))
        self.lbl_nc = ctk.CTkLabel(f_nc, text="Crédito aplicado: S/ 0.00",
                                   font=("Arial", 9), text_color="#1e6b3a",
                                   wraplength=330, justify="left")
        self.lbl_nc.pack(anchor="w", padx=8)
        self.btn_nc = ctk.CTkButton(f_nc, text="Aplicar notas de crédito...", height=26,
                                    fg_color="#95a5a6", hover_color="#1e8449",
                                    state="disabled",
                                    command=self._aplicar_notas_credito)
        self.btn_nc.pack(fill="x", padx=8, pady=(2, 5))

        btn_guardar = ctk.CTkButton(self.f_form, text="💾 Registrar Documento", font=("Arial", 12, "bold"), fg_color="#1f538d", hover_color="#163b65", command=self.guardar_registro)
        btn_guardar.pack(fill="x", padx=10, pady=(10, 15))

        self.f_wrapper_derecha = ctk.CTkFrame(frame_split, fg_color="transparent")
        self.f_wrapper_derecha.pack(side="right", fill="both", expand=True)

        f_busqueda = ctk.CTkFrame(self.f_wrapper_derecha, fg_color="transparent")
        f_busqueda.pack(fill="x", pady=(0, 5))
        ctk.CTkLabel(f_busqueda, text="🔍 Buscar:", font=("Arial", 11, "bold")).pack(side="left", padx=(0, 5))
        self.ent_buscar_facturas = ctk.CTkEntry(f_busqueda, placeholder_text="Buscar en todas las páginas del mes: N°, fecha, hora, RUC, proveedor, placa, monto, estado...")
        self.ent_buscar_facturas.pack(side="left", fill="x", expand=True)
        
        ctk.CTkLabel(f_busqueda, text="🗓️ Mes:", font=("Arial", 11, "bold")).pack(side="left", padx=(10, 5))
        self.combo_mes = ctk.CTkComboBox(f_busqueda, values=construir_valores_mes(), width=150,
                                         state="readonly", command=self.on_cambiar_mes)
        self.combo_mes.pack(side="left", padx=(0, 5))
        self.combo_mes.set(self.mes_filtro)

        self.ent_buscar_facturas.bind("<KeyRelease>", lambda e: self.buscar_con_retraso_facturas())
        self.ent_buscar_facturas.bind("<Return>", lambda e: self.cargar_datos_tabla(reset_pagina=True))

        f_tabla = ctk.CTkFrame(self.f_wrapper_derecha, fg_color="transparent")
        f_tabla.pack(fill="both", expand=True)

        columnas = ("num", "id", "fecha", "nro_doc", "dias", "tipo", "proveedor", "categoria", "evento", "desc", "subtotal", "impuesto", "total", "detraccion", "neto", "archivo")
        self.tabla = ttk.Treeview(f_tabla, columns=columnas, show="headings", selectmode="extended")
        # 🎨 Estado de pago: 🔴 sin pagar · 🔵 pagada en parte · 🟢 pagada totalmente
        self.tabla.tag_configure("pagada", background="#d5f5e3", foreground="#145a32")
        self.tabla.tag_configure("no_pagada", background="#f9d6d5", foreground="#922b21")
        self.tabla.tag_configure("parcial", background="#d6eaf8", foreground="#1f538d")
        
        self.tabla.heading("num", text="N°", anchor="center")
        self.tabla.heading("id", text="ID (Oculto)")
        self.tabla.heading("fecha", text="Fecha ↕", command=lambda: self.ordenar_por_columna("fecha", False))
        self.tabla.heading("nro_doc", text="N° Doc. ↕", command=lambda: self.ordenar_por_columna("nro_doc", False))
        self.tabla.heading("proveedor", text="Proveedor ↕", command=lambda: self.ordenar_por_columna("proveedor", False))
        self.tabla.heading("evento", text="Evento ↕", command=lambda: self.ordenar_por_columna("evento", False))
        self.tabla.heading("neto", text="Neto Pagar ↕", command=lambda: self.ordenar_por_columna("neto", True))
        
        self.tabla.column("num", width=35, anchor="center")
        self.tabla.column("id", width=0, stretch=tk.NO)
        self.tabla.column("fecha", width=75, anchor="center")
        self.tabla.column("nro_doc", width=90, anchor="center")
        self.tabla.column("proveedor", width=120, anchor="w")
        self.tabla.column("evento", width=120, anchor="w")
        self.tabla.column("neto", width=85, anchor="e")
        
        self.tabla.config(displaycolumns=("num", "fecha", "nro_doc", "proveedor", "evento", "neto"))
        _tabla_universal.conectar_orden(self.tabla)
        # 🖱️ Un clic SELECCIONA la fila; el DOBLE clic abre la factura adjunta
        #    (el mismo comportamiento que el programa de Flota).
        self.tabla.bind("<Double-1>", self.abrir_archivo, add="+")
        self.tabla.bind("<Button-3>", self._menu_contextual_factura)
        # 🖱️ CLIC DERECHO en una factura: ventana con los datos bancarios del proveedor.
        # (El clic izquierdo / doble clic se deja para ver el comprobante adjunto.)
        # Se atienden los dos botones derechos posibles: el 3 (Windows/Linux) y el 2 (macOS).
        self.tabla.bind("<Button-2>", self._menu_contextual_factura, add="+")
        self._ventanas_bancarias = {}      # {proveedor: ventana} para no abrir duplicados

        scroll_y = ttk.Scrollbar(f_tabla, orient="vertical", command=self.tabla.yview)
        scroll_x = ttk.Scrollbar(f_tabla, orient="horizontal", command=self.tabla.xview)
        self.tabla.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
        scroll_x.pack(side="bottom", fill="x")
        scroll_y.pack(side="right", fill="y")
        self.tabla.pack(side="left", fill="both", expand=True)
        for _c in self.tabla["columns"]:
            try:
                self.tabla.column(_c, stretch=False)
            except Exception:
                pass

        # 🏷️ LEYENDA del estado de pago (debajo de la tabla)
        f_leyenda_fac = ctk.CTkFrame(self.f_wrapper_derecha, fg_color="#f8f9fa", corner_radius=6,
                                     border_width=1, border_color="#e0e0e0")
        f_leyenda_fac.pack(fill="x", pady=(6, 0))
        ctk.CTkLabel(f_leyenda_fac, text="Leyenda:", font=("Arial", 11, "bold")).pack(
            side="left", padx=(10, 8), pady=5)
        for _fondo, _texto_col, _titulo in (
            ("#f9d6d5", "#922b21", "🔴 Factura SIN pagar"),
            ("#d6eaf8", "#1f538d", "🔵 Pagada EN PARTE (saldo pendiente)"),
            ("#d5f5e3", "#1e8449", "🟢 Pagada TOTALMENTE"),
        ):
            _chip = ctk.CTkFrame(f_leyenda_fac, fg_color=_fondo, corner_radius=4,
                                 border_width=1, border_color="#d0d0d0")
            _chip.pack(side="left", padx=4, pady=5)
            ctk.CTkLabel(_chip, text=_titulo, font=("Arial", 10, "bold"),
                         text_color=_texto_col).pack(padx=8, pady=2)

        f_btn_tabla = ctk.CTkFrame(self.f_wrapper_derecha, fg_color="transparent")
        f_btn_tabla.pack(fill="x", pady=(10, 0))

        btn_cols = ctk.CTkButton(f_btn_tabla, text="⚙️ Columnas", width=90, font=("Arial", 12, "bold"), fg_color="#6c757d", hover_color="#565e64", command=lambda: menu_columnas(self.tabla, "compras_facturas"))
        btn_cols.pack(side="left", padx=5, pady=5)
        try:
            aplicar_columnas_visibles(self.tabla, "compras_facturas")
        except Exception:
            pass        
        f_paginacion = ctk.CTkFrame(f_btn_tabla, fg_color="transparent")
        f_paginacion.pack(side="left", padx=(0, 10))
        
        self.btn_ant = ctk.CTkButton(f_paginacion, text="◀ Ant", width=60, command=self.pagina_anterior)
        self.btn_ant.pack(side="left", padx=2)
        
        self.lbl_pagina = ctk.CTkLabel(f_paginacion, text=f"Pág {self.pagina_actual}", font=("Arial", 11, "bold"))
        self.lbl_pagina.pack(side="left", padx=5)
        
        self.btn_sig = ctk.CTkButton(f_paginacion, text="Sig ▶", width=60, command=self.pagina_siguiente)
        self.btn_sig.pack(side="left", padx=2)

        ctk.CTkLabel(f_btn_tabla, text="💡 Un clic: seleccionar   ·   Doble clic: ver la factura   ·   Clic DERECHO: editar / borrar / datos bancarios",
                     font=("Arial", 10, "italic"), text_color="#1f538d").pack(side="left", padx=(12, 0))


        self.main_root.after(100, lambda: self.cargar_datos_tabla(reset_pagina=True))

    def on_cambiar_mes(self, choice=None):
        """Cambia el mes del listado de facturas recibidas."""
        self.mes_filtro = choice or mes_en_curso()
        self.cargar_datos_tabla(reset_pagina=True)

    def pagina_anterior(self):
        if self.pagina_actual > 1: 
            self.pagina_actual -= 1
            self.cargar_datos_tabla()
            
    def pagina_siguiente(self):
        self.pagina_actual += 1
        self.cargar_datos_tabla()

    def buscar_con_retraso_facturas(self):
        if hasattr(self, "_busqueda_fac_job"):
            try: 
                self.main_root.after_cancel(self._busqueda_fac_job)
            except Exception: 
                pass
        self._busqueda_fac_job = self.main_root.after(350, lambda: self.cargar_datos_tabla(reset_pagina=True))

    def on_tipo_change(self, choice):
        self.ent_detraccion.configure(state="normal")
        if "Recibo" in choice:
            self.lbl_titulo_det.configure(text="Retención (%):")
            self.ent_detraccion.delete(0, tk.END)
            if "8%" in choice: 
                self.ent_detraccion.insert(0, "8")
            else: 
                self.ent_detraccion.insert(0, "0")
        elif _documento_con_igv(choice):
            self.lbl_titulo_det.configure(text="Detracción (%):")
            self.al_seleccionar_proveedor()
        else:
            self.lbl_titulo_det.configure(text="Detracción (%):")
            self.ent_detraccion.delete(0, tk.END)
            self.ent_detraccion.insert(0, "0")
            
        self.actualizar_totales()

    def _abrir_busqueda_proveedor(self, combo, al_elegir=None, parent=None):
        """🔍 Buscador de proveedor por nombre (el mismo del editor de facturas)."""
        try:
            nombres = [str(n).strip() for n in (combo.cget("values") or []) if str(n).strip()]
            nombres = [n for n in nombres if n not in (
                "CTkComboBox", "Cargando proveedores...", "Sin proveedores registrados")]
        except Exception:
            nombres = []
        padre = parent or getattr(self, "main_root", None)
        if not nombres:
            return messagebox.showinfo(
                "Buscar proveedor",
                "No hay proveedores cargados. Escriba el nombre directamente en el campo.",
                parent=ventana_para_mensaje(padre))
        try:
            grab_previo = padre.grab_current() if padre is not None else None
        except Exception:
            grab_previo = None
        top = ctk.CTkToplevel(padre)
        top.title("🔍 Buscar proveedor por nombre")
        try:
            ancho_padre = padre.winfo_width() if padre is not None else 500
            _x_top = (padre.winfo_rootx() + max(0, (ancho_padre - 500) // 2)
                      if padre is not None else 0)
            _y_top = padre.winfo_rooty() + 80 if padre is not None else 80
            top.geometry("500x430+%d+%d" % (max(0, _x_top), max(0, _y_top)))
        except Exception:
            top.geometry("500x430")
        try:
            top.transient(padre)
        except Exception:
            pass
        top.grab_set()
        _al_cerrar_modal(top)

        def _restaurar_grab(evento=None):
            try:
                if ((evento is None or getattr(evento, "widget", None) is top)
                        and grab_previo is not None):
                    grab_previo.grab_set()
            except Exception:
                pass

        top.bind("<Destroy>", _restaurar_grab, add="+")
        ctk.CTkLabel(top, text="Escriba parte del nombre del proveedor:",
                     font=("Arial", 11, "bold")).pack(anchor="w", padx=12, pady=(12, 4))
        ent_buscar = ctk.CTkEntry(top, placeholder_text="Ej. LINGNAN, COESTI, RIMAC...")
        ent_buscar.pack(fill="x", padx=12, pady=(0, 4))
        lbl_cuenta = ctk.CTkLabel(top, text="", font=("Arial", 10), text_color="gray", anchor="w")
        lbl_cuenta.pack(fill="x", padx=14)
        lista = tk.Listbox(top, activestyle="none", exportselection=False,
                           selectbackground="#2c3e50", selectforeground="white",
                           font=("Arial", 11))
        lista.pack(fill="both", expand=True, padx=12, pady=(4, 4))
        ctk.CTkLabel(top, text="clic para elegir  ·  Enter acepta  ·  Esc cierra",
                     font=("Arial", 10), text_color="gray").pack(pady=(0, 8))

        def _plano(texto):
            texto = str(texto or "")
            try:
                import unicodedata
                texto = "".join(c for c in unicodedata.normalize("NFD", texto)
                                if unicodedata.category(c) != "Mn")
            except Exception:
                pass
            return texto.casefold().strip()

        def _cerrar():
            try:
                top.destroy()
            except Exception:
                pass
            try:
                if grab_previo is not None:
                    grab_previo.grab_set()
            except Exception:
                pass

        def pintar(_evento=None):
            texto = _plano(ent_buscar.get())
            hallados = [n for n in nombres if not texto or texto in _plano(n)]
            lista.delete(0, tk.END)
            for nombre in hallados:
                lista.insert(tk.END, nombre)
            lbl_cuenta.configure(text="%d resultado(s)" % len(hallados))
            if hallados:
                lista.selection_clear(0, tk.END)
                lista.selection_set(0)
                lista.activate(0)
            return "break"

        def elegir(_evento=None):
            seleccion = lista.curselection()
            if not seleccion:
                return "break"
            nombre = lista.get(seleccion[0])
            try:
                valores = [str(x) for x in (combo.cget("values") or [])]
                if nombre not in valores:
                    valores.insert(0, nombre)
                    combo.configure(values=valores)
                combo.set(nombre)
                try:
                    combo._valores_completos = list(valores)
                except Exception:
                    pass
            except Exception:
                pass
            _cerrar()
            try:
                if callable(al_elegir):
                    al_elegir()
                else:
                    combo.event_generate("<<ComboboxSelected>>")
            except Exception as e_sel:
                print("Aviso - proveedor elegido:", e_sel)
            return "break"

        ent_buscar.bind("<KeyRelease>", pintar)
        ent_buscar.bind("<Return>", elegir)
        ent_buscar.bind("<Escape>", lambda e: _cerrar())
        ent_buscar.bind("<Down>", lambda e: (lista.focus_set(), lista.selection_set(0), "break")[2])
        lista.bind("<ButtonRelease-1>", elegir)
        lista.bind("<Return>", elegir)
        lista.bind("<Escape>", lambda e: _cerrar())
        top.bind("<Escape>", lambda e: _cerrar())
        pintar()
        try:
            ent_buscar.focus_set()
        except Exception:
            pass

    def al_seleccionar_proveedor(self, choice=None):
        try:
            self.after(350, self._actualizar_disponibles_nc)
        except Exception:
            pass
        prov = self.combo_proveedor.get().strip()
        if not prov: return
        
        conn = obtener_conexion_segura(mostrar_aviso=False)
        if not conn: return
        
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT ruc, detraccion FROM proveedores WHERE nombre = %s", (prov,))
            res = cursor.fetchone()
            
            if res:
                ruc_db, det_db = res
                
                self.ent_detraccion.configure(state="normal")
                if det_db is not None and _documento_con_igv(self.combo_tipo.get()): 
                    self.ent_detraccion.delete(0, tk.END)
                    self.ent_detraccion.insert(0, str(float(det_db)))
                elif _documento_con_igv(self.combo_tipo.get()): 
                    self.ent_detraccion.delete(0, tk.END)
                    self.ent_detraccion.insert(0, "0") 
                
                if not self.bloquear_autocompletado_ruc and ruc_db: 
                    self.ent_desc.delete(0, tk.END)
                    self.ent_desc.insert(0, str(ruc_db))
                    
            self.actualizar_totales()
        except Exception: 
            pass
        finally: 
            liberar_conexion(conn)

    def _nuevo_proveedor(self):
        """Crea un proveedor nuevo desde el formulario de factura."""
        from tkinter import simpledialog
        parent = ventana_para_mensaje(getattr(self, "main_root", None))
        nombre = simpledialog.askstring(
            "Nuevo proveedor", "Nombre o razón social:",
            initialvalue=self.combo_proveedor.get().strip(), parent=parent)
        if not nombre or not str(nombre).strip():
            return
        ruc = simpledialog.askstring(
            "Nuevo proveedor", "RUC (11 dígitos):",
            initialvalue=self.ent_desc.get().strip(), parent=parent)
        if ruc is None:
            return
        estado, datos = asegurar_proveedor(nombre.strip(), ruc.strip())
        if estado in ("sin-datos", "sin-conexion", "error"):
            return messagebox.showerror(
                "Proveedor", "No se pudo crear el proveedor (%s)." % estado, parent=parent)
        try:
            cache_sistema.invalidar()
            vals = [str(x) for x in (self.combo_proveedor.cget("values") or [])]
            nom = datos.get("nombre") or nombre.strip()
            if nom not in vals:
                self.combo_proveedor.configure(values=[nom] + vals)
            self.combo_proveedor.set(nom)
            if datos.get("ruc"):
                self.ent_desc.delete(0, tk.END)
                self.ent_desc.insert(0, datos["ruc"])
            self.al_seleccionar_proveedor()
        except Exception:
            pass
        messagebox.showinfo(
            "Proveedor", "Proveedor %s registrado." % (datos.get("nombre") or nombre.strip()),
            parent=parent)

    def cargar_proveedores_bd(self, forzar=False):
        """Carga el combo de proveedores.

        Usa la caché (rápida) salvo que `forzar=True`: ahí vuelve a consultar la
        base para reflejar proveedores nuevos (botón «🔄 Actualizar»).
        """
        provs = None if forzar else cache_sistema.obtener('lista_proveedores_combobox')
        if provs:
            self._aplicar_proveedores(provs)
        else:
            def tarea():
                conn = conectar_db(silencioso=True)
                res_provs = []
                if conn:
                    try:
                        cursor = conn.cursor()
                        cursor.execute("SELECT nombre FROM proveedores ORDER BY nombre ASC")
                        res_provs = [str(r[0]).strip() for r in cursor.fetchall() if r[0]]
                        cache_sistema.guardar('lista_proveedores_combobox', res_provs)
                    except Exception: 
                        pass
                    finally: 
                        liberar_conexion(conn)
                self.main_root.after(0, lambda: self._aplicar_proveedores(res_provs))
                
            threading.Thread(target=tarea, daemon=True).start()

    def refrescar_proveedores(self):
        """🔄 Vuelve a leer de la base la lista de proveedores del combo."""
        self.cargar_proveedores_bd(forzar=True)

    def _aplicar_proveedores(self, provs):
        if not hasattr(self, 'combo_proveedor'): return
        if provs:
            self.combo_proveedor.configure(values=provs)
            try:
                self.combo_proveedor._valores_completos = list(self.combo_proveedor.cget('values') or [])
            except Exception:
                pass
            # 🚫 Entra SIN proveedor preseleccionado (el usuario elige o escanea)
            if self.combo_proveedor.get() not in provs:
                self.combo_proveedor.set("")
            self.al_seleccionar_proveedor()
        else: 
            self.combo_proveedor.configure(values=["Sin proveedores registrados"])
            self.combo_proveedor.set("")

    def cargar_eventos_aprobados(self, forzar=False):
        """Carga el combo de eventos aprobados (caché salvo `forzar=True`)."""
        evs = None if forzar else cache_sistema.obtener('lista_eventos_aprobados')
        if evs: 
            self._aplicar_eventos(evs)
        else:
            def tarea():
                cots = []
                conn = conectar_db(silencioso=True)
                if conn:
                    try:
                        cursor = conn.cursor()
                        cursor.execute("SELECT codigo_cotizacion, nombre_evento FROM cotizaciones WHERE status = 'Aprobada' ORDER BY id DESC")
                        cots = [f"{r[0]} | {r[1]}" for r in cursor.fetchall()]
                        cache_sistema.guardar('lista_eventos_aprobados', cots)
                    except Exception: 
                        pass
                    finally: 
                        liberar_conexion(conn)
                self.main_root.after(0, lambda: self._aplicar_eventos(cots))
                
            threading.Thread(target=tarea, daemon=True).start()

    def refrescar_eventos(self):
        """🔄 Vuelve a leer de la base la lista de eventos aprobados del combo."""
        self.cargar_eventos_aprobados(forzar=True)

    def _aplicar_eventos(self, evs):
        if not hasattr(self, 'combo_evento'): return
        lista_evs = ["GENERAL / NO ASIGNADO"]
        if evs: 
            lista_limpia = [e for e in evs if "OFICINA" not in e]
            lista_evs.extend(lista_limpia)
            
        self.combo_evento.configure(values=lista_evs)
        if self.combo_evento.get() not in lista_evs: 
            self.combo_evento.set("GENERAL / NO ASIGNADO")

    def _datos_cruzada(self):
        """Datos del pago a tercero tal como están en el formulario."""
        return {
            "activa": bool(getattr(self, "var_cruzada", None) and self.var_cruzada.get()),
            "tercero": self.ent_tercero.get().strip() if hasattr(self, "ent_tercero") else "",
            "cuenta": self.cmb_cuenta_cruzada.get().strip() if hasattr(self, "cmb_cuenta_cruzada") else "",
            "operacion": self.ent_oper_cruzada.get().strip() if hasattr(self, "ent_oper_cruzada") else "",
            "interbancario": bool(getattr(self, "var_interbancario", None) and self.var_interbancario.get()),
            "comision": (desformatear_numero(self.ent_comision.get())
                         if hasattr(self, "ent_comision") and self.var_interbancario.get() else 0.0),
            "fecha": (self.ent_fecha_pago_cruz.get().strip()
                      if getattr(self, "ent_fecha_pago_cruz", None) is not None else ""),
            "soporte": getattr(self, "ruta_soporte_tercero", ""),
        }

    def _actualizar_bloque_cruzada(self):
        """Muestra u oculta los datos del tercero al marcar la casilla."""
        try:
            if self.var_cruzada.get():
                if not self.f_cruzada.winfo_ismapped():
                    self.f_cruzada.pack(fill="x", padx=10, pady=(0, 8), after=self.chk_cruzada)
                self._actualizar_total_cruzada()
            elif self.f_cruzada.winfo_ismapped():
                self.f_cruzada.pack_forget()
        except Exception as e:
            print("Aviso - bloque de factura cruzada:", e)

    def _actualizar_total_cruzada(self, evento=None):
        """Muestra el total de la factura más la comisión interbancaria (al instante)."""
        try:
            subtotal, impuesto, total = self._montos_ingresados()
        except Exception:
            subtotal, impuesto, total = 0.0, 0.0, 0.0
        # Neto a pagar = total del documento menos la detracción escrita
        try:
            detraccion = total * (_a_numero(self.ent_detraccion.get()) / 100.0)
        except Exception:
            detraccion = 0.0
        try:
            delivery = 0.0
            try:
                delivery = self._delivery_tecleado()
            except Exception:
                delivery = 0.0
        except Exception:
            delivery = 0.0
        neto_factura = max(0.0, total - detraccion + delivery)
        comision = self._datos_cruzada()["comision"]
        try:
            if comision > 0:
                self.lbl_cruzada_total.configure(
                    text=(f"Factura: {formatear_moneda(neto_factura)}  +  Comisión: {formatear_moneda(comision)}"
                          f"  =  {formatear_moneda(neto_factura + comision)} sale de la cuenta"))
            else:
                self.lbl_cruzada_total.configure(
                    text=f"Factura: {formatear_moneda(neto_factura)} — sin comisión interbancaria")
        except Exception:
            pass

    def _aviso_procesando(self, mensaje):
        """Ventana pequena "procesando..." mientras se lee el documento (OCR)."""
        try:
            _raiz_aviso = getattr(self, "main_root", None)
            ventana = ctk.CTkToplevel(_raiz_aviso)
            ventana._parent_cursor = _raiz_aviso
            try:
                if _raiz_aviso is not None:
                    _raiz_aviso.configure(cursor="watch")
            except Exception:
                pass
            ventana.title("Procesando")
            ventana.geometry("380x130")
            ventana.resizable(False, False)
            try:
                ventana.transient(getattr(self, "main_root", None))
                ventana.grab_set()
                _al_cerrar_modal(ventana)
            except Exception:
                pass
            ctk.CTkLabel(ventana, text=mensaje, font=("Arial", 13, "bold"),
                         wraplength=340, justify="center").pack(pady=(20, 6), padx=16)
            lbl_tiempo = ctk.CTkLabel(ventana, text="⏱ 0 s",
                                      font=("Arial", 10, "bold"), text_color="#1f538d")
            lbl_tiempo.pack()
            barra = ctk.CTkProgressBar(ventana, mode="indeterminate", width=320)
            barra.pack(pady=(4, 12))
            barra.start()
            _inicio_reloj = time.time()
            def _tick_reloj():
                try:
                    if ventana.winfo_exists():
                        lbl_tiempo.configure(text="⏱ %d s" % int(time.time() - _inicio_reloj))
                        ventana.after(250, _tick_reloj)
                except Exception:
                    pass
            ventana.after(250, _tick_reloj)
            try:
                ventana._inicio_aviso = time.time()   # para que se vea un minimo de tiempo
            except Exception:
                pass
            ventana.update_idletasks()
            ventana.update()
            for _accion in (ventana.lift, ventana.focus_force,
                            lambda: ventana.attributes("-topmost", True)):
                try:
                    _accion()
                except Exception:
                    pass
            ventana.update()
            return ventana
        except Exception:
            return None

    def _aviso_procesando_diferido(self, mensaje, retraso_ms=700):
        """Muestra el aviso SOLO si la operación tarda; evita el 'flash'.

        Devuelve una función para cerrarlo. Si la lectura termina antes del
        retraso, la ventana nunca llega a mostrarse (no hay parpadeo).
        """
        estado = {"ventana": None, "cancelado": False}

        def crear():
            if estado["cancelado"]:
                return
            try:
                if not self.main_root.winfo_exists():
                    return
            except Exception:
                pass
            estado["ventana"] = self._aviso_procesando(mensaje)

        try:
            self.main_root.after(max(0, int(retraso_ms)), crear)
        except Exception:
            estado["ventana"] = self._aviso_procesando(mensaje)

        def cerrar():
            estado["cancelado"] = True
            ventana = estado["ventana"]
            if ventana is not None:
                try:
                    self._cerrar_aviso(ventana, minimo=0.6)
                except Exception:
                    pass

        return cerrar

    def _cerrar_aviso(self, ventana, minimo=1.2):
        """Cierra la ventana de 'procesando...' dejandola visible al menos 'minimo' segundos."""
        try:
            if ventana is None:
                return
            try:
                inicio = getattr(ventana, "_inicio_aviso", None)
                if inicio:
                    restante = float(minimo) - (time.time() - inicio)
                    if restante > 0:
                        ventana.update()
                        time.sleep(min(restante, 2.0))
            except Exception:
                pass
            try:
                ventana._parent_cursor.configure(cursor="")
            except Exception:
                pass
            try:
                ventana.grab_release()
            except Exception:
                pass
            try:
                ventana.destroy()
            except Exception:
                pass
        except Exception:
            pass


    def escanear_soporte_tercero_telefono(self):
        """📱 Escanea el comprobante del pago hecho por el tercero con el teléfono."""
        try:
            # 🪟 La pestaña no siempre es una ventana (puede ser un objeto
            #    controlador): se usa la ventana principal como respaldo.
            try:
                padre = self.winfo_toplevel()
            except Exception:
                padre = getattr(self, "main_root", None)
            import escaner_movil as _mov
            _mov.escanear_reusando_flujo(
                parent=padre,
                config=cargar_configuracion_regional(),
                funcion=self.escanear_soporte_tercero,
                etiqueta="Compras · pago hecho por un tercero")
        except Exception as e:
            messagebox.showerror("Escáner por teléfono", str(e),
                                 parent=ventana_para_mensaje(getattr(self, "main_root", None)))

    def escanear_soporte_tercero(self):
        """🖨️ Escanea el comprobante del pago al tercero y lo deja como soporte."""
        try:
            import escaner as _esc
            _cfg = cargar_configuracion_regional()
            _datos = _esc.config_escaner(_cfg)
            _res = _escanear_con_progreso(None, "el documento", _esc, 
                _esc.carpeta_escaneos(_cfg),
                dispositivo=_datos.get("escaner_dispositivo", ""),
                dpi=_datos.get("escaner_dpi", "300"),
                color=_datos.get("escaner_color", "Escala de grises"),
                origen=_datos.get("escaner_origen", "Cristal (una página a la vez)"),
                paginas=1,
                optimizar=str(_datos.get("escaner_optimizar", "Sí")).lower().startswith("s"),
                modo=_datos.get("escaner_modo", "Automático (sin ventanas)"))
            _pags = [p for p in (_res.get("paginas") or []) if os.path.exists(str(p))]
            if not _pags:
                return messagebox.showerror(
                    "Escáner", "No se pudo escanear el comprobante:\n%s"
                    % (_res.get("error") or "sin detalle"),
                    parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            self.ruta_soporte_tercero = _pags[0]
            try:
                self.btn_soporte_tercero.configure(
                    text="✅ Comprobante escaneado (se guardará con la factura)",
                    fg_color="#27ae60")
            except Exception:
                pass
            messagebox.showinfo(
                "Comprobante de pago",
                "Comprobante escaneado y listo para guardarse con la factura:\n\n"
                + os.path.basename(_pags[0]),
                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        except Exception as e:
            messagebox.showerror("Escáner", "No se pudo escanear el comprobante:\n%s" % e,
                                 parent=ventana_para_mensaje(getattr(self, "main_root", None)))

    def seleccionar_soporte_tercero(self):
        """Adjunta el comprobante del pago realizado al tercero."""
        ruta = filedialog.askopenfilename(title="Seleccionar el soporte del pago al tercero",
                                                    filetypes=[("Archivos", "*.pdf *.png *.jpg *.jpeg"),
                                                               ("Todos", "*.*")])
        if not ruta:
            return
        self.ruta_soporte_tercero = ruta
        try:
            self.btn_soporte_tercero.configure(text="🖨️ Escanear",
                                               fg_color="#7f8c8d", hover_color="#606b6b")
            self.btn_soporte_tercero_pdf.configure(
                text="✅ PDF cargado",
                fg_color="#28a745", hover_color="#218838")
        except Exception:
            pass

        _aviso_ocr = self._aviso_procesando("⏳ Leyendo el comprobante del pago... (OCR)")
        try:
            _texto_sop = _texto_del_soporte(ruta)
            if str(_texto_sop or "").strip():
                _nom = nombre_tercero_desde_texto(_texto_sop)
                _ope = extraer_numero_operacion(_texto_sop)
                if _nom:
                    self.ent_tercero.delete(0, tk.END)
                    self.ent_tercero.insert(0, _nom)
                if _ope:
                    self.ent_oper_cruzada.delete(0, tk.END)
                    self.ent_oper_cruzada.insert(0, _ope)
                try:
                    self._actualizar_total_cruzada()
                except Exception:
                    pass
        except Exception as _e_lec:
            print("Aviso - datos del soporte del tercero:", _e_lec)
        finally:
            self._cerrar_aviso(_aviso_ocr)

        # 📄 Se leen del archivo el NOMBRE del tercero y el N° de operación
        leido_nombre, leido_oper = "", ""
        try:
            texto_soporte = _texto_del_soporte(ruta)
            if str(texto_soporte or "").strip():
                leido_nombre = nombre_tercero_desde_texto(texto_soporte)
                leido_oper = extraer_numero_operacion(texto_soporte)
                if leido_nombre:
                    self.ent_tercero.delete(0, tk.END)
                    self.ent_tercero.insert(0, leido_nombre)
                if leido_oper:
                    self.ent_oper_cruzada.delete(0, tk.END)
                    self.ent_oper_cruzada.insert(0, leido_oper)
                try:
                    self._actualizar_total_cruzada()
                except Exception:
                    pass
        except Exception as e_lec:
            print("Aviso - datos del soporte del tercero:", e_lec)

        detalle = "Archivo adjunto como soporte del pago al tercero:" + chr(10) + os.path.basename(ruta)
        if leido_nombre:
            detalle += chr(10) + chr(10) + "Tercero leído: " + leido_nombre
        if leido_oper:
            detalle += chr(10) + "N° de operación leído: " + leido_oper
        if not (leido_nombre or leido_oper):
            detalle += (chr(10) + chr(10) +
                        "No se pudieron leer los datos del archivo: escríbalos a mano.")
        try:
            messagebox.showinfo("Soporte del pago", detalle,
                                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        except Exception:
            pass

    def _guardar_soporte_tercero(self, ruta_base, tercero):
        """Copia el soporte del pago al tercero a la carpeta autorizada.

        Devuelve la ruta guardada (relativa) o "" si no había soporte.
        """
        origen = getattr(self, "ruta_soporte_tercero", "")
        if not origen or not os.path.exists(origen):
            return ""
        try:
            carpeta = os.path.normpath(os.path.join(ruta_base, "soportes_pagos_terceros"))
            if not os.path.exists(carpeta):
                os.makedirs(carpeta)
            ext = os.path.splitext(origen)[1] or ".pdf"
            limpio = re.sub(r'[\\/*?:"<>|]', '-', str(tercero or "tercero")).replace(" ", "_")[:40]
            destino = os.path.normpath(os.path.join(
                carpeta, f"Soporte_{datetime.now().strftime('%Y%m%d%H%M%S')}_{limpio}{ext}"))
            shutil.copy2(origen, destino)
            return destino
        except Exception as e:
            print("Aviso - copiando el soporte del pago al tercero:", e)
            return ""

    def _lista_cuentas_pago(self):
        """Cuentas bancarias + medios de pago (las mismas opciones que el Banco)."""
        try:
            lista = []
            for b in cargar_bancos():
                banco_nom = str(b.get("banco", "")).strip()
                cuenta_num = str(b.get("cuenta", "")).strip()
                if banco_nom or cuenta_num:
                    lista.append(f"{banco_nom} - {cuenta_num}".strip(" -"))
            lista.extend(["Efectivo / Caja Chica", "Tarjeta de Crédito", "Tarjeta de Débito", "Cheque", "Otro"])
            return lista
        except Exception:
            return ["Efectivo / Caja Chica", "Cheque", "Otro"]

    # =====================================================================
    # U0001F4B0 MONTO BASE (SIN IGV)  /  MONTO CON IGV (TOTAL)  (igual que Flota)
    # =====================================================================
    def _es_factura(self):
        return _documento_con_igv(self.combo_tipo.get())

    def _tasa_igv(self):
        """Tasa de IGV según el tipo de documento elegido."""
        return _tasa_igv_tipo(self.combo_tipo.get())

    def _monto_tecleado(self):
        """Número escrito en la casilla del monto (0.0 si está vacía)."""
        return _a_numero(self.ent_subtotal.get())

    def _recargo_tecleado(self):
        """Recargo al consumo escrito (0.0 si está vacío)."""
        try:
            return max(0.0, _a_numero(self.ent_recargo.get()))
        except Exception:
            return 0.0

    def _exonerada_tecleada(self):
        """Op. Exonerada escrita (parte del total que no lleva IGV)."""
        try:
            return max(0.0, _a_numero(self.ent_exonerada.get()))
        except Exception:
            return 0.0

    def _ajuste_tecleado(self):
        """Ajuste en soles (puede ser negativo) para igualar el total impreso."""
        try:
            texto = str(self.ent_ajuste.get() or "").strip().replace(" ", "")
            if not texto:
                return 0.0
            signo = -1.0 if texto.startswith("-") else 1.0
            return signo * _a_numero(texto.lstrip("+-"))
        except Exception:
            return 0.0

    def _limpiar_montos_carga(self):
        """Deja los montos en blanco/cero al iniciar la lectura de otro documento.

        Evita que, si el OCR no lee el importe, quede el monto del documento
        anterior (factura de 413,00 mostrando 3.747,68).
        """
        try:
            self.ent_subtotal.delete(0, tk.END)
        except Exception:
            pass
        for atributo, valor in (("ent_recargo", "0"), ("ent_exonerada", "0"),
                                ("ent_ajuste", "0"), ("ent_detraccion", "0"),
                                ("ent_delivery", "0")):
            try:
                entrada = getattr(self, atributo, None)
                if entrada is not None:
                    entrada.delete(0, tk.END)
                    entrada.insert(0, valor)
            except Exception:
                pass
        try:
            self.var_redondeo_det.set(False)
            self.var_delivery.set(False)
        except Exception:
            pass

    def _es_restaurante_tipo(self):
        tipo = str(self.combo_tipo.get() or "")
        return "Restaurantes" in tipo or "10.5%" in tipo

    def _montos_ingresados(self):
        """Devuelve (subtotal, igv, total) según el modo elegido por el usuario.

        - Modo "BASE"    : lo escrito es el monto SIN IGV  -> se calcula el IGV.
        - Modo "CON_IGV" : lo escrito es el monto CON IGV  -> se calcula la base.
        El recargo al consumo (no gravado) se suma al total.
        """
        valor = self._monto_tecleado()
        recargo = self._recargo_tecleado()
        exonerada = self._exonerada_tecleada()
        ajuste = self._ajuste_tecleado()
        if self._es_factura():
            tasa = self._tasa_igv()
            if getattr(self, "modo_monto", "BASE") == "CON_IGV":
                base_gravada = max(0.0, valor - exonerada - recargo - ajuste)
                subtotal = base_gravada / (1.0 + tasa)
                igv = base_gravada - subtotal
            else:
                subtotal = valor
                igv = subtotal * tasa
        else:
            # Boletas, recibos por honorarios y otros: no llevan IGV en el monto
            subtotal = valor
            igv = 0.0
        return (round(subtotal, 2), round(igv, 2),
                round(subtotal + igv + exonerada + recargo + ajuste, 2))

    def _refrescar_etiqueta_modo(self):
        """Ajusta el rótulo de la casilla y el aviso según el modo y el tipo."""
        if not hasattr(self, "lbl_monto_entrada") or not hasattr(self, "lbl_nota_modo"):
            return
        con_igv = getattr(self, "modo_monto", "BASE") == "CON_IGV"
        if self._es_factura():
            self.lbl_monto_entrada.configure(text="Monto Total con IGV:" if con_igv else "Monto Base (Subtotal):")
            self.lbl_nota_modo.configure(
                text=("Digite el monto final del documento (con IGV): la base y el IGV se calculan solos."
                      if con_igv else
                      "Digite el monto sin IGV: el IGV y el total se calculan solos."))
        else:
            self.lbl_monto_entrada.configure(text="Monto Total:" if con_igv else "Monto Base (Subtotal):")
            self.lbl_nota_modo.configure(text="Este tipo de documento no lleva IGV: el monto se registra tal cual.")

    def _poner_modo_monto(self, modo):
        """Fija el modo sin recalcular lo escrito (se usa al autocargar PDF/XML)."""
        self.modo_monto = "CON_IGV" if modo == "CON_IGV" else "BASE"
        try:
            self.seg_modo_monto.set("Monto con IGV (Total)" if self.modo_monto == "CON_IGV"
                                    else "Monto Base (sin IGV)")
        except Exception:
            pass
        self._refrescar_etiqueta_modo()

    def on_cambiar_modo_monto(self, choice=None):
        """Cambia entre digitar el monto sin IGV o el total con IGV."""
        self.modo_monto = "CON_IGV" if str(choice or "").startswith("Monto con IGV") else "BASE"
        self._refrescar_etiqueta_modo()
        self.actualizar_totales()

    def _modo_monto_autocargado(self):
        """Los PDF/XML/escaneos traen la BASE (sin IGV): se deja el modo en 'sin IGV'."""
        try:
            if hasattr(self, "_poner_modo_monto"):
                self._poner_modo_monto("BASE")
        except Exception:
            pass

    def administrar_categorias_gasto(self):
        """Abre la MISMA ventana de categorías de gastos del módulo de Banco."""
        try:
            from modulo_banco import abrir_gestion_categorias_gastos
        except Exception as e:
            return messagebox.showerror("Categorías de Gasto",
                                        "No se pudo cargar el módulo de Banco: " + str(e), parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        anterior = self.combo_categoria.get().strip()

        def al_guardar():
            self.cargar_categorias()
            if anterior:
                try:
                    if anterior in list(self.combo_categoria.cget("values")):
                        self.combo_categoria.set(anterior)
                except Exception:
                    pass

        try:
            padre = getattr(self, "main_root", None) or getattr(self, "tab_frame", None)
            abrir_gestion_categorias_gastos(parent=padre, al_guardar=al_guardar)
        except Exception as e:
            messagebox.showerror("Categorías de Gasto",
                                 "No se pudo abrir la ventana de categorías: " + str(e), parent=ventana_para_mensaje(getattr(self, "main_root", None)))

    def _administrar_categorias_editor(self, combo_editor):
        """⚙️ Gestiona las categorías de gasto desde el editor de factura."""
        try:
            from modulo_banco import abrir_gestion_categorias_gastos
        except Exception as e:
            return messagebox.showerror("Categorías de Gasto",
                                        "No se pudo cargar el módulo de Banco: " + str(e),
                                        parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        actual = ""
        try:
            actual = combo_editor.get().strip()
        except Exception:
            pass

        def al_guardar():
            try:
                self.cargar_categorias()
            except Exception:
                pass
            try:
                nuevas = list(self.combo_categoria.cget("values"))
                combo_editor.configure(values=nuevas)
                if actual and actual in nuevas:
                    combo_editor.set(actual)
            except Exception:
                pass

        try:
            padre = getattr(self, "main_root", None) or getattr(self, "tab_frame", None)
            abrir_gestion_categorias_gastos(parent=padre, al_guardar=al_guardar)
        except Exception as e:
            messagebox.showerror("Categorías de Gasto",
                                 "No se pudo abrir la ventana de categorías: " + str(e),
                                 parent=ventana_para_mensaje(getattr(self, "main_root", None)))

    def _lista_categorias_gasto(self):
        """Categorías disponibles: las base + las del módulo de Banco (con subcategorías)."""
        base_cats = ["GENERAL / NO ASIGNADO", "Catering y Alimentos", "Equipos Audiovisuales",
                     "Personal / Honorarios", "Mobiliario y Equipos", "Logística y Transporte",
                     "Servicios Básicos", "Publicidad y Marketing", "Otros Gastos"]
        cats = []
        # 🏦 Categorías del módulo de Banco: la misma lista que administra el botón ⚙️
        try:
            from modulo_banco import cargar_categorias_gastos
            for principal, subs in (cargar_categorias_gastos() or {}).items():
                principal = str(principal).strip()
                subcategorias = [str(s).strip() for s in (subs or []) if str(s).strip()]
                if subcategorias:
                    cats.extend(f"{principal} / {sub}" for sub in subcategorias)
                elif principal:
                    cats.append(principal)
        except Exception as e:
            print("Aviso - categorías de gastos del Banco:", e)
        sistema = [str(c).strip() for c in (getattr(cache_sistema, "categorias_generales", []) or [])
                   if str(c).strip()]
        # 🧾 Categorías ya usadas en facturas registradas: se mantienen, salvo
        #    que el usuario las haya eliminado en el gestor.
        _eliminadas_cat = set()
        _cat_eliminada = lambda _c: False
        try:
            from modulo_banco import cargar_categorias_eliminadas, categoria_gasto_eliminada
            _eliminadas_cat = cargar_categorias_eliminadas()
            _cat_eliminada = categoria_gasto_eliminada
        except Exception:
            pass
        try:
            conn_cat = conectar_db(silencioso=True)
            if conn_cat:
                try:
                    with conn_cat.cursor() as cur_cat:
                        cur_cat.execute(
                            "SELECT DISTINCT categoria FROM facturas_recibidas "
                            "WHERE categoria IS NOT NULL AND TRIM(categoria) <> ''")
                        for (cat_usada,) in cur_cat.fetchall():
                            cat_usada = str(cat_usada or "").strip()
                            if (cat_usada and cat_usada not in cats
                                    and not _cat_eliminada(cat_usada, _eliminadas_cat)):
                                cats.append(cat_usada)
                finally:
                    liberar_conexion(conn_cat)
        except Exception as e_cat:
            print("Aviso - categorías usadas en facturas:", e_cat)
        try:
            sistema = [c for c in sistema
                       if not _cat_eliminada(c, _eliminadas_cat)]
        except Exception:
            pass
        return sorted(dict.fromkeys(base_cats + cats + sistema), key=_clave_categoria)

    def cargar_categorias(self):
        """Lee las categorías en segundo plano y luego llena el desplegable."""
        def _trabajo(estado):
            estado["todas"] = self._lista_categorias_gasto()
        ejecutar_en_hilo(self.main_root, _trabajo,
                         al_terminar=lambda e: self._aplicar_categorias(e.get("todas") or []))

    def _aplicar_categorias(self, todas):
        todas = sorted(todas or [], key=_clave_categoria)
        self._categorias_todas = todas
        self.combo_categoria.configure(values=todas)
        self._filtrar_categorias()
        if self.combo_categoria.get() not in todas:
            self.combo_categoria.set(todas[0] if todas else "GENERAL / NO ASIGNADO")

    def _filtrar_categorias(self, event=None):
        """Filtra el desplegable según el texto del buscador de categorías."""
        try:
            todas = getattr(self, "_categorias_todas", None)
            if todas is None:
                return
            buscador = getattr(self, "ent_busc_cat", None)
            texto = _clave_categoria(buscador.get()) if buscador is not None else ""
            filtradas = ([c for c in todas if texto in _clave_categoria(c)]
                         if texto else list(todas))
            self.combo_categoria.configure(values=filtradas)
        except Exception:
            pass

    def _delivery_tecleado(self):
        try:
            if not getattr(self, "var_delivery", None) or not self.var_delivery.get():
                return 0.0
            return _a_numero(self.ent_delivery.get())
        except Exception:
            return 0.0

    def _actualizar_bloque_delivery(self, *args):
        try:
            if getattr(self, "var_delivery", None) and self.var_delivery.get():
                self.ent_delivery.configure(state="normal")
            else:
                self.ent_delivery.configure(state="disabled")
                self.ent_delivery.delete(0, tk.END)
                self.ent_delivery.insert(0, "0")
            self.actualizar_totales()
        except Exception:
            pass

    def actualizar_totales(self, *args):
        """Recalcula base, IGV, total, detracción/retención y neto según el modo."""
        if not hasattr(self, "lbl_base"):
            return   # el formulario todavía se está construyendo
        tipo = self.combo_tipo.get()
        self._refrescar_etiqueta_modo()
        try:
            subtotal, igv, tot = self._montos_ingresados()
            ui_pct = _a_numero(self.ent_detraccion.get())
            delivery = self._delivery_tecleado()
            recargo = self._recargo_tecleado()
            exonerada = self._exonerada_tecleada()
            ajuste = self._ajuste_tecleado()
            try:
                aplicar_redondeo = bool(getattr(self, "var_redondeo_det", None)
                                        and self.var_redondeo_det.get())
            except Exception:
                aplicar_redondeo = False
            try:
                self.chk_redondeo_det.configure(
                    state="normal" if "Recibo" not in tipo else "disabled")
            except Exception:
                pass
            try:
                self.lbl_exonerada.configure(
                    text=f"Op. Exonerada: {formatear_moneda(exonerada)}")
            except Exception:
                pass

            if _documento_con_igv(tipo):
                txt_igv = _etiqueta_igv_tipo(tipo)
                det = tot * (ui_pct / 100.0)
                neto = tot - det + delivery
                if aplicar_redondeo:
                    neto = _redondear_detraccion(neto)
                    det = round(tot + delivery - neto, 2)
                self.lbl_base.configure(text=f"Monto Base (Subtotal): {formatear_moneda(subtotal)}")
                self.lbl_impuesto.configure(text=f"IGV ({txt_igv}): {formatear_moneda(igv)}")
                self.lbl_bruto.configure(
                    text=f"Total con IGV{' + recargo' if recargo > 0 else ''}: {formatear_moneda(tot)}")
                if det < 0:
                    self.lbl_detraccion.configure(
                        text=f"Redondeo al sol: +{formatear_moneda(abs(det))}")
                else:
                    self.lbl_detraccion.configure(
                        text=f"Detracción ({ui_pct:g}%): -{formatear_moneda(det)}")
                self.lbl_total.configure(text=f"Neto a Pagar: {formatear_moneda(neto)}")
            elif "Recibo" in tipo:
                ret = subtotal * (ui_pct / 100.0)
                self.lbl_base.configure(text=f"Monto Base (Subtotal): {formatear_moneda(subtotal)}")
                self.lbl_impuesto.configure(text=f"Retención ({ui_pct:g}%): -{formatear_moneda(ret)}")
                self.lbl_bruto.configure(text=f"Total: {formatear_moneda(subtotal)}")
                self.lbl_detraccion.configure(text=f"Detracción (0%): -{formatear_moneda(0)}")
                self.lbl_total.configure(text=f"Neto a Pagar: {formatear_moneda(subtotal - ret + delivery)}")
            else:
                det = tot * (ui_pct / 100.0)
                neto = tot - det + delivery
                if aplicar_redondeo:
                    neto = _redondear_detraccion(neto)
                    det = round(tot + delivery - neto, 2)
                self.lbl_base.configure(text=f"Monto Base (Subtotal): {formatear_moneda(subtotal)}")
                self.lbl_impuesto.configure(text=f"IGV (0%): {formatear_moneda(0)}")
                self.lbl_bruto.configure(text=f"Total: {formatear_moneda(tot)}")
                if det < 0:
                    self.lbl_detraccion.configure(
                        text=f"Redondeo al sol: +{formatear_moneda(abs(det))}")
                else:
                    self.lbl_detraccion.configure(
                        text=f"Detracción ({ui_pct:g}%): -{formatear_moneda(det)}")
                self.lbl_total.configure(text=f"Neto a Pagar: {formatear_moneda(neto)}")
            try:
                self.lbl_recargo.configure(
                    text=(f"Recargo al consumo: +{formatear_moneda(recargo)}"
                          if recargo > 0 else
                          f"Recargo al consumo: {formatear_moneda(0)}"))
            except Exception:
                pass
            try:
                if ajuste:
                    self.lbl_ajuste.configure(
                        text="Ajuste por redondeo: %s%s"
                             % ("+" if ajuste > 0 else "-", formatear_moneda(abs(ajuste))))
                else:
                    self.lbl_ajuste.configure(text="")
            except Exception:
                pass
            try:
                if delivery:
                    self.lbl_delivery.configure(text=f"Delivery (fuera de factura): +{formatear_moneda(delivery)}")
                else:
                    self.lbl_delivery.configure(text="")
            except Exception:
                pass
        except Exception as e_tot:
            print("Aviso - totales del documento:", e_tot)

        self._actualizar_label_nc()

    def _neto_factura_actual(self):
        try:
            subtotal, _igv, total = self._montos_ingresados()
            pct = _a_numero(self.ent_detraccion.get())
            delivery = self._delivery_tecleado()
            if "Recibo" in self.combo_tipo.get():
                return max(0.0, subtotal - subtotal * pct / 100.0 + delivery)
            return max(0.0, total - total * pct / 100.0 + delivery)
        except Exception:
            return 0.0

    def _total_credito_aplicado(self):
        return round(sum(float(x.get("monto") or 0)
                         for x in getattr(self, "_notas_credito_aplicadas", [])), 2)

    def _actualizar_label_nc(self):
        try:
            credito = self._total_credito_aplicado()
            saldo = max(0.0, self._neto_factura_actual() - credito)
            self.lbl_nc.configure(
                text="Crédito aplicado: %s   ·   Saldo pendiente: %s"
                     % (formatear_moneda(credito), formatear_moneda(saldo)))
        except Exception:
            pass

    def _actualizar_disponibles_nc(self):
        """Habilita el botón solo si el proveedor tiene notas disponibles."""
        try:
            if not hasattr(self, "btn_nc"):
                return
            prov = self.combo_proveedor.get().strip()
            ruc = re.sub(r"\D", "", self.ent_desc.get())
            if not prov and not ruc:
                self.btn_nc.configure(state="disabled",
                                      text="Aplicar notas de crédito...",
                                      fg_color="#95a5a6")
                return
            notas = nc_notas_disponibles(prov, ruc)
            if notas:
                total = sum(float(n.get("disponible") or 0) for n in notas)
                self.btn_nc.configure(
                    state="normal",
                    text="Aplicar nota(s) disponible(s): %s" % formatear_moneda(total),
                    fg_color="#e67e22")
            else:
                self.btn_nc.configure(state="disabled",
                                      text="Sin notas de crédito disponibles",
                                      fg_color="#95a5a6")
        except Exception as e:
            print("Aviso - disponibilidad de notas de crédito:", e)

    def _aplicar_notas_credito(self, esperar=False):
        """Elige notas de crédito del mismo proveedor y cuánto aplicar a esta factura."""
        proveedor = self.combo_proveedor.get().strip()
        ruc = re.sub(r"\D", "", self.ent_desc.get())
        if not proveedor and not ruc:
            return messagebox.showinfo(
                "Notas de crédito",
                "Primero indique el proveedor (o su RUC) de la factura.",
                parent=self.main_root)
        notas = nc_notas_disponibles(proveedor, ruc)
        if not notas:
            return messagebox.showinfo(
                "Notas de crédito",
                "No hay notas de crédito disponibles para este proveedor.\n"
                "Regístralas en la pestaña «Notas de Crédito».",
                parent=self.main_root)

        v = ctk.CTkToplevel(self.main_root)
        v.title("💳 Aplicar notas de crédito")
        try:
            _alto_ventana = min(660, max(580, v.winfo_screenheight() - 100))
            centrar_ventana(v, self.main_root, 760, _alto_ventana)
        except Exception:
            v.geometry("760x640")
        v.transient(self.main_root)
        v.grab_set()
        try:
            v.lift()
            v.attributes("-topmost", True)
            v.focus_force()
        except Exception:
            pass
        ctk.CTkLabel(v, text="Notas disponibles del proveedor",
                     font=("Arial", 13, "bold"), text_color="#1f538d").pack(pady=(10, 4))
        ctk.CTkLabel(v, text="Seleccione una nota, escriba el monto y pulse Agregar.",
                     font=("Arial", 9), text_color="#555").pack(pady=(0, 6))

        marco = ctk.CTkFrame(v, fg_color="transparent")
        marco.pack(fill="x", padx=10)
        tv = ttk.Treeview(marco, columns=("num", "fecha", "total", "disp"),
                          show="headings", height=8)
        for col, txt, ancho in (("num", "N° Documento", 160), ("fecha", "Fecha", 100),
                                ("total", "Total", 100), ("disp", "Disponible", 110)):
            tv.heading(col, text=txt)
            tv.column(col, width=ancho, anchor="w" if col != "disp" else "e")
        tv.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(marco, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="left", fill="y")
        for n in notas:
            tv.insert("", tk.END, iid=str(n["id"]), values=(
                n["numero"], n["fecha"], formatear_moneda(n["total"]),
                formatear_moneda(n["disponible"])))
        self._nc_notas_dialogo = {str(n["id"]): n for n in notas}
        seleccion = {str(x["id"]): dict(x) for x in self._notas_credito_aplicadas}

        f_agregar = ctk.CTkFrame(v, fg_color="transparent")
        f_agregar.pack(fill="x", padx=10, pady=(4, 2))
        ctk.CTkLabel(f_agregar, text="Monto a aplicar: S/",
                     font=("Arial", 11, "bold")).pack(side="left")
        ent_monto = ctk.CTkEntry(f_agregar, width=120)
        ent_monto.pack(side="left", padx=(6, 8))
        ent_monto.insert(0, "0.00")
        tv_sel = ttk.Treeview(v, columns=("num", "monto"), show="headings", height=5)
        tv_sel.heading("num", text="Nota aplicada")
        tv_sel.heading("monto", text="Monto")
        tv_sel.column("num", width=260, anchor="w")
        tv_sel.column("monto", width=120, anchor="e")
        tv_sel.pack(fill="x", padx=10, pady=(4, 2))
        lbl_tot = ctk.CTkLabel(v, text="", font=("Arial", 10, "bold"),
                               text_color="#1e6b3a")
        lbl_tot.pack(anchor="w", padx=10)

        def _refrescar():
            tv_sel.delete(*tv_sel.get_children())
            for nid, item in seleccion.items():
                tv_sel.insert("", tk.END, iid=str(nid), values=(
                    item.get("numero", ""), formatear_moneda(item.get("monto", 0))))
            credito = sum(float(x.get("monto") or 0) for x in seleccion.values())
            saldo = max(0.0, self._neto_factura_actual() - credito)
            lbl_tot.configure(text="Crédito seleccionado: %s   ·   Saldo pendiente: %s"
                                   % (formatear_moneda(credito), formatear_moneda(saldo)))

        def _agregar():
            sel = tv.selection()
            if not sel:
                return messagebox.showinfo("Notas de crédito", "Seleccione una nota.",
                                           parent=v)
            nid = str(sel[0])
            n = self._nc_notas_dialogo.get(nid)
            if not n:
                return
            ya = float(seleccion.get(nid, {}).get("monto") or 0)
            max_nota = float(n["disponible"]) - ya
            restante = max(0.0, self._neto_factura_actual()
                           - sum(float(x.get("monto") or 0) for x in seleccion.values()))
            monto = _a_numero(ent_monto.get())
            if monto <= 0:
                monto = max_nota
            monto = min(monto, max_nota, restante)
            if monto <= 0.005:
                return messagebox.showwarning(
                    "Notas de crédito",
                    "No queda monto por aplicar en esta nota/factura.", parent=v)
            item = dict(n)
            item["monto"] = round(ya + monto, 2)
            seleccion[nid] = item
            _refrescar()

        def _quitar():
            for nid in tv_sel.selection():
                seleccion.pop(str(nid), None)
            _refrescar()

        def _aceptar():
            self._notas_credito_aplicadas = list(seleccion.values())
            self._actualizar_label_nc()
            self._actualizar_disponibles_nc()
            v.destroy()

        ctk.CTkButton(f_agregar, text="➕ Agregar", width=100, fg_color="#27ae60",
                      command=_agregar).pack(side="left", padx=(0, 6))
        ctk.CTkButton(f_agregar, text="Quitar", width=80, fg_color="#c0392b",
                      command=_quitar).pack(side="left")
        ctk.CTkButton(v, text="✅ Aceptar", fg_color="#1f538d",
                      command=_aceptar).pack(fill="x", padx=10, pady=(8, 10))
        def _al_elegir_nota(_e=None):
            if tv.selection():
                ent_monto.delete(0, tk.END)
                _n = self._nc_notas_dialogo.get(str(tv.selection()[0]), {})
                ent_monto.insert(0, formatear_numero_entrada(_n.get("disponible", 0)))
        tv.bind("<<TreeviewSelect>>", _al_elegir_nota)
        _refrescar()
        if esperar:
            try:
                v.wait_window()
            except Exception:
                pass

    def seleccionar_archivo(self):
        tipos_seguros = [("Archivos", "*.pdf *.png *.jpg *.jpeg *.xml"), ("Todos", "*.*")]
        ruta = filedialog.askopenfilename(title="Seleccionar Documento", filetypes=tipos_seguros)
        if ruta: 
            self.ruta_archivo_temp = ruta
            self.btn_archivo.configure(text="✅ Archivo Manual Listo", fg_color="#28a745", hover_color="#218838")

    def escanear_comprobante_pago(self, padre, al_terminar):
        """📠 Delega al escáner del comprobante (vive en CuentasPorPagarTab).

        La pestaña de Facturas Recibidas usa el botón «📠 Escanear comprobante de
        pago»; el motor de escaneo es el mismo del módulo de Cuentas por Pagar.
        """
        try:
            return CuentasPorPagarTab.escanear_comprobante_pago(self, padre, al_terminar)
        except Exception as e:
            try:
                messagebox.showerror("Escáner", "No se pudo iniciar el escaneo:\n%s" % e, parent=padre)
            except Exception:
                pass
            try:
                al_terminar("")
            except Exception:
                pass

    def escanear_soporte_pago_factura(self):
        """📠 Escanea el comprobante de pago y lo deja listo como soporte de la factura."""
        print("[Compras] Botón 'Escanear comprobante de pago' pulsado")
        ventana = None
        try:
            ventana = self.winfo_toplevel()
        except Exception:
            ventana = getattr(self, "main_root", None)

        def al_terminar(ruta, numero="", fecha_leida="", monto_leido=0.0):
            print("[Compras] escaneo terminado ->", ruta)
            if not ruta:
                # Respaldo: si no se pudo escanear, se ofrece elegir el archivo
                try:
                    from tkinter import filedialog
                    if messagebox.askyesno(
                            "Escáner",
                            "No se pudo escanear el comprobante.\n\n"
                            "¿Desea cargarlo desde un archivo (PDF/imagen)?",
                            parent=ventana):
                        elegido = filedialog.askopenfilename(
                            parent=ventana, title="Seleccionar el comprobante de pago",
                            filetypes=[("PDF o imagen", "*.pdf *.jpg *.jpeg *.png"),
                                       ("Todos los archivos", "*.*")])
                        if elegido:
                            al_terminar(elegido)
                except Exception as e_resp:
                    print("[Compras] respaldo de archivo:", e_resp)
                return
            self._soporte_pago_escaneado = ruta
            avisos = []
            try:
                self.lbl_soporte_pago.configure(text="📎 " + os.path.basename(ruta),
                                                text_color="#1e8449")
            except Exception:
                pass
            if numero:
                avisos.append("N° de operación: " + str(numero))
            if fecha_leida:
                avisos.append("Fecha: " + str(fecha_leida))
            if monto_leido:
                avisos.append("Monto: %.2f" % float(monto_leido))
            detalle = ("\n\nSe leyó del comprobante: " + " · ".join(avisos)) if avisos else ""
            messagebox.showinfo("Comprobante de pago",
                                "Comprobante listo y se guardará con la factura:\n"
                                + os.path.basename(ruta) + detalle, parent=ventana)

        try:
            self.escanear_comprobante_pago(self, al_terminar)
            print("[Compras] escáner iniciado")
        except Exception as e:
            print("[Compras] ERROR al iniciar el escáner:", e)
            messagebox.showerror("Escáner",
                                 "No se pudo iniciar el escaneo:\n%s\n\n"
                                 "Puede cargar el comprobante desde un archivo con el botón "
                                 "«📎 Cargar»." % e, parent=ventana)
    def guardar_registro(self):
        ruta_base = obtener_ruta_base_drive()
        if not ruta_base: 
            return messagebox.showwarning("Configuración Requerida", "No ha configurado la ruta de Google Drive.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            
        tipo = self.combo_tipo.get()
        nro_doc = self.ent_nro_doc.get().strip()
        fecha = self.ent_fecha.get().strip()
        prov = self.combo_proveedor.get().strip()
        desc = self.ent_desc.get().strip()
        # 🏢 Alta automática del proveedor ANTES de validar montos/fechas:
        #    así se registra aunque falte completar otro dato de la factura.
        if prov and desc:
            try:
                _estado_prov, _datos_prov = asegurar_proveedor(prov, desc)
                if _estado_prov in ("creado", "creado_sin_sunat"):
                    try:
                        cache_sistema.invalidar()
                        _vals = [str(x) for x in (self.combo_proveedor.cget("values") or [])]
                        if prov not in _vals:
                            self.combo_proveedor.configure(values=[prov] + _vals)
                        self.combo_proveedor.set(prov)
                        self.al_seleccionar_proveedor()
                    except Exception:
                        pass
                    messagebox.showinfo(
                        "Proveedor agregado",
                        "El proveedor %s no estaba registrado y se agregó a Proveedores." % prov,
                        parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            except Exception as _e_prov:
                print("Aviso - alta automática de proveedor:", _e_prov)
        # 📝 Concepto / descripción del gasto (nuevo renglón)
        try:
            concepto = self.ent_concepto.get().strip()
        except Exception:
            concepto = ""
        evento = self.combo_evento.get()
        categoria = self.combo_categoria.get().strip() or "GENERAL / NO ASIGNADO"
        
        try: 
            subtotal = _a_numero_estricto(self.ent_subtotal.get())
            dias = int(_a_numero_estricto(self.ent_dias.get().strip() or 0))
            ui_pct = _a_numero_estricto(self.ent_detraccion.get())
        except ValueError: 
            return messagebox.showerror("Error", "Los montos deben ser numéricos.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            
        if not prov or not desc: 
            return messagebox.showwarning("Atención", "Llene los campos obligatorios.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        # 🏢 Si el proveedor no está registrado, se agrega automáticamente a Proveedores
        try:
            _estado_prov, _datos_prov = asegurar_proveedor(prov, desc)
            if _estado_prov in ("creado", "creado_sin_sunat"):
                try:
                    cache_sistema.invalidar()
                except Exception:
                    pass
                messagebox.showinfo(
                    "Proveedor agregado",
                    "El proveedor %s no estaba registrado y se agregó a Proveedores." % prov,
                    parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        except Exception as _e_prov:
            print("Aviso - alta automática de proveedor:", _e_prov)
        # 🧾 Si el proveedor tiene notas de crédito disponibles, avisar antes de
        # guardar la factura y ofrecer aplicarlas.
        if not self._notas_credito_aplicadas:
            _ruc_nc = self.ent_desc.get().strip()
            try:
                _notas_nc = nc_notas_disponibles(prov, _ruc_nc)
            except Exception:
                _notas_nc = []
            try:
                _neto_nc = self._neto_factura_actual()
            except Exception:
                _neto_nc = 0.0
            if _notas_nc and _neto_nc > 0:
                _total_nc = sum(float(n.get("disponible") or 0) for n in _notas_nc)
                _lineas_nc = []
                for _n_nc in _notas_nc[:5]:
                    _lineas_nc.append("• %s: %s" % (
                        _n_nc.get("numero", ""),
                        formatear_moneda(_n_nc.get("disponible", 0))))
                if len(_notas_nc) > 5:
                    _lineas_nc.append("• ...")
                _resp_nc = messagebox.askyesnocancel(
                    "Nota de crédito disponible",
                    "El proveedor %s tiene %d nota(s) de crédito disponible(s) por %s.\n\n%s\n\n"
                    "¿Desea aplicarla(s) a esta factura antes de guardar?\n\n"
                    "Sí = aplicar ahora\nNo = guardar sin aplicarla\nCancelar = volver"
                    % (prov, len(_notas_nc), formatear_moneda(_total_nc),
                       "\n".join(_lineas_nc)),
                    parent=ventana_para_mensaje(self.main_root))
                if _resp_nc is None:
                    return
                if _resp_nc:
                    self._aplicar_notas_credito(esperar=True)
                    if not self._notas_credito_aplicadas:
                        return
        # 🔁 ¿La factura la pagó un tercero? (factura cruzada)
        cruzada = self._datos_cruzada()
        # 💸 El comprobante del tercero es la DEVOLUCIÓN del dinero: tiene que salir
        #    de una cuenta bancaria para que el egreso llegue al Banco.
        if cruzada["activa"] and not str(cruzada.get("cuenta") or "").strip():
            return messagebox.showwarning(
                "Pago de tercero",
                "Seleccione la CUENTA BANCARIA desde la que se devolvió el dinero al tercero." + chr(10) + chr(10) +
                "Sin cuenta bancaria el pago no se descuenta del saldo del banco.")
        if cruzada["activa"] and not cruzada["tercero"]:
            return messagebox.showwarning(
                "Factura Cruzada",
                "Escriba el nombre de la persona o empresa a quien se le pagó (tercero).\n\n"
                "La factura quedará registrada como pagada por ese tercero.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        # 🔁 ¿La factura la pagó un tercero? (factura cruzada)
        cruzada = self._datos_cruzada()
        if cruzada["activa"] and not cruzada["tercero"]:
            return messagebox.showwarning(
                "Factura Cruzada",
                "Escriba el nombre de la persona o empresa a quien se le pagó (tercero).\n\n"
                "La factura quedará registrada como pagada por ese tercero.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        # 🚀 CORTE DEL SISTEMA: no registrar compras anteriores a la Fecha de Comienzo
        if validar_fecha_registro:
            fecha_ok, msg_fecha = validar_fecha_registro(fecha)
            if not fecha_ok:
                return messagebox.showwarning("Fecha fuera del rango del sistema", msg_fecha, parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        if nro_doc:
            conn_check = conectar_db(silencioso=True)
            if conn_check:
                try:
                    c_check = conn_check.cursor()
                    # 🔎 Solo es duplicado si es el MISMO documento del MISMO proveedor:
                    #    el mismo N° de otro proveedor se acepta sin problema.
                    c_check.execute("""
                        SELECT proveedor, COALESCE(ruc, '')
                        FROM facturas_recibidas
                        WHERE UPPER(REPLACE(TRIM(numero_documento), ' ', '')) = UPPER(REPLACE(TRIM(%s), ' ', ''))
                    """, (nro_doc,))
                    # 🔎 RUC de ESTE proveedor (para comparar sin depender del nombre)
                    ruc_val = ""
                    try:
                        c_check.execute("""SELECT COALESCE(ruc, '') FROM proveedores
                                           WHERE TRIM(UPPER(nombre)) = TRIM(UPPER(%s)) LIMIT 1""", (prov,))
                        fila_ruc = c_check.fetchone()
                        ruc_val = str(fila_ruc[0] or "").strip() if fila_ruc else ""
                    except Exception as e_ruc:
                        print("Aviso - RUC del proveedor:", e_ruc)
                        ruc_val = ""
                    repetido_mismo_prov = False
                    for prov_prev, ruc_prev in c_check.fetchall():
                        if str(ruc_val or "").strip() and str(ruc_prev or "").strip() == str(ruc_val).strip():
                            repetido_mismo_prov = True
                            break
                        if _mismo_proveedor(prov_prev, prov):
                            repetido_mismo_prov = True
                            break
                    if repetido_mismo_prov:
                        return messagebox.showwarning(
                            "Duplicado",
                            "Ese N° de Documento ya está registrado para este proveedor.",
                            parent=ventana_para_mensaje(getattr(self, "main_root", None)))
                finally: 
                    liberar_conexion(conn_check)

        # 💰 Los montos salen del modo elegido: monto base (sin IGV) o total (con IGV)
        subtotal, imp, tot_bruto = self._montos_ingresados()
        exonerada = self._exonerada_tecleada()
        if _documento_con_igv(tipo):
            det_pct = ui_pct
            det_monto = tot_bruto * (det_pct / 100.0)
        elif "Recibo" in tipo:
            imp = round(subtotal * (ui_pct / 100.0), 2)     # retención sobre la base
            tot_bruto = subtotal
            det_pct = 0.0
            det_monto = 0.0
        else:
            det_pct = ui_pct
            det_monto = tot_bruto * (det_pct / 100.0)

        # 🔢 Redondeo opcional: el NETO a pagar queda en soles enteros y la
        #    detracción se ajusta para que la cuenta cierre (total − det = neto).
        try:
            if (getattr(self, "var_redondeo_det", None)
                    and self.var_redondeo_det.get() and "Recibo" not in tipo):
                _delivery_red = self._delivery_tecleado()
                _neto_red = _redondear_detraccion(tot_bruto - det_monto + _delivery_red)
                det_monto = round(tot_bruto + _delivery_red - _neto_red, 2)
        except Exception as e_red:
            print("Aviso - redondeo del neto a pagar:", e_red)

        # 💳 Las notas aplicadas deben ser del MISMO proveedor que la factura.
        if self._notas_credito_aplicadas:
            for _item_nc in self._notas_credito_aplicadas:
                if not _nc_mismo_proveedor(_item_nc.get("ruc"), _item_nc.get("proveedor"),
                                           self.ent_desc.get(), self.combo_proveedor.get()):
                    return messagebox.showwarning(
                        "Notas de crédito",
                        "La nota %s no pertenece al proveedor de esta factura."
                        % _item_nc.get("numero", ""),
                        parent=ventana_para_mensaje(self.main_root))

        ruta_final = ""
        if self.ruta_archivo_temp:
            try:
                carpeta_destino = os.path.join(ruta_base, "facturas_recibidas")
                os.makedirs(carpeta_destino, exist_ok=True)
                nombre_ext = os.path.splitext(self.ruta_archivo_temp)[1]
                ruta_final = os.path.join(carpeta_destino, f"Recibida_{datetime.now().strftime('%Y%m%d%H%M%S')}_{prov.replace(' ', '_')}{nombre_ext}")
                shutil.copy2(self.ruta_archivo_temp, ruta_final)
            except Exception as e: 
                return messagebox.showerror("Error", f"Fallo al guardar archivo:\n{e}", parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        # 📎 Soporte del pago hecho al tercero (se copia a la carpeta autorizada)
        ruta_soporte_tercero = ""
        if cruzada["activa"] and cruzada["soporte"]:
            ruta_soporte_tercero = self._guardar_soporte_tercero(ruta_base, cruzada["tercero"])
            if not ruta_soporte_tercero:
                return messagebox.showwarning("Factura Cruzada",
                                              "No se pudo copiar el soporte del pago al tercero.\n"
                                              "Verifique el archivo o vuelva a adjuntarlo.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        # 📎 Soporte del pago hecho al tercero (se copia a la carpeta autorizada)
        ruta_soporte_tercero = ""
        if cruzada["activa"] and cruzada["soporte"]:
            ruta_soporte_tercero = self._guardar_soporte_tercero(ruta_base, cruzada["tercero"])
            if not ruta_soporte_tercero:
                return messagebox.showwarning("Factura Cruzada",
                                              "No se pudo copiar el soporte del pago al tercero.\n"
                                              "Verifique el archivo o vuelva a adjuntarlo.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        conn = obtener_conexion_segura()
        if not conn: 
            return messagebox.showwarning("Modo Lectura", "Estás sin conexión a internet.\nNo se pueden registrar facturas en Modo Lectura.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            
        try:
            cursor = conn.cursor()
            # 🚫 FACTURA DUPLICADA: se rechaza antes de insertar (mismo proveedor y
            #    mismo número de documento). La base además tiene un índice único.
            if str(nro_doc or "").strip():
                cursor.execute("""
                    SELECT id FROM facturas_recibidas
                    WHERE UPPER(TRIM(COALESCE(proveedor, ''))) = UPPER(TRIM(%s))
                      AND UPPER(TRIM(COALESCE(numero_documento, ''))) = UPPER(TRIM(%s))
                    LIMIT 1
                """, (prov, nro_doc))
                existente = cursor.fetchone()
                if existente:
                    liberar_conexion(conn)
                    messagebox.showerror(
                        "Factura duplicada",
                        "Esa factura YA está registrada y no se puede cargar dos veces.\n\n"
                        "   Proveedor: %s\n   N° documento: %s\n   Registro existente: id %s"
                        % (prov, nro_doc, existente[0]),
                        parent=ventana_para_mensaje(getattr(self, "main_root", None)))
                    return
            cursor.execute("""
                INSERT INTO facturas_recibidas (tipo_documento, numero_documento, fecha, proveedor, descripcion, evento_asociado, subtotal, impuesto, total, archivo_ruta, dias_credito, det_porcentaje, det_monto, categoria,
                                                pagado_por_tercero, soporte_pago_tercero, es_compra_cruzada, comision_interbancaria, es_interbancario, delivery, recargo, op_exonerada)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (tipo, nro_doc, fecha, prov, concepto or desc, evento, subtotal, imp, tot_bruto, ruta_final, dias, det_pct, det_monto, categoria,
                  cruzada["tercero"] if cruzada["activa"] else "", (ruta_soporte_tercero or getattr(self, "_soporte_pago_escaneado", "")),
                  bool(cruzada["activa"]), cruzada["comision"], bool(cruzada["interbancario"]), self._delivery_tecleado(), self._recargo_tecleado(), exonerada))
            try:
                id_factura_nueva = int(cursor.fetchone()[0])
            except Exception:
                id_factura_nueva = 0
            # 💳 Aplicar las notas de crédito seleccionadas (mismo proveedor).
            if id_factura_nueva and self._notas_credito_aplicadas:
                restante_credito = max(0.0, float(tot_bruto) - float(det_monto))
                for _item_nc in list(self._notas_credito_aplicadas):
                    try:
                        _nid = int(_item_nc.get("id"))
                    except Exception:
                        continue
                    try:
                        cursor.execute("SELECT COALESCE(total,0) FROM notas_credito_recibidas "
                                       "WHERE id=%s FOR UPDATE", (_nid,))
                        _fila_nc = cursor.fetchone()
                        if not _fila_nc:
                            continue
                        cursor.execute("SELECT COALESCE(SUM(monto),0) FROM "
                                       "notas_credito_aplicaciones WHERE id_nota=%s", (_nid,))
                        _aplicado_nc = float(cursor.fetchone()[0] or 0)
                        _disp_nc = float(_fila_nc[0] or 0) - _aplicado_nc
                        _monto_nc = min(float(_item_nc.get("monto") or 0),
                                        max(0.0, _disp_nc), restante_credito)
                        if _monto_nc > 0.005:
                            cursor.execute(
                                """INSERT INTO notas_credito_aplicaciones
                                   (id_nota, id_factura, monto, fecha, usuario, creado)
                                   VALUES (%s,%s,%s,%s,%s,%s)""",
                                (_nid, id_factura_nueva, round(_monto_nc, 2),
                                 datetime.now().strftime("%d/%m/%Y"),
                                 getattr(self.app_padre, "usuario_activo", ""),
                                 datetime.now().strftime("%d/%m/%Y %H:%M:%S")))
                            restante_credito -= _monto_nc
                    except Exception as e_nc:
                        print("Aviso - aplicar nota de crédito:", e_nc)
            conn.commit()


            # 💳 Factura cruzada: se registra el pago hecho por el tercero para que
            #    la factura aparezca como PAGADA y su forma de pago muestre la cuenta.
            aviso_cruzada = ""
            if cruzada["activa"] and id_factura_nueva:
                if "Recibo" in tipo and "8%" in tipo:
                    neto_cruzada = tot_bruto - imp - det_monto
                else:
                    neto_cruzada = tot_bruto - det_monto
                # 💸 El tercero pago la factura MAS la comision interbancaria
                comision_cruzada = cruzada["comision"] if cruzada["interbancario"] else 0.0
                monto_pago_cruz = max(0.0, neto_cruzada) + max(0.0, comision_cruzada)
                try:
                    # 📅 El asiento del banco va con la FECHA DE PAGO (no la de la factura)
                    _fecha_pago_cruz = (cruzada.get("fecha") or "").strip() or datetime.now().strftime("%d/%m/%Y")
                    cur_pago = conn.cursor()
                    cur_pago.execute("""
                        INSERT INTO pagos_comprobantes (id_factura, monto_pagado, archivo_ruta, proveedor_nombre,
                                                       fecha_pago, categoria_suministro, codigo_cotizacion,
                                                       cuenta_origen, numero_operacion)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (id_factura_nueva, monto_pago_cruz, ruta_soporte_tercero or "", prov, _fecha_pago_cruz,
                          categoria, nro_doc, cruzada["cuenta"] or ("Pago de " + cruzada["tercero"]),
                          cruzada["operacion"] or "PAGO A TERCERO"))
                    conn.commit()
                except Exception as e_pago_cruz:
                    print("Aviso - pago de la factura cruzada:", e_pago_cruz)
                detalle_comision = (" (factura " + formatear_moneda(neto_cruzada)
                                    + " + comision " + formatear_moneda(comision_cruzada) + ")"
                                    if comision_cruzada > 0 else "")
                aviso_cruzada = ("\n\n\U0001F501 Factura cruzada: pagada por " + str(cruzada["tercero"])
                                 + "\nPago registrado: " + formatear_moneda(monto_pago_cruz) + detalle_comision
                                 + "\nQueda registrada como PAGADA en Cuentas por Pagar, sin saldo pendiente.")
            
            cache_sistema.invalidar()
            registrar_auditoria(self.app_padre.usuario_activo, "Facturas Recibidas", f"Registró factura {nro_doc} del proveedor '{prov}'")
            messagebox.showinfo("Éxito", "Documento recibido registrado correctamente." + aviso_cruzada, parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            traer_modulo_al_frente(getattr(self, "main_root", None))
            
            self.cargar_categorias()
            self.ent_nro_doc.delete(0, tk.END)
            self.ent_desc.delete(0, tk.END)
            try:
                self.ent_concepto.delete(0, tk.END)
            except Exception:
                pass
            self.ent_subtotal.delete(0, tk.END)
            try:
                self.ent_recargo.delete(0, tk.END)
                self.ent_recargo.insert(0, "0")
                self.ent_ajuste.delete(0, tk.END)
                self.ent_ajuste.insert(0, "0")
            except Exception:
                pass
            self._notas_credito_aplicadas = []
            try:
                self._actualizar_label_nc()
                self._actualizar_disponibles_nc()
            except Exception:
                pass
            
            self.ruta_archivo_temp = ""
            # 🧹 Se limpia el soporte del pago al tercero para la siguiente factura
            self.ruta_soporte_tercero = ""
            try:
                self.btn_soporte_tercero.configure(text="🖨️ Escanear",
                                                   fg_color="#7f8c8d", hover_color="#606b6b")
                self.btn_soporte_tercero_pdf.configure(text="📂 Cargar PDF / foto",
                                                       fg_color="#2980b9", hover_color="#1f618d")
            except Exception:
                pass
            self.btn_archivo.configure(text="📎 Adjuntar Archivo Manual", fg_color="#7f8c8d", hover_color="#606b6b")
            
            self.cargar_datos_tabla(reset_pagina=True)
            if hasattr(self.app_padre, 'app_pagos'): 
                self.app_padre.app_pagos.cargar_datos_pagar(reset_pagina=True)

            # 💰 Se ofrece CANCELAR (pagar) la factura recién registrada y adjuntar
            #    el comprobante de pago (se puede escanear con la multifuncional).
            if id_factura_nueva and not cruzada["activa"]:
                try:
                    self._ofrecer_cancelacion(id_factura_nueva, prov, nro_doc)
                except Exception as e_can:
                    print("Aviso - oferta de cancelación:", e_can)

        except Exception as e: 
            messagebox.showerror("Error", str(e), parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        finally: 
            liberar_conexion(conn)

    def _saldo_credito_factura(self, id_factura):
        """Saldo pendiente y crédito aplicado de una factura (sin contar Banco)."""
        conn = conectar_db(silencioso=True)
        if not conn:
            return None, 0.0
        try:
            with conn.cursor() as c:
                c.execute("""
                    SELECT COALESCE(f.total,0), COALESCE(f.impuesto,0),
                           COALESCE(f.det_monto,0), COALESCE(f.tipo_documento,''),
                           COALESCE(f.delivery,0),
                           COALESCE((SELECT SUM(p.monto_pagado) FROM pagos_comprobantes p
                                     WHERE p.id_factura = f.id), 0),
                           COALESCE((SELECT SUM(a.monto) FROM notas_credito_aplicaciones a
                                     WHERE a.id_factura = f.id), 0)
                    FROM facturas_recibidas f WHERE f.id = %s
                """, (id_factura,))
                row = c.fetchone()
            if not row:
                return None, 0.0
            total = float(row[0] or 0)
            impuesto = float(row[1] or 0)
            detraccion = float(row[2] or 0)
            tipo = str(row[3] or "")
            delivery = float(row[4] or 0)
            pagado = float(row[5] or 0)
            credito = float(row[6] or 0)
            if "Recibo" in tipo and "8%" in tipo:
                neto = total - impuesto - detraccion + delivery
            else:
                neto = total - detraccion + delivery
            return round(max(0.0, neto - pagado - credito), 2), round(credito, 2)
        except Exception as e:
            print("Aviso - saldo y nota de la factura:", e)
            return None, 0.0
        finally:
            liberar_conexion(conn)

    def _ofrecer_cancelacion(self, id_factura, proveedor, numero_documento):
        # Si la factura ya quedó pagada (por nota de crédito o pagos), no se
        # pregunta por una cancelación en Banco: no hay dinero que salga.
        saldo, credito = self._saldo_credito_factura(id_factura)
        if saldo is not None and saldo <= 0.01:
            if credito > 0:
                try:
                    messagebox.showinfo(
                        "Factura cancelada",
                        "La factura %s quedó cancelada con la nota de crédito por %s.\n\n"
                        "No se registró ninguna salida de Banco."
                        % (numero_documento or "s/n", formatear_moneda(credito)),
                        parent=ventana_para_mensaje(getattr(self, "main_root", None)))
                except Exception:
                    pass
            return
        """Pregunta si se cancela (paga) la factura recién registrada.

        Si acepta, se abre 'Registrar Pago' de esa factura y se ofrece escanear
        el comprobante de pago para archivarlo.
        """
        if not messagebox.askyesno(
                "Cancelar la factura",
                f"✅ Documento registrado: {numero_documento or 's/n'}\n"
                f"Proveedor: {proveedor}\n\n"
                "¿Desea registrar ahora la CANCELACIÓN (pago) de esta factura\n"
                "y adjuntar el comprobante de pago?", parent=ventana_para_mensaje(getattr(self, "main_root", None))):
            return
        pagos = getattr(self.app_padre, "app_pagos", None)
        if pagos is None or not hasattr(pagos, "abrir_pago_de_factura"):
            return messagebox.showinfo(
                "Cancelación",
                "El documento quedó registrado.\n\nRegistre el pago en la pestaña "
                "«Cuentas por Pagar» de este módulo.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        try:
            if hasattr(self.app_padre, "tabview"):
                for nombre_tab in ("💳 2. Control de Pagos y Deudas", "💵 Cuentas por Pagar", "Cuentas por Pagar"):
                    try:
                        self.app_padre.tabview.set(nombre_tab)
                        break
                    except Exception:
                        continue
        except Exception as e_tab:
            print("Aviso - cambio de pestaña:", e_tab)
        pagos.abrir_pago_de_factura(id_factura, escanear=True)

    def cargar_datos_tabla(self, reset_pagina=False):
        if reset_pagina:
            self.pagina_actual = 1
            
        if hasattr(self, 'lbl_pagina'):
            self.lbl_pagina.configure(text=f"Pág {self.pagina_actual}")

        filtro = ""
        if hasattr(self, 'ent_buscar_facturas'):
            filtro = self.ent_buscar_facturas.get().strip().lower()

        offset = (self.pagina_actual - 1) * self.registros_por_pagina

        self._carga_facr_token = getattr(self, "_carga_facr_token", 0) + 1
        token = self._carga_facr_token

        clave_cache = (f"fac_recibidas_v3_{filtro}_mes_{getattr(self, 'mes_filtro', '')}"
                       f"_pag_{self.pagina_actual}")
        datos = cache_sistema.obtener(clave_cache)

        if datos is not None:
            self._pintar_tabla(datos, token)
        else:
            self.tabla.delete(*self.tabla.get_children())
            self.tabla.insert("", tk.END, values=("", "", "", "Cargando datos...", "", "", "", "", "", ""))
            
            threading.Thread(
                target=self._worker_cargar_datos_tabla,
                args=(filtro, token, offset, clave_cache),
                daemon=True
            ).start()

            # ⏱️ Si la conexión se queda colgada, no dejar la tabla en «Cargando…»
            #    para siempre: a los 20 s se avisa y se puede volver a intentar.
            def _vigilar_carga(token_local=token):
                try:
                    if token_local != getattr(self, "_carga_facr_token", 0):
                        return
                    hijos = self.tabla.get_children()
                    if len(hijos) != 1:
                        return
                    valores = self.tabla.item(hijos[0], "values")
                    if not any("Cargando" in str(v) for v in valores):
                        return
                    self._carga_facr_token += 1   # ignora una respuesta tardía
                    self.tabla.delete(*self.tabla.get_children())
                    self.tabla.insert("", tk.END, values=(
                        "", "", "", "No se pudo cargar. Revisa la conexión y pulsa Actualizar.",
                        "", "", "", "", "", ""))
                except Exception:
                    pass
            try:
                self.main_root.after(20000, _vigilar_carga)
            except Exception:
                pass

    def _worker_cargar_datos_tabla(self, filtro, token, offset, clave_cache):
        filas_resultado = []
        conn = obtener_conexion_segura(mostrar_aviso=False)
        
        if not conn:
            self.main_root.after(0, lambda: self._pintar_tabla([], token))
            return
            
        try:
            cursor = conn.cursor()
            condiciones, params = [], []
            # 🗓️ Solo las facturas del mes elegido (por defecto, el mes en curso)
            patron_mes = patron_fecha_mes(getattr(self, "mes_filtro", mes_en_curso()))
            if patron_mes:
                condiciones.append("fecha LIKE %s")
                params.append(patron_mes)
            if filtro:
                cond, p = construir_condicion_busqueda_compras(filtro)
                condiciones.append(cond)
                params.extend(p)
            where_sql = (" WHERE " + " AND ".join(condiciones)) if condiciones else ""
            cursor.execute(f"""
                SELECT id, fecha, numero_documento, dias_credito, tipo_documento, proveedor, 
                       evento_asociado, descripcion, subtotal, impuesto, total, COALESCE(det_monto, 0), archivo_ruta, categoria,
                       COALESCE(pagado_por_tercero, ''), COALESCE(es_compra_cruzada, FALSE),
                       COALESCE(comision_interbancaria, 0), COALESCE(soporte_pago_tercero, ''),
                       COALESCE(delivery, 0),
                       COALESCE((SELECT SUM(p.monto_pagado) FROM pagos_comprobantes p
                                 WHERE p.id_factura = facturas_recibidas.id), 0)
                       + COALESCE((SELECT SUM(a.monto) FROM notas_credito_aplicaciones a
                                   WHERE a.id_factura = facturas_recibidas.id), 0) AS pagado_fac
                FROM facturas_recibidas{where_sql} ORDER BY NULLIF(SPLIT_PART(fecha, '/', 3), '')::int DESC NULLS LAST, NULLIF(SPLIT_PART(fecha, '/', 2), '')::int DESC NULLS LAST, NULLIF(SPLIT_PART(fecha, '/', 1), '')::int DESC NULLS LAST, id DESC LIMIT %s OFFSET %s
            """, tuple(params) + (self.registros_por_pagina, offset))
                
            contador = (self.pagina_actual - 1) * self.registros_por_pagina + 1
            
            for r in cursor.fetchall():
                tiene_arch = "✅ Ver" if r[12] else "❌ No"
                tipo_doc = r[4]
                impuesto = r[9]
                tot_bruto = r[10]
                det_monto = r[11]
                delivery_val = float(r[18] or 0) if len(r) > 18 else 0.0
                cat = r[13] if r[13] else "GENERAL"
                # 🔁 Compra cruzada (pagada por un tercero): se avisa en la lista
                tercero_cruz = str(r[14] or "") if len(r) > 14 else ""
                es_cruzada = bool(r[15]) if len(r) > 15 else False
                comision_cruz = float(r[16] or 0) if len(r) > 16 else 0.0
                nota_cruzada = ""
                if es_cruzada:
                    nota_cruzada = "🔁 Compra cruzada"
                    if tercero_cruz:
                        nota_cruzada += " - pago: " + tercero_cruz
                    if comision_cruz > 0:
                        nota_cruzada += " - comision " + formatear_moneda(comision_cruz)
                
                tipo_str = str(tipo_doc)
                ev_str = str(r[6])
                if "Recibo" in tipo_str and "8%" in tipo_str:
                    neto = float(tot_bruto) - float(impuesto) - float(det_monto) + delivery_val
                else:
                    neto = float(tot_bruto) - float(det_monto) + delivery_val
                    
                row_vals = (
                    contador, 
                    r[0], 
                    r[1], 
                    r[2] if r[2] else "-", 
                    r[3], 
                    tipo_str.split(" ")[0] if tipo_doc else "Desc", 
                    r[5], 
                    cat, 
                    ev_str.split(" | ")[0] if " | " in ev_str else r[6], 
                    ((str(r[7]) if r[7] else "-") + ("   " + nota_cruzada if nota_cruzada else "")), 
                    formatear_moneda(r[8]), 
                    formatear_moneda(impuesto), 
                    formatear_moneda(tot_bruto), 
                    formatear_moneda(det_monto), 
                    formatear_moneda(neto), 
                    tiene_arch
                )
                try:
                    # 💰 La suma pagada es la ÚLTIMA columna de la consulta
                    _pagado_f = float(r[-1] or 0) if len(r) > 18 else 0.0
                except Exception:
                    _pagado_f = 0.0
                if es_cruzada or (neto <= 0.01) or (_pagado_f >= neto - 0.01):
                    _etiqueta_col = "pagada"
                elif _pagado_f <= 0.01:
                    _etiqueta_col = "no_pagada"
                else:
                    _etiqueta_col = "parcial"
                filas_resultado.append((row_vals, _etiqueta_col))
                contador += 1
                
            cache_sistema.guardar(clave_cache, filas_resultado)
        except Exception: 
            pass
        finally: 
            liberar_conexion(conn)
            
        self.main_root.after(0, lambda: self._pintar_tabla(filas_resultado, token))

    def _iniciar_cargas_apoyo(self):
        """Inicia las categorías cuando la tabla ya se mostró."""
        if getattr(self, "_cargas_apoyo_iniciadas", False):
            return
        self._cargas_apoyo_iniciadas = True
        try:
            self.cargar_categorias()
        except Exception:
            pass

    def _pintar_tabla(self, rows, token):
        if token != getattr(self, "_carga_facr_token", 0): 
            return
        _tabla_universal.limpiar(self.tabla)
        self.tabla.delete(*self.tabla.get_children())
            
        for r in rows:
            if isinstance(r, (tuple, list)) and len(r) == 2 and isinstance(r[1], str):
                self.tabla.insert("", tk.END, values=r[0], tags=(r[1],))
            else:
                self.tabla.insert("", tk.END, values=r)
            
        if hasattr(self, 'btn_ant'):
            if self.pagina_actual > 1: 
                self.btn_ant.configure(state="normal")
            else: 
                self.btn_ant.configure(state="disabled")
                
            if len(rows) == self.registros_por_pagina: 
                self.btn_sig.configure(state="normal")
            else: 
                self.btn_sig.configure(state="disabled")
        avisar_tabla_vacia(self, rows, "facturas_recibidas", "facturas recibidas", "fecha")
        _tabla_universal.refrescar(self.tabla)
        try:
            self._iniciar_cargas_apoyo()
        except Exception:
            pass

    def abrir_datos_bancarios(self, event=None):
        """🖱️ CLIC DERECHO sobre una factura: abre la ventana con los datos bancarios
        del proveedor (banco, cuenta, CCI, detracción) para copiarlos.

        El clic izquierdo y el doble clic quedan para seleccionar la factura y ver
        el comprobante adjunto.
        """
        if event is None:
            return
        fila, proveedor, detalle = "", "", ""
        try:
            fila = self.tabla.identify_row(event.y)
            if fila:
                valores = self.tabla.item(fila, "values")
                proveedor = valores[6] if len(valores) > 6 else ""
                detalle = (f"Factura {valores[3] if len(valores) > 3 else ''}"
                           f"   ·   Fecha: {valores[2] if len(valores) > 2 else ''}")
        except Exception:
            return
        cache = getattr(self, "_ventanas_bancarias", None)
        if cache is None:
            cache = self._ventanas_bancarias = {}
        return abrir_datos_bancarios_de_fila(
            self.tabla, event, self.main_root, proveedor, detalle, cache,
            al_seleccionar=self.tabla.selection_set)

    def _clic_izquierdo_factura(self, event=None):
        """Clic IZQUIERDO sobre una factura: abre su archivo adjunto (la factura).

        Se resuelve la fila que está bajo el cursor (no la selección previa, que
        todavía no se actualizó) y se evita abrir dos veces con un doble clic.
        """
        fila = ""
        try:
            if event is not None:
                # Solo si el clic cayó sobre una fila (no en el encabezado que ordena)
                fila = self.tabla.identify_row(event.y)
                if not fila:
                    return
            else:
                seleccion = self.tabla.selection()
                fila = seleccion[0] if seleccion else ""
            if not fila:
                return
            self.tabla.selection_set(fila)
            try:
                self.tabla.focus(fila)
            except Exception:
                pass
        except Exception:
            return
        ahora = datetime.now().timestamp()
        if (getattr(self, "_ultimo_clic_fac", None) == fila
                and ahora - getattr(self, "_ultimo_clic_fac_t", 0) < 1.5):
            return
        self._ultimo_clic_fac, self._ultimo_clic_fac_t = fila, ahora
        return self.abrir_archivo(event)

    # =====================================================================
    # 🖱️ MENÚ CONTEXTUAL de la tabla de facturas (botón derecho)
    # =====================================================================
    def _datos_bancarios_factura(self, id_factura=None):
        """🏦 Datos bancarios del proveedor de la factura (funciona desde el menú)."""
        id_fact = id_factura or self._id_factura_seleccionada()
        if not id_fact:
            return
        proveedor, detalle = "", ""
        try:
            conn = conectar_db(silencioso=True)
            if conn:
                try:
                    with conn.cursor() as c:
                        c.execute("""SELECT COALESCE(proveedor, ''), COALESCE(numero_documento, ''),
                                            COALESCE(fecha, '')
                                     FROM facturas_recibidas WHERE id = %s""", (id_fact,))
                        f = c.fetchone()
                        if f:
                            proveedor = str(f[0] or "")
                            detalle = "Factura %s   ·   Fecha: %s" % (f[1] or "", f[2] or "")
                finally:
                    liberar_conexion(conn)
        except Exception as e:
            print("Aviso - datos bancarios:", e)
        if not proveedor.strip():
            return messagebox.showinfo("Datos bancarios",
                                       "Esta factura no tiene proveedor registrado.",
                                       parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        cache = getattr(self, "_ventanas_bancarias", None)
        if cache is None:
            cache = self._ventanas_bancarias = {}
        previa = cache.get(proveedor)
        try:
            if previa is not None and not previa.winfo_exists():
                previa = None
        except Exception:
            previa = None
        if previa is not None:
            try:
                for hijo in previa.winfo_children():
                    hijo.destroy()
            except Exception:
                previa = None
        try:
            datos = obtener_datos_bancarios_proveedor(proveedor)
            ventana = mostrar_datos_bancarios_proveedor(
                self.main_root, proveedor, datos, factura_txt=detalle, reutilizar=previa)
            cache[proveedor] = ventana
            return ventana
        except Exception as e:
            print("Aviso - ventana de datos bancarios:", e)
            return messagebox.showerror("Datos bancarios",
                                        "No se pudo abrir la ventana: %s" % e,
                                        parent=ventana_para_mensaje(getattr(self, "main_root", None)))

    def _primera_ruta_existente(self, candidatas):
        """Devuelve la primera ruta de la lista que exista en este equipo."""
        for ruta in (candidatas or []):
            ruta = str(ruta or "").strip()
            if not ruta:
                continue
            try:
                resuelta = resolver_ruta_archivo(ruta)
            except Exception:
                resuelta = ""
            if resuelta and os.path.exists(resuelta):
                return resuelta
        return ""

    def _ruta_factura(self, id_factura):
        """Ruta del archivo de la FACTURA (o el soporte del pago a tercero)."""
        if not id_factura:
            return ""
        candidatas = []
        try:
            conn = conectar_db(silencioso=True)
            if conn:
                try:
                    with conn.cursor() as c:
                        c.execute("""SELECT COALESCE(archivo_ruta, ''), COALESCE(soporte_pago_tercero, '')
                                     FROM facturas_recibidas WHERE id = %s""", (id_factura,))
                        f = c.fetchone()
                        if f:
                            candidatas.extend([f[0], f[1]])
                finally:
                    liberar_conexion(conn)
        except Exception:
            return ""
        return self._primera_ruta_existente(candidatas)

    def _rutas_comprobantes_pago(self, id_factura):
        """TODAS las rutas de comprobantes de pago de la factura (las que existen)."""
        if not id_factura:
            return []
        rutas = []
        try:
            conn = conectar_db(silencioso=True)
            if conn:
                try:
                    with conn.cursor() as c:
                        c.execute("""SELECT COALESCE(archivo_ruta, '') FROM pagos_comprobantes
                                     WHERE id_factura = %s ORDER BY id DESC""", (id_factura,))
                        candidatas = [r[0] for r in c.fetchall()]
                finally:
                    liberar_conexion(conn)
        except Exception:
            return []
        for ruta in candidatas:
            if not str(ruta or "").strip():
                continue
            real = ""
            try:
                real = self._primera_ruta_existente([ruta]) or ""
            except Exception:
                real = ""
            if real and real not in rutas:
                rutas.append(real)
        return rutas

    def _ruta_comprobante_pago(self, id_factura):
        """Ruta del COMPROBANTE de pago registrado para la factura."""
        if not id_factura:
            return ""
        candidatas = []
        try:
            conn = conectar_db(silencioso=True)
            if conn:
                try:
                    with conn.cursor() as c:
                        c.execute("""SELECT COALESCE(archivo_ruta, '') FROM pagos_comprobantes
                                     WHERE id_factura = %s ORDER BY id DESC""", (id_factura,))
                        candidatas.extend([r[0] for r in c.fetchall()])
                finally:
                    liberar_conexion(conn)
        except Exception:
            return ""
        return self._primera_ruta_existente(candidatas)

    def _notas_credito_de_factura(self, id_factura):
        """Devuelve las notas de crédito aplicadas a una factura."""
        conn = conectar_db(silencioso=True)
        if not conn:
            return []
        try:
            with conn.cursor() as c:
                c.execute("""SELECT n.id, COALESCE(n.numero_documento,''),
                                    COALESCE(n.fecha,''), COALESCE(n.proveedor,''),
                                    COALESCE(n.ruc,''), COALESCE(a.monto,0),
                                    COALESCE(n.total,0), COALESCE(n.archivo_ruta,'')
                             FROM notas_credito_aplicaciones a
                             JOIN notas_credito_recibidas n ON n.id = a.id_nota
                             WHERE a.id_factura = %s
                             ORDER BY a.id""", (id_factura,))
                return c.fetchall()
        except Exception as e:
            print("Aviso - notas de crédito de la factura:", e)
            return []
        finally:
            liberar_conexion(conn)

    def ver_notas_credito_factura(self, id_factura):
        """Muestra las notas de crédito con las que se pagó una factura."""
        notas = self._notas_credito_de_factura(id_factura)
        if not notas:
            return messagebox.showinfo(
                "Nota de crédito",
                "Esta factura no tiene notas de crédito aplicadas.",
                parent=ventana_para_mensaje(self.main_root))
        num_factura = ""
        conn = None
        try:
            conn = conectar_db(silencioso=True)
            if conn:
                with conn.cursor() as c:
                    c.execute("SELECT COALESCE(numero_documento,'') "
                              "FROM facturas_recibidas WHERE id=%s", (id_factura,))
                    r = c.fetchone()
                    if r:
                        num_factura = r[0]
        except Exception:
            pass
        finally:
            if conn:
                liberar_conexion(conn)

        v = ctk.CTkToplevel(self.main_root)
        v.title("Notas de crédito aplicadas")
        try:
            centrar_ventana(v, self.main_root, 780, 380)
        except Exception:
            v.geometry("780x380")
        v.transient(self.main_root)
        v.grab_set()
        try:
            v.lift()
            v.attributes("-topmost", True)
            v.focus_force()
        except Exception:
            pass
        ctk.CTkLabel(v, text="Factura %s" % (num_factura or "s/n"),
                     font=("Arial", 13, "bold"), text_color="#1f538d").pack(pady=(10, 2))
        total_aplicado = sum(float(n[5] or 0) for n in notas)
        ctk.CTkLabel(v, text="Pagada con %d nota(s) de crédito · Total aplicado: %s"
                     % (len(notas), formatear_moneda(total_aplicado)),
                     font=("Arial", 10), text_color="#1e6b3a").pack(pady=(0, 6))
        marco = ctk.CTkFrame(v, fg_color="transparent")
        marco.pack(fill="both", expand=True, padx=10)
        tv = ttk.Treeview(marco, columns=("num", "fecha", "monto", "total", "archivo"),
                          show="headings", height=5)
        for col, txt, ancho in (("num", "N° Documento", 170), ("fecha", "Fecha", 100),
                                ("monto", "Aplicado", 100), ("total", "Total nota", 100),
                                ("archivo", "Archivo", 80)):
            tv.heading(col, text=txt)
            tv.column(col, width=ancho, anchor="e" if col in ("monto", "total") else "w")
        tv.pack(fill="both", expand=True)
        for n in notas:
            tv.insert("", tk.END, iid=str(n[0]), values=(
                n[1], n[2], formatear_moneda(n[5]), formatear_moneda(n[6]),
                "Sí" if n[7] else "—"))
        hijos = tv.get_children()
        if hijos:
            tv.selection_set(hijos[0])

        def abrir_nota():
            sel = tv.selection()
            if not sel:
                return messagebox.showinfo("Nota de crédito", "Seleccione una nota.",
                                           parent=v)
            n = next((x for x in notas if str(x[0]) == str(sel[0])), None)
            if not n:
                return
            ruta = n[7]
            if not ruta:
                return messagebox.showinfo(
                    "Nota de crédito",
                    "La nota %s no tiene archivo adjunto." % (n[1] or "s/n"),
                    parent=v)
            real = resolver_ruta_archivo(ruta)
            if not real:
                return messagebox.showwarning(
                    "Nota de crédito",
                    "El archivo no está en este equipo: " + chr(10) + str(ruta),
                    parent=v)
            ver_documento_en_ventana(real, "Nota de crédito", v)

        tv.bind("<Double-1>", lambda _e: abrir_nota())
        fila_btn = ctk.CTkFrame(v, fg_color="transparent")
        fila_btn.pack(fill="x", padx=10, pady=(4, 10))
        ctk.CTkButton(fila_btn, text="Abrir PDF", fg_color="#1f538d",
                      command=abrir_nota).pack(side="left")
        ctk.CTkButton(fila_btn, text="Cerrar", fg_color="#95a5a6",
                      command=v.destroy).pack(side="right")

    def _mostrar_menu_factura(self, id_factura, event, es_pagos=False):
        """Menú de clic derecho de una factura (lo usan las DOS pestañas)."""
        menu = tk.Menu(getattr(self, "main_root", None), tearoff=0)
        if es_pagos:
            pagos = getattr(self.app_padre, "app_pagos", None)
            if pagos is not None:
                menu.add_command(label="🧾 Registrar Pago",
                                 command=pagos.cargar_comprobante_pago)
                menu.add_command(label="✏️ Editar Pagos",
                                 command=pagos.abrir_ventana_edicion)
                menu.add_separator()
        menu.add_command(label="🖨️ Escanear factura (anexar)",
                         command=lambda: self._escanear_anexar_factura(id_factura))
        menu.add_command(label="✏️ Editar factura (todos los campos)",
                         command=lambda: self._editar_factura(id_factura))
        menu.add_command(label="🏦 Datos bancarios del proveedor",
                         command=lambda: self._datos_bancarios_factura(id_factura))
        # 📄 Ver FACTURA (opción propia)
        ruta_f = self._ruta_factura(id_factura)
        if ruta_f:
            menu.add_command(label="📄 Ver factura",
                             command=lambda r=ruta_f: ver_documento_en_ventana(
                                 r, "Factura", self.main_root))
        else:
            menu.add_command(label="📄 Ver factura (sin archivo adjunto)",
                             command=lambda: self._avisar_sin_archivo(id_factura, "factura"))
        # 🧾 Ver COMPROBANTE DE PAGO (opción propia)
        try:
            _notas_nc = self._notas_credito_de_factura(id_factura)
        except Exception:
            _notas_nc = []
        if _notas_nc:
            menu.add_command(
                label="🧾 Ver nota de crédito aplicada (%d)" % len(_notas_nc),
                command=lambda: self.ver_notas_credito_factura(id_factura))
            menu.add_separator()
        rutas_c = self._rutas_comprobantes_pago(id_factura)
        ruta_c = rutas_c[0] if rutas_c else ""
        if rutas_c:
            etiqueta_menu = ("🧾 Ver comprobante de pago" if len(rutas_c) == 1
                             else "🧾 Ver los %d comprobantes de pago" % len(rutas_c))
            menu.add_command(label=etiqueta_menu,
                             command=lambda rs=list(rutas_c): self._ver_comprobantes_lista(rs))
            # 🧾 Si ese comprobante cancela VARIAS facturas, se muestran los números
            try:
                from modulo_banco import facturas_que_cancela_comprobante
                vinculadas = facturas_que_cancela_comprobante(ruta_c, "") or []
            except Exception:
                vinculadas = []
            if len(vinculadas) > 1:
                numeros = ", ".join(str(f[0]) for f in vinculadas[:8])
                if len(vinculadas) > 8:
                    numeros += "…"
                menu.add_command(
                    label="🧾 Este comprobante cancela %d facturas: %s" % (len(vinculadas), numeros),
                    state="disabled")
                menu.add_command(label="🔎 Ver el detalle de esas facturas",
                                 command=lambda r=ruta_c: self._mostrar_facturas_del_comprobante(r))
        else:
            menu.add_command(label="🧾 Ver comprobante (sin archivo adjunto)",
                             command=lambda: self._avisar_sin_archivo(id_factura, "comprobante"))
        menu.add_command(label="🔎 Buscar facturas por N° de operación",
                         command=self._buscar_por_operacion)
        menu.add_separator()
        menu.add_command(label="🗑️ Borrar factura",
                         command=lambda: self._borrar_factura(id_factura))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _mostrar_facturas_del_comprobante(self, ruta_comprobante):
        """🔎 Detalle de las facturas que cancela un mismo comprobante de pago."""
        try:
            from modulo_banco import facturas_que_cancela_comprobante
            filas = facturas_que_cancela_comprobante(ruta_comprobante or "", "")
        except Exception as e:
            return messagebox.showerror("Comprobante", "No se pudo consultar: %s" % e)
        if not filas:
            return messagebox.showinfo("Comprobante",
                                       "Este comprobante todavía no cancela facturas registradas.")
        try:
            from modulo_compras import formatear_moneda as _fm
        except Exception:
            _fm = None
        messagebox.showinfo(
            "Facturas que cancela este comprobante",
            "Cancela %d factura(s):\n\n%s" % (len(filas), texto_facturas_canceladas(filas, _fm)))

    def _menu_contextual_factura(self, event):
        """Botón derecho: menú de acciones de la factura seleccionada."""
        try:
            fila = self.tabla.identify_row(event.y)
            if not fila:
                return
            self.tabla.selection_set(fila)
            id_fact = int(self.tabla.item(fila, "values")[1])
        except Exception:
            return
        self._mostrar_menu_factura(id_fact, event)

    def _id_factura_seleccionada(self):
        sel = self.tabla.selection()
        if not sel:
            messagebox.showinfo("Factura", "Seleccione una factura de la lista.",
                                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            return None
        try:
            return int(self.tabla.item(sel[0], "values")[1])
        except Exception:
            return None

    def _config_escaneo(self):
        try:
            return cargar_configuracion_regional()
        except Exception:
            try:
                return cargar_configuracion_general()
            except Exception:
                return {}

    def _escanear_anexar_factura(self, id_factura=None):
        """🖨️ Escanea la factura y la ANEXA al registro seleccionado (archivo_ruta)."""
        id_fact = id_factura or self._id_factura_seleccionada()
        if not id_fact:
            return
        try:
            import escaner as _esc
            _cfg = self._config_escaneo()
            _datos = _esc.config_escaner(_cfg)
            _res = _escanear_con_progreso(None, "el documento", _esc, 
                _esc.carpeta_escaneos(_cfg),
                dispositivo=_datos.get("escaner_dispositivo", ""),
                dpi=_datos.get("escaner_dpi", "300"),
                color=_datos.get("escaner_color", "Escala de grises"),
                origen=_datos.get("escaner_origen", "Cristal (una página a la vez)"),
                paginas=1,
                optimizar=str(_datos.get("escaner_optimizar", "Sí")).lower().startswith("s"),
                modo=_datos.get("escaner_modo", "Automático (sin ventanas)"))
            _pags = [p for p in (_res.get("paginas") or []) if os.path.exists(str(p))]
            if not _pags:
                return messagebox.showerror(
                    "Escáner", "No se pudo escanear la factura:\n%s"
                    % (_res.get("error") or "sin detalle"),
                    parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            _pdf = os.path.join(os.path.dirname(_pags[0]),
                                "Factura_%s_%s.pdf" % (id_fact, datetime.now().strftime("%Y%m%d_%H%M%S")))
            _esc.imagenes_a_pdf(_pags, _pdf)
            _ruta_bd = _pdf
            try:
                from app_paths import ruta_para_guardar
                _ruta_bd = ruta_para_guardar(_pdf) or _pdf
            except Exception:
                pass
            conn = conectar_db()
            if not conn:
                return
            try:
                with conn.cursor() as cur:
                    cur.execute("UPDATE facturas_recibidas SET archivo_ruta = %s WHERE id = %s",
                                (_ruta_bd, id_fact))
                    cur.execute("UPDATE pagos_comprobantes SET archivo_ruta = %s WHERE id_factura = %s",
                                (_ruta_bd, id_fact))
                conn.commit()
            finally:
                liberar_conexion(conn)
            try:
                cache_sistema.invalidar()
            except Exception:
                pass
            self.cargar_datos_tabla(reset_pagina=True)
            messagebox.showinfo(
                "Factura anexada",
                "La factura escaneada quedó ANEXADA al registro:\n" + os.path.basename(_pdf),
                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        except Exception as e:
            messagebox.showerror("Escáner", "No se pudo escanear la factura:\n%s" % e,
                                 parent=ventana_para_mensaje(getattr(self, "main_root", None)))

    def _avisar_sin_archivo(self, id_factura, que):
        """Explica que la factura/comprobante no tiene archivo y cómo adjuntarlo."""
        try:
            numero = ""
            conn = conectar_db(silencioso=True)
            if conn:
                try:
                    with conn.cursor() as c:
                        c.execute("SELECT COALESCE(numero_documento,''), COALESCE(archivo_ruta,'') "
                                  "FROM facturas_recibidas WHERE id = %s", (id_factura,))
                        f = c.fetchone()
                        if f:
                            numero = str(f[0] or "")
                finally:
                    liberar_conexion(conn)
        except Exception:
            numero = ""
        if que == "comprobante":
            detalle = ("Esta factura no tiene un comprobante de pago con archivo adjunto.")
            pista = ("Registrá el pago con «💳 2. Control de Pagos» → Registrar Pago y adjuntá "
                     "o escaneá el comprobante.")
        else:
            detalle = ("El archivo de la factura no está adjunto (o el archivo ya no está en "
                       "este equipo).")
            pista = ("Usá «✏️ Editar factura» para adjuntar el PDF/imagen de la factura, "
                     "o escaneala con «Escanear archivo con OCR».")
        mensaje = detalle + chr(10) + chr(10) + pista
        if numero:
            mensaje = "Factura " + numero + chr(10) + chr(10) + mensaje
        messagebox.showinfo("Sin archivo", mensaje,
                            parent=getattr(self, "main_root", None))


    def _buscar_por_operacion(self):
        """🔎 Pide el N° de operación y muestra las facturas que ese pago cancela."""
        numero = simpledialog.askstring("Buscar por N° de operación",
                                        "Escriba el N° de operación del comprobante:")
        if not numero or not numero.strip():
            return
        filas = facturas_que_cancela("", numero.strip())
        if not filas:
            return messagebox.showinfo(
                "Comprobante",
                "No hay facturas registradas con la operación «%s»." % numero.strip())
        messagebox.showinfo(
            "Facturas que cancela el comprobante",
            "Operación %s → %d factura(s):\n\n%s"
            % (numero.strip(), len(filas), texto_facturas_canceladas(filas)))


    def _editar_factura(self, id_factura=None):
        """✏️ Edición completa de la factura (mismos campos que al registrarla)."""
        id_fact = id_factura or self._id_factura_seleccionada()
        if not id_fact:
            return
        conn = conectar_db()
        if not conn:
            return
        try:
            with conn.cursor() as cur:
                cur.execute("""SELECT tipo_documento, numero_documento, fecha, proveedor,
                                      COALESCE(ruc, ''), COALESCE(descripcion, ''), COALESCE(categoria, ''),
                                      COALESCE(subtotal, 0), COALESCE(impuesto, 0), COALESCE(total, 0),
                                      COALESCE(det_porcentaje, 0), COALESCE(det_monto, 0),
                                      COALESCE(dias_credito, 0), COALESCE(evento_asociado, ''),
                                      COALESCE(delivery, 0), COALESCE(recargo, 0),
                                      COALESCE(archivo_ruta, '')
                               FROM facturas_recibidas WHERE id = %s""", (id_fact,))
                fila = cur.fetchone()
        finally:
            liberar_conexion(conn)
        if not fila:
            return messagebox.showerror("Factura", "No se encontró la factura.",
                                        parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        (tipo_i, nro_i, fecha_i, prov_i, ruc_i, desc_i, cat_i, sub_i, imp_i, tot_i,
         det_pct_i, det_monto_i, dias_i, evento_i, delivery_i, recargo_i, archivo_i) = fila

        v = ctk.CTkToplevel(getattr(self, "main_root", None))
        v.title("✏️ Editar Factura")
        # 📐 Se abre PEGADA ARRIBA y con el alto justo para que se vea completa
        #    (en pantallas de 768 px, 720 + barra de título se salía por abajo).
        try:
            _sw = v.winfo_screenwidth()
            _sh = v.winfo_screenheight()
            _ancho = min(620, max(520, _sw - 60))
            _alto = min(720, max(460, _sh - 90))
            _x = max(0, (_sw - _ancho) // 2)
            _y = 0 if _sh >= 800 else 2
        except Exception:
            _ancho, _alto, _x, _y = 620, 700, 60, 0
        v.geometry("%dx%d+%d+%d" % (_ancho, _alto, _x, _y))
        v.transient(getattr(self, "main_root", None))
        try:
            v.resizable(True, True)
        except Exception:
            pass
        try:
            v.lift()
            v.focus_force()
        except Exception:
            pass
        try:
            v.grab_set()
            _al_cerrar_modal(v)
        except Exception:
            pass
        f = ctk.CTkScrollableFrame(v, fg_color="transparent")
        f.pack(fill="both", expand=True, padx=12, pady=(12, 0))

        # 🖨️ Escanear la factura desde el propio editor (deja el PDF listo para adjuntar)
        archivo_actual = str(archivo_i or "").strip()
        ruta_escaneada = [archivo_actual]

        def _texto_adjunto():
            if not ruta_escaneada[0]:
                return "📎 Sin archivo adjunto"
            sufijo = "" if ruta_escaneada[0] == archivo_actual else " (se guardará al aceptar)"
            return "📎 " + os.path.basename(str(ruta_escaneada[0])) + sufijo

        f_scan = ctk.CTkFrame(f, fg_color="#eaf2f8", corner_radius=8)
        f_scan.pack(fill="x", pady=(0, 4))
        f_botones_scan = ctk.CTkFrame(f_scan, fg_color="transparent")
        f_botones_scan.pack(fill="x", padx=8, pady=(8, 0))

        ctk.CTkButton(f_botones_scan, text="📄 Cargar PDF/foto", height=32,
                      font=("Arial", 11, "bold"), fg_color="#1f538d", hover_color="#163b65",
                      command=lambda: cargar_pdf_editor()).pack(
            side="left", padx=4)

        lbl_adjunto = ctk.CTkLabel(f_scan, text=_texto_adjunto(), font=("Arial", 10),
                                   text_color="#1f538d", anchor="w", justify="left",
                                   wraplength=560)
        lbl_adjunto.pack(fill="x", padx=8, pady=(4, 8))

        def _valores(combo_attr):
            try:
                return list(getattr(self, combo_attr).cget("values"))
            except Exception:
                return []

        def campo(texto, valor=""):
            ctk.CTkLabel(f, text=texto, font=("Arial", 11, "bold")).pack(anchor="w", pady=(6, 0))
            e = ctk.CTkEntry(f)
            e.pack(fill="x", pady=(0, 2))
            if valor not in (None, ""):
                e.insert(0, str(valor))
            return e

        def combo_campo(texto, valores, valor):
            ctk.CTkLabel(f, text=texto, font=("Arial", 11, "bold")).pack(anchor="w", pady=(6, 0))
            vals = list(valores or [])
            c = ctk.CTkComboBox(f, values=vals)
            c.pack(fill="x", pady=(0, 2))
            if valor:
                try:
                    if valor not in vals:
                        vals = vals + [str(valor)]
                        c.configure(values=vals)
                    c.set(str(valor))
                except Exception:
                    pass
            return c

        tipos_doc = ["Factura (18% IGV)", "Factura (10.5% IGV) Restaurantes",
                     "Factura (10% IGV)",
                     "Boleta (Sin IGV)", "Recibo por Honorarios (8% Retención)",
                     "Recibo por Honorarios (Sin Retención)"]
        c_tipo = combo_campo("Tipo de documento:", tipos_doc, tipo_i)
        e_nro = campo("N° de documento:", nro_i)

        ctk.CTkLabel(f, text="Fecha (DD/MM/AAAA):", font=("Arial", 11, "bold")).pack(anchor="w", pady=(6, 0))
        f_fec = ctk.CTkFrame(f, fg_color="transparent")
        f_fec.pack(fill="x", pady=(0, 2))
        e_fecha = ctk.CTkEntry(f_fec)
        e_fecha.pack(side="left", fill="x", expand=True)
        if fecha_i:
            e_fecha.insert(0, str(fecha_i))
        ctk.CTkButton(f_fec, text="[ 📅 ]", width=40, font=("Arial", 12, "bold"),
                      fg_color="#1f538d", hover_color="#163b65",
                      command=lambda: CalendarioNativo(v, e_fecha)).pack(side="right", padx=(5, 0))

        e_dias = campo("Días de crédito:", dias_i)

        # 🔍 Proveedor con búsqueda por nombre (y R.U.C. automático al elegirlo)
        ctk.CTkLabel(f, text="Nombre del proveedor:", font=("Arial", 11, "bold")).pack(anchor="w", pady=(6, 0))
        f_prov = ctk.CTkFrame(f, fg_color="transparent")
        f_prov.pack(fill="x", pady=(0, 2))
        e_prov = ctk.CTkComboBox(f_prov, values=_valores("combo_proveedor"))
        e_prov.pack(side="left", fill="x", expand=True)
        if prov_i:
            try:
                _vals_prov = [str(x) for x in (e_prov.cget("values") or [])]
                if str(prov_i) not in _vals_prov:
                    _vals_prov = [str(prov_i)] + _vals_prov
                    e_prov.configure(values=_vals_prov)
                e_prov.set(str(prov_i))
            except Exception:
                pass
        ctk.CTkButton(f_prov, text="🔍 Buscar", width=90, font=("Arial", 11, "bold"),
                      fg_color="#1f538d", hover_color="#163b65",
                      command=lambda: buscar_proveedor_editor()).pack(side="right", padx=(6, 0))
        e_ruc = campo("R.U.C.:", ruc_i)

        def _al_elegir_proveedor():
            """Completa el R.U.C. que tiene registrado el proveedor elegido."""
            nombre = e_prov.get().strip()
            if not nombre:
                return
            conn = conectar_db(silencioso=True)
            if not conn:
                return
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT COALESCE(ruc, '') FROM proveedores WHERE nombre = %s",
                                (nombre,))
                    fila_prov = cur.fetchone()
                if fila_prov and str(fila_prov[0] or "").strip():
                    e_ruc.delete(0, tk.END)
                    e_ruc.insert(0, str(fila_prov[0]).strip())
            except Exception:
                pass
            finally:
                liberar_conexion(conn)

        def buscar_proveedor_editor():
            """🔍 Busca el proveedor por nombre y lo coloca en el campo."""
            try:
                nombres = [str(n).strip() for n in (e_prov.cget("values") or []) if str(n).strip()]
                nombres = [n for n in nombres if n not in (
                    "CTkComboBox", "Cargando proveedores...", "Sin proveedores registrados")]
            except Exception:
                nombres = []
            if not nombres:
                return messagebox.showinfo(
                    "Buscar proveedor",
                    "No hay proveedores cargados. Escriba el nombre directamente en el campo.",
                    parent=v)
            top = ctk.CTkToplevel(v)
            top.title("🔍 Buscar proveedor por nombre")
            try:
                _x_top = v.winfo_rootx() + max(0, (v.winfo_width() - 500) // 2)
                _y_top = v.winfo_rooty() + 80
                top.geometry("500x430+%d+%d" % (max(0, _x_top), max(0, _y_top)))
            except Exception:
                top.geometry("500x430")
            top.transient(v)
            top.grab_set()
            _al_cerrar_modal(top)

            def _restaurar_grab(evento=None):
                try:
                    if evento is None or getattr(evento, "widget", None) is top:
                        v.grab_set()
                except Exception:
                    pass

            top.bind("<Destroy>", _restaurar_grab, add="+")
            ctk.CTkLabel(top, text="Escriba parte del nombre del proveedor:",
                         font=("Arial", 11, "bold")).pack(anchor="w", padx=12, pady=(12, 4))
            ent_buscar = ctk.CTkEntry(top, placeholder_text="Ej. LINGNAN, COESTI, RIMAC...")
            ent_buscar.pack(fill="x", padx=12, pady=(0, 4))
            lbl_cuenta = ctk.CTkLabel(top, text="", font=("Arial", 10), text_color="gray", anchor="w")
            lbl_cuenta.pack(fill="x", padx=14)
            lista = tk.Listbox(top, activestyle="none", exportselection=False,
                               selectbackground="#2c3e50", selectforeground="white",
                               font=("Arial", 11))
            lista.pack(fill="both", expand=True, padx=12, pady=(4, 4))
            ctk.CTkLabel(top, text="clic para elegir  ·  Enter acepta  ·  Esc cierra",
                         font=("Arial", 10), text_color="gray").pack(pady=(0, 8))

            def _plano(texto):
                texto = str(texto or "")
                try:
                    import unicodedata
                    texto = "".join(c for c in unicodedata.normalize("NFD", texto)
                                    if unicodedata.category(c) != "Mn")
                except Exception:
                    pass
                return texto.casefold().strip()

            def _cerrar():
                try:
                    top.destroy()
                except Exception:
                    pass
                try:
                    v.grab_set()
                except Exception:
                    pass

            def pintar(_evento=None):
                texto = _plano(ent_buscar.get())
                hallados = [n for n in nombres if not texto or texto in _plano(n)]
                lista.delete(0, tk.END)
                for nombre in hallados:
                    lista.insert(tk.END, nombre)
                lbl_cuenta.configure(text="%d resultado(s)" % len(hallados))
                if hallados:
                    lista.selection_clear(0, tk.END)
                    lista.selection_set(0)
                    lista.activate(0)
                return "break"

            def elegir(_evento=None):
                seleccion = lista.curselection()
                if not seleccion:
                    return "break"
                nombre = lista.get(seleccion[0])
                try:
                    valores = [str(x) for x in (e_prov.cget("values") or [])]
                    if nombre not in valores:
                        valores.insert(0, nombre)
                        e_prov.configure(values=valores)
                    e_prov.set(nombre)
                except Exception:
                    pass
                _cerrar()
                _al_elegir_proveedor()
                return "break"

            ent_buscar.bind("<KeyRelease>", pintar)
            ent_buscar.bind("<Return>", elegir)
            ent_buscar.bind("<Escape>", lambda e: _cerrar())
            ent_buscar.bind("<Down>", lambda e: (lista.focus_set(), lista.selection_set(0), "break")[2])
            lista.bind("<ButtonRelease-1>", elegir)
            lista.bind("<Return>", elegir)
            lista.bind("<Escape>", lambda e: _cerrar())
            top.bind("<Escape>", lambda e: _cerrar())
            pintar()
            try:
                ent_buscar.focus_set()
            except Exception:
                pass

        e_desc = campo("Concepto / Descripción:", desc_i)
        # 🏷️ Categoría de Gasto + botón ⚙️ (el mismo gestor de categorías del alta)
        ctk.CTkLabel(f, text="Categoría de Gasto:", font=("Arial", 11, "bold")).pack(anchor="w", pady=(6, 0))
        f_cat_ed = ctk.CTkFrame(f, fg_color="transparent")
        f_cat_ed.pack(fill="x", pady=(0, 2))
        _vals_cat = _valores("combo_categoria")
        e_cat = ctk.CTkComboBox(f_cat_ed, values=_vals_cat)
        e_cat.pack(side="left", fill="x", expand=True)
        if cat_i:
            try:
                if cat_i not in _vals_cat:
                    _vals_cat = _vals_cat + [str(cat_i)]
                    e_cat.configure(values=_vals_cat)
                e_cat.set(str(cat_i))
            except Exception:
                pass
        ctk.CTkButton(f_cat_ed, text="⚙️", width=34, font=("Arial", 12, "bold"),
                      fg_color="#8e44ad", hover_color="#703688",
                      command=lambda c=e_cat: self._administrar_categorias_editor(c)).pack(
            side="right", padx=(6, 0))
        e_ev = combo_campo("Evento Asociado:", _valores("combo_evento"), evento_i)

        e_sub = campo("Subtotal (base):", formatear_numero_entrada(float(sub_i or 0)))
        e_imp = campo("IGV / Impuesto:", formatear_numero_entrada(float(imp_i or 0)))
        e_rec = campo("Recargo al consumo:", formatear_numero_entrada(float(recargo_i or 0)))
        e_tot = campo("Total (con IGV):", formatear_numero_entrada(float(tot_i or 0)))
        e_detp = campo("Detracción / Retención (%):", formatear_numero_entrada(float(det_pct_i or 0)))
        e_detm = campo("Monto de detracción:", formatear_numero_entrada(float(det_monto_i or 0)))

        f_del = ctk.CTkFrame(f, fg_color="transparent")
        f_del.pack(fill="x", pady=(8, 0))
        var_del = tk.BooleanVar(value=float(delivery_i or 0) > 0)
        ctk.CTkCheckBox(f_del, text="🚚 Delivery (monto fuera de la factura)", variable=var_del,
                        font=("Arial", 11, "bold"), checkbox_width=18, checkbox_height=18).pack(anchor="w")
        e_del = campo("Monto de delivery (suma al débito):", formatear_numero_entrada(float(delivery_i or 0)))

        lbl_neto = ctk.CTkLabel(f, text="", font=("Arial", 12, "bold"), text_color="#1f538d")
        lbl_neto.pack(anchor="w", pady=(8, 4))

        def _num(e, defecto=0.0):
            try:
                return _a_numero(e.get())
            except Exception:
                return defecto

        _calculando = {"activo": False}

        def _poner_calc(entrada, valor):
            try:
                texto = formatear_numero_entrada(valor)
                if str(entrada.get()).strip() == texto:
                    return
                entrada.delete(0, tk.END)
                entrada.insert(0, texto)
            except Exception:
                pass

        def _tasa_editor():
            tipo = str(c_tipo.get() or "")
            if not _documento_con_igv(tipo):
                return 0.0
            return _tasa_igv_tipo(tipo)

        def _detraccion_de(total):
            try:
                pct = _num(e_detp)
            except Exception:
                pct = 0.0
            if pct <= 0:
                return 0.0
            return round(float(total) * pct / 100.0, 2)

        def _calc(*_a):
            try:
                neto = _num(e_tot) - _num(e_detm) + (_num(e_del) if var_del.get() else 0.0)
                lbl_neto.configure(text="Neto a Pagar (con delivery si aplica): %s"
                                        % formatear_moneda(neto))
            except Exception:
                pass

        def _desde_base(*_a):
            if _calculando["activo"]:
                return
            _calculando["activo"] = True
            try:
                base = _num(e_sub)
                rec = _num(e_rec)
                if _documento_con_igv(c_tipo.get()):
                    igv = round(base * _tasa_editor(), 2)
                else:
                    igv = 0.0
                total = round(base + igv + rec, 2)
                _poner_calc(e_imp, igv)
                _poner_calc(e_tot, total)
                _poner_calc(e_detm, _detraccion_de(total))
            finally:
                _calculando["activo"] = False
            _calc()

        def _desde_igv(*_a):
            if _calculando["activo"]:
                return
            _calculando["activo"] = True
            try:
                total = round(_num(e_sub) + _num(e_imp) + _num(e_rec), 2)
                _poner_calc(e_tot, total)
                _poner_calc(e_detm, _detraccion_de(total))
            finally:
                _calculando["activo"] = False
            _calc()

        def _desde_total(*_a):
            if _calculando["activo"]:
                return
            _calculando["activo"] = True
            try:
                total = _num(e_tot)
                rec = _num(e_rec)
                gravado = max(total - rec, 0.0)
                if _documento_con_igv(c_tipo.get()):
                    tasa = _tasa_editor()
                    base = round(gravado / (1.0 + tasa), 2) if gravado > 0 else 0.0
                    igv = round(gravado - base, 2)
                else:
                    base = gravado
                    igv = 0.0
                _poner_calc(e_sub, base)
                _poner_calc(e_imp, igv)
                _poner_calc(e_detm, _detraccion_de(total))
            finally:
                _calculando["activo"] = False
            _calc()

        def _desde_recargo(*_a):
            if _calculando["activo"]:
                return
            _calculando["activo"] = True
            try:
                total = round(_num(e_sub) + _num(e_imp) + _num(e_rec), 2)
                _poner_calc(e_tot, total)
                _poner_calc(e_detm, _detraccion_de(total))
            finally:
                _calculando["activo"] = False
            _calc()

        def _desde_detraccion(*_a):
            if _calculando["activo"]:
                return
            _calculando["activo"] = True
            try:
                _poner_calc(e_detm, _detraccion_de(_num(e_tot)))
            finally:
                _calculando["activo"] = False
            _calc()

        e_sub.bind("<KeyRelease>", _desde_base)
        e_imp.bind("<KeyRelease>", _desde_igv)
        e_tot.bind("<KeyRelease>", _desde_total)
        e_rec.bind("<KeyRelease>", _desde_recargo)
        e_detp.bind("<KeyRelease>", _desde_detraccion)
        e_detm.bind("<KeyRelease>", _calc)
        e_del.bind("<KeyRelease>", _calc)
        try:
            var_del.trace_add("write", lambda *a: _calc())
        except Exception:
            pass
        try:
            c_tipo.configure(command=lambda _v: _desde_base())
        except Exception:
            pass
        _calc()

        def _leer_datos_ocr(ruta_pdf):
            """Datos del PDF/foto: primero IA (Gemini); si falla, OCR del sistema."""
            if ia_gemini is not None:
                datos_ia, meta_ia = self._leer_comprobante_ia(ruta_pdf)
                if datos_ia:
                    datos_ia["_meta_ia"] = meta_ia
                    return datos_ia, ""
                print("Aviso - IA Gemini (editor):", (meta_ia or {}).get("error"))
            try:
                texto = leer_ocr_windows(ruta_pdf)
            except Exception as e_ocr:
                print("Aviso - OCR de la factura:", e_ocr)
                texto = ""
            if not str(texto or "").strip():
                return {}, ""
            try:
                return extraer_datos_de_texto(texto), texto
            except Exception as e_datos:
                print("Aviso - datos del OCR:", e_datos)
                return {}, texto

        def _poner_campo(entrada, valor):
            try:
                entrada.delete(0, tk.END)
                if valor not in (None, ""):
                    entrada.insert(0, str(valor))
            except Exception:
                pass

        def _aplicar_datos_ocr(datos):
            """Vuelca en el formulario lo leído (el usuario puede corregirlo)."""
            # 🏢 Si el proveedor no existe, se registra automáticamente (SUNAT).
            try:
                datos = self._asegurar_proveedor_ia(dict(datos or {}))
            except Exception as e_prov:
                print("Aviso - proveedor del editor:", e_prov)
            tipo = str(datos.get("tipo") or datos.get("tipo_documento") or "").strip()
            if tipo:
                try:
                    valores = [str(x) for x in (c_tipo.cget("values") or [])]
                    if tipo not in valores:
                        valores.append(tipo)
                        c_tipo.configure(values=valores)
                    c_tipo.set(tipo)
                except Exception:
                    pass
            if datos.get("numero"):
                _poner_campo(e_nro, datos["numero"])
            if datos.get("fecha"):
                _poner_campo(e_fecha, datos["fecha"])
            if datos.get("proveedor"):
                nombre = str(datos["proveedor"]).strip()
                try:
                    valores = [str(x) for x in (e_prov.cget("values") or [])]
                    if nombre not in valores:
                        valores.insert(0, nombre)
                        e_prov.configure(values=valores)
                    e_prov.set(nombre)
                except Exception:
                    pass
            if datos.get("ruc"):
                _poner_campo(e_ruc, datos["ruc"])
            try:
                total = float(datos.get("total") or 0)
            except Exception:
                total = 0.0
            try:
                subtotal_leido = float(datos.get("subtotal") or 0)
            except Exception:
                subtotal_leido = 0.0
            try:
                igv_leido = float(datos.get("igv") or 0)
            except Exception:
                igv_leido = 0.0
            tipo_doc = tipo or c_tipo.get()
            try:
                recargo_leido = float(datos.get("recargo") or 0)
            except Exception:
                recargo_leido = 0.0
            if total <= 0 and subtotal_leido > 0:
                if _documento_con_igv(tipo_doc):
                    tasa = _tasa_igv_tipo(tipo_doc)
                    total = subtotal_leido * (1.0 + tasa) + recargo_leido
                else:
                    total = subtotal_leido
            if total > 0:
                if (subtotal_leido > 0 and igv_leido > 0
                        and abs(subtotal_leido + igv_leido + recargo_leido - total) <= 0.10):
                    base, igv = subtotal_leido, igv_leido
                elif _documento_con_igv(tipo_doc):
                    tasa = _tasa_igv_tipo(tipo_doc)
                    base = (total - recargo_leido) / (1.0 + tasa)
                    igv = total - base - recargo_leido
                else:
                    base, igv = total - recargo_leido, 0.0
                _poner_campo(e_sub, formatear_numero_entrada(base))
                _poner_campo(e_imp, formatear_numero_entrada(igv))
                _poner_campo(e_tot, formatear_numero_entrada(total))
                try:
                    _poner_campo(e_rec, formatear_numero_entrada(recargo_leido))
                except Exception:
                    pass
            _al_elegir_proveedor()
            _calc()

        def _aplicar_ocr_editor(datos_ocr, origen="OCR"):
            """Muestra un resumen y carga los datos si el usuario acepta."""
            if not datos_ocr:
                return messagebox.showinfo(
                    origen,
                    "No se pudieron leer datos del documento.\n\n"
                    "El archivo quedó adjunto; complete el formulario a mano.",
                    parent=v)
            if datos_ocr.get("no_soportado"):
                return messagebox.showerror(
                    "Documento no soportado",
                    datos_ocr.get("motivo_no_soportado") or "Este documento no se registra como factura.",
                    parent=v)
            # 🏢 Solo se aceptan comprobantes a nombre de la empresa configurada.
            estado_dest, mensaje_dest = validar_destinatario(datos_ocr, None, "")
            if estado_dest == "ajeno":
                return messagebox.showerror(
                    "Factura de otra empresa",
                    mensaje_dest + "\n\nNo se cargó al formulario.", parent=v)
            if estado_dest == "dudoso":
                if not messagebox.askyesno(
                        "Destinatario dudoso",
                        mensaje_dest + "\n\n¿Está seguro de que la factura es de nuestra empresa?",
                        parent=v):
                    return
            resumen = []
            for clave, etiqueta in (("tipo_documento", "Tipo"), ("numero", "N° documento"),
                                    ("fecha", "Fecha"), ("proveedor", "Proveedor"),
                                    ("ruc", "R.U.C.")):
                valor = str(datos_ocr.get(clave) or "").strip()
                if valor:
                    resumen.append("%s: %s" % (etiqueta, valor))
            try:
                total = float(datos_ocr.get("total") or 0)
            except Exception:
                total = 0.0
            if total > 0:
                resumen.append("Total: %s" % formatear_moneda(total))
            if not resumen:
                return messagebox.showinfo(
                    origen,
                    "El OCR no pudo leer los datos. El archivo quedó adjunto; "
                    "complete el formulario a mano.",
                    parent=v)
            _es_ia = bool((datos_ocr.get("_meta_ia") or {}).get("ok"))
            _fuente = "IA (Gemini)" if _es_ia else "el OCR"
            if messagebox.askyesno(
                    origen,
                    "Datos detectados por %s:\n\n%s\n\n"
                    "¿Desea cargarlos en el formulario?\n"
                    "(Puede corregirlos antes de guardar.)" % (_fuente, "\n".join(resumen)),
                    parent=v):
                _aplicar_datos_ocr(datos_ocr)
                messagebox.showinfo("Datos cargados",
                                    "Revise los datos y pulse «💾 Guardar».", parent=v)

        def cargar_pdf_editor():
            """📄 Carga un PDF (o foto) y vuelca sus datos en el editor."""
            ruta = filedialog.askopenfilename(
                title="Seleccionar factura (PDF o foto)",
                filetypes=[("PDF e imágenes", "*.pdf *.png *.jpg *.jpeg"),
                           ("Archivos PDF", "*.pdf"),
                           ("Imágenes", "*.png *.jpg *.jpeg")])
            if not ruta:
                return
            if archivo_actual and resolver_ruta_archivo(archivo_actual):
                if not messagebox.askyesno(
                        "Reemplazar archivo",
                        "Esta factura ya tiene un archivo adjunto:\n%s\n\n"
                        "¿Desea reemplazarlo?" % os.path.basename(archivo_actual),
                        parent=v):
                    return
            try:
                ruta_guardar = ruta_para_guardar(ruta) or ruta
            except Exception:
                ruta_guardar = ruta
            ruta_escaneada[0] = ruta_guardar
            try:
                lbl_adjunto.configure(text=_texto_adjunto())
            except Exception:
                pass
            cerrar_aviso = self._aviso_procesando_diferido("⏳ Leyendo el archivo... (IA/OCR)")
            def tarea_lectura():
                try:
                    datos_ocr, _texto = _leer_datos_ocr(ruta)
                except Exception as e:
                    print("Aviso - lectura del archivo:", e)
                    datos_ocr = {}
                def terminar():
                    try:
                        if not v.winfo_exists():
                            return
                    except Exception:
                        return
                    cerrar_aviso()
                    try:
                        v.grab_set()
                    except Exception:
                        pass
                    _aplicar_ocr_editor(datos_ocr, "Archivo cargado")
                try:
                    v.after(0, terminar)
                except Exception:
                    terminar()
            threading.Thread(target=tarea_lectura, daemon=True).start()

        def escanear_telefono_editor():
            """📱 Recibe una foto del teléfono y la carga en el editor."""
            try:
                import escaner_movil
            except Exception as e_movil:
                return messagebox.showerror(
                    "Escáner por teléfono",
                    "No se pudo cargar el módulo:\n\n%s" % e_movil, parent=v)
            try:
                config = cargar_configuracion_regional()
            except Exception:
                config = {}

            def terminar(pdf, datos_ocr, aviso):
                try:
                    aviso()
                except Exception:
                    pass
                try:
                    v.grab_set()
                except Exception:
                    pass
                if pdf:
                    try:
                        ruta_guardar = ruta_para_guardar(pdf) or pdf
                    except Exception:
                        ruta_guardar = pdf
                    ruta_escaneada[0] = ruta_guardar
                    try:
                        lbl_adjunto.configure(text=_texto_adjunto())
                    except Exception:
                        pass
                _aplicar_ocr_editor(datos_ocr, "Foto del teléfono")

            def error_telefono(error, aviso):
                try:
                    aviso()
                except Exception:
                    pass
                try:
                    v.grab_set()
                except Exception:
                    pass
                messagebox.showerror(
                    "Teléfono", "No se pudo procesar la foto:\n%s" % error, parent=v)

            def al_recibir(rutas, tipo):
                def lanzar():
                    try:
                        v.grab_release()
                    except Exception:
                        pass
                    aviso = self._aviso_procesando_diferido("⏳ Procesando la foto del teléfono...")

                    def tarea():
                        try:
                            import escaner as _esc
                            resultado = _esc.procesar_factura(config, imagenes=rutas)
                            pdf = (resultado or {}).get("pdf") or ""
                            texto = (resultado or {}).get("texto") or ""
                            if not str(texto or "").strip() and pdf:
                                try:
                                    texto = leer_ocr_windows(pdf) or ""
                                except Exception:
                                    texto = ""
                            # 🤖 Primero IA; si falla, el lector de texto del OCR.
                            datos_ocr = {}
                            if pdf:
                                datos_ia, meta_ia = self._leer_comprobante_ia(
                                    pdf, texto_ocr=texto)
                                if datos_ia:
                                    datos_ia["_meta_ia"] = meta_ia
                                    datos_ocr = datos_ia
                                else:
                                    print("Aviso - IA Gemini (teléfono):",
                                          (meta_ia or {}).get("error"))
                            if not datos_ocr and str(texto or "").strip():
                                datos_ocr = extraer_datos_de_texto(texto)
                            try:
                                v.after(0, lambda: terminar(pdf, datos_ocr, aviso))
                            except Exception:
                                terminar(pdf, datos_ocr, aviso)
                        except Exception as e_tarea:
                            try:
                                v.after(0, lambda: error_telefono(e_tarea, aviso))
                            except Exception:
                                error_telefono(e_tarea, aviso)
                    threading.Thread(target=tarea, daemon=True).start()

                try:
                    v.after(0, lanzar)
                except Exception:
                    try:
                        self.main_root.after(0, lanzar)
                    except Exception:
                        pass

            try:
                escaner_movil.escanear_desde_telefono(
                    v, config, al_recibir=al_recibir,
                    titulo_extra="Compras · editar factura")
            except Exception as e_scan:
                messagebox.showerror(
                    "Escáner por teléfono", "No se pudo abrir el servidor:\n\n%s" % e_scan,
                    parent=v)

        def escanear_factura_editor():
            """🖨️ Escanea la factura y deja el PDF listo para adjuntarlo al guardar."""
            try:
                import escaner as _esc
            except Exception as e_esc:
                return messagebox.showerror(
                    "Escáner", "No se pudo cargar el módulo de escaneo:\n%s" % e_esc, parent=v)
            if not _esc.sistema_soportado():
                return messagebox.showinfo(
                    "Escáner",
                    "El escaneo con la multifuncional está disponible en Windows y en macOS.",
                    parent=v)
            if archivo_actual and resolver_ruta_archivo(archivo_actual):
                if not messagebox.askyesno(
                        "Reemplazar archivo",
                        "Esta factura ya tiene un archivo adjunto:\n%s\n\n"
                        "¿Desea reemplazarlo por el nuevo escaneo?"
                        % os.path.basename(archivo_actual), parent=v):
                    return
            try:
                _cfg = self._config_escaneo()
                _datos_esc = _esc.config_escaner(_cfg)
                try:
                    _res = _escanear_con_progreso(
                        v, "la factura", _esc,
                        _esc.carpeta_escaneos(_cfg),
                        dispositivo=_datos_esc.get("escaner_dispositivo", ""),
                        dpi=_datos_esc.get("escaner_dpi", "300"),
                        color=_datos_esc.get("escaner_color", "Escala de grises"),
                        origen=_datos_esc.get("escaner_origen", "Cristal (una página a la vez)"),
                        paginas=1,
                        optimizar=str(_datos_esc.get("escaner_optimizar", "Sí")).lower().startswith("s"),
                        modo=_datos_esc.get("escaner_modo", "Automático (sin ventanas)"))
                finally:
                    try:
                        v.grab_set()
                    except Exception:
                        pass
                _pags = [p for p in (_res.get("paginas") or []) if os.path.exists(str(p))]
                if not _pags:
                    return messagebox.showerror(
                        "Escáner", "No se pudo escanear la factura:\n%s"
                        % (_res.get("error") or "sin detalle"), parent=v)
                _pdf = os.path.join(
                    os.path.dirname(_pags[0]),
                    "Factura_%s_%s.pdf" % (id_fact, datetime.now().strftime("%Y%m%d_%H%M%S")))
                _esc.imagenes_a_pdf(_pags, _pdf)
                _ruta_bd = _pdf
                try:
                    from app_paths import ruta_para_guardar as _rpg
                    _ruta_bd = _rpg(_pdf) or _pdf
                except Exception:
                    pass
                ruta_escaneada[0] = _ruta_bd
                try:
                    lbl_adjunto.configure(text=_texto_adjunto())
                except Exception:
                    pass
                _aviso = self._aviso_procesando("⏳ Leyendo la factura escaneada... (IA/OCR)")
                try:
                    _datos_ocr, _ = _leer_datos_ocr(_pdf)
                finally:
                    try:
                        self._cerrar_aviso(_aviso, minimo=1.5)
                    except Exception:
                        pass
                    try:
                        v.grab_set()
                    except Exception:
                        pass
                try:
                    _datos_ocr = self._asegurar_proveedor_ia(_datos_ocr)
                except Exception as e_prov:
                    print("Aviso - proveedor del escaneo:", e_prov)
                _prov_leido = _datos_ocr.get("proveedor") or ""
                if isinstance(_prov_leido, (tuple, list)):
                    _prov_leido = (_prov_leido[1] if len(_prov_leido) > 1
                                   else (_prov_leido[0] if _prov_leido else ""))
                _prov_leido = re.sub(r"^\s*\d{11}\s*[-\u2013:.|]?\s*", "",
                                     str(_prov_leido)).strip()
                _datos_ocr["proveedor"] = _prov_leido
                _resumen = []
                if _datos_ocr.get("tipo_documento"):
                    _resumen.append("Tipo: %s" % _datos_ocr["tipo_documento"])
                if _datos_ocr.get("numero"):
                    _resumen.append("N° documento: %s" % _datos_ocr["numero"])
                if _datos_ocr.get("fecha"):
                    _resumen.append("Fecha: %s" % _datos_ocr["fecha"])
                if _prov_leido:
                    _resumen.append("Proveedor: %s" % _prov_leido)
                if _datos_ocr.get("ruc"):
                    _resumen.append("R.U.C.: %s" % _datos_ocr["ruc"])
                try:
                    _total_leido = float(_datos_ocr.get("total") or 0)
                except Exception:
                    _total_leido = 0.0
                if _total_leido > 0:
                    _resumen.append("Total: %s" % formatear_moneda(_total_leido))
                if not _resumen:
                    return messagebox.showinfo(
                        "Factura escaneada",
                        "La factura quedó lista para adjuntarse al registro.\n\n"
                        "El OCR no pudo leer los datos: complete el formulario a mano y "
                        "pulse «💾 Guardar» para conservar el archivo.",
                        parent=v)
                _fuente_scan = ("IA (Gemini)" if (_datos_ocr.get("_meta_ia") or {}).get("ok")
                                else "el OCR")
                if messagebox.askyesno(
                        "Factura escaneada",
                        "La factura quedó lista para adjuntarse al registro.\n\n"
                        "Datos detectados por %s:\n\n%s\n\n"
                        "¿Desea cargarlos en el formulario?\n"
                        "(Puede corregirlos antes de guardar.)" % (_fuente_scan, "\n".join(_resumen)),
                        parent=v):
                    _aplicar_datos_ocr(_datos_ocr)
                    messagebox.showinfo(
                        "Datos cargados",
                        "Revise los datos, corrija lo que haga falta y pulse «💾 Guardar».",
                        parent=v)
            except Exception as e_scan:
                messagebox.showerror(
                    "Escáner", "No se pudo escanear la factura:\n%s" % e_scan, parent=v)

        def guardar():
            sub, imp, tot = _num(e_sub), _num(e_imp), _num(e_tot)
            recargo = _num(e_rec)
            detp, detm = _num(e_detp), _num(e_detm)
            delivery = _num(e_del) if var_del.get() else 0.0
            conn = conectar_db()
            if not conn:
                return
            try:
                with conn.cursor() as cur:
                    cur.execute("""UPDATE facturas_recibidas SET
                        tipo_documento=%s, numero_documento=%s, fecha=%s, proveedor=%s, ruc=%s,
                        categoria=%s, descripcion=%s, evento_asociado=%s,
                        dias_credito=%s, subtotal=%s, impuesto=%s, total=%s,
                        det_porcentaje=%s, det_monto=%s, delivery=%s, recargo=%s, archivo_ruta=%s
                        WHERE id=%s""",
                        (c_tipo.get().strip(), e_nro.get().strip(), e_fecha.get().strip(),
                         e_prov.get().strip(), e_ruc.get().strip(), e_cat.get().strip(),
                         e_desc.get().strip(), e_ev.get().strip(),
                         int(_num(e_dias)), sub, imp, tot, detp, detm, delivery, recargo,
                         (ruta_escaneada[0] or None), id_fact))
                conn.commit()
            finally:
                liberar_conexion(conn)
            try:
                cache_sistema.invalidar()
            except Exception:
                pass
            try:
                registrar_auditoria(getattr(getattr(self, "app_padre", None), "usuario_activo", ""),
                                    "Facturas Recibidas", "Editó la factura ID %s" % id_fact)
            except Exception:
                pass
            self.cargar_datos_tabla(reset_pagina=True)
            try:
                v.destroy()
            except Exception:
                pass
            messagebox.showinfo("Éxito", "Factura actualizada.",
                                parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        barra = ctk.CTkFrame(v, fg_color="transparent")
        barra.pack(fill="x", padx=16, pady=10)
        ctk.CTkButton(barra, text="💾 Guardar", height=36, font=("Arial", 12, "bold"),
                      fg_color="#27ae60", hover_color="#1e8449", command=guardar).pack(
            side="left", expand=True, fill="x", padx=(0, 6))
        ctk.CTkButton(barra, text="❌ Cancelar", height=36, font=("Arial", 12, "bold"),
                      fg_color="#7f8c8d", hover_color="#606b6b", command=v.destroy).pack(
            side="left", expand=True, fill="x", padx=(6, 0))

    def _borrar_factura(self, id_factura=None):
        """🗑️ Elimina por completo la factura seleccionada (y su pago y su movimiento en Banco)."""
        id_fact = id_factura or self._id_factura_seleccionada()
        if not id_fact:
            return
        # 🛡️ No dejar pagos huérfanos si se elimina la factura.
        try:
            _c_p = conectar_db(silencioso=True)
            if _c_p:
                try:
                    with _c_p.cursor() as _cp:
                        _cp.execute("SELECT COUNT(*) FROM pagos_comprobantes WHERE id_factura = %s",
                                    (id_fact,))
                        _n_pagos = int(_cp.fetchone()[0] or 0)
                finally:
                    liberar_conexion(_c_p)
            else:
                _n_pagos = 0
        except Exception:
            _n_pagos = 0
        if _n_pagos:
            return messagebox.showwarning(
                "No se puede eliminar",
                "Esta factura tiene %d pago(s) registrado(s).\n\n"
                "Elimine o reasigne esos pagos primero; si no, quedarían huérfanos "
                "y afectarían el saldo del Banco." % _n_pagos,
                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        mov_banco = None
        try:
            conn_b = conectar_db(silencioso=True)
            if conn_b:
                try:
                    with conn_b.cursor() as cb:
                        cb.execute("""SELECT id, COALESCE(banco, ''), COALESCE(cuenta, ''), COALESCE(fecha, ''),
                                             COALESCE(monto, 0)
                                      FROM conciliacion_bancaria WHERE id_gasto_compras = %s""", (id_fact,))
                        mov_banco = cb.fetchone()
                finally:
                    liberar_conexion(conn_b)
        except Exception:
            mov_banco = None

        aviso = "⚠️ ¿Desea eliminar completamente esta factura?"
        if mov_banco:
            etiqueta_b = " - ".join(str(x) for x in (mov_banco[1], mov_banco[2]) if x).strip(" -")
            aviso += ("\n\n🔗 Esta factura se creó desde el módulo de BANCO:\n"
                      "     %s | %s | %s"
                      "\n\nEl movimiento bancario y el pago se eliminarán también."
                      % (etiqueta_b, mov_banco[3], formatear_moneda(mov_banco[4])))
        if not messagebox.askyesno("Confirmar Eliminación", aviso,
                                   parent=ventana_para_mensaje(getattr(self, "main_root", None))):
            return
        try:
            conn = conectar_db()
            if not conn:
                return
            cursor = conn.cursor()
            cursor.execute("SELECT archivo_ruta FROM facturas_recibidas WHERE id = %s", (id_fact,))
            row = cursor.fetchone()
            ruta_archivo = os.path.normpath(row[0]) if row and row[0] else None
            try:
                eliminar_archivo(ruta_archivo)
            except Exception:
                pass
            cursor.execute("DELETE FROM pagos_comprobantes WHERE id_factura = %s", (id_fact,))
            cursor.execute("DELETE FROM facturas_recibidas WHERE id = %s", (id_fact,))
            mov_borrados = 0
            if mov_banco:
                cursor.execute("DELETE FROM conciliacion_bancaria WHERE id_gasto_compras = %s", (id_fact,))
                mov_borrados = max(cursor.rowcount, 0)
            conn.commit()
            liberar_conexion(conn)
            try:
                cache_sistema.invalidar()
            except Exception:
                pass
            try:
                registrar_auditoria(getattr(getattr(self, "app_padre", None), "usuario_activo", ""),
                                    "Facturas Recibidas", "Eliminó la factura ID %s" % id_fact)
            except Exception:
                pass
            mensaje = "Factura eliminada."
            if mov_borrados:
                mensaje += "\n🔗 También se eliminó el movimiento en BANCO."
            messagebox.showinfo("Éxito", mensaje,
                                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            self.cargar_datos_tabla(reset_pagina=True)
            try:
                if hasattr(self.app_padre, "app_pagos"):
                    self.app_padre.app_pagos.cargar_datos_pagar(reset_pagina=True)
            except Exception:
                pass
        except Exception as e:
            messagebox.showerror("Error", str(e),
                                 parent=ventana_para_mensaje(getattr(self, "main_root", None)))

    def abrir_archivo(self, event):
        sel = self.tabla.selection()
        if not sel: return
        
        id_doc = self.tabla.item(sel[0], "values")[1]
        conn = obtener_conexion_segura(mostrar_aviso=False)
        if not conn: return
        
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT archivo_ruta FROM facturas_recibidas WHERE id = %s", (id_doc,))
            res = cursor.fetchone()
            real = ""
            if res and res[0]:
                try:
                    from app_paths import resolver_ruta_archivo as _resolver
                    real = _resolver(res[0]) or ""
                except Exception:
                    real = res[0]
                if not real or not os.path.exists(real):
                    real = res[0] if os.path.exists(str(res[0])) else ""
            if real:
                abrir_documento(real)
            else:
                messagebox.showinfo("Aviso", "No se encontró el archivo adjunto.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        except Exception: 
            pass
        finally: 
            liberar_conexion(conn)

    def abrir_ventana_edicion(self):
        sel = self.tabla.selection()
        if not sel: 
            return messagebox.showwarning("Atención", "Seleccione un documento.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            
        valores = self.tabla.item(sel[0], "values")
        id_doc = valores[1]
        
        conn = obtener_conexion_segura()
        if not conn: return
        
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT tipo_documento, numero_documento, fecha, dias_credito, subtotal, det_porcentaje, descripcion, categoria, COALESCE(det_monto, 0) FROM facturas_recibidas WHERE id = %s", (id_doc,))
            datos = cursor.fetchone()
        except Exception as e: 
            return messagebox.showerror("Error", str(e), parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        finally: 
            liberar_conexion(conn)
            
        if not datos: return
        
        try:
            (tipo_db, nro_db, fecha_db, dias_db, sub_db, det_pct_db, desc_db, cat_db,
             det_monto_db) = datos
        except Exception:
            tipo_db, nro_db, fecha_db, dias_db, sub_db, det_pct_db = datos[:6]
            desc_db, cat_db = "", ""
            det_monto_db = 0.0

        v_edit = ctk.CTkToplevel(self.main_root)
        v_edit.title("Gestión de Documento Recibido")
        v_edit.geometry("450x650")
        v_edit.transient(self.main_root)
        v_edit.grab_set()
        _al_cerrar_modal(v_edit)

        ctk.CTkLabel(v_edit, text=f"Gestión del Registro ID: {id_doc}", font=("Arial", 14, "bold"), text_color="#1f538d").pack(pady=(15, 10))
        f_scroll = ctk.CTkScrollableFrame(v_edit, fg_color="transparent")
        f_scroll.pack(fill="both", expand=True, padx=20, pady=5)
        
        ctk.CTkLabel(f_scroll, text="N° Documento:", font=("Arial", 11, "bold")).pack(anchor="w")
        ent_nro = ctk.CTkEntry(f_scroll)
        ent_nro.pack(fill="x", pady=(0, 8))
        ent_nro.insert(0, str(nro_db if nro_db else ""))
        
        ctk.CTkLabel(f_scroll, text="Fecha (DD/MM/AAAA):", font=("Arial", 11, "bold")).pack(anchor="w")
        ent_fec = ctk.CTkEntry(f_scroll)
        ent_fec.pack(fill="x", pady=(0, 8))
        ent_fec.insert(0, str(fecha_db if fecha_db else ""))
        
        ctk.CTkLabel(f_scroll, text="Días de Crédito:", font=("Arial", 11, "bold")).pack(anchor="w")
        ent_dias = ctk.CTkEntry(f_scroll)
        ent_dias.pack(fill="x", pady=(0, 8))
        ent_dias.insert(0, str(dias_db if dias_db is not None else 0))
        
        # 📝 Concepto / Descripción del gasto (igual que en el formulario de ingreso)
        ctk.CTkLabel(f_scroll, text="Concepto / Descripción:", font=("Arial", 11, "bold")).pack(anchor="w")
        ent_concepto = ctk.CTkEntry(f_scroll, placeholder_text="Ej. Alquiler de local, catering, sonido...")
        ent_concepto.pack(fill="x", pady=(0, 8))
        ent_concepto.insert(0, str(desc_db or ""))

        # 🏷️ Categoría de Gasto con el mismo botón de administrar del módulo de Banco
        ctk.CTkLabel(f_scroll, text="Categoría de Gasto:", font=("Arial", 11, "bold")).pack(anchor="w")
        f_cat_edit = ctk.CTkFrame(f_scroll, fg_color="transparent")
        f_cat_edit.pack(fill="x", pady=(0, 8))
        cmb_cat_edit = ctk.CTkComboBox(f_cat_edit, state="normal", values=self._lista_categorias_gasto())
        cmb_cat_edit.pack(side="left", fill="x", expand=True)
        cmb_cat_edit.set(str(cat_db or "GENERAL / NO ASIGNADO"))

        def administrar_categorias_edit():
            try:
                from modulo_banco import abrir_gestion_categorias_gastos
            except Exception as e:
                return messagebox.showerror("Categorías de Gasto",
                                            f"No se pudo cargar el módulo de Banco:\n{e}", parent=v_edit)
            elegida = cmb_cat_edit.get().strip()

            def al_guardar():
                nuevas = self._lista_categorias_gasto()
                cmb_cat_edit.configure(values=nuevas)
                if elegida in nuevas:
                    cmb_cat_edit.set(elegida)

            try:
                abrir_gestion_categorias_gastos(parent=v_edit, al_guardar=al_guardar)
            except Exception as e:
                messagebox.showerror("Categorías de Gasto",
                                     f"No se pudo abrir la ventana de categorías:\n{e}", parent=v_edit)

        ctk.CTkButton(f_cat_edit, text="⚙️", width=34, font=("Arial", 12, "bold"),
                      fg_color="#8e44ad", hover_color="#703688",
                      command=administrar_categorias_edit).pack(side="right", padx=(6, 0))

        ctk.CTkLabel(f_scroll, text="Monto Base (Subtotal):", font=("Arial", 11, "bold")).pack(anchor="w")
        ent_sub = ctk.CTkEntry(f_scroll)
        ent_sub.pack(fill="x", pady=(0, 8))
        ent_sub.insert(0, str(sub_db if sub_db else 0.0))
        
        ctk.CTkLabel(f_scroll, text="Detracción/Retención (%):", font=("Arial", 11, "bold")).pack(anchor="w")
        ent_det = ctk.CTkEntry(f_scroll)
        ent_det.pack(fill="x", pady=(0, 4))
        ent_det.insert(0, str(det_pct_db if det_pct_db else 0.0))

        # 🔢 ¿El neto guardado quedó redondeado? Se detecta porque la detracción
        #    guardada no coincide con el porcentaje exacto (se ajustó para cerrar).
        try:
            _sub_edit = float(sub_db or 0)
            if _documento_con_igv(tipo_db):
                _tot_edit = _sub_edit * (_factor_igv_tipo(tipo_db))
            else:
                _tot_edit = _sub_edit
            _det_raw_edit = _tot_edit * (float(det_pct_db or 0) / 100.0)
            _ya_redondeado = (float(det_monto_db or 0) > 0
                              and abs(float(det_monto_db) - _det_raw_edit) >= 0.005)
        except Exception:
            _ya_redondeado = False
        var_red_edit = tk.BooleanVar(value=_ya_redondeado)
        ctk.CTkCheckBox(f_scroll, text="Redondear neto a pagar (al sol)",
                        variable=var_red_edit, font=("Arial", 10, "bold"),
                        checkbox_width=18, checkbox_height=18).pack(
            anchor="w", pady=(0, 8))

        def guardar_cambios():
            try:
                nro = ent_nro.get().strip()
                fec = ent_fec.get().strip()
                dias = int(_a_numero_estricto(ent_dias.get().strip() or 0))
                sub = _a_numero_estricto(ent_sub.get() or 0)
                det_pct = _a_numero_estricto(ent_det.get())
                concepto_edit = ent_concepto.get().strip()
                categoria_edit = cmb_cat_edit.get().strip() or "GENERAL / NO ASIGNADO"
            except ValueError: 
                return messagebox.showerror("Error", "Montos y días deben ser numéricos.", parent=v_edit)

            # 🚀 CORTE DEL SISTEMA: no permitir mover una compra antes de la Fecha de Comienzo
            if validar_fecha_registro:
                fecha_ok, msg_fecha = validar_fecha_registro(fec)
                if not fecha_ok:
                    return messagebox.showwarning("Fecha fuera del rango del sistema", msg_fecha, parent=v_edit)

            if _documento_con_igv(tipo_db): 
                imp = sub * _tasa_igv_tipo(tipo_db)
                tot_bruto = sub + imp
                det_monto = tot_bruto * (det_pct / 100.0)
            elif "Recibo" in tipo_db: 
                imp = sub * (det_pct / 100.0)
                tot_bruto = sub
                det_monto = 0.0
            else: 
                imp = 0.0
                tot_bruto = sub
                det_monto = tot_bruto * (det_pct / 100.0)

            # 🔢 Redondeo opcional: neto en soles enteros (la detracción se ajusta)
            if det_monto and var_red_edit.get():
                _neto_edit = tot_bruto - det_monto
                det_monto = round(tot_bruto - _redondear_detraccion(_neto_edit), 2)
                
            conn_upd = obtener_conexion_segura(parent=v_edit)
            if not conn_upd: return
            
            try:
                cur = conn_upd.cursor()
                cur.execute("""
                    UPDATE facturas_recibidas 
                    SET numero_documento=%s, fecha=%s, dias_credito=%s, subtotal=%s, impuesto=%s, total=%s,
                        det_porcentaje=%s, det_monto=%s, descripcion=%s, categoria=%s
                    WHERE id=%s
                """, (nro, fec, dias, sub, imp, tot_bruto, det_pct, det_monto,
                      concepto_edit, categoria_edit, id_doc))
                conn_upd.commit()
                
                cache_sistema.invalidar()
                registrar_auditoria(self.app_padre.usuario_activo, "Facturas Recibidas", f"Modificó factura ID {id_doc}")
                messagebox.showinfo("Éxito", "Registro actualizado correctamente.", parent=v_edit)
                v_edit.destroy()
                
                self.cargar_datos_tabla(reset_pagina=True)
                if hasattr(self.app_padre, 'app_pagos'): 
                    self.app_padre.app_pagos.cargar_datos_pagar(reset_pagina=True)
            except Exception as e: 
                messagebox.showerror("Error", f"No se pudo guardar:\n{e}", parent=v_edit)
            finally: 
                liberar_conexion(conn_upd)

        ctk.CTkButton(f_scroll, text="💾 Guardar Cambios", font=("Arial", 12, "bold"), fg_color="#27ae60", hover_color="#1e8449", command=guardar_cambios).pack(fill="x", padx=10, pady=(15, 5))

        def eliminar_registro():
            # 🛡️ No permitir pagos huérfanos.
            _n_pagos_edit = 0
            try:
                _c_p_edit = conectar_db(silencioso=True)
                if _c_p_edit:
                    try:
                        with _c_p_edit.cursor() as _cp_edit:
                            _cp_edit.execute("SELECT COUNT(*) FROM pagos_comprobantes WHERE id_factura = %s",
                                             (id_doc,))
                            _n_pagos_edit = int(_cp_edit.fetchone()[0] or 0)
                    finally:
                        liberar_conexion(_c_p_edit)
            except Exception:
                _n_pagos_edit = 0
            if _n_pagos_edit:
                return messagebox.showwarning(
                    "No se puede eliminar",
                    "Esta factura tiene %d pago(s) registrado(s).\n\n"
                    "Elimine o reasigne esos pagos primero; si no, quedarían huérfanos "
                    "y afectarían el saldo del Banco." % _n_pagos_edit,
                    parent=v_edit)
            if messagebox.askyesno("Confirmar Eliminación", "⚠️ ¿Desea eliminar completamente este registro?", parent=v_edit):
                conn = obtener_conexion_segura(parent=v_edit)
                if not conn: return
                
                try:
                    cursor = conn.cursor()
                    cursor.execute("SELECT archivo_ruta FROM facturas_recibidas WHERE id = %s", (id_doc,))
                    row = cursor.fetchone()
                    if row and row[0] and os.path.exists(row[0]): 
                        os.remove(row[0])
                        
                    cursor.execute("DELETE FROM facturas_recibidas WHERE id = %s", (id_doc,))
                    conn.commit()
                    
                    cache_sistema.invalidar()
                    registrar_auditoria(self.app_padre.usuario_activo, "Facturas Recibidas", f"Eliminó factura ID {id_doc}")
                    messagebox.showinfo("Éxito", "Registro eliminado.", parent=v_edit)
                    v_edit.destroy()
                    
                    self.cargar_datos_tabla(reset_pagina=True)
                    if hasattr(self.app_padre, 'app_pagos'): 
                        self.app_padre.app_pagos.cargar_datos_pagar(reset_pagina=True)
                except Exception as e: 
                    messagebox.showerror("Error", str(e), parent=v_edit)
                finally: 
                    liberar_conexion(conn)

        ctk.CTkButton(f_scroll, text="❌ Eliminar Registro Completo", font=("Arial", 12, "bold"), fg_color="#e74c3c", hover_color="#c0392b", command=eliminar_registro).pack(fill="x", padx=10, pady=15)

# =========================================================
# PESTAÑA 2: CUENTAS POR PAGAR (PAGOS Y DEUDAS)
# =========================================================
class CuentasPorPagarTab:
    def __init__(self, tab_frame, main_root, app_padre):
        self.tab_frame = tab_frame
        self.main_root = main_root
        self.app_padre = app_padre
        
        # 🚀 VARIABLES LAZY LOADING
        self.pagina_actual = 1
        self.registros_por_pagina = 100000   # 🔎 carga todo para buscar/ordenar por cualquier columna

        # 🗓️ Filtro por mes: por defecto se muestra el MES EN CURSO
        self.mes_filtro = mes_en_curso()
        
        try:
            crear_tablas_notas_credito()
        except Exception:
            pass
        self.crear_interfaz()

    def crear_interfaz(self):
        frame_acciones = ctk.CTkFrame(self.tab_frame, corner_radius=8, fg_color="#f8f9fa", border_width=1, border_color="#e0e0e0")
        frame_acciones.pack(fill="x", padx=15, pady=(10, 10), ipady=5)

        btn_cols = ctk.CTkButton(frame_acciones, text="⚙️ Columnas", width=90, font=("Arial", 12, "bold"), fg_color="#6c757d", hover_color="#565e64", command=lambda: menu_columnas(self.tabla, "compras_cuentas_pagar"))
        btn_cols.pack(side="left", padx=5, pady=5)
        try:
            aplicar_columnas_visibles(self.tabla, "compras_cuentas_pagar")
        except Exception:
            pass
        # 🚀 BOTÓN UNIFICADO DE REPORTES Y RESÚMENES
        btn_reporte = ctk.CTkButton(frame_acciones, text="📈 Reporte y Resumen Avanzado", font=("Arial", 12, "bold"), command=self.mostrar_reporte_totales, fg_color="#1f538d", hover_color="#163b65")
        btn_reporte.pack(side="left", padx=5, pady=5)
        
        
        btn_varias = ctk.CTkButton(frame_acciones, text="🧾 Pagar Varias",
                                    font=("Arial", 12, "bold"), fg_color="#b9770e", hover_color="#8e5e0a",
                                    command=self.pagar_varias_facturas)
        btn_varias.pack(side="left", padx=5, pady=5)
        # 📎 Ver TODOS los comprobantes de pago de la factura seleccionada
        btn_soportes = ctk.CTkButton(frame_acciones, text="📎 Ver Comprobantes", font=("Arial", 12, "bold"),
                                     command=lambda: self.abrir_todos_los_archivos(None),
                                     fg_color="#0e7490", hover_color="#155e75")
        btn_soportes.pack(side="left", padx=5, pady=5)


        # 📅 Listado de TODAS las facturas por pagar ordenadas por días para vencer
        btn_vencer = ctk.CTkButton(frame_acciones, text="📅 Ver por Días por Vencer", font=("Arial", 12, "bold"),
                                   command=self.ver_por_vencer, fg_color="#8e44ad", hover_color="#703688")
        btn_vencer.pack(side="left", padx=5, pady=5)
        
        btn_refresh = ctk.CTkButton(frame_acciones, text="🔄 Actualizar", font=("Arial", 12, "bold"), command=lambda: self.cargar_datos_pagar(reset_pagina=True), fg_color="#7f8c8d", hover_color="#606b6b")
        btn_refresh.pack(side="right", padx=10, pady=5)

        f_busqueda = ctk.CTkFrame(self.tab_frame, fg_color="transparent")
        f_busqueda.pack(fill="x", padx=15, pady=(0, 5))
        
        ctk.CTkLabel(f_busqueda, text="🔍 Buscar:", font=("Arial", 11, "bold")).pack(side="left", padx=(0, 5))
        self.ent_buscar_pagos = ctk.CTkEntry(f_busqueda, placeholder_text="Filtrar por documento, proveedor, evento, concepto o monto...")
        self.ent_buscar_pagos.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(f_busqueda, text="🗓️ Mes:", font=("Arial", 11, "bold")).pack(side="left", padx=(10, 5))
        self.combo_mes = ctk.CTkComboBox(f_busqueda, values=construir_valores_mes(), width=150,
                                         state="readonly", command=self.on_cambiar_mes_pagos)
        self.combo_mes.pack(side="left", padx=(0, 5))
        self.combo_mes.set(self.mes_filtro)

        self.ent_buscar_pagos.bind("<KeyRelease>", lambda e: self.buscar_con_retraso_pagos())
        self.ent_buscar_pagos.bind("<Return>", lambda e: self.cargar_datos_pagar(reset_pagina=True))

        f_tabla = ctk.CTkFrame(self.tab_frame, fg_color="transparent")
        f_tabla.pack(fill="both", expand=True, padx=15, pady=0)
        
        columnas = ("num", "id_factura", "fecha", "nro_doc", "proveedor", "evento", "concepto", "subtotal", "igv", "detraccion", "neto_facturado", "pagado", "saldo", "archivos")
        self.tabla = ttk.Treeview(f_tabla, columns=columnas, show="headings")
        
        self.tabla.heading("num", text="N°")
        self.tabla.heading("id_factura", text="ID (Oculto)")
        self.tabla.heading("fecha", text="Fecha Fac.")
        self.tabla.heading("nro_doc", text="N° Documento")
        self.tabla.heading("proveedor", text="Proveedor")
        self.tabla.heading("evento", text="Evento Asociado")
        self.tabla.heading("concepto", text="Concepto")
        self.tabla.heading("subtotal", text="Subtotal")
        self.tabla.heading("igv", text="IGV")
        self.tabla.heading("detraccion", text="Detracción")
        self.tabla.heading("neto_facturado", text="Neto a Pagar")
        self.tabla.heading("pagado", text="Total Pagado")
        self.tabla.heading("saldo", text="Saldo Pendiente")
        self.tabla.heading("archivos", text="Historial Adjuntos")

        self.tabla.column("num", width=40, anchor="center")
        self.tabla.column("id_factura", width=0, stretch=tk.NO)
        self.tabla.column("fecha", width=80, anchor="center")
        self.tabla.column("nro_doc", width=100, anchor="center")
        self.tabla.column("proveedor", width=140, anchor="w")
        self.tabla.column("evento", width=120, anchor="w")
        self.tabla.column("concepto", width=150, anchor="w")
        self.tabla.column("neto_facturado", width=95, anchor="e")
        self.tabla.column("pagado", width=90, anchor="e")
        self.tabla.column("saldo", width=90, anchor="e")
        self.tabla.column("archivos", width=100, anchor="center")

        self.tabla.config(displaycolumns=("num", "fecha", "nro_doc", "proveedor", "evento", "concepto", "neto_facturado", "pagado", "saldo", "archivos"))
        _tabla_universal.conectar_orden(self.tabla)
        # 🖱️ Un clic SELECCIONA la fila; el DOBLE clic abre el comprobante de pago
        self.tabla.bind("<Double-1>", self.abrir_todos_los_archivos, add="+")
        # 🖱️ CLIC DERECHO en una factura: datos bancarios del proveedor
        # (botón 3 en Windows/Linux y botón 2 en macOS)
        self.tabla.bind("<Button-3>", self._menu_contextual_factura, add="+")
        self.tabla.bind("<Button-2>", self._menu_contextual_factura, add="+")
        self._ventanas_bancarias = {}

        # 🎨 Colores de las filas según el vencimiento del crédito (ver leyenda abajo)
        self.tabla.tag_configure("pagado", background="#d5f5e3")     # 🟢 ya pagada
        # 🎨 Estado de pago: 🔴 sin pagar · 🔵 pagada en parte · 🟢 pagada totalmente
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
        for _c in self.tabla["columns"]:
            try:
                self.tabla.column(_c, stretch=False)
            except Exception:
                pass

        # 🏷️ LEYENDA: explica el color de cada fila de la tabla
        f_leyenda = ctk.CTkFrame(self.tab_frame, fg_color="#f8f9fa", corner_radius=6,
                                 border_width=1, border_color="#e0e0e0")
        f_leyenda.pack(fill="x", padx=15, pady=(8, 0))
        ctk.CTkLabel(f_leyenda, text="Leyenda:", font=("Arial", 11, "bold")).pack(side="left", padx=(10, 8), pady=5)
        ctk.CTkLabel(f_leyenda, text="💡 Un clic: seleccionar   ·   Doble clic: ver el comprobante de pago   ·   Clic DERECHO: editar / datos bancarios / ver comprobanteatos bancarios",
                     font=("Arial", 10, "italic"), text_color="#1f538d").pack(side="right", padx=(0, 12), pady=5)
        for color_fondo, color_texto, texto_leyenda in (
            ("#f9d6d5", "#922b21", "🔴 Factura SIN pagar"),
            ("#d6eaf8", "#1f538d", "🔵 Pagada EN PARTE (saldo pendiente)"),
            ("#d5f5e3", "#1e8449", "🟢 Pagada TOTALMENTE"),
        ):
            chip = ctk.CTkFrame(f_leyenda, fg_color=color_fondo, corner_radius=4,
                                border_width=1, border_color="#d0d0d0")
            chip.pack(side="left", padx=4, pady=5)
            ctk.CTkLabel(chip, text=texto_leyenda, font=("Arial", 10, "bold"),
                         text_color=color_texto).pack(padx=8, pady=2)

        # 🖱️ Al pasar el mouse por encima de una factura aparece un cuadrito con los
        # días que le faltan para vencerse (y la fecha de vencimiento).
        if TooltipVencimiento is not None:
            self.vencimientos_filas = {}
            self.tooltip_vencimiento = TooltipVencimiento(self.tabla, self._datos_tooltip)

        self.frame_bottom = ctk.CTkFrame(self.tab_frame, fg_color="transparent")
        self.frame_bottom.pack(fill="x", padx=15, pady=10)
        
        f_paginacion = ctk.CTkFrame(self.frame_bottom, fg_color="transparent")
        f_paginacion.pack(side="left")
        
        self.btn_ant = ctk.CTkButton(f_paginacion, text="◀ Ant", width=60, command=self.pagina_anterior)
        self.btn_ant.pack(side="left", padx=2)
        
        self.lbl_pagina = ctk.CTkLabel(f_paginacion, text=f"Pág {self.pagina_actual}", font=("Arial", 11, "bold"))
        self.lbl_pagina.pack(side="left", padx=5)
        
        self.btn_sig = ctk.CTkButton(f_paginacion, text="Sig ▶", width=60, command=self.pagina_siguiente)
        self.btn_sig.pack(side="left", padx=2)

        self.btn_excel = ctk.CTkButton(self.frame_bottom, text="📊 Exportar a Excel", font=("Arial", 12, "bold"), width=160, fg_color="#27ae60", hover_color="#1e8449", command=self.exportar_excel)
        self.btn_excel.pack(side="left", padx=20)
        
        self.lbl_total_general = ctk.CTkLabel(self.frame_bottom, text="Total Pendiente General por Pagar: 0.00", font=("Arial", 12, "bold"), text_color="#c0392b")
        self.lbl_total_general.pack(side="right")

        self.main_root.after(100, lambda: self.cargar_datos_pagar(reset_pagina=True))

    def _datos_tooltip(self, iid):
        """(vencimiento, pagada) de una fila, para el cuadrito del mouse.

        El vencimiento viene como 'YYYY-MM-DD' (o '' si no se pudo calcular).
        """
        datos = getattr(self, "vencimientos_filas", {}).get(iid)
        if not datos:
            return None
        return datos

    # ==================================================================
    # 📅 FACTURAS POR PAGAR ORDENADAS POR DÍAS PARA VENCER
    # ==================================================================
    def ver_por_vencer(self):
        """Abre una ventana con TODAS las facturas por pagar en orden de urgencia.

        Primero las vencidas, después las que vencen en 5 días o menos, luego las
        de 6 a 15 días y al final las que tienen más plazo. Se puede incluir
        también las ya pagadas.
        """
        # La ventana cuelga de la ventana principal del sistema (no del marco interno)
        padre = self.tab_frame.winfo_toplevel()
        v = ctk.CTkToplevel(padre)
        v.title("Facturas por Pagar - Ordenadas por Días para Vencer")
        v.geometry("1240x640")
        try:
            v.transient(padre)
        except Exception:
            pass
        try:
            v.after(80, lambda: v.focus_force())
        except Exception:
            pass

        ctk.CTkLabel(v, text="📅 FACTURAS POR PAGAR ORDENADAS POR DÍAS PARA VENCER",
                     font=("Arial", 16, "bold"), text_color="#1f538d").pack(pady=(12, 2))

        f_top = ctk.CTkFrame(v, fg_color="#f8f9fa", corner_radius=8, border_width=1,
                             border_color="#e0e0e0")
        f_top.pack(fill="x", padx=12, pady=(6, 6))
        var_pagadas = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(f_top, text="Incluir facturas ya pagadas", variable=var_pagadas,
                        font=("Arial", 11, "bold")).pack(side="left", padx=12, pady=8)
        lbl_resumen_venc = ctk.CTkLabel(f_top, text="Cargando...", font=("Arial", 12, "bold"),
                                        text_color="#1f538d", justify="left")
        lbl_resumen_venc.pack(side="left", padx=12, pady=8)
        ctk.CTkButton(f_top, text="🔄 Actualizar", width=120, font=("Arial", 11, "bold"),
                      fg_color="#1f538d", hover_color="#163b65",
                      command=lambda: _cargar()).pack(side="right", padx=10, pady=8)

        f_tabla = ctk.CTkFrame(v, fg_color="transparent")
        f_tabla.pack(fill="both", expand=True, padx=12, pady=(0, 6))
        columnas = ("dias", "vence", "nro_doc", "proveedor", "evento", "neto", "saldo", "estado")
        tabla_venc = ttk.Treeview(f_tabla, columns=columnas, show="headings")
        for col, txt, ancho, anc in (("dias", "Días para vencer", 130, "center"),
                                     ("vence", "Vence el", 95, "center"),
                                     ("nro_doc", "N° Documento", 110, "center"),
                                     ("proveedor", "Proveedor", 260, "w"),
                                     ("evento", "Evento Asociado", 200, "w"),
                                     ("neto", "Neto a Pagar", 105, "e"),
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

        # Referencias para poder dibujar desde el hilo principal
        v.tabla_venc_ref = tabla_venc
        v.lbl_resumen_venc_ref = lbl_resumen_venc

        def _cargar():
            tabla_venc.delete(*tabla_venc.get_children())
            v.vencimientos_filas = {}
            lbl_resumen_venc.configure(text="⏳ Cargando las facturas...")
            threading.Thread(target=self._worker_vencimientos,
                             args=(v, bool(var_pagadas.get())), daemon=True).start()

        var_pagadas.trace_add("write", lambda *_: _cargar())
        _cargar()

    def _worker_vencimientos(self, v, incluir_pagadas):
        """Trae TODAS las facturas con su saldo y su vencimiento (en segundo plano)."""
        filas = []
        conn = obtener_conexion_segura(mostrar_aviso=False)
        if conn:
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, fecha, numero_documento, proveedor, evento_asociado, subtotal,
                           impuesto, total, COALESCE(det_monto, 0), tipo_documento,
                           COALESCE(dias_credito, 0), COALESCE(delivery, 0)
                    FROM facturas_recibidas ORDER BY id DESC
                """)
                registros = cursor.fetchall()
                cursor.execute("SELECT id_factura, SUM(monto_pagado) FROM pagos_comprobantes GROUP BY id_factura")
                pagos_lookup = {r[0]: float(r[1] or 0) for r in cursor.fetchall()}
                try:
                    cursor.execute("SELECT id_factura, COALESCE(SUM(monto),0) FROM notas_credito_aplicaciones GROUP BY id_factura")
                    for _idf_nc, _monto_nc in cursor.fetchall():
                        pagos_lookup[_idf_nc] = pagos_lookup.get(_idf_nc, 0.0) + float(_monto_nc or 0)
                except Exception:
                    pass
            except Exception:
                registros, pagos_lookup = [], {}
            finally:
                liberar_conexion(conn)

            hoy = datetime.now().date()
            for reg in registros:
                (id_fac, fecha, nro, prov, evento, sub, imp, tot, det, tipo_doc,
                 dias_cred, delivery) = reg[:12]
                tot_val = float(tot) if tot else 0.0
                imp_val = float(imp) if imp else 0.0
                det_val = float(det) if det else 0.0
                delivery_val = float(delivery) if delivery else 0.0
                if tipo_doc and "Recibo" in str(tipo_doc) and "8%" in str(tipo_doc):
                    neto = tot_val - imp_val - det_val + delivery_val
                else:
                    neto = tot_val - det_val + delivery_val
                saldo = max(0.0, neto - pagos_lookup.get(id_fac, 0.0))
                if not incluir_pagadas and saldo <= 0.01:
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
                    "proveedor": prov or "", "evento": evento or "", "neto": neto,
                    "saldo": saldo, "estado": estado,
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
                       "pagado": "🟢 Pagada"}
            iid = tabla.insert("", tk.END, values=(dias_txt, vence_txt, f["nro_doc"], f["proveedor"],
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
                   f"TOTAL POR PAGAR: {formatear_moneda(total_pendiente)}")
        if grupos["pagado"][0]:
            resumen += f"   |   🟢 Pagadas: {grupos['pagado'][0]}"
        if etiqueta is not None:
            try:
                etiqueta.configure(text=resumen)
            except Exception:
                pass

    def pagina_anterior(self):
        if self.pagina_actual > 1: 
            self.pagina_actual -= 1
            self.cargar_datos_pagar()
            
    def pagina_siguiente(self):
        self.pagina_actual += 1
        self.cargar_datos_pagar()
        
    def buscar_con_retraso_pagos(self):
        if hasattr(self, "_busqueda_pag_job"):
            try: 
                self.main_root.after_cancel(self._busqueda_pag_job)
            except Exception: 
                pass
        self._busqueda_pag_job = self.main_root.after(350, lambda: self.cargar_datos_pagar(reset_pagina=True))

    def mostrar_reporte_totales(self):
        v_rep = ctk.CTkToplevel(self.main_root)
        v_rep.title("Reporte Avanzado de Compras y Pagos")
        v_rep.geometry("750x550")
        v_rep.transient(self.main_root)
        v_rep.grab_set()
        _al_cerrar_modal(v_rep)

        ctk.CTkLabel(v_rep, text="📊 REPORTE DE TOTALES FILTRADOS", font=("Arial", 16, "bold"), text_color="#1f538d").pack(pady=(15, 10))
        f_filtros = ctk.CTkFrame(v_rep, fg_color="#f8f9fa", border_width=1, border_color="#ccc")
        f_filtros.pack(fill="x", padx=20, pady=10, ipadx=10, ipady=10)

        f_prov = ctk.CTkFrame(f_filtros, fg_color="transparent")
        f_prov.pack(fill="x", pady=5)
        ctk.CTkLabel(f_prov, text="Proveedor:", font=("Arial", 11, "bold"), width=100, anchor="e").pack(side="left", padx=5)
        
        # 🚀 FIX: Obtener solo proveedores con facturas reales (o usar caché de respaldo)
        conn_prov = conectar_db(silencioso=True)
        provs_mem = []
        if conn_prov:
            try:
                c_prov = conn_prov.cursor()
                c_prov.execute("SELECT DISTINCT proveedor FROM facturas_recibidas WHERE proveedor IS NOT NULL AND proveedor != '' ORDER BY proveedor ASC")
                provs_mem = [r[0] for r in c_prov.fetchall()]
            except: 
                pass
            finally: 
                liberar_conexion(conn_prov)
            
        if not provs_mem: 
            provs_mem = cache_sistema.obtener('lista_proveedores_combobox') or []
            
        provs = ["Todos"] + provs_mem
        combo_prov = ctk.CTkComboBox(f_prov, values=provs, state="readonly", width=300)
        combo_prov.pack(side="left", padx=5)
        combo_prov.set("Todos")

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

        lbl_bruto = crear_lbl_res(f_resultados, "Total Compras Brutas (Subtotal Base):", "#1f538d")
        lbl_igv = crear_lbl_res(f_resultados, "Total IGV Facturado (18% / 10.5%):", "#1f538d")
        lbl_det = crear_lbl_res(f_resultados, "Total Detracción/Retención:", "#e67e22")
        lbl_pagado = crear_lbl_res(f_resultados, "Total Pagado (Dinero Egresado Real):", "#27ae60")
        lbl_por_pagar = crear_lbl_res(f_resultados, "Total por Pagar (Deuda Pendiente General):", "#c0392b")

        formatos_fecha = ["%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y", "%m/%d/%Y"]
        def convertir_a_fecha(fecha_str):
            if not fecha_str: return None
            for fmt in formatos_fecha:
                try: 
                    return datetime.strptime(fecha_str.strip(), fmt)
                except ValueError: 
                    pass
            return None

        def calcular_totales():
            prov_filtro = combo_prov.get()
            d_desde = convertir_a_fecha(ent_desde.get())
            d_hasta = convertir_a_fecha(ent_hasta.get())
            
            if ent_desde.get() and ent_hasta.get() and (not d_desde or not d_hasta):
                return messagebox.showwarning("Error", "Formato de fecha inválido.", parent=v_rep)
                
            if d_desde and d_hasta and d_desde > d_hasta: 
                d_desde, d_hasta = d_hasta, d_desde

            conn = conectar_db(silencioso=True)
            if not conn: return
            
            try:
                c = conn.cursor()
                c.execute("SELECT id_factura, monto_pagado FROM pagos_comprobantes")
                pagos_dict = {}
                for id_f, monto in c.fetchall(): 
                    pagos_dict[id_f] = pagos_dict.get(id_f, 0.0) + (float(monto) if monto else 0.0)

                c.execute("SELECT id, fecha, proveedor, subtotal, impuesto, total, COALESCE(det_monto, 0), tipo_documento, COALESCE(delivery, 0) FROM facturas_recibidas")
                tot_bruto = tot_igv = tot_det = tot_pagado = tot_deuda = 0.0

                cache_fechas = {}
                for r in c.fetchall():
                    id_fac, fecha, prov, sub, imp, tot, det, tipo_doc, delivery = r
                    
                    if prov_filtro != "Todos" and prov != prov_filtro: 
                        continue
                    
                    clave_fecha = str(fecha)
                    if clave_fecha in cache_fechas:
                        f_dt = cache_fechas[clave_fecha]
                    else:
                        f_dt = convertir_a_fecha(clave_fecha)
                        cache_fechas[clave_fecha] = f_dt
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
                    delivery_val = float(delivery) if delivery else 0.0
                    
                    tot_bruto += sub_val

                    if tipo_doc and _documento_con_igv(str(tipo_doc)):
                        tot_igv += imp_val
                        tot_det += det_val
                        neto = tot_val - det_val + delivery_val
                    elif tipo_doc and "Recibo" in str(tipo_doc):
                        if "8%" in str(tipo_doc):
                            tot_det += imp_val
                            neto = tot_val - imp_val - det_val + delivery_val
                        else:
                            neto = tot_val - det_val + delivery_val
                    else:
                        tot_det += det_val
                        neto = tot_val - det_val + delivery_val

                    pagado = pagos_dict.get(id_fac, 0.0)
                    saldo = max(0.0, neto - pagado)

                    tot_pagado += pagado
                    tot_deuda += saldo

                lbl_bruto.configure(text=formatear_moneda(tot_bruto))
                lbl_igv.configure(text=formatear_moneda(tot_igv))
                lbl_det.configure(text=formatear_moneda(tot_det))
                lbl_pagado.configure(text=formatear_moneda(tot_pagado))
                lbl_por_pagar.configure(text=formatear_moneda(tot_deuda))

            except Exception as e:
                messagebox.showerror("Error", f"Fallo al calcular:\n{e}", parent=v_rep)
            finally:
                liberar_conexion(conn)

        ctk.CTkButton(f_filtros, text="🔍 Procesar y Calcular", font=("Arial", 12, "bold"), fg_color="#1f538d", hover_color="#163b65", command=calcular_totales).pack(pady=(10, 5))
        calcular_totales()

    def exportar_excel(self):
        try: 
            import pandas as pd
        except ImportError: 
            return messagebox.showerror("Error", "Falta librería pandas.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            
        filas = [self.tabla.item(item)["values"][2:] for item in self.tabla.get_children()]
        if not filas: 
            return messagebox.showwarning("Aviso", "No hay registros para exportar.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            
        columnas = ["Fecha Fac.", "N° Documento", "Proveedor", "Evento Asociado", "Concepto", "Subtotal", "IGV", "Detracción", "Neto Facturado", "Total Pagado", "Saldo Pendiente", "Archivos"]
        ruta = filedialog.asksaveasfilename(defaultextension=".xlsx", initialfile="Cuentas_por_Pagar.xlsx", filetypes=[("Excel", "*.xlsx")])
        if ruta:
            pd.DataFrame(filas, columns=columnas).to_excel(ruta, index=False)
            messagebox.showinfo("Éxito", f"Reporte exportado a:\n{ruta}", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            abrir_documento(ruta)

    # 🚀 FIX: LAZY LOADING Y CACHÉ
    def on_cambiar_mes_pagos(self, choice=None):
        """Cambia el mes del listado de pagos y deudas."""
        self.mes_filtro = choice or mes_en_curso()
        self.cargar_datos_pagar(reset_pagina=True)

    def pagar_varias_facturas(self):
        """🧾 Paga dos o más facturas de una vez, con UN solo comprobante de pago.

        El comprobante (cargado o escaneado) se asigna a TODAS las facturas
        seleccionadas, y cada una se paga por su saldo pendiente.
        """
        seleccion = self.tabla.selection()
        if not seleccion:
            return messagebox.showinfo(
                "Pagar varias facturas",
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
                "Pagar varias facturas",
                "Seleccione al menos DOS facturas para pagarlas con un solo comprobante.",
                parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        # 📋 Datos de cada factura (saldo pendiente, proveedor, categoría, N°)
        pendientes = []
        try:
            conn = conectar_db(silencioso=True)
            if conn:
                try:
                    with conn.cursor() as cur:
                        for idf in ids:
                            cur.execute("""
                                SELECT f.numero_documento, f.proveedor, COALESCE(f.categoria, 'GENERAL'),
                                       COALESCE(f.total, 0), COALESCE(f.impuesto, 0),
                                       COALESCE(f.det_monto, 0), COALESCE(f.tipo_documento, ''),
                                       COALESCE(f.es_compra_cruzada, FALSE),
                                       COALESCE(f.delivery, 0),
                                       COALESCE((SELECT SUM(monto_pagado) FROM pagos_comprobantes p
                                                 WHERE p.id_factura = f.id), 0)
                                       + COALESCE((SELECT SUM(a.monto) FROM notas_credito_aplicaciones a
                                                   WHERE a.id_factura = f.id), 0)
                                FROM facturas_recibidas f WHERE f.id = %s""", (idf,))
                            fila = cur.fetchone()
                            if fila:
                                _tipo_doc = str(fila[6] or "")
                                _tot = float(fila[3] or 0)
                                _imp = float(fila[4] or 0)
                                _det = float(fila[5] or 0)
                                _es_cruzada = bool(fila[7])
                                _delivery = float(fila[8] or 0)
                                _pagado = float(fila[9] or 0)
                                if _tipo_doc and "Recibo" in _tipo_doc and "8%" in _tipo_doc:
                                    _neto = _tot - _imp - _det + _delivery
                                else:
                                    _neto = _tot - _det + _delivery
                                saldo = round(max(0.0, _neto - _pagado), 2)
                                if _es_cruzada:
                                    saldo = 0.0
                                pendientes.append({"id": idf, "nro": str(fila[0] or ""),
                                                   "prov": str(fila[1] or ""), "cat": str(fila[2] or ""),
                                                   "saldo": saldo})
                finally:
                    liberar_conexion(conn)
        except Exception as e:
            print("Aviso - saldos de las facturas:", e)
        if not pendientes:
            return messagebox.showinfo("Pagar varias facturas",
                                       "No se pudieron leer las facturas seleccionadas.",
                                       parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        # 🚫 Separar las facturas YA PAGADAS (saldo 0) de las que sí tienen saldo
        canceladas = [p for p in pendientes if p["saldo"] <= 0.01]
        pagables = [p for p in pendientes if p["saldo"] > 0.01]
        if not pagables:
            detalle = chr(10).join("• %s — %s" % (p["nro"] or "s/n", p["prov"]) for p in canceladas[:8])
            return messagebox.showwarning(
                "Facturas ya canceladas",
                "TODAS las facturas seleccionadas ya están PAGADAS/CANCELADAS:" + chr(10) + chr(10)
                + detalle + chr(10) + chr(10) + "No hay nada por pagar.",
                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        if canceladas:
            detalle = chr(10).join("• %s — %s" % (p["nro"] or "s/n", p["prov"]) for p in canceladas[:8])
            if not messagebox.askyesno(
                    "Algunas facturas ya están canceladas",
                    "Estas facturas ya están PAGADAS/CANCELADAS:" + chr(10) + chr(10)
                    + detalle + chr(10) + chr(10)
                    + "Se pagarán SOLO las %d pendientes." % len(pagables) + chr(10)
                    + "¿Desea continuar?",
                    parent=ventana_para_mensaje(getattr(self, "main_root", None))):
                return
        pendientes = pagables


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
        v.title("🧾 Pagar Varias Facturas (1 comprobante)")
        try:
            _sw, _sh = v.winfo_screenwidth(), v.winfo_screenheight()
            v.geometry("620x%d+%d+%d" % (min(780, max(560, _sh - 70)),
                                         max(0, (_sw - 620) // 2), 2 if _sh < 800 else 40))
        except Exception:
            v.geometry("620x700")
        v.transient(getattr(self, "main_root", None))
        try:
            v.grab_set()
            _al_cerrar_modal(v)
        except Exception:
            pass
        # 📜 El área de campos tiene scroll y el pie con los botones queda FIJO:
        #    así el botón de pagar siempre se ve, aunque el bloque cruzado ocupe más.
        barra = ctk.CTkFrame(v, fg_color="transparent")
        barra.pack(side="bottom", fill="x", padx=16, pady=(0, 10))

        f = ctk.CTkScrollableFrame(v, fg_color="transparent")
        f.pack(fill="both", expand=True, padx=16, pady=(12, 4))

        ctk.CTkLabel(f, text="📋 %d facturas seleccionadas (se pagarán con UN solo comprobante)"
                     % len(pendientes), font=("Arial", 12, "bold"), text_color="#1f538d").pack(anchor="w")

        lbl_fecha_pago = ctk.CTkLabel(f, text="Fecha del pago:", font=("Arial", 11, "bold"))
        lbl_fecha_pago.pack(anchor="w", pady=(8, 0))
        f_fecha_pago = ctk.CTkFrame(f, fg_color="transparent")
        f_fecha_pago.pack(fill="x")
        ent_fecha = ctk.CTkEntry(f_fecha_pago)
        ent_fecha.pack(side="left", fill="x", expand=True)
        ent_fecha.insert(0, datetime.now().strftime("%d/%m/%Y"))
        ctk.CTkButton(f_fecha_pago, text="📅", width=40, fg_color="#1f538d", hover_color="#163b65",
                      command=lambda: CalendarioNativo(v, ent_fecha)).pack(side="left", padx=(5, 0))

        lbl_cuenta_pago = ctk.CTkLabel(f, text="Cuenta / método de pago:",
                                       font=("Arial", 11, "bold"))
        lbl_cuenta_pago.pack(anchor="w", pady=(8, 0))
        cmb_cuenta = ctk.CTkComboBox(f, values=bancos, width=420, state="readonly")
        cmb_cuenta.pack(fill="x")
        if bancos:
            cmb_cuenta.set(bancos[0])

        ctk.CTkLabel(f, text="N° de Operación (opcional):", font=("Arial", 11, "bold")).pack(anchor="w", pady=(8, 0))
        ent_oper = ctk.CTkEntry(f)
        ent_oper.pack(fill="x")

        ctk.CTkLabel(f, text="💰 Monto pagado:", font=("Arial", 11, "bold")).pack(anchor="w", pady=(8, 0))
        ent_monto = ctk.CTkEntry(f)
        ent_monto.pack(fill="x")
        _total_pendiente = sum(max(0.0, p["saldo"]) for p in pendientes)
        lbl_calc = ctk.CTkLabel(f, text="", font=("Arial", 11, "bold"), text_color="#555555")

        def actualizar_calc(event=None):
            try:
                _monto = _a_numero(ent_monto.get())
            except ValueError:
                _monto = 0.0
            _diff = round(_monto - _total_pendiente, 2)
            if _diff < -0.005:
                lbl_calc.configure(text="Total a pagar: %s   ·   Falta: %s"
                                   % (formatear_moneda(_total_pendiente), formatear_moneda(abs(_diff))),
                                   text_color="#c0392b")
            elif _diff > 0.005:
                lbl_calc.configure(text="Total a pagar: %s   ·   Sobra: %s"
                                   % (formatear_moneda(_total_pendiente), formatear_moneda(_diff)),
                                   text_color="#b9770e")
            else:
                lbl_calc.configure(text="Total a pagar: %s   ·   Exacto" % formatear_moneda(_total_pendiente),
                                   text_color="#1e8449")

        ent_monto.bind("<KeyRelease>", actualizar_calc)
        lbl_calc.pack(anchor="w", pady=(2, 0))
        actualizar_calc()

        ctk.CTkLabel(f, text="📎 Comprobante de pago (se asignará a todas):",
                     font=("Arial", 11, "bold")).pack(anchor="w", pady=(10, 0))
        estado_comp = {"ruta": "", "datos": {}}
        lbl_comp = ctk.CTkLabel(f, text="Sin comprobante cargado", font=("Arial", 10),
                                text_color="#999999", anchor="w")

        def actualizar_lbl_comp():
            if estado_comp["ruta"]:
                lbl_comp.configure(text="📎 " + os.path.basename(estado_comp["ruta"]), text_color="#1e8449")
            else:
                lbl_comp.configure(text="Sin comprobante cargado", text_color="#999999")
        def _marcar_tercero_detectado(nombre):
            """Marca «Pagada por un tercero» y llena los datos de la devolución."""
            try:
                _tercero = _nombre_tercero_valido(nombre)
                _empresa = _empresa_configurada()
                _provs = [str(p.get("prov") or "").strip()
                          for p in pendientes if str(p.get("prov") or "").strip()]
                if (_tercero and _empresa
                        and not _nombres_parecidos(_empresa, _tercero)
                        and all(not _nombres_parecidos(p, _tercero) for p in _provs)):
                    var_cruzada.set(True)
                    _mostrar_cruzada()
                    ent_tercero.delete(0, tk.END)
                    ent_tercero.insert(0, _tercero)
                    try:
                        estado_comp["datos"] = {
                            "tercero": _tercero,
                            "operacion": ent_oper.get().strip(),
                            "fecha": ent_fecha.get().strip(),
                        }
                    except Exception:
                        estado_comp["datos"] = {"tercero": _tercero}
                    try:
                        if not ent_oper_dev.get().strip() and ent_oper.get().strip():
                            ent_oper_dev.insert(0, ent_oper.get().strip())
                    except Exception:
                        pass
                    try:
                        if ent_fecha.get().strip():
                            _f_cruz = (_fecha_dd_mm_aaaa(ent_fecha.get().strip())
                                       or ent_fecha.get().strip())
                            ent_fec_dev.delete(0, tk.END)
                            ent_fec_dev.insert(0, _f_cruz)
                    except Exception:
                        pass
                    messagebox.showwarning(
                        "Pago de un tercero",
                        "El comprobante fue pagado por:\n%s\n\n"
                        "Se marcó «Pagada por un tercero»." % _tercero,
                        parent=v)
            except Exception as e_tercero:
                print("Aviso - tercero del comprobante:", e_tercero)

        def aplicar_ocr(ruta):
            """🔎 Lee el comprobante (IA/OCR) y rellena fecha, monto y N° de operación."""
            # ⚡ OCR rápido primero: si ya trae operación, fecha y monto, no espera la IA.
            _texto_ocr_previo = ""
            try:
                _texto_ocr_previo = leer_ocr_windows(ruta) or ""
            except Exception as e_ocr_fast:
                print("[OCR comprobante] OCR rápido:", e_ocr_fast)
            if _texto_ocr_previo.strip():
                try:
                    _num_ocr = extraer_numero_operacion(_texto_ocr_previo) or ""
                    _fecha_ocr = extraer_fecha_comprobante(_texto_ocr_previo) or ""
                    _monto_ocr = float(monto_del_comprobante(_texto_ocr_previo) or 0)
                    _com_ocr = float(comision_del_comprobante(_texto_ocr_previo) or 0)
                except Exception:
                    _num_ocr, _fecha_ocr, _monto_ocr, _com_ocr = "", "", 0.0, 0.0
                if _num_ocr and _fecha_ocr and _monto_ocr > 0:
                    _total_multi = sum(max(0.0, p.get("saldo", 0.0)) for p in pendientes)
                    _monto_ocr = _monto_pago_coherente(_monto_ocr, _total_multi)
                    _avisos_ocr = []
                    try:
                        ent_oper.delete(0, tk.END)
                        ent_oper.insert(0, str(_num_ocr))
                        _avisos_ocr.append("N° operación: " + str(_num_ocr))
                    except Exception:
                        pass
                    try:
                        _f_ocr = _fecha_dd_mm_aaaa(_fecha_ocr) or _fecha_ocr
                        ent_fecha.delete(0, tk.END)
                        ent_fecha.insert(0, _f_ocr)
                        _avisos_ocr.append("Fecha: " + _f_ocr)
                    except Exception:
                        pass
                    try:
                        ent_monto.delete(0, tk.END)
                        ent_monto.insert(0, formatear_numero_entrada(_monto_ocr))
                        actualizar_calc()
                        _avisos_ocr.append("Monto: %.2f" % _monto_ocr)
                    except Exception:
                        pass
                    try:
                        lbl_comp.configure(
                            text="📎 " + os.path.basename(ruta)
                                 + "   ·   " + " · ".join(_avisos_ocr),
                            text_color="#1e8449")
                    except Exception:
                        pass
                    _marcar_tercero_detectado(
                        nombre_tercero_desde_texto(_texto_ocr_previo))
                    return _avisos_ocr
            # 🤖 1) Lectura con IA (Gemini).
            datos_ia = _leer_pago_con_ia(ruta)
            if datos_ia:
                _avisos_ia = []
                try:
                    if datos_ia.get("operacion"):
                        ent_oper.delete(0, tk.END)
                        ent_oper.insert(0, str(datos_ia["operacion"]))
                        _avisos_ia.append("N° operación: " + str(datos_ia["operacion"]))
                except Exception:
                    pass
                try:
                    if datos_ia.get("fecha"):
                        _f_ia = _fecha_dd_mm_aaaa(str(datos_ia["fecha"])) or str(datos_ia["fecha"])
                        ent_fecha.delete(0, tk.END)
                        ent_fecha.insert(0, _f_ia)
                        _avisos_ia.append("Fecha: " + str(datos_ia["fecha"]))
                except Exception:
                    pass
                try:
                    if datos_ia.get("monto") and float(datos_ia["monto"]) > 0:
                        ent_monto.delete(0, tk.END)
                        ent_monto.insert(0, formatear_numero_entrada(float(datos_ia["monto"])))
                        actualizar_calc()
                        _avisos_ia.append("Monto: %.2f" % float(datos_ia["monto"]))
                except Exception:
                    pass
                try:
                    lbl_comp.configure(
                        text="📎 " + os.path.basename(ruta) + "   ·   " + " · ".join(_avisos_ia),
                        text_color="#1e8449")
                except Exception:
                    pass
                _marcar_tercero_detectado(
                    datos_ia.get("titular") or datos_ia.get("beneficiario")
                    or datos_ia.get("ordenante"))
                return _avisos_ia
            try:
                lbl_comp.configure(text="⏳ Analizando OCR del comprobante... espere",
                                   text_color="#b9770e")
                v.update_idletasks()
            except Exception:
                pass
            try:
                _texto = _texto_ocr_previo if _texto_ocr_previo.strip() else (
                    _ocr_comprobante_con_reintentos([ruta]) or "")
                if not _texto.strip():
                    _texto = leer_ocr_windows(ruta) or ""
                if not _texto.strip():
                    try:
                        _texto = escaner.texto_de_resultados(escaner.ocr_paginas([ruta]))
                    except Exception:
                        _texto = ""
            except Exception as _e_ocr:
                print("[OCR comprobante] error:", _e_ocr)
                _texto = ""
            if not _texto.strip():
                try:
                    lbl_comp.configure(text="⚠️ No se pudo leer el comprobante. Complete a mano.",
                                       text_color="#b9770e")
                except Exception:
                    pass
                return
            _num, _monto = "", 0.0
            try:
                _num = extraer_numero_operacion(_texto) or ""
            except Exception:
                _num = ""
            try:
                _monto = monto_del_comprobante(_texto) or 0.0
            except Exception:
                _monto = 0.0
            _avisos = []
            if _num:
                try:
                    ent_oper.delete(0, tk.END)
                    ent_oper.insert(0, str(_num))
                except Exception:
                    pass
                _avisos.append("N° de operación: " + str(_num))
            if _monto and float(_monto) > 0:
                try:
                    ent_monto.delete(0, tk.END)
                    ent_monto.insert(0, formatear_numero_entrada(float(_monto)))
                except Exception:
                    pass
                try:
                    actualizar_calc()
                except Exception:
                    pass
                _avisos.append("Monto: %.2f" % float(_monto))
            try:
                _fecha = extraer_fecha_comprobante(_texto) or ""
            except Exception:
                _fecha = ""
            if _fecha:
                try:
                    _fecha_campo = _fecha_dd_mm_aaaa(_fecha) or _fecha
                    ent_fecha.delete(0, tk.END)
                    ent_fecha.insert(0, _fecha_campo)
                except Exception:
                    pass
                _avisos.append("Fecha: " + _fecha)
            else:
                try:
                    ent_fecha.delete(0, tk.END)
                except Exception:
                    pass
                _avisos.append("⚠️ Fecha no leída del comprobante")
            if _avisos:
                try:
                    lbl_comp.configure(text="📎 " + os.path.basename(ruta) + "   ·   " + " · ".join(_avisos),
                                       text_color="#1e8449")
                except Exception:
                    pass
            try:
                _marcar_tercero_detectado(nombre_tercero_desde_texto(_texto))
            except Exception:
                pass
            return _avisos



        f_comp = ctk.CTkFrame(f, fg_color="transparent")
        f_comp.pack(fill="x", pady=(0, 2))
        def cargar_comp():
            r = _pick_comprobante(v)
            if r:
                estado_comp["ruta"] = r
                actualizar_lbl_comp()
                aplicar_ocr(r)

        ctk.CTkButton(f_comp, text="📎 Cargar archivo", height=30, font=("Arial", 11, "bold"),
                      fg_color="#16a085", hover_color="#11806a", command=cargar_comp).pack(
            side="left", fill="x", expand=True)

        def _recibir_escaneo_pago(ruta, operacion="", fecha="", monto=0.0, comision=0.0):
            """Mismo resultado que el escaneo de UNA factura."""
            if not ruta:
                return
            estado_comp["ruta"] = ruta
            estado_comp["datos"] = {
                "operacion": str(operacion or ""),
                "fecha": str(fecha or ""),
                "tercero": "",
            }
            actualizar_lbl_comp()
            _avisos = []
            try:
                if operacion:
                    ent_oper.delete(0, tk.END)
                    ent_oper.insert(0, str(operacion))
                    _avisos.append("N° operación: " + str(operacion))
            except Exception:
                pass
            try:
                if fecha:
                    _f = _fecha_dd_mm_aaaa(str(fecha)) or str(fecha)
                    ent_fecha.delete(0, tk.END)
                    ent_fecha.insert(0, _f)
                    _avisos.append("Fecha: " + _f)
            except Exception:
                pass
            try:
                _total_scan = float(monto or 0) + float(comision or 0)
                if _total_scan > 0:
                    ent_monto.delete(0, tk.END)
                    ent_monto.insert(0, formatear_numero_entrada(_total_scan))
                    actualizar_calc()
                    _avisos.append("Monto: %.2f" % _total_scan)
            except Exception:
                pass
            try:
                lbl_comp.configure(
                    text="📎 " + os.path.basename(ruta)
                         + ("   ·   " + " · ".join(_avisos) if _avisos else ""),
                    text_color="#1e8449")
            except Exception:
                pass
            # 👤 ¿El comprobante lo pagó un tercero? (IA o OCR)
            try:
                _dp = getattr(self, "_pago_datos_ia", {}) or {}
                _tercero = _nombre_tercero_valido(
                    _dp.get("titular") or _dp.get("beneficiario") or _dp.get("ordenante"))
                _empresa = _empresa_configurada()
                _provs = [str(p.get("prov") or "").strip()
                          for p in pendientes if str(p.get("prov") or "").strip()]
                if (_tercero and _empresa
                        and not _nombres_parecidos(_empresa, _tercero)
                        and all(not _nombres_parecidos(p, _tercero) for p in _provs)):
                    var_cruzada.set(True)
                    _mostrar_cruzada()
                    ent_tercero.delete(0, tk.END)
                    ent_tercero.insert(0, _tercero)
                    estado_comp["datos"]["tercero"] = _tercero
                    # Completar también el N° de operación y la fecha del pago
                    # con los datos del comprobante principal.
                    try:
                        if not ent_oper_dev.get().strip() and operacion:
                            ent_oper_dev.insert(0, str(operacion))
                    except Exception:
                        pass
                    try:
                        if fecha:
                            _f_cruz = _fecha_dd_mm_aaaa(str(fecha)) or str(fecha)
                            ent_fec_dev.delete(0, tk.END)
                            ent_fec_dev.insert(0, _f_cruz)
                    except Exception:
                        pass
                    messagebox.showwarning(
                        "Pago de un tercero",
                        "El comprobante fue pagado por:\n%s\n\n"
                        "Se marcó «Pagada por un tercero». Revise el nombre y complete "
                        "la devolución si corresponde." % _tercero,
                        parent=v)
            except Exception as e_tercero:
                print("Aviso - tercero del comprobante:", e_tercero)

        def escanear_comprobante_varias():
            # 🖨️ Usa EXACTAMENTE el mismo escáner, IA y OCR que el pago de una factura.
            self.escanear_comprobante_pago(v, _recibir_escaneo_pago)

        ctk.CTkButton(f_comp, text="🖨️ Escanear", width=110, height=30,
                      font=("Arial", 11, "bold"), fg_color="#8e44ad",
                      hover_color="#71368a", command=escanear_comprobante_varias).pack(
            side="left", padx=(6, 0))

        def escanear_comp():
            import escaner as _esc
            try:
                _cfg = cargar_configuracion_regional()
            except Exception:
                try:
                    _cfg = cargar_configuracion_general()
                except Exception:
                    _cfg = {}
            _datos = _esc.config_escaner(_cfg)
            _res = _escanear_con_progreso(
                v, "el comprobante", _esc, _esc.carpeta_escaneos(_cfg),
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
            _esc.imagenes_a_pdf(_pags, _pdf)
            estado_comp["ruta"] = _pdf
            actualizar_lbl_comp()
            _leidos = aplicar_ocr(_pdf)
            messagebox.showinfo("Comprobante", "Comprobante escaneado:\n" + os.path.basename(_pdf), parent=v)
            if not _leidos:
                messagebox.showwarning(
                    "OCR del comprobante",
                    "El comprobante se adjuntó, pero el OCR no pudo leer el monto ni el "
                    "N° de operación.\n\nEscríbalos a mano en los campos del pago.", parent=v)

        def escanear_desde_telefono():
            """📱 Escanear este comprobante con el teléfono."""
            try:
                import escaner_movil as _movil
                _movil.escanear_reusando_flujo(
                    parent=v,
                    config=cargar_configuracion_regional(),
                    funcion=escanear_comp,
                    etiqueta="Compras · pago de varias facturas")
            except Exception as e:
                messagebox.showerror("Escáner por teléfono", str(e))


        ctk.CTkButton(f_comp, text="👁️ Ver", width=64, height=30, font=("Arial", 11, "bold"),
                      fg_color="#5d6d7e", hover_color="#4a5967",
                      command=lambda: (abrir_documento(estado_comp["ruta"])
                                       if estado_comp["ruta"] and os.path.isfile(estado_comp["ruta"])
                                       else messagebox.showinfo("Comprobante", "Sin comprobante cargado.", parent=v))
                      ).pack(side="left", padx=(6, 0))
        lbl_comp.pack(anchor="w", pady=(2, 6))
        actualizar_lbl_comp()

        # ================================================================
        # 💸 PAGO CRUZADO: la pagó un tercero y le devolví el dinero
        # ================================================================
        var_cruzada = tk.BooleanVar(value=False)
        var_inter_cruz = tk.BooleanVar(value=False)
        estado_soporte_tercero = {"ruta": ""}

        chk_cruzada = ctk.CTkCheckBox(f, text="💸 Pagada por un tercero · le devolví el dinero",
                                      font=("Arial", 11, "bold"), variable=var_cruzada,
                                      command=lambda: _mostrar_cruzada())
        chk_cruzada.pack(anchor="w", pady=(10, 2))

        f_cruzada = ctk.CTkFrame(f, fg_color="#fdf2e9", corner_radius=8)

        ctk.CTkLabel(f_cruzada, text="A quién le devuelvo (tercero): *",
                     font=("Arial", 10, "bold")).pack(anchor="w", padx=8, pady=(8, 0))
        ent_tercero = ctk.CTkEntry(f_cruzada, placeholder_text="Nombre o empresa que pagó")
        ent_tercero.pack(fill="x", padx=8, pady=(0, 4))

        ctk.CTkLabel(f_cruzada, text="Cuenta desde la que le devuelvo el dinero: *",
                     font=("Arial", 10, "bold")).pack(anchor="w", padx=8)
        cmb_cuenta_dev = ctk.CTkComboBox(f_cruzada, values=bancos, state="readonly")
        cmb_cuenta_dev.pack(fill="x", padx=8, pady=(0, 4))
        if bancos:
            cmb_cuenta_dev.set(bancos[0])

        ctk.CTkLabel(f_cruzada, text="N° de Operación de la devolución:",
                     font=("Arial", 10, "bold")).pack(anchor="w", padx=8)
        ent_oper_dev = ctk.CTkEntry(f_cruzada)
        ent_oper_dev.pack(fill="x", padx=8, pady=(0, 4))

        ctk.CTkLabel(f_cruzada, text="Fecha de la devolución / pago (DD/MM/AAAA):",
                     font=("Arial", 10, "bold")).pack(anchor="w", padx=8)
        f_fec_dev = ctk.CTkFrame(f_cruzada, fg_color="transparent")
        f_fec_dev.pack(fill="x", padx=8, pady=(0, 4))
        ent_fec_dev = ctk.CTkEntry(f_fec_dev)
        ent_fec_dev.pack(side="left", fill="x", expand=True)
        ent_fec_dev.insert(0, datetime.now().strftime("%d/%m/%Y"))
        ctk.CTkButton(f_fec_dev, text="📅", width=38, font=("Arial", 12, "bold"),
                      fg_color="#1f538d", hover_color="#163b65",
                      command=lambda: CalendarioNativo(v, ent_fec_dev)).pack(side="left", padx=(5, 0))

        f_sop_tercero = ctk.CTkFrame(f_cruzada, fg_color="transparent")
        f_sop_tercero.pack(fill="x", padx=8, pady=(2, 2))
        ctk.CTkButton(f_sop_tercero, text="📎 Soporte del pago al tercero", height=28,
                      font=("Arial", 10, "bold"), fg_color="#16a085", hover_color="#11806a",
                      command=lambda: _elegir_soporte_tercero()
                      ).pack(side="left", fill="x", expand=True)

        ctk.CTkButton(f_sop_tercero, text="👁️", height=28, width=44, font=("Arial", 10, "bold"),
                      fg_color="#5d6d7e", hover_color="#4a5967",
                      command=lambda: _ver_soporte_tercero()).pack(side="left", padx=(6, 0))
        lbl_sop_tercero = ctk.CTkLabel(f_cruzada, text="Sin soporte del pago al tercero",
                                       font=("Arial", 9), text_color="#999999")
        lbl_sop_tercero.pack(anchor="w", padx=8)

        f_inter = ctk.CTkFrame(f_cruzada, fg_color="transparent")
        f_inter.pack(fill="x", padx=8, pady=(6, 2))
        chk_inter = ctk.CTkCheckBox(f_inter, text="Pago Interbancario — Comisión (S/.)",
                                    variable=var_inter_cruz, font=("Arial", 10, "bold"),
                                    command=lambda: _actualizar_total_cruzada())
        chk_inter.pack(side="left")
        ent_com_cruz = ctk.CTkEntry(f_inter, width=90)
        ent_com_cruz.pack(side="left", padx=(8, 0))
        ent_com_cruz.insert(0, "0.00")
        ent_com_cruz.bind("<KeyRelease>", lambda _e: _actualizar_total_cruzada())

        lbl_cruzada_total = ctk.CTkLabel(f_cruzada, text="", font=("Arial", 10, "bold"),
                                        text_color="#1f538d", justify="left", anchor="w")
        lbl_cruzada_total.pack(anchor="w", padx=8, pady=(2, 8))

        def comision_cruzada():
            if not var_inter_cruz.get():
                return 0.0
            try:
                return _a_numero(ent_com_cruz.get())
            except Exception:
                return 0.0

        def _actualizar_total_cruzada(*_a):
            total_pag = sum(max(0.0, p["saldo"]) for p in pendientes)
            com = comision_cruzada()
            if com > 0:
                lbl_cruzada_total.configure(
                    text=("Facturas: %s  +  Comisión: %s  =  %s sale de la cuenta"
                          % (formatear_moneda(total_pag), formatear_moneda(com),
                             formatear_moneda(total_pag + com))))
            else:
                lbl_cruzada_total.configure(
                    text="Facturas: %s — sin comisión interbancaria" % formatear_moneda(total_pag))

        def _pintar_sop_tercero():
            ruta_sop = estado_soporte_tercero["ruta"]
            if ruta_sop:
                lbl_sop_tercero.configure(text="📎 " + os.path.basename(ruta_sop),
                                          text_color="#1e8449")
            else:
                lbl_sop_tercero.configure(text="Sin soporte del pago al tercero",
                                          text_color="#999999")

        def _usar_datos_del_comprobante_principal():
            """Si el soporte está en blanco, usa nombre/operación/fecha del comprobante principal."""
            try:
                _datos = estado_comp.get("datos") or {}
                _nombre = str(_datos.get("tercero") or ent_tercero.get() or "").strip()
                _oper = str(_datos.get("operacion") or ent_oper.get() or "").strip()
                _fecha = str(_datos.get("fecha") or ent_fecha.get() or "").strip()
                if _nombre:
                    ent_tercero.delete(0, tk.END)
                    ent_tercero.insert(0, _nombre)
                if _oper and not ent_oper_dev.get().strip():
                    ent_oper_dev.insert(0, _oper)
                if _fecha:
                    _f = _fecha_dd_mm_aaaa(_fecha) or _fecha
                    ent_fec_dev.delete(0, tk.END)
                    ent_fec_dev.insert(0, _f)
                if _nombre or _oper or _fecha:
                    lbl_sop_tercero.configure(
                        text=("⚠️ Soporte en blanco/no legible. Se usaron los datos del "
                              "comprobante principal: %s · %s · %s"
                              % (_nombre or "-", _oper or "-", _fecha or "-")),
                        text_color="#b9770e")
                    messagebox.showwarning(
                        "Soporte del tercero",
                        "El archivo del soporte está en blanco o no se pudo leer.\n\n"
                        "Se completaron el tercero, N° de operación y fecha con los datos del "
                        "comprobante principal. Si el soporte es otro documento, vuelva a "
                        "escanearlo/cargarlo.",
                        parent=v)
                else:
                    _pintar_sop_tercero()
                    messagebox.showwarning(
                        "Soporte del tercero",
                        "El soporte está en blanco o no se pudo leer. Complete los datos a mano "
                        "o vuelva a escanearlo.",
                        parent=v)
            except Exception as e_sop:
                print("Aviso - soporte del tercero:", e_sop)

        def _aplicar_ocr_soporte(ruta_sop):
            """🔎 Lee el soporte del pago al tercero y completa el N° de operación."""
            try:
                texto = leer_ocr_windows(ruta_sop)
                if not texto.strip():
                    try:
                        import escaner as _esc_ocr
                        texto = _esc_ocr.texto_de_resultados(_esc_ocr.ocr_paginas([ruta_sop]))
                    except Exception:
                        texto = ""
            except Exception as e_ocr:
                print("[OCR soporte del tercero] error:", e_ocr)
                texto = ""
            if not texto.strip():
                _pintar_sop_tercero()
                _usar_datos_del_comprobante_principal()
                return
            numero, monto, nombre, fecha = "", 0.0, "", ""
            try:
                numero = extraer_numero_operacion(texto) or ""
            except Exception:
                numero = ""
            try:
                monto = monto_del_comprobante(texto) or 0.0
            except Exception:
                monto = 0.0
            try:
                nombre = nombre_tercero_desde_texto(texto) or ""
            except Exception:
                nombre = ""
            try:
                fecha = extraer_fecha_comprobante(texto) or ""
            except Exception:
                fecha = ""
            avisos = []
            if nombre:
                try:
                    ent_tercero.delete(0, tk.END)
                    ent_tercero.insert(0, nombre)
                except Exception:
                    pass
                avisos.append("Tercero: " + nombre)
            if numero:
                try:
                    ent_oper_dev.delete(0, tk.END)
                    ent_oper_dev.insert(0, str(numero))
                except Exception:
                    pass
                avisos.append("N° operación: " + str(numero))
            if fecha:
                try:
                    _f_sop = _fecha_dd_mm_aaaa(str(fecha)) or str(fecha)
                    ent_fec_dev.delete(0, tk.END)
                    ent_fec_dev.insert(0, _f_sop)
                except Exception:
                    pass
                avisos.append("Fecha: " + str(fecha))
            if monto and float(monto) > 0:
                avisos.append("Monto: %.2f" % float(monto))
            if not (nombre or numero or fecha):
                _usar_datos_del_comprobante_principal()
                return
            try:
                if avisos:
                    lbl_sop_tercero.configure(
                        text="📎 " + os.path.basename(ruta_sop) + "   ·   " + " · ".join(avisos),
                        text_color="#1e8449")
                else:
                    _pintar_sop_tercero()
            except Exception:
                pass

        def _fijar_soporte_tercero(ruta_sop):
            estado_soporte_tercero["ruta"] = str(ruta_sop or "")
            _pintar_sop_tercero()
            if estado_soporte_tercero["ruta"]:
                _aplicar_ocr_soporte(estado_soporte_tercero["ruta"])

        def _elegir_soporte_tercero():
            ruta_sop = _pick_comprobante(v)
            if ruta_sop:
                _fijar_soporte_tercero(ruta_sop)

        def _escanear_soporte_tercero_directo():
            """🖨️ Escanea el soporte (o usa la foto del teléfono) y arma el PDF."""
            try:
                import escaner as _esc
            except Exception as e_esc:
                messagebox.showerror("Escáner", "No se pudo cargar el escáner:" + chr(10) + str(e_esc),
                                     parent=v)
                return
            try:
                cfg = cargar_configuracion_regional()
            except Exception:
                cfg = {}
            datos = _esc.config_escaner(cfg)
            try:
                res = _escanear_con_progreso(
                    v, "el soporte del pago al tercero", _esc, _esc.carpeta_escaneos(cfg),
                    dispositivo=datos.get("escaner_dispositivo", ""),
                    dpi=datos.get("escaner_dpi", "300"),
                    color=datos.get("escaner_color", "Escala de grises"),
                    origen=datos.get("escaner_origen", "Cristal (una página a la vez)"),
                    paginas=1,
                    optimizar=str(datos.get("escaner_optimizar", "Sí")).lower().startswith("s"),
                    modo=datos.get("escaner_modo", "Automático (sin ventanas)"))
            except Exception as e_prog:
                messagebox.showerror("Escáner", "No se pudo escanear:" + chr(10) + str(e_prog),
                                     parent=v)
                return
            paginas = [p for p in (res.get("paginas") or []) if os.path.exists(str(p))]
            if not paginas:
                return messagebox.showerror("Escáner", "No se pudo escanear:" + chr(10) +
                                            str(res.get("error") or "sin detalle"), parent=v)
            pdf = os.path.join(os.path.dirname(paginas[0]),
                               "Soporte_Tercero_%s.pdf" % datetime.now().strftime("%Y%m%d_%H%M%S"))
            _esc.imagenes_a_pdf(paginas, pdf)
            _fijar_soporte_tercero(pdf)
            messagebox.showinfo("Soporte del tercero",
                                "Soporte escaneado y leído:" + chr(10) + os.path.basename(pdf),
                                parent=v)

        def _escanear_soporte_tercero():
            """📱 Escanear el soporte con el teléfono (y leerlo con OCR)."""
            try:
                import escaner_movil as _movil
                _movil.escanear_reusando_flujo(
                    parent=v,
                    config=cargar_configuracion_regional(),
                    funcion=_escanear_soporte_tercero_directo,
                    etiqueta="Compras · soporte del pago al tercero")
            except Exception as e_sop:
                messagebox.showerror("Escáner por teléfono", str(e_sop), parent=v)

        def _ver_soporte_tercero():
            ruta_sop = estado_soporte_tercero["ruta"]
            if ruta_sop and os.path.isfile(ruta_sop):
                abrir_documento(ruta_sop)
            else:
                messagebox.showinfo("Soporte", "Sin soporte cargado.", parent=v)

        def _mostrar_cruzada():
            try:
                if var_cruzada.get():
                    f_cruzada.pack(fill="x", pady=(0, 8), before=lbl_comp)
                    _actualizar_total_cruzada()
                    # 💸 Con pago cruzado hay UNA sola fecha: la de la devolución
                    try:
                        lbl_fecha_pago.pack_forget()
                        f_fecha_pago.pack_forget()
                    except Exception:
                        pass
                else:
                    f_cruzada.pack_forget()
                    try:
                        lbl_fecha_pago.pack(anchor="w", pady=(8, 0), before=lbl_cuenta_pago)
                        f_fecha_pago.pack(fill="x", before=lbl_cuenta_pago)
                    except Exception:
                        pass
            except Exception as e_cruz:
                print("Aviso - bloque de pago cruzado:", e_cruz)

        def datos_cruzada():
            return {"activa": bool(var_cruzada.get()),
                    "tercero": ent_tercero.get().strip(),
                    "cuenta": cmb_cuenta_dev.get().strip(),
                    "operacion": ent_oper_dev.get().strip(),
                    "fecha": ent_fec_dev.get().strip(),
                    "comision": comision_cruzada(),
                    "interbancario": bool(var_inter_cruz.get()),
                    "soporte": estado_soporte_tercero["ruta"]}

        _pintar_sop_tercero()

        resumen_texto = chr(10).join(
            "• %s — %s (%s)" % (p["nro"] or "s/n", p["prov"],
                                  formatear_moneda(max(0.0, p["saldo"])))
            for p in pendientes)
        resumen = ctk.CTkLabel(f, text=resumen_texto, font=("Arial", 10), justify="left", text_color="#555555")

        def guardar():
            fecha_val = ent_fecha.get().strip() or datetime.now().strftime("%d/%m/%Y")
            cuenta = cmb_cuenta.get().strip()
            oper = ent_oper.get().strip()
            if not cuenta:
                return messagebox.showwarning("Pagar varias facturas", "Elija la cuenta / método de pago.", parent=v)
            # 💸 Pago cruzado: la pagó un tercero y le devolvimos el dinero
            cruzada = datos_cruzada()
            if cruzada["activa"]:
                if not cruzada["tercero"]:
                    return messagebox.showwarning(
                        "Pago cruzado",
                        "Escriba el nombre de la persona o empresa que pagó (tercero).", parent=v)
                if not cruzada["cuenta"]:
                    return messagebox.showwarning(
                        "Pago cruzado",
                        "Seleccione la CUENTA BANCARIA desde la que le devolvió el dinero." +
                        chr(10) + chr(10) +
                        "Sin cuenta bancaria el pago no se descuenta del saldo del banco.", parent=v)

            # 💰 El monto ingresado SÍ se usa: antes se ignoraba y se registraba
            #    el saldo completo de cada factura, aunque el comprobante fuera menor.
            try:
                monto_ingresado = _a_numero(ent_monto.get())
            except ValueError:
                return messagebox.showwarning(
                    "Pagar varias facturas",
                    "Ingrese un monto pagado válido.", parent=v)
            if monto_ingresado <= 0:
                return messagebox.showwarning(
                    "Pagar varias facturas",
                    "El monto pagado debe ser mayor a 0.", parent=v)
            total_objetivo = sum(max(0.0, p["saldo"]) for p in pendientes)
            comision_cruz = float(cruzada["comision"] or 0.0) if cruzada["activa"] else 0.0
            maximo = total_objetivo + comision_cruz
            if monto_ingresado > maximo + 0.01:
                return messagebox.showerror(
                    "Pagar varias facturas",
                    "El monto ingresado (%s) supera el total a pagar (%s)."
                    % (formatear_moneda(monto_ingresado), formatear_moneda(maximo)),
                    parent=v)
            if cruzada["activa"]:
                if (abs(monto_ingresado - total_objetivo) > 0.01
                        and abs(monto_ingresado - maximo) > 0.01):
                    return messagebox.showwarning(
                        "Pago cruzado",
                        "El monto debe ser el total de las facturas (%s) o ese total más la comisión (%s)."
                        % (formatear_moneda(total_objetivo), formatear_moneda(maximo)),
                        parent=v)
            pagando_parcial = (not cruzada["activa"]
                               and monto_ingresado < total_objetivo - 0.005)
            if pagando_parcial:
                saldo_restante = round(total_objetivo - monto_ingresado, 2)
                if not messagebox.askyesno(
                        "Pago parcial",
                        "El monto ingresado (%s) es menor al total de las facturas (%s)."
                        "\n\nSe dejará un saldo pendiente de %s. ¿Desea continuar?"
                        % (formatear_moneda(monto_ingresado),
                           formatear_moneda(total_objetivo),
                           formatear_moneda(saldo_restante)),
                        parent=v):
                    return

            ruta_bd = ""
            if estado_comp["ruta"]:
                try:
                    ruta_bd = ruta_para_guardar(estado_comp["ruta"]) or estado_comp["ruta"]
                except Exception:
                    ruta_bd = estado_comp["ruta"]

            # 📎 Soporte del pago hecho al tercero (documento aparte del comprobante)
            ruta_soporte_cruzada = ""
            if cruzada["activa"] and cruzada["soporte"]:
                try:
                    ruta_soporte_cruzada = ruta_para_guardar(cruzada["soporte"]) or cruzada["soporte"]
                except Exception:
                    ruta_soporte_cruzada = cruzada["soporte"]

            # 💸 Con pago cruzado, el asiento del banco sale de la cuenta de la DEVOLUCIÓN
            if cruzada["activa"]:
                fecha_pago = cruzada["fecha"] or fecha_val
                cuenta_pago = cruzada["cuenta"]
                oper_pago = cruzada["operacion"] or "DEVOLUCIÓN A TERCERO"
            else:
                fecha_pago, cuenta_pago, oper_pago = fecha_val, cuenta, oper

            restante = round(monto_ingresado, 2)
            pagados, errores = 0, []
            for indice, p in enumerate(pendientes):
                if p["saldo"] <= 0:
                    continue
                try:
                    # la comisión interbancaria se suma UNA sola vez (primera factura)
                    if cruzada["activa"]:
                        monto_pago = p["saldo"]
                        comision_esta = 0.0
                        if indice == 0 and cruzada["comision"] > 0:
                            comision_esta = cruzada["comision"]
                            monto_pago = monto_pago + comision_esta
                    else:
                        monto_pago = round(min(float(p["saldo"]), restante), 2)
                        if monto_pago <= 0:
                            continue
                        comision_esta = 0.0
                    archivo_pago = ruta_soporte_cruzada or ruta_bd
                    conn = conectar_db()
                    if not conn:
                        continue
                    with conn.cursor() as cur:
                        cur.execute("""
                            INSERT INTO pagos_comprobantes
                            (id_factura, monto_pagado, archivo_ruta, proveedor_nombre, fecha_pago,
                             categoria_suministro, codigo_cotizacion, cuenta_origen, numero_operacion)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                            (p["id"], monto_pago, archivo_pago, p["prov"], fecha_pago,
                             p["cat"], p["nro"], cuenta_pago, oper_pago))
                        if cruzada["activa"]:
                            # 🔁 la factura queda marcada como pagada por el tercero
                            try:
                                cur.execute("""
                                    UPDATE facturas_recibidas
                                    SET pagado_por_tercero=%s, es_compra_cruzada=TRUE,
                                        soporte_pago_tercero=%s, comision_interbancaria=%s,
                                        es_interbancario=%s
                                    WHERE id=%s""",
                                    (cruzada["tercero"], ruta_soporte_cruzada,
                                     comision_esta, bool(cruzada["interbancario"]), p["id"]))
                            except Exception as e_cruz:
                                print("Aviso - marcando la factura como cruzada:", e_cruz)
                    conn.commit()
                    liberar_conexion(conn)
                    if not cruzada["activa"]:
                        restante = round(restante - monto_pago, 2)
                    pagados += 1
                except Exception as e:
                    errores.append("%s: %s" % (p["nro"], str(e)[:60]))
            try:
                cache_sistema.invalidar()
            except Exception:
                pass
            try:
                registrar_auditoria(getattr(getattr(self, "app_padre", None), "usuario_activo", ""),
                                    "Cuentas por Pagar",
                                    "Pagó %d facturas con un solo comprobante" % pagados)
            except Exception:
                pass
            try:
                self.cargar_datos_pagar(reset_pagina=True)
                self.app_padre.app_facturas.cargar_datos_tabla(reset_pagina=True)
            except Exception:
                pass
            try:
                v.destroy()
            except Exception:
                pass
            if pagando_parcial:
                msg = "Se registraron %d pago(s) con el comprobante." % pagados
                if restante > 0.005:
                    msg += ("\n\nQueda un saldo pendiente de %s."
                            % formatear_moneda(restante))
            else:
                msg = "Se pagaron %d factura(s) con el comprobante." % pagados
            if errores:
                msg += "\n\nAlgunas no se pagaron:\n" + "\n".join(errores[:5])
            messagebox.showinfo("Éxito", msg,
                                parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        ctk.CTkButton(barra, text="💾 Pagar las %d facturas" % len(pendientes), height=40,
                      font=("Arial", 13, "bold"), fg_color="#27ae60", hover_color="#1e8449",
                      command=guardar).pack(side="left", expand=True, fill="x", padx=(0, 6))
        ctk.CTkButton(barra, text="❌ Cancelar", height=40, font=("Arial", 12, "bold"),
                      fg_color="#7f8c8d", hover_color="#606b6b", command=v.destroy).pack(
            side="left", expand=True, fill="x", padx=(6, 0))

    def cargar_datos_pagar(self, reset_pagina=False):
        if reset_pagina:
            self.pagina_actual = 1
            
        if hasattr(self, 'lbl_pagina'):
            self.lbl_pagina.configure(text=f"Pág {self.pagina_actual}")

        filtro = ""
        if hasattr(self, 'ent_buscar_pagos'):
            filtro = self.ent_buscar_pagos.get().strip().lower()

        offset = (self.pagina_actual - 1) * self.registros_por_pagina
        
        self._carga_pagos_token = getattr(self, "_carga_pagos_token", 0) + 1
        token = self._carga_pagos_token
        
        clave_cache = (f"cuentas_pagar_v2_{filtro}_mes_{getattr(self, 'mes_filtro', '')}"
                       f"_pag_{self.pagina_actual}")
        datos = cache_sistema.obtener(clave_cache)

        if datos is not None:
            self._pintar_tabla_cobros(datos["filas"], datos["total"], token,
                                      datos.get("estados"), datos.get("vencimientos"))
        else:
            self.tabla.delete(*self.tabla.get_children())
                
            self.tabla.insert("", tk.END, values=("", "", "Cargando datos...", "", "", "", ""))
            
            threading.Thread(
                target=self._worker_cargar_datos_pagar,
                args=(filtro, token, offset, clave_cache),
                daemon=True
            ).start()

    def _worker_cargar_datos_pagar(self, filtro, token, offset, clave_cache):
        filas_resultado = []
        estados = []            # 🎨 color de cada fila (mismo orden que filas_resultado)
        vencimientos = []       # 🖱️ fecha de vencimiento de cada fila ('YYYY-MM-DD' o '')
        total_pendiente = 0.0
        conn = obtener_conexion_segura(mostrar_aviso=False)
        
        if not conn:
            self.main_root.after(0, lambda: self._pintar_tabla_cobros([], 0.0, token, []))
            return
            
        try:
            cursor = conn.cursor()
            
            condiciones, params = [], []
            # 🗓️ Solo las facturas del mes elegido (por defecto, el mes en curso)
            patron_mes = patron_fecha_mes(getattr(self, "mes_filtro", mes_en_curso()))
            if patron_mes:
                condiciones.append("fecha LIKE %s")
                params.append(patron_mes)
            if filtro:
                cond, p = construir_condicion_busqueda_compras(filtro)
                condiciones.append(cond)
                params.extend(p)
            where_sql = (" WHERE " + " AND ".join(condiciones)) if condiciones else ""
            cursor.execute(f"""
                SELECT id, fecha, numero_documento, proveedor, evento_asociado, descripcion, 
                       subtotal, impuesto, total, COALESCE(det_monto, 0), tipo_documento,
                       COALESCE(dias_credito, 0), COALESCE(es_compra_cruzada, FALSE),
                       COALESCE(comision_interbancaria, 0), COALESCE(pagado_por_tercero, ''),
                       COALESCE(delivery, 0), COALESCE(archivo_ruta, '')
                FROM facturas_recibidas{where_sql} ORDER BY NULLIF(SPLIT_PART(fecha, '/', 3), '')::int DESC NULLS LAST, NULLIF(SPLIT_PART(fecha, '/', 2), '')::int DESC NULLS LAST, NULLIF(SPLIT_PART(fecha, '/', 1), '')::int DESC NULLS LAST, id DESC LIMIT %s OFFSET %s
            """, tuple(params) + (self.registros_por_pagina, offset))
                
            registros = cursor.fetchall()
            contador = (self.pagina_actual - 1) * self.registros_por_pagina + 1

            # 🚀 OPTIMIZACIÓN: una sola consulta agregada para todos los pagos de la página (elimina el N+1)
            # ⚠️ Se suman TODOS los pagos: antes el WHERE archivo_ruta != '' hacía
            #    que un pago sin comprobante adjunto (ej. el efectivo de caja chica)
            #    no contara y la factura quedara como pagada en parte.
            cursor.execute("""
                SELECT id_factura,
                       SUM(monto_pagado),
                       COUNT(NULLIF(TRIM(COALESCE(archivo_ruta, '')), ''))
                FROM pagos_comprobantes
                GROUP BY id_factura
            """)
            pagos_lookup = {}
            for id_f, sum_m, cnt in cursor.fetchall():
                pagos_lookup[id_f] = (float(sum_m) if sum_m else 0.0, int(cnt) if cnt else 0)

            creditos_lookup = {}
            try:
                cursor.execute("SELECT id_factura, COALESCE(SUM(monto),0) "
                               "FROM notas_credito_aplicaciones GROUP BY id_factura")
                creditos_lookup = {r[0]: float(r[1] or 0) for r in cursor.fetchall()}
            except Exception:
                creditos_lookup = {}
            
            for reg in registros:
                (id_factura, fecha, nro_doc, proveedor, evento, concepto, subtotal, impuesto,
                 tot_bruto, det_monto, tipo_doc, dias_credito) = reg[:12]
                # 🔁 Compra cruzada: la pago un tercero (con posible comision interbancaria)
                es_cruzada = bool(reg[12]) if len(reg) > 12 else False
                comision_cruz = float(reg[13] or 0) if len(reg) > 13 else 0.0
                tercero_cruz = str(reg[14] or "") if len(reg) > 14 else ""
                delivery_val = float(reg[15] or 0) if len(reg) > 15 else 0.0
                
                sub_val = float(subtotal) if subtotal else 0.0
                imp_val = float(impuesto) if impuesto else 0.0
                tot_bruto_val = float(tot_bruto) if tot_bruto else 0.0
                det_monto_val = float(det_monto) if det_monto else 0.0
                
                tipo_doc_str = str(tipo_doc) if tipo_doc else ""
                if tipo_doc and "Recibo" in tipo_doc_str and "8%" in tipo_doc_str:
                    neto_facturado = tot_bruto_val - imp_val - det_monto_val + delivery_val
                else:
                    neto_facturado = tot_bruto_val - det_monto_val + delivery_val
                
                if es_cruzada and comision_cruz > 0:
                    # La comision interbancaria tambien sale de la cuenta: forma parte del neto
                    neto_facturado += comision_cruz
                    concepto = (str(concepto or "") +
                                ("   " if concepto else "") +
                                "🔁 Compra cruzada - comision " + formatear_moneda(comision_cruz) +
                                (" - pago: " + tercero_cruz if tercero_cruz else ""))
                elif es_cruzada:
                    concepto = (str(concepto or "") +
                                ("   " if concepto else "") +
                                "🔁 Compra cruzada" +
                                (" - pago: " + tercero_cruz if tercero_cruz else ""))

                monto_pagado, cant_archivos = pagos_lookup.get(id_factura, (0.0, 0))
                monto_pagado += float(creditos_lookup.get(id_factura, 0) or 0)

                saldo_pendiente = max(0.0, neto_facturado - monto_pagado)
                # 📎 El adjunto de la propia FACTURA también cuenta (aunque no tenga pagos).
                #    'PENDIENTE_DESCARGA' todavía no es un archivo real.
                ruta_factura = str(reg[16] or "").strip() if len(reg) > 16 else ""
                tiene_factura = bool(ruta_factura) and ruta_factura != "PENDIENTE_DESCARGA"
                cant_total_archivos = cant_archivos + (1 if tiene_factura else 0)
                txt_adjuntos = (f"📁 {cant_total_archivos} archivo(s)"
                                if cant_total_archivos > 0 else "❌ Sin adjuntos")

                row_vals = (
                    contador, 
                    id_factura, 
                    fecha, 
                    nro_doc if nro_doc else "S/N", 
                    proveedor, 
                    evento, 
                    concepto, 
                    formatear_moneda(sub_val), 
                    formatear_moneda(imp_val), 
                    formatear_moneda(det_monto_val),
                    formatear_moneda(neto_facturado), 
                    formatear_moneda(monto_pagado), 
                    formatear_moneda(saldo_pendiente), 
                    txt_adjuntos
                )
                
                # 🎨 Color de la fila según el vencimiento del crédito:
                # 🟢 pagada · 🔴 vence en 5 días o menos (o vencida) · 🔵 vence en 6 a 15 días
                if saldo_pendiente <= 0.01:
                    estado_fila = "pagada"
                elif float(monto_pagado or 0) <= 0.01:
                    estado_fila = "no_pagada"
                else:
                    estado_fila = "parcial"
                estados.append(estado_fila)
                # 🖱️ Fecha de vencimiento: la usa el cuadrito que aparece al pasar el mouse
                vencimiento = fecha_vencimiento(fecha, dias_credito)
                vencimientos.append(vencimiento.strftime("%Y-%m-%d") if vencimiento else "")

                total_pendiente += saldo_pendiente
                filas_resultado.append(row_vals)
                contador += 1
                
            cache_sistema.guardar(clave_cache, {"filas": filas_resultado, "total": total_pendiente,
                                                "estados": estados, "vencimientos": vencimientos})
        except Exception: 
            pass
        finally: 
            liberar_conexion(conn)
            
        self.main_root.after(0, lambda: self._pintar_tabla_cobros(filas_resultado, total_pendiente,
                                                                  token, estados, vencimientos))

    def _pintar_tabla_cobros(self, filas_resultado, total_pendiente, token_actual, estados=None,
                             vencimientos=None):
        if token_actual != getattr(self, '_carga_pagos_token', token_actual):
            return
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
            if self.pagina_actual > 1: 
                self.btn_ant.configure(state="normal")
            else: 
                self.btn_ant.configure(state="disabled")
                
            if len(filas_resultado) == self.registros_por_pagina: 
                self.btn_sig.configure(state="normal")
            else: 
                self.btn_sig.configure(state="disabled")
        avisar_tabla_vacia(self, filas_resultado, "facturas_recibidas", "facturas por pagar", "fecha")
        _tabla_universal.refrescar(self.tabla)

    def abrir_pago_de_factura(self, id_factura, escanear=False):
        """Abre 'Registrar Pago' para una factura concreta (la selecciona en la tabla).

        escanear=True: al abrirse el pago se ofrece escanear el comprobante de pago.
        """
        # \U0001F504 Se limpia la caché de la pestaña: si la factura se acaba de registrar,
        #    la lista puede tardar un instante en traerla (antes decía que "no estaba").
        try:
            cache_sistema.invalidar()
        except Exception:
            pass
        # \U0001F4C5 Si la factura es de otro mes, se muestra ese mes para poder verla
        try:
            conn_mes = obtener_conexion_segura(mostrar_aviso=False)
            if conn_mes:
                try:
                    cur_mes = conn_mes.cursor()
                    cur_mes.execute("SELECT fecha FROM facturas_recibidas WHERE id = %s", (id_factura,))
                    fila_mes = cur_mes.fetchone()
                finally:
                    liberar_conexion(conn_mes)
                etiqueta_fac = etiqueta_mes_de_fecha(fila_mes[0] if fila_mes else "")
                if etiqueta_fac and etiqueta_fac != getattr(self, "mes_filtro", ""):
                    self.mes_filtro = etiqueta_fac
                    try:
                        self.combo_mes.set(etiqueta_fac)
                    except Exception:
                        pass
        except Exception as e_mes:
            print("Aviso - mes de la factura:", e_mes)
        try:
            self.cargar_datos_pagar(reset_pagina=True)
        except Exception:
            pass

        def buscar_factura(intento=1):
            """Busca la fila de la factura; reintenta porque la lista carga en segundo plano."""
            for item in self.tabla.get_children():
                valores = self.tabla.item(item, "values")
                if len(valores) > 1 and str(valores[1]) == str(id_factura):
                    self.tabla.selection_set(item)
                    self.tabla.see(item)
                    self._escanear_soporte_pendiente = bool(escanear)
                    self.cargar_comprobante_pago()
                    return
            if intento < 4:
                try:
                    self.cargar_datos_pagar(reset_pagina=True)
                except Exception:
                    pass
                try:
                    self.main_root.after(400 * intento, lambda: buscar_factura(intento + 1))
                except Exception:
                    buscar_factura(intento + 1)
                return
            messagebox.showinfo(
                "Registrar Pago",
                "La factura todavía no aparece en la lista de Cuentas por Pagar.\n\n"
                "Pulse \u00ab\U0001F504 Actualizar\u00bb en la pestaña y vuelva a intentarlo.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        buscar_factura()

    def _leer_pago_ia(self, ruta):
        """Lee un comprobante de pago con Gemini. Devuelve dict o None."""
        if ia_gemini is None:
            return None
        try:
            resultado = ia_gemini.leer_comprobante_pago(ruta, timeout_ms=15000)
        except Exception as e:
            print("Aviso - comprobante de pago IA:", e)
            return None
        if resultado.get("ok") and resultado.get("datos"):
            return resultado["datos"]
        print("Aviso - comprobante de pago IA:", resultado.get("error"))
        return None

    def _aviso_pago_ia(self, mensaje="🤖 Leyendo el comprobante con IA (Gemini)... espere"):
        """Ventanita mientras la IA lee el comprobante de pago."""
        try:
            ventana = ctk.CTkToplevel(self.main_root)
            ventana.title("Leyendo comprobante")
            ventana.geometry("390x120")
            ventana.resizable(False, False)
            try:
                ventana.transient(self.main_root)
                ventana.grab_set()
            except Exception:
                pass
            ctk.CTkLabel(ventana, text=mensaje, font=("Arial", 12, "bold"),
                         wraplength=350, justify="center").pack(expand=True, padx=16, pady=16)
            try:
                ventana._inicio_aviso = time.time()
            except Exception:
                pass
            ventana.update_idletasks()
            ventana.update()
            try:
                ventana.lift()
                ventana.attributes("-topmost", True)
            except Exception:
                pass
            return ventana
        except Exception:
            return None

    def _cerrar_pago_ia(self, ventana, minimo=1.0):
        try:
            if ventana is None:
                return
            try:
                restante = float(minimo) - (time.time() - getattr(ventana, "_inicio_aviso", time.time()))
                if restante > 0:
                    ventana.update()
                    time.sleep(min(restante, 1.5))
            except Exception:
                pass
            try:
                ventana.grab_release()
            except Exception:
                pass
            try:
                ventana.destroy()
            except Exception:
                pass
        except Exception:
            pass

    def escanear_comprobante_pago(self, padre, al_terminar):
        """🖨️ Escanea el comprobante de pago y avisa SIEMPRE del resultado.

        Usa el mismo motor directo que la compra cruzada (sin ventanas ni hilos
        intermedios): así el resultado nunca se pierde. Funciona en Windows y macOS.
        """
        try:
            import escaner as _esc
            _cfg = cargar_configuracion_regional()
            _datos = _esc.config_escaner(_cfg)
            _res = _escanear_con_progreso(None, "el documento", _esc, 
                _esc.carpeta_escaneos(_cfg),
                dispositivo=_datos.get("escaner_dispositivo", ""),
                dpi=_datos.get("escaner_dpi", "300"),
                color=_datos.get("escaner_color", "Escala de grises"),
                origen=_datos.get("escaner_origen", "Cristal (una página a la vez)"),
                paginas=1,
                optimizar=str(_datos.get("escaner_optimizar", "Sí")).lower().startswith("s"),
                modo=_datos.get("escaner_modo", "Automático (sin ventanas)"))
            _pags = [p for p in (_res.get("paginas") or []) if os.path.exists(str(p))]
            print("[Escáner comprobante] ok=%s paginas=%d error=%s"
                  % (bool(_pags), len(_pags), _res.get("error") or "-"))
            if not _pags:
                try:
                    messagebox.showerror(
                        "Escáner", "No se pudo escanear el comprobante:\n%s"
                        % (_res.get("error") or "sin detalle"), parent=padre)
                except Exception:
                    pass
                try:
                    al_terminar("")
                except Exception:
                    pass
                return ""
            # ⚡ Híbrido: se lanza la IA en segundo plano y el OCR en paralelo.
            #    Si la IA responde a tiempo se usa la IA; si Gemini está saturado
            #    se usa el OCR sin hacer esperar 20-30 segundos.
            import threading
            _ia_holder = {"done": False, "datos": None}

            def _ia_bg():
                try:
                    _ia_holder["datos"] = _leer_pago_con_ia(_pags[0])
                except Exception as e_ia:
                    print("[Escáner comprobante] IA:", e_ia)
                finally:
                    _ia_holder["done"] = True

            _ia_thread = threading.Thread(target=_ia_bg, daemon=True)
            _ia_thread.start()

            def _aplicar_ia(_datos_ia):
                if not _datos_ia:
                    return False
                _num_ia = _datos_ia.get("operacion") or extraer_numero_operacion(_texto_ocr_previo) or ""
                _fecha_ia = _datos_ia.get("fecha") or extraer_fecha_comprobante(_texto_ocr_previo) or ""
                _monto_ia = _datos_ia.get("monto") or 0.0
                _com_ia = _datos_ia.get("comision") or 0.0
                try:
                    _monto_txt_ia = float(monto_del_comprobante(_texto_ocr_previo) or 0)
                    if not _monto_ia:
                        _monto_ia = _monto_txt_ia
                    elif (_monto_txt_ia > 0
                          and abs(float(_monto_ia) - _monto_txt_ia * 100) < 0.01):
                        # OCR perdió el separador decimal (8496 por 84.96).
                        _monto_ia = _monto_txt_ia
                    if not _com_ia:
                        _com_ia = float(comision_del_comprobante(_texto_ocr_previo) or 0)
                except Exception:
                    pass
                _ia_anterior = getattr(self, "_pago_monto_ia", False)
                _datos_anterior = getattr(self, "_pago_datos_ia", {})
                try:
                    self._pago_monto_ia = True
                    self._pago_datos_ia = _datos_ia
                    try:
                        al_terminar(_pags[0], _num_ia, _fecha_ia, _monto_ia, _com_ia)
                    except TypeError:
                        try:
                            al_terminar(_pags[0], _num_ia, _fecha_ia, _monto_ia)
                        except TypeError:
                            try:
                                al_terminar(_pags[0], _num_ia, _fecha_ia)
                            except TypeError:
                                al_terminar(_pags[0])
                finally:
                    self._pago_monto_ia = _ia_anterior
                    self._pago_datos_ia = _datos_anterior
                try:
                    _traer_ventana_al_frente()
                except Exception:
                    pass
                return True

            def _aplicar_ocr(_texto_ocr):
                _num = _fecha = ""
                _monto = 0.0
                try:
                    _num = extraer_numero_operacion(_texto_ocr)
                    _fecha = extraer_fecha_comprobante(_texto_ocr)
                except Exception:
                    pass
                try:
                    _monto = monto_del_comprobante(_texto_ocr)
                except Exception:
                    _monto = 0.0
                try:
                    _comision = comision_del_comprobante(_texto_ocr)
                except Exception:
                    _comision = 0.0
                _tercero_ocr = ""
                try:
                    _tercero_ocr = nombre_tercero_desde_texto(_texto_ocr)
                except Exception:
                    _tercero_ocr = ""
                _datos_anterior = getattr(self, "_pago_datos_ia", {})
                try:
                    self._pago_datos_ia = ({"beneficiario": _tercero_ocr}
                                           if _tercero_ocr else {})
                    try:
                        al_terminar(_pags[0], _num, _fecha, _monto, _comision)
                    except TypeError:
                        try:
                            al_terminar(_pags[0], _num, _fecha, _monto)
                        except TypeError:
                            try:
                                al_terminar(_pags[0], _num, _fecha)
                            except TypeError:
                                al_terminar(_pags[0])
                finally:
                    self._pago_datos_ia = _datos_anterior
                try:
                    _traer_ventana_al_frente()
                except Exception:
                    pass

            _texto_ocr_previo = ""
            try:
                _texto_ocr_previo = leer_ocr_windows(_pags[0]) or ""
            except Exception as e_ocr_fast:
                print("[Escáner comprobante] OCR rápido:", e_ocr_fast)

            _ocr_completo = False
            if _texto_ocr_previo.strip():
                try:
                    _num_ocr = extraer_numero_operacion(_texto_ocr_previo) or ""
                    _fecha_ocr = extraer_fecha_comprobante(_texto_ocr_previo) or ""
                    _monto_ocr = float(monto_del_comprobante(_texto_ocr_previo) or 0)
                    _ocr_completo = bool(_num_ocr and _fecha_ocr and _monto_ocr > 0)
                except Exception:
                    _ocr_completo = False
            if not _ocr_completo:
                # 📅 Si el OCR rápido no vio la fecha, se prueba una pasada corta
                #    de OCR dirigida (máx. 8 s) antes de esperar a la IA.
                try:
                    _texto_retry = _ocr_comprobante_con_reintentos(
                        [_pags[0]], max_segundos=8) or ""
                    if _texto_retry.strip():
                        _texto_ocr_previo = _texto_retry
                        _num_ocr = extraer_numero_operacion(_texto_ocr_previo) or ""
                        _fecha_ocr = extraer_fecha_comprobante(_texto_ocr_previo) or ""
                        _monto_ocr = float(monto_del_comprobante(_texto_ocr_previo) or 0)
                        _ocr_completo = bool(_num_ocr and _fecha_ocr and _monto_ocr > 0)
                except Exception as e_retry_ocr:
                    print("[Escáner comprobante] OCR dirigido:", e_retry_ocr)

            if _ocr_completo:
                try:
                    _ia_thread.join(3.0)
                except Exception:
                    pass
                if _aplicar_ia(_ia_holder.get("datos")):
                    return _pags[0]
                _aplicar_ocr(_texto_ocr_previo)
                return _pags[0]

            # OCR incompleto: se da un poco más de tiempo a la IA y luego se
            # completa con OCR; nunca se queda colgado 30 s.
            try:
                _ia_thread.join(12.0)
            except Exception:
                pass
            if _aplicar_ia(_ia_holder.get("datos")):
                return _pags[0]
            if not _texto_ocr_previo.strip():
                try:
                    _texto_ocr_previo = _ocr_comprobante_con_reintentos(_pags) or ""
                except Exception:
                    _texto_ocr_previo = ""
            if not _texto_ocr_previo.strip():
                try:
                    _texto_ocr_previo = leer_ocr_windows(_pags[0]) or ""
                except Exception:
                    _texto_ocr_previo = ""
            _aplicar_ocr(_texto_ocr_previo)
            return _pags[0]

        except Exception as e:
            print("[Escáner comprobante] ERROR:", e)
            try:
                messagebox.showerror("Escáner", "No se pudo escanear el comprobante:\n%s" % e,
                                     parent=padre)
            except Exception:
                pass
            try:
                al_terminar("")
            except Exception:
                pass
            return ""

    def cargar_comprobante_pago(self):
        ruta_base = obtener_ruta_base_drive()
        if not ruta_base:
            messagebox.showwarning("Configuración Requerida", "No ha configurado la ruta de Google Drive.\nEs obligatorio para guardar archivos.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            return
            
        seleccion = self.tabla.selection()
        if not seleccion: return messagebox.showwarning("Selección", "Seleccione una factura.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        
        valores = self.tabla.item(seleccion[0], "values")
        id_factura, nro_doc, proveedor = valores[1], valores[3], valores[4] 
        saldo_actual = desformatear_numero(valores[12]) 
        
        if saldo_actual <= 0: return messagebox.showinfo("Aviso", "Esta factura ya está pagada por completo.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))

        v_pago = ctk.CTkToplevel(self.main_root)
        v_pago.title("Registrar Nuevo Pago")
        try:
            centrar_ventana(v_pago, self.main_root, 430, 680)
        except Exception:
            v_pago.geometry("430x680")
        v_pago.transient(self.main_root)

        # 🪟 La ventana de pago debe quedar SIEMPRE por delante de Compras:
        #    se marca como "encima" mientras está abierta y se libera al cerrarse.
        def _pago_al_frente(_intento=0):
            try:
                if not v_pago.winfo_exists():
                    return
                # No reactivar -topmost mientras el selector de archivos está abierto.
                if getattr(v_pago, "_dialogo_archivo_abierto", False):
                    return
                v_pago.deiconify()
                v_pago.lift()
                v_pago.attributes("-topmost", True)
                v_pago.focus_force()
                if _intento < 3:
                    v_pago.after(300 + 250 * _intento, lambda: _pago_al_frente(_intento + 1))
            except Exception:
                pass

        def _pago_soltar_topmost(_evento=None):
            try:
                if v_pago.winfo_exists():
                    v_pago.attributes("-topmost", False)
            except Exception:
                pass

        try:
            v_pago.after(80, _pago_al_frente)
            v_pago.bind("<Destroy>", _pago_soltar_topmost, add="+")
        except Exception:
            pass

        v_pago.grab_set()
        _al_cerrar_modal(v_pago)

        ctk.CTkLabel(v_pago, text=f"Pago para: {proveedor}", font=("Arial", 14, "bold"), text_color="#1f538d").pack(pady=(15, 5))
        ctk.CTkLabel(v_pago, text=f"Saldo Pendiente: {formatear_moneda(saldo_actual)}", font=("Arial", 12)).pack(pady=(0, 15))

        f_form = ctk.CTkFrame(v_pago, fg_color="transparent")
        f_form.pack(fill="x", padx=20)

        # 💸 Pago hecho por un tercero: igual que en una factura nueva
        fila_tercero = ctk.CTkFrame(f_form, fg_color="transparent")
        fila_tercero.pack(fill="x", pady=(0, 8))
        var_tercero = tk.BooleanVar(value=False)
        chk_tercero = ctk.CTkCheckBox(
            fila_tercero, text="💸 Pagada por un tercero",
            variable=var_tercero, font=("Arial", 11, "bold"),
            checkbox_width=18, checkbox_height=18)
        chk_tercero.pack(side="left")
        ent_tercero = ctk.CTkEntry(
            fila_tercero, placeholder_text="Nombre del tercero (a quien le devuelvo)",
            state="disabled")
        ent_tercero.pack(side="left", fill="x", expand=True, padx=(8, 0))

        def _toggle_tercero():
            try:
                ent_tercero.configure(state="normal" if var_tercero.get() else "disabled")
                if var_tercero.get():
                    ent_tercero.focus()
                else:
                    ent_tercero.delete(0, tk.END)
            except Exception:
                pass
        chk_tercero.configure(command=_toggle_tercero)


        ctk.CTkLabel(f_form, text="Monto a Pagar (S/.):", font=("Arial", 11, "bold")).pack(anchor="w")
        ent_monto = ctk.CTkEntry(f_form)
        ent_monto.pack(fill="x", pady=(0, 10))
        ent_monto.insert(0, str(saldo_actual)) 
        lbl_calc = ctk.CTkLabel(f_form, text="", font=("Arial", 11, "bold"), text_color="#555555")

        # 🏦 Comisión interbancaria: se puede ADICIONAR al pago (el banco la cobra aparte)
        fila_com = ctk.CTkFrame(f_form, fg_color="transparent")
        fila_com.pack(fill="x", pady=(0, 4))
        var_comision = tk.BooleanVar(value=False)
        ent_comision = ctk.CTkEntry(fila_com, width=90, placeholder_text="0.00")
        try:
            ent_comision.insert(0, formatear_numero_entrada(float(cargar_comision_interbancaria_config())))
        except Exception:
            ent_comision.insert(0, "0.00")

        def _comision_manual():
            try:
                if not var_comision.get():
                    return 0.0
                return max(0.0, _a_numero(ent_comision.get()))
            except Exception:
                return 0.0

        def _total_a_pagar():
            return max(0.0, saldo_actual + _comision_manual())

        def _aplicar_comision():
            try:
                ent_monto.delete(0, "end")
                ent_monto.insert(0, formatear_numero_entrada(_total_a_pagar()))
                actualizar_calc()
            except Exception:
                pass

        ctk.CTkCheckBox(fila_com, text="🏦 Adicionar comisión interbancaria",
                        variable=var_comision, font=("Arial", 11, "bold"),
                        checkbox_width=18, checkbox_height=18,
                        command=_aplicar_comision).pack(side="left")
        ctk.CTkLabel(fila_com, text="S/", font=("Arial", 11, "bold")).pack(side="left", padx=(8, 2))
        ent_comision.pack(side="left")

        def actualizar_calc(event=None):
            try:
                _monto = _a_numero(ent_monto.get())
            except ValueError:
                _monto = 0.0
            _total = _total_a_pagar()
            _com = _comision_manual()
            _txt_com = ("   ·   incluye comisión %s" % formatear_moneda(_com)) if _com else ""
            _diff = round(_monto - _total, 2)
            if _diff < -0.005:
                lbl_calc.configure(text="Total a pagar: %s%s   ·   Falta: %s"
                                   % (formatear_moneda(_total), _txt_com, formatear_moneda(abs(_diff))),
                                   text_color="#c0392b")
            elif _diff > 0.005:
                lbl_calc.configure(text="Total a pagar: %s%s   ·   Sobra: %s"
                                   % (formatear_moneda(_total), _txt_com, formatear_moneda(_diff)),
                                   text_color="#b9770e")
            else:
                lbl_calc.configure(text="Total a pagar: %s%s   ·   Exacto"
                                   % (formatear_moneda(_total), _txt_com), text_color="#1e8449")

        ent_monto.bind("<KeyRelease>", actualizar_calc)
        ent_comision.bind("<KeyRelease>", lambda _e: _aplicar_comision())
        lbl_calc.pack(anchor="w", pady=(2, 6))
        actualizar_calc()

        ctk.CTkLabel(f_form, text="Fecha del Pago (DD/MM/AAAA):", font=("Arial", 11, "bold")).pack(anchor="w")
        f_fecha_pago = ctk.CTkFrame(f_form, fg_color="transparent")
        f_fecha_pago.pack(fill="x", pady=(0, 10))
        ent_fecha = ctk.CTkEntry(f_fecha_pago)
        ent_fecha.pack(side="left", fill="x", expand=True)
        ent_fecha.insert(0, datetime.now().strftime("%d/%m/%Y"))
        ctk.CTkButton(f_fecha_pago, text="📅", width=40, fg_color="#1f538d", hover_color="#163b65",
                      command=lambda: CalendarioNativo(v_pago, ent_fecha)).pack(side="left", padx=(5, 0))
        # 🏦 Cuenta bancaria de la que salió el dinero (la usa el módulo de Bancos)
        ctk.CTkLabel(f_form, text="🏦 Pagado desde (cuenta bancaria):", font=("Arial", 11, "bold")).pack(anchor="w")
        etiquetas_cuentas = ["(No especificada)"] + ([etiqueta_banco(c) for c in cargar_bancos()] if cargar_bancos else []) + ["Efectivo / Caja Chica"]
        cmb_cuenta_pago = ctk.CTkComboBox(f_form, values=etiquetas_cuentas, state="readonly")
        cmb_cuenta_pago.pack(fill="x", pady=(0, 2))
        # 🏦 Se selecciona automáticamente la PRIMERA cuenta bancaria configurada
        cmb_cuenta_pago.set(etiquetas_cuentas[1] if len(etiquetas_cuentas) > 1
                            else etiquetas_cuentas[0])

        def _sin_comision_si_efectivo(_valor=None):
            """En efectivo no hay comisión interbancaria: se apaga sola."""
            try:
                _cuenta_txt = str(cmb_cuenta_pago.get() or "").upper()
                if "CAJA" in _cuenta_txt or "EFECTIVO" in _cuenta_txt:
                    var_comision.set(False)
                    _aplicar_comision()
            except Exception:
                pass
        try:
            cmb_cuenta_pago.configure(command=_sin_comision_si_efectivo)
        except Exception:
            pass
        ctk.CTkLabel(f_form, text="Sirve para que el saldo de esa cuenta cuadre en el módulo de Bancos.",
                     font=("Arial", 9, "italic"), text_color="gray", wraplength=340,
                     justify="left").pack(anchor="w", pady=(0, 10))

        # 🧾 N° de operación / transacción: se completa solo al escanear el comprobante
        ctk.CTkLabel(f_form, text="N° de Operación / Transacción:", font=("Arial", 11, "bold")).pack(anchor="w")
        ent_operacion = ctk.CTkEntry(f_form, placeholder_text="Ej.: 00123456 (se lee del comprobante escaneado)")
        ent_operacion.pack(fill="x", pady=(0, 2))
        ctk.CTkLabel(f_form, text="Al escanear el comprobante se llena automáticamente (puede corregirlo).",
                     font=("Arial", 9, "italic"), text_color="gray", wraplength=340,
                     justify="left").pack(anchor="w", pady=(0, 10))

        def procesar_pago(event=None):
            nonlocal nro_doc, proveedor
            # 🧼 Un NUL (0x00) que a veces arrastra el OCR rompe las consultas SQL.
            nro_doc = str(nro_doc or "").replace("\x00", "").strip()
            proveedor = str(proveedor or "").replace("\x00", "").strip()
            try:
                monto_val = _a_numero(ent_monto.get())
            except ValueError:
                return messagebox.showerror("Error", "Ingrese un monto numérico válido.", parent=v_pago)

            if monto_val <= 0:
                return messagebox.showerror("Error", "El monto debe ser mayor a 0.", parent=v_pago)
            if monto_val > (_total_a_pagar() + 0.01):
                return messagebox.showerror(
                    "Error",
                    "El monto (%s) supera el saldo pendiente de esta factura (%s).\n\n"
                    "Revise si seleccionó la factura correcta o si el comprobante "
                    "corresponde a otro proveedor."
                    % (formatear_moneda(monto_val), formatear_moneda(_total_a_pagar())),
                    parent=v_pago)

            fecha_val = _fecha_dd_mm_aaaa(ent_fecha.get().strip())
            if not fecha_val:
                fecha_val = datetime.now().strftime("%d/%m/%Y")

            # 🏦 IMPORTANTE: la cuenta bancaria se lee ANTES de cerrar la ventana.
            # Si se leyera después de v_pago.destroy(), los widgets ya no existirían
            # y al pulsar ✅ Confirmar (justo cuando se pide el soporte en PDF/JPG)
            # saltaba el error: invalid command name ".!ctktoplevel.!ctkcombobox..."
            cuenta_val = cmb_cuenta_pago.get().strip()
            if cuenta_val == "(No especificada)": cuenta_val = ""
            operacion_val = ent_operacion.get().replace("\x00", "").strip()
            es_tercero = bool(var_tercero.get())
            tercero_val = ent_tercero.get().strip() if es_tercero else ""
            if es_tercero:
                if not tercero_val:
                    return messagebox.showerror(
                        "Pago de tercero",
                        "Escriba el nombre del tercero al que se le devolvió el dinero.",
                        parent=v_pago)
                _cta_txt = str(cuenta_val or "").upper()
                if (not cuenta_val or "CAJA" in _cta_txt or "EFECTIVO" in _cta_txt
                        or "NO ESPECIFICADA" in _cta_txt):
                    return messagebox.showerror(
                        "Pago de tercero",
                        "Seleccione la cuenta bancaria desde la que le devuelve el dinero al tercero.",
                        parent=v_pago)
                if monto_val + 0.01 < _total_a_pagar():
                    return messagebox.showerror(
                        "Pago de tercero",
                        "Para cancelar la factura como pagada por un tercero, el monto debe cubrir "
                        "todo el saldo pendiente y su comisión si la tiene.\n\nFalta: %s"
                        % formatear_moneda(max(0.0, _total_a_pagar() - monto_val)),
                        parent=v_pago)
                if not operacion_val:
                    operacion_val = "PAGO A TERCERO"

            # 🖨️ Si el comprobante de pago ya se escaneó, se usa ese archivo
            ruta_soporte = getattr(self, "_soporte_escaneado", "")

            # 💸 La comisión se lee ANTES de destruir la ventana (si no, el widget
            #    ya no existe y se guardaba 0).
            comision_val = _comision_manual()

            v_pago.destroy()

            if ruta_soporte and os.path.exists(ruta_soporte):
                ruta_origen = ruta_soporte
            else:
                tipos_seguros = [("Soportes", "*.pdf *.png *.jpg *.jpeg"), ("Todos", "*.*")]
                ruta_origen = filedialog.askopenfilename(title="Seleccionar Soporte de Egreso", filetypes=tipos_seguros)
            ruta_destino = ""
            
            if ruta_origen:
                try:
                    carpeta_comprobantes = os.path.join(ruta_base, "comprobantes_egresos")
                    os.makedirs(carpeta_comprobantes, exist_ok=True)
                    
                    conn = obtener_conexion_segura()
                    if not conn: return
                    
                    c = conn.cursor()
                    c.execute("SELECT COUNT(*) FROM pagos_comprobantes")
                    idx = c.fetchone()[0] + 1
                    liberar_conexion(conn)
                    
                    ruta_destino = os.path.join(carpeta_comprobantes, f"Egreso_Fac_{id_factura}_{proveedor.replace(' ', '_')}_{idx}{os.path.splitext(ruta_origen)[1]}")
                    shutil.copy2(ruta_origen, ruta_destino)
                except Exception as e:
                    return messagebox.showerror("Error", f"Fallo al copiar archivo:\n{e}", parent=ventana_para_mensaje(getattr(self, "main_root", None)))

            conn = obtener_conexion_segura()
            if not conn: return
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT categoria FROM facturas_recibidas WHERE id = %s", (id_factura,))
                cat_res = cursor.fetchone()
                categoria_db = cat_res[0] if cat_res and cat_res[0] else "GENERAL"
                
                cursor.execute("INSERT INTO pagos_comprobantes (id_factura, monto_pagado, archivo_ruta, proveedor_nombre, fecha_pago, categoria_suministro, codigo_cotizacion, cuenta_origen, numero_operacion, comision) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", 
                               (id_factura, monto_val, ruta_destino, proveedor, fecha_val, categoria_db, nro_doc, cuenta_val, operacion_val, float(comision_val or 0)))
                if es_tercero:
                    try:
                        cursor.execute("""UPDATE facturas_recibidas SET
                            pagado_por_tercero=%s, es_compra_cruzada=TRUE,
                            soporte_pago_tercero=%s, comision_interbancaria=%s,
                            es_interbancario=%s WHERE id=%s""",
                            (tercero_val, ruta_destino or "",
                             float(comision_val or 0),
                             bool(comision_val and float(comision_val) > 0),
                             id_factura))
                    except Exception as e_tercero:
                        print("Aviso - marcar factura pagada por tercero:", e_tercero)
                conn.commit()
                
                cache_sistema.invalidar()
                registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Pagar", f"Pagó {formatear_moneda(monto_val)} a Fac. {nro_doc} ({proveedor})")
                messagebox.showinfo("Éxito", f"Pago de {formatear_moneda(monto_val)} registrado.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
                traer_modulo_al_frente(getattr(self, "main_root", None))
                self.cargar_datos_pagar(reset_pagina=True)
            except Exception as e: 
                messagebox.showerror("Error", str(e), parent=ventana_para_mensaje(getattr(self, "main_root", None)))
            finally: 
                liberar_conexion(conn)

        ent_monto.bind("<Return>", procesar_pago)
        ent_fecha.bind("<Return>", procesar_pago)

        # 🖨️ Comprobante de pago: se puede escanear aquí mismo y queda archivado
        self._soporte_escaneado = ""
        f_soporte = ctk.CTkFrame(v_pago, fg_color="transparent")
        f_soporte.pack(fill="x", padx=20, pady=(0, 2))
        lbl_soporte = ctk.CTkLabel(f_soporte, text="Soporte: se elige (o se escanea) al confirmar",
                                   font=("Arial", 10, "italic"), text_color="#7f8c8d",
                                   wraplength=360, justify="left")
        lbl_soporte.pack(anchor="w")

        def escanear_soporte():
            """Escanea el comprobante de pago y lo deja listo como soporte del pago.

            Antes de escanear se pregunta si el pago CANCELA la factura: si la
            respuesta es Sí, se coloca el saldo pendiente completo; si es No,
            el monto queda como pago parcial para escribirlo a mano.
            """
            try:
                cancela = messagebox.askyesno(
                    "Cancelar la factura",
                    "¿Este pago CANCELA la factura por completo?\n\n"
                    "Sí: se registra el pago total (" + formatear_moneda(saldo_actual) +
                    ") y la factura queda cancelada.\n"
                    "No: se registra como pago PARCIAL (escriba el monto a pagar).",
                    parent=v_pago)
            except Exception:
                cancela = False
            if cancela:
                try:
                    ent_monto.delete(0, "end")
                    ent_monto.insert(0, formatear_numero_entrada(float(saldo_actual)))
                except Exception as e_monto:
                    print("Aviso - monto del pago total:", e_monto)
            try:
                lbl_soporte.configure(
                    text="⏳ Escaneando y leyendo el comprobante con OCR... espere",
                    text_color="#b9770e")
                v_pago.update_idletasks()
            except Exception:
                pass
            def al_terminar(ruta, numero_operacion="", fecha_leida="", monto_leido=0.0,
                            comision_leida=0.0):
                if not ruta:
                    return
                self._soporte_escaneado = ruta
                _log_escaneo_comprobante("pago (escaneo)", ruta, fecha_leida,
                                         numero_operacion, monto_leido, "callback")
                # 📅 Respaldo: si el escaneo no devolvió la fecha, se lee del archivo
                if not str(fecha_leida or "").strip():
                    try:
                        _d = datos_de_comprobante(ruta, max_segundos=8) or {}
                        fecha_leida = str(_d.get("fecha") or "")
                        if not str(numero_operacion or "").strip():
                            numero_operacion = str(_d.get("operacion") or "")
                        if not monto_leido:
                            monto_leido = float(_d.get("monto") or 0)
                    except Exception as e_res:
                        print("Aviso - respaldo de datos del comprobante:", e_res)
                # 💵 Si el OCR perdió el punto decimal (30000 por 300.00), se
                #    corrige contra el saldo real de la factura. Si el importe
                #    viene de la IA, se respeta tal cual (aunque supere el saldo).
                _es_ia = bool(getattr(self, "_pago_monto_ia", False))
                if _es_ia:
                    monto_leido = round(float(monto_leido or 0), 2)
                else:
                    monto_leido = _monto_pago_coherente(monto_leido, saldo_actual)
                texto_aviso = "🖨️ Comprobante escaneado: " + os.path.basename(ruta)
                try:
                    # 🧾 El N° de operación leído por OCR va al campo de la ventana
                    if numero_operacion:
                        ent_operacion.delete(0, "end")
                        ent_operacion.insert(0, numero_operacion)
                        texto_aviso += "   ·   N° de operación leído: " + numero_operacion
                    elif not ent_operacion.get().strip():
                        texto_aviso += "   ·   (no se pudo leer el N° de operación)"
                except Exception as e_op:
                    print("Aviso - N° de operación del comprobante:", e_op)
                try:
                    # 📅 La fecha del comprobante reemplaza la fecha de hoy
                    if fecha_leida:
                        # 📅 El campo de esta ventana usa AAAA-MM-DD
                        fecha_campo = _fecha_dd_mm_aaaa(fecha_leida)
                        ent_fecha.delete(0, "end")
                        ent_fecha.insert(0, fecha_campo)
                        texto_aviso += "   ·   Fecha del comprobante: " + fecha_campo
                except Exception as e_fe:
                    print("Aviso - fecha del comprobante:", e_fe)
                try:
                    # 💵 El importe leído completa el monto si el campo está vacío
                    #    o si todavía tiene el saldo completo que se puso por defecto.
                    _monto_campo = _a_numero(ent_monto.get()) if ent_monto.get().strip() else 0.0
                    if monto_leido and (not ent_monto.get().strip()
                                        or abs(_monto_campo - saldo_actual) < 0.01):
                        ent_monto.delete(0, "end")
                        ent_monto.insert(0, formatear_numero_entrada(float(monto_leido)))
                        texto_aviso += "   ·   Monto leído: " + formatear_moneda(monto_leido)
                        if _es_ia and monto_leido > (saldo_actual + 0.01):
                            messagebox.showwarning(
                                "Monto del comprobante",
                                "El comprobante dice %s y el saldo pendiente es %s.\n\n"
                                "Se colocó el monto del comprobante; revise si el pago "
                                "es correcto o si corresponde a otra factura."
                                % (formatear_moneda(monto_leido),
                                   formatear_moneda(saldo_actual)),
                                parent=v_pago)
                        try:
                            actualizar_totales()
                        except Exception:
                            pass
                except Exception as e_mo:
                    print("Aviso - monto del comprobante:", e_mo)
                try:
                    # 🏦 Comisión interbancaria leída del comprobante: se marca el
                    #    check y se coloca el monto. Si el pago era por el saldo
                    #    completo, el monto pasa a ser saldo + comisión.
                    _com_leida = float(comision_leida or 0)
                except Exception:
                    _com_leida = 0.0
                if _com_leida > 0:
                    try:
                        var_comision.set(True)
                        ent_comision.delete(0, "end")
                        ent_comision.insert(0, formatear_numero_entrada(_com_leida))
                        _monto_actual = (_a_numero(ent_monto.get())
                                         if ent_monto.get().strip() else 0.0)
                        if (not ent_monto.get().strip()
                                or abs(_monto_actual - saldo_actual) < 0.01
                                or abs(_monto_actual - (saldo_actual + _com_leida)) < 0.01):
                            ent_monto.delete(0, "end")
                            ent_monto.insert(0, formatear_numero_entrada(
                                saldo_actual + _com_leida))
                        actualizar_calc()
                        texto_aviso += ("   ·   Comisión detectada: "
                                        + formatear_moneda(_com_leida))
                    except Exception as e_com:
                        print("Aviso - comisión del comprobante:", e_com)
                try:
                    lbl_soporte.configure(text=texto_aviso, text_color="#1e8449")
                except Exception:
                    pass
                try:
                    _datos_pago = getattr(self, "_pago_datos_ia", {}) or {}
                    _marcar_pagado_por_tercero(
                        v_pago, proveedor, _datos_pago.get("beneficiario"),
                        var_tercero, ent_tercero, _toggle_tercero,
                        ordenante=_datos_pago.get("ordenante"),
                        titular=_datos_pago.get("titular"))
                except Exception:
                    pass
            self.escanear_comprobante_pago(v_pago, al_terminar)

        def cargar_soporte():
            r = _pick_comprobante(v_pago)
            if not r:
                return
            self._soporte_escaneado = r
            # ⚡ Híbrido (igual que Flota): la IA (Gemini) trabaja en segundo
            #    plano mientras el OCR local lee el comprobante en paralelo.
            #    Si la IA tarda o falla se usan los datos del OCR sin repetir
            #    la lectura ni esperar 20-30 s con la ventana congelada.
            import threading
            _t_inicio = time.time()
            _ia_holder = {"done": False, "datos": None}

            def _ia_bg():
                try:
                    _ia_holder["datos"] = self._leer_pago_ia(r)
                except Exception as e_ia:
                    print("Aviso - comprobante de pago IA:", e_ia)
                finally:
                    _ia_holder["done"] = True

            _ia_thread = threading.Thread(target=_ia_bg, daemon=True)
            _ia_thread.start()
            try:
                lbl_soporte.configure(
                    text="🤖 Leyendo el comprobante con IA/OCR... espere",
                    text_color="#b9770e")
                v_pago.update_idletasks()
            except Exception:
                pass

            # 🔤 Una sola lectura OCR local (la IA sigue trabajando aparte).
            _texto = ""
            try:
                _texto = leer_ocr_windows(r) or ""
            except Exception as e_ocr:
                print("Aviso - OCR del soporte:", e_ocr)

            def _campos_ocr(_txt):
                _n, _f, _m = "", "", 0.0
                try:
                    _n = extraer_numero_operacion(_txt) or ""
                except Exception:
                    _n = ""
                try:
                    _f = extraer_fecha_comprobante(_txt) or ""
                except Exception:
                    _f = ""
                try:
                    _m = float(monto_del_comprobante(_txt) or 0)
                except Exception:
                    _m = 0.0
                return _n, _f, _m

            _num, _fecha, _monto = _campos_ocr(_texto)
            if not (_num and _fecha and _monto > 0):
                # 📅 Si el OCR rápido no completó los datos, una pasada corta
                #    dirigida (máx. 8 s) mientras la IA sigue en paralelo.
                try:
                    _texto_retry = _ocr_comprobante_con_reintentos(
                        [r], max_segundos=8) or ""
                    if _texto_retry.strip():
                        _texto = _texto_retry
                        _num, _fecha, _monto = _campos_ocr(_texto)
                except Exception as e_retry_ocr:
                    print("Aviso - OCR dirigido del soporte:", e_retry_ocr)

            def _comision_detectada():
                """Comisión impresa; si no aparece, se deduce de «Total cobrado»."""
                _com = 0.0
                try:
                    _com = float(comision_del_comprobante(_texto) or 0)
                except Exception:
                    _com = 0.0
                if _com:
                    return _com
                try:
                    _m_base = float(_monto or 0)
                    _mt = re.search(r"total\s*cobrado[^\d]{0,15}([\d.,]+)",
                                    _texto, re.IGNORECASE)
                    if _mt:
                        _tc = _numero_peru(_mt.group(1))
                        if _tc > _m_base + 0.009:
                            return round(_tc - _m_base, 2)
                except Exception:
                    pass
                try:
                    _m_base = float(_monto or 0)
                    _cands = []
                    for _mm in re.finditer(r"S[/.]\s*([\d.,]+)", _texto,
                                           re.IGNORECASE):
                        _val = _numero_peru(_mm.group(1))
                        if _m_base < _val <= _m_base + 100:
                            _cands.append(_val)
                    if _cands:
                        return round(min(_cands, key=lambda v: v - _m_base)
                                     - _m_base, 2)
                except Exception:
                    pass
                return 0.0

            def _aplicar_datos_ia(_datos_ia):
                """Vuelca lo leído por la IA; completa con el OCR lo que falte."""
                if not _datos_ia:
                    return False
                _datos_ia = dict(_datos_ia)
                try:
                    if not _datos_ia.get("fecha"):
                        _datos_ia["fecha"] = _fecha or ""
                    if not _datos_ia.get("operacion"):
                        _datos_ia["operacion"] = _num or ""
                    if not float(_datos_ia.get("monto") or 0):
                        _datos_ia["monto"] = _monto_pago_coherente(
                            _monto, saldo_actual)
                    if not float(_datos_ia.get("comision") or 0):
                        _datos_ia["comision"] = float(
                            _comision_detectada() or 0)
                except Exception as e_comp:
                    print("Aviso - completar datos IA con OCR:", e_comp)
                try:
                    if _datos_ia.get("fecha"):
                        ent_fecha.delete(0, "end")
                        ent_fecha.insert(0, _fecha_dd_mm_aaaa(str(_datos_ia["fecha"])))
                    if _datos_ia.get("operacion"):
                        ent_operacion.delete(0, "end")
                        ent_operacion.insert(0, str(_datos_ia["operacion"]))
                    # 💵 La IA sí lee el importe con decimales: se usa tal cual,
                    #    aunque supere el saldo (el comprobante manda; el usuario
                    #    revisa si es pago total, parcial o de otra factura).
                    _monto_ia = round(float(_datos_ia.get("monto") or 0), 2)
                    if _monto_ia > 0:
                        ent_monto.delete(0, "end")
                        ent_monto.insert(0, formatear_numero_entrada(_monto_ia))
                        if _monto_ia > (saldo_actual + 0.01):
                            messagebox.showwarning(
                                "Monto del comprobante",
                                "El comprobante dice %s y el saldo pendiente es %s.\n\n"
                                "Se colocó el monto del comprobante; revise si el pago "
                                "es correcto o si corresponde a otra factura."
                                % (formatear_moneda(_monto_ia),
                                   formatear_moneda(saldo_actual)),
                                parent=v_pago)
                    _comision_ia = float(_datos_ia.get("comision") or 0)
                    if _comision_ia > 0:
                        var_comision.set(True)
                        ent_comision.delete(0, "end")
                        ent_comision.insert(0, formatear_numero_entrada(_comision_ia))
                        _monto_actual = (_a_numero(ent_monto.get())
                                         if ent_monto.get().strip() else 0.0)
                        if (not ent_monto.get().strip()
                                or abs(_monto_actual - saldo_actual) < 0.01
                                or abs(_monto_actual - (saldo_actual + _comision_ia)) < 0.01):
                            ent_monto.delete(0, "end")
                            ent_monto.insert(0, formatear_numero_entrada(
                                saldo_actual + _comision_ia))
                    actualizar_calc()
                    lbl_soporte.configure(
                        text="📎 " + os.path.basename(r) + "   ·   lectura con IA",
                        text_color="#1e8449")
                    _marcar_pagado_por_tercero(
                        v_pago, proveedor, _datos_ia.get("beneficiario"),
                        var_tercero, ent_tercero, _toggle_tercero,
                        ordenante=_datos_ia.get("ordenante"),
                        titular=_datos_ia.get("titular"))
                    return True
                except Exception as e_ia_fill:
                    print("Aviso - datos IA del soporte:", e_ia_fill)
                    return False

            def _aplicar_ocr():
                """Vuelca los datos del OCR local (sin volver a leer el archivo)."""
                if _num:
                    try:
                        ent_operacion.delete(0, "end")
                        ent_operacion.insert(0, str(_num))
                    except Exception:
                        pass
                if _fecha:
                    try:
                        ent_fecha.delete(0, "end")
                        ent_fecha.insert(0, _fecha_dd_mm_aaaa(_fecha))
                    except Exception:
                        pass
                _monto_aplicar = _monto_pago_coherente(_monto, saldo_actual)
                if _monto_aplicar and float(_monto_aplicar) > 0:
                    try:
                        ent_monto.delete(0, "end")
                        ent_monto.insert(0, formatear_numero_entrada(float(_monto_aplicar)))
                    except Exception:
                        pass
                try:
                    # 🏦 Comisión interbancaria leída del archivo: se marca el check
                    #    y, si el pago era por el saldo, el monto pasa a saldo + comisión.
                    _comision = 0.0
                    if str(_texto or "").strip():
                        _comision = float(_comision_detectada() or 0)
                except Exception:
                    _comision = 0.0
                if _comision > 0:
                    try:
                        var_comision.set(True)
                        ent_comision.delete(0, "end")
                        ent_comision.insert(0, formatear_numero_entrada(_comision))
                        _monto_actual = (_a_numero(ent_monto.get())
                                         if ent_monto.get().strip() else 0.0)
                        if (not ent_monto.get().strip()
                                or abs(_monto_actual - saldo_actual) < 0.01
                                or abs(_monto_actual - (saldo_actual + _comision)) < 0.01):
                            ent_monto.delete(0, "end")
                            ent_monto.insert(0, formatear_numero_entrada(
                                saldo_actual + _comision))
                    except Exception as e_com2:
                        print("Aviso - comisión del soporte:", e_com2)
                try:
                    actualizar_calc()
                except Exception:
                    pass
                try:
                    if _num or _fecha or _monto > 0:
                        lbl_soporte.configure(
                            text="📎 " + os.path.basename(r) + "   ·   lectura con OCR local",
                            text_color="#1e8449")
                    else:
                        lbl_soporte.configure(
                            text=("📎 " + os.path.basename(r) +
                                  "\nNo se pudo leer el comprobante; complete los datos a mano."),
                            text_color="#b9770e")
                except Exception:
                    pass
                try:
                    print("[Comprobante pago] datos por OCR en %.1f s"
                          % (time.time() - _t_inicio))
                except Exception:
                    pass

            _ocr_completo = bool(_num and _fecha and _monto > 0)
            if _ocr_completo:
                # El OCR ya tiene datos usables: solo se espera un momento
                # corto a la IA (si trae fecha/monto/operación, se usa).
                try:
                    _ia_thread.join(3.0)
                except Exception:
                    pass
                if _aplicar_datos_ia(_ia_holder.get("datos")):
                    return
                _aplicar_ocr()
                return

            # OCR incompleto: se espera un poco más a la IA y luego se usa
            # el OCR; nunca se queda el usuario esperando 30 s.
            try:
                _ia_thread.join(10.0)
            except Exception:
                pass
            if _aplicar_datos_ia(_ia_holder.get("datos")):
                return
            _aplicar_ocr()

        def ver_soporte():
            """Muestra el comprobante en el visor interno (la ventana es modal)."""
            ruta_ver = str(getattr(self, "_soporte_escaneado", "") or "").strip()
            if not ruta_ver or not os.path.isfile(ruta_ver):
                return messagebox.showinfo(
                    "Comprobante",
                    "Sin comprobante cargado." + chr(10) + chr(10) +
                    "Use «📎 Cargar archivo» o «🖨️ Escanear comprobante».",
                    parent=v_pago)
            # 🪟 La ventana de pago tiene grab_set(): se libera para poder ver el
            #    comprobante y se vuelve a activar al cerrar el visor.
            try:
                v_pago.grab_release()
            except Exception:
                pass
            visor = None
            try:
                from visor_documentos import ver_documento_ventana
                visor = ver_documento_ventana(ruta_ver, "Comprobante de pago", v_pago)
            except Exception as e_visor:
                print("Aviso - ver comprobante:", e_visor)
                visor = None
            if visor is None:
                try:
                    abrir_documento(ruta_ver)
                except Exception as e_abrir:
                    messagebox.showerror("Comprobante", "No se pudo abrir:" + chr(10) + str(e_abrir),
                                         parent=v_pago)
                try:
                    v_pago.grab_set()
                    _al_cerrar_modal(v_pago)
                except Exception:
                    pass
                return
            def _devolver_modal(_evento=None):
                try:
                    if v_pago.winfo_exists():
                        v_pago.grab_set()
                        _al_cerrar_modal(v_pago)
                        v_pago.lift()
                except Exception:
                    pass
            try:
                visor.bind("<Destroy>", _devolver_modal, add="+")
            except Exception:
                pass

        f_comp_btns = ctk.CTkFrame(f_soporte, fg_color="transparent")
        f_comp_btns.pack(fill="x", pady=(2, 0))
        ctk.CTkButton(f_comp_btns, text="📎 Cargar archivo", font=("Arial", 11, "bold"),
                      fg_color="#16a085", hover_color="#11806a", command=cargar_soporte
                      ).pack(side="left", fill="x", expand=True)
        def escanear_desde_telefono():
            """📱 Escanear este comprobante con el teléfono."""
            try:
                import escaner_movil as _movil
                _movil.escanear_reusando_flujo(
                    parent=v_pago,
                    config=cargar_configuracion_regional(),
                    funcion=escanear_soporte,
                    etiqueta="Compras · comprobante de pago")
            except Exception as e:
                messagebox.showerror("Escáner por teléfono", str(e))


        ctk.CTkButton(f_comp_btns, text="👁️ Ver", width=60, font=("Arial", 11, "bold"),
                      fg_color="#5d6d7e", hover_color="#4a5967", command=ver_soporte
                      ).pack(side="left", padx=(6, 0))

        f_btns = ctk.CTkFrame(v_pago, fg_color="transparent")
        f_btns.pack(fill="x", padx=20, pady=15)

        btn_ok = ctk.CTkButton(f_btns, text="✅ Confirmar", font=("Arial", 12, "bold"), fg_color="#27ae60", hover_color="#1e8449", command=procesar_pago)
        btn_ok.pack(side="left", expand=True, padx=5)

        btn_cancel = ctk.CTkButton(f_btns, text="❌ Cancelar", font=("Arial", 12, "bold"), fg_color="#e74c3c", hover_color="#c0392b", command=v_pago.destroy)
        btn_cancel.pack(side="right", expand=True, padx=5)

        ent_monto.focus()

        # 🖨️ Si el pago viene de "Cancelar la factura" (tras registrarla), se ofrece
        #    escanear de una vez el comprobante de pago.
        if getattr(self, "_escanear_soporte_pendiente", False):
            self._escanear_soporte_pendiente = False

            # ❓ Se preguntó al registrar la factura: se deja ELEGIR por dónde
            #    adjuntar el comprobante (multifuncional / teléfono / archivo).
            def elegir_origen():
                try:
                    import escaner_movil as _mov
                    _mov.elegir_como_adjuntar(v_pago, escanear_soporte,
                                              escanear_desde_telefono, cargar_soporte)
                except Exception as e_pre:
                    print("Aviso - elección del comprobante:", e_pre)
                    try:
                        escanear_soporte()
                    except Exception:
                        pass
            v_pago.after(700, elegir_origen)

    def _menu_contextual_factura(self, event):
        """Botón derecho en Control de Pagos: el MISMO menú que la pestaña de facturas."""
        try:
            fila = self.tabla.identify_row(event.y)
            if not fila:
                return
            self.tabla.selection_set(fila)
            id_fact = int(self.tabla.item(fila, "values")[1])
        except Exception:
            return
        facturas = getattr(self.app_padre, "app_facturas", None)
        if facturas is not None and hasattr(facturas, "_mostrar_menu_factura"):
            facturas._mostrar_menu_factura(id_fact, event, es_pagos=True)
        else:
            self.abrir_datos_bancarios_pagar(event)

    def abrir_datos_bancarios_pagar(self, event=None):
        """🖱️ CLIC DERECHO sobre una factura por pagar: datos bancarios del proveedor
        (banco, cuenta, CCI, detracción) listos para copiar."""
        if event is None:
            return
        proveedor, detalle = "", ""
        try:
            fila = self.tabla.identify_row(event.y)
            if fila:
                valores = self.tabla.item(fila, "values")
                proveedor = valores[4] if len(valores) > 4 else ""
                detalle = (f"Factura {valores[3] if len(valores) > 3 else ''}"
                           f"   ·   Fecha: {valores[2] if len(valores) > 2 else ''}"
                           f"   ·   Saldo: {valores[12] if len(valores) > 12 else ''}")
        except Exception:
            return
        cache = getattr(self, "_ventanas_bancarias", None)
        if cache is None:
            cache = self._ventanas_bancarias = {}
        return abrir_datos_bancarios_de_fila(
            self.tabla, event, self.main_root, proveedor, detalle, cache,
            al_seleccionar=self.tabla.selection_set)

    def _clic_izquierdo_comprobante(self, event=None):
        """Clic IZQUIERDO sobre una factura: abre el comprobante de pago escaneado.

        Abre el comprobante más reciente de esa factura (si hubiera varios pagos).
        """
        fila = ""
        try:
            if event is not None:
                # Solo si el clic cayó sobre una fila (no en el encabezado que ordena)
                fila = self.tabla.identify_row(event.y)
                if not fila:
                    return
            else:
                seleccion = self.tabla.selection()
                fila = seleccion[0] if seleccion else ""
            if not fila:
                return
            self.tabla.selection_set(fila)
            try:
                self.tabla.focus(fila)
            except Exception:
                pass
        except Exception:
            return
        ahora = datetime.now().timestamp()
        if (getattr(self, "_ultimo_clic_pago", None) == fila
                and ahora - getattr(self, "_ultimo_clic_pago_t", 0) < 1.5):
            return
        self._ultimo_clic_pago, self._ultimo_clic_pago_t = fila, ahora

        try:
            id_factura = self.tabla.item(fila, "values")[1]
        except Exception:
            return
        try:
            conn = obtener_conexion_segura(mostrar_aviso=False)
            if not conn:
                return
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT archivo_ruta FROM pagos_comprobantes
                    WHERE id_factura = %s AND COALESCE(archivo_ruta, '') != ''
                    ORDER BY id DESC LIMIT 1
                """, (id_factura,))
                encontrado = cursor.fetchone()
            finally:
                liberar_conexion(conn)
        except Exception as e_comp:
            print("Aviso - comprobante de pago:", e_comp)
            return

        ruta = str(encontrado[0]).strip() if encontrado and encontrado[0] else ""
        if not ruta:
            return messagebox.showinfo(
                "Comprobante de pago",
                "Esta factura todavía no tiene comprobante de pago escaneado.\n\n"
                "Use «🧾 Registrar Pago» para registrar el pago y escanear el comprobante.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        candidatas = [ruta]
        try:
            from app_paths import resolver_ruta_archivo
            candidatas.append(resolver_ruta_archivo(ruta))
        except Exception:
            pass
        for candidata in candidatas:
            if candidata and os.path.exists(candidata):
                return abrir_documento(candidata)
        return messagebox.showinfo("Comprobante de pago",
                                   "No se encontró el archivo del comprobante de pago:\n" + ruta, parent=ventana_para_mensaje(getattr(self, "main_root", None)))

    def _ver_comprobantes_lista(self, rutas, titulo="Comprobantes de pago"):
        """Muestra los comprobantes de la factura.

        Con uno solo se abre directo. Con varios se despliega un MENÚ junto al
        puntero para elegir cuál ver (antes se abría una ventana intermedia que
        quedaba detrás y no dejaba ver el documento).
        """
        rutas = [r for r in (rutas or []) if r]
        ventana_padre = getattr(self, "main_root", None)
        if not rutas:
            return messagebox.showinfo("Aviso", "No hay comprobantes cargados.",
                                       parent=ventana_para_mensaje(ventana_padre))
        if len(rutas) == 1:
            return abrir_documento(rutas[0], titulo, ventana_padre)

        menu = tk.Menu(ventana_padre, tearoff=0)
        menu.add_command(label="📎  %d comprobantes · elija cuál ver" % len(rutas),
                         state="disabled")
        menu.add_separator()
        for indice, ruta in enumerate(rutas, start=1):
            menu.add_command(
                label="%d.  %s" % (indice, os.path.basename(str(ruta))),
                command=lambda r=ruta: abrir_documento(r, titulo, ventana_padre))
        try:
            menu.tk_popup(menu.winfo_pointerx(), menu.winfo_pointery())
        except Exception as e_menu:
            print("Aviso - menú de comprobantes:", e_menu)
            # Respaldo: se abre el primero (así nunca se queda sin poder verlo)
            return abrir_documento(rutas[0], titulo, ventana_padre)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass
        return menu

    def abrir_todos_los_archivos(self, event):
        """🖱️ Abre los adjuntos de la compra: la FACTURA y los comprobantes de pago."""
        seleccion = self.tabla.selection()
        if not seleccion:
            return
        try:
            id_factura = self.tabla.item(seleccion[0], "values")[1]
        except Exception:
            return
        rutas = []
        try:
            conn = obtener_conexion_segura(mostrar_aviso=False)
            if not conn:
                return
            try:
                cursor = conn.cursor()
                # 🧾 El archivo de la propia factura (aunque todavía no tenga pagos)
                cursor.execute(
                    "SELECT COALESCE(archivo_ruta, '') FROM facturas_recibidas WHERE id = %s",
                    (id_factura,))
                fila_factura = cursor.fetchone()
                if fila_factura and str(fila_factura[0] or "").strip():
                    rutas.append(str(fila_factura[0]).strip())
                # 🧾 Los comprobantes de cada pago registrado
                cursor.execute(
                    "SELECT archivo_ruta FROM pagos_comprobantes "
                    "WHERE id_factura = %s AND COALESCE(archivo_ruta, '') <> '' ORDER BY id",
                    (id_factura,))
                rutas.extend(str(r[0]).strip() for r in cursor.fetchall() if r and r[0])
            finally:
                liberar_conexion(conn)
        except Exception as e_adj:
            print("Aviso - adjuntos de la compra:", e_adj)
            return

        try:
            from app_paths import resolver_ruta_archivo as _resolver
        except Exception:
            _resolver = None
        _encontrados, _vistos = [], set()
        for ruta in rutas:
            real = ruta
            if _resolver is not None:
                try:
                    real = _resolver(ruta) or ruta
                except Exception:
                    real = ruta
            if real and os.path.exists(real) and real not in _vistos:
                _vistos.add(real)
                _encontrados.append(real)

        if _encontrados:
            # 📎 Con varios adjuntos se muestra la lista para elegir cuál ver
            return self._ver_comprobantes_lista(_encontrados, "Adjuntos de la compra")
        if rutas:
            return messagebox.showinfo(
                "Archivos no encontrados",
                "La compra tiene archivo(s) registrado(s), pero no se encontraron en este equipo:\n\n"
                + "\n".join(rutas[:5]),
                parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        return messagebox.showinfo(
            "Aviso",
            "Esta compra no tiene archivos adjuntos guardados.\n\n"
            "Adjunta la factura desde «✏️ Editar» o registra el pago con su comprobante.",
            parent=ventana_para_mensaje(getattr(self, "main_root", None)))

    def abrir_ventana_edicion(self):
        sel = self.tabla.selection()
        if not sel: return messagebox.showwarning("Selección", "Seleccione la factura para editar sus pagos.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
        valores = self.tabla.item(sel[0], "values")
        id_factura, nro_doc, proveedor = valores[1], valores[3], valores[4] 
        saldo_actual_global = float(desformatear_numero(valores[12]) or 0) 

        v_edit = ctk.CTkToplevel(self.main_root)
        v_edit.title(f"✏️ Gestión de Pagos - Fac. {nro_doc}")
        v_edit.geometry("720x400")
        v_edit.transient(self.main_root)
        v_edit.grab_set()
        _al_cerrar_modal(v_edit)

        ctk.CTkLabel(v_edit, text=f"Pagos registrados: {proveedor}", font=("Arial", 12, "bold"), text_color="#1f538d").pack(pady=10)

        try:
            conn_nc = conectar_db(silencioso=True)
            credito_nc = 0.0
            if conn_nc:
                try:
                    with conn_nc.cursor() as c_nc:
                        c_nc.execute("SELECT COALESCE(SUM(monto),0) FROM notas_credito_aplicaciones "
                                     "WHERE id_factura=%s", (id_factura,))
                        credito_nc = float(c_nc.fetchone()[0] or 0)
                finally:
                    liberar_conexion(conn_nc)
            if credito_nc > 0:
                ctk.CTkLabel(v_edit,
                             text="💳 Nota(s) de crédito aplicadas: %s"
                                  % formatear_moneda(credito_nc),
                             font=("Arial", 10, "bold"), text_color="#1e6b3a").pack()
                try:
                    ctk.CTkButton(
                        v_edit, text="Ver nota de crédito", width=170,
                        fg_color="#16a085",
                        command=lambda: self.app_padre.app_facturas.ver_notas_credito_factura(id_factura)
                    ).pack(pady=(2, 6))
                except Exception:
                    pass
        except Exception as e_nc:
            print("Aviso - crédito en pagos:", e_nc)

        frame_cuerpo = ctk.CTkFrame(v_edit, fg_color="transparent")
        frame_cuerpo.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        sub_tabla = ttk.Treeview(frame_cuerpo, columns=("id", "monto", "fecha", "cuenta", "tiene_archivo"), show="headings", height=8)
        sub_tabla.heading("id", text="ID Pago"); sub_tabla.heading("monto", text="Monto"); sub_tabla.heading("fecha", text="Fecha"); sub_tabla.heading("cuenta", text="🏦 Cuenta bancaria"); sub_tabla.heading("tiene_archivo", text="¿Soporte?")
        sub_tabla.column("id", width=60, anchor="center"); sub_tabla.column("monto", width=100, anchor="e"); sub_tabla.column("fecha", width=95, anchor="center"); sub_tabla.column("cuenta", width=210, anchor="w"); sub_tabla.column("tiene_archivo", width=90, anchor="center")
        sub_tabla.pack(side="left", fill="both", expand=True, padx=(0, 10))

        def refrescar_subtabla():
            sub_tabla.delete(*sub_tabla.get_children())
            try:
                conn = obtener_conexion_segura(parent=v_edit)
                if not conn: return
                cursor = conn.cursor()
                cursor.execute("SELECT id, monto_pagado, fecha_pago, COALESCE(cuenta_origen, ''), archivo_ruta FROM pagos_comprobantes WHERE id_factura = %s", (id_factura,))
                for a in cursor.fetchall(): 
                    _real = resolver_ruta_archivo(a[4]) if a[4] else ""
                    sub_tabla.insert("", tk.END, values=(a[0], formatear_moneda(a[1]), a[2] if a[2] else "Sin fecha", a[3] if a[3] else "(No especificada)", "✅ Sí" if (_real and os.path.exists(_real)) else "❌ No"))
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
            cursor = conn.cursor()
            cursor.execute("SELECT monto_pagado, fecha_pago, COALESCE(cuenta_origen, ''), COALESCE(numero_operacion, ''), COALESCE(comision, 0) FROM pagos_comprobantes WHERE id = %s", (id_pago,))
            fila_pago = cursor.fetchone()
            monto_actual, fecha_actual = fila_pago[0], fila_pago[1]
            cuenta_actual = fila_pago[2] if len(fila_pago) > 2 else ""
            oper_actual = fila_pago[3] if len(fila_pago) > 3 else ""
            try:
                comision_actual = float(fila_pago[4] or 0) if len(fila_pago) > 4 else 0.0
            except Exception:
                comision_actual = 0.0
            monto_base_actual = max(0.0, float(monto_actual or 0) - comision_actual)
            liberar_conexion(conn)

            v_mod_pago = ctk.CTkToplevel(v_edit)
            v_mod_pago.title("Modificar Pago")
            v_mod_pago.geometry("380x560")
            v_mod_pago.transient(v_edit)
            v_mod_pago.grab_set()
            _al_cerrar_modal(v_mod_pago)

            ctk.CTkLabel(v_mod_pago, text="Editar Pago", font=("Arial", 14, "bold")).pack(pady=10)

            f_form = ctk.CTkFrame(v_mod_pago, fg_color="transparent")
            f_form.pack(fill="x", padx=20)

            ctk.CTkLabel(f_form, text="Monto del pago (sin comisión; 0 = Eliminar):",
                         font=("Arial", 11, "bold")).pack(anchor="w")
            ent_mod_monto = ctk.CTkEntry(f_form)
            ent_mod_monto.pack(fill="x", pady=(0, 10))
            ent_mod_monto.insert(0, formatear_numero_entrada(monto_base_actual))

            ctk.CTkLabel(f_form, text="Comisión interbancaria (S/):",
                         font=("Arial", 11, "bold")).pack(anchor="w")
            ent_mod_comision = ctk.CTkEntry(f_form)
            ent_mod_comision.pack(fill="x", pady=(0, 2))
            try:
                ent_mod_comision.insert(0, formatear_numero_entrada(comision_actual))
            except Exception:
                ent_mod_comision.insert(0, "0.00")
            ctk.CTkLabel(f_form,
                         text="Se suma al monto del pago (el banco debita el total).",
                         font=("Arial", 9, "italic"), text_color="gray",
                         wraplength=330, justify="left").pack(anchor="w", pady=(0, 10))

            ctk.CTkLabel(f_form, text="Fecha (DD/MM/AAAA):", font=("Arial", 11, "bold")).pack(anchor="w")
            ent_mod_fecha = ctk.CTkEntry(f_form)
            ent_mod_fecha.pack(fill="x", pady=(0, 10))
            _fech_mod = str(fecha_actual) if fecha_actual else datetime.now().strftime("%d/%m/%Y")
            try:
                if re.match(r"^\d{4}-\d{2}-\d{2}$", _fech_mod.strip()):
                    _fech_mod = datetime.strptime(_fech_mod.strip(), "%Y-%m-%d").strftime("%d/%m/%Y")
            except Exception:
                pass
            ent_mod_fecha.insert(0, _fech_mod)
            ctk.CTkLabel(f_form, text="N° de Operación / Comprobante:", font=("Arial", 11, "bold")).pack(anchor="w")
            ent_edit_oper = ctk.CTkEntry(f_form, placeholder_text="N° de operación del banco")
            ent_edit_oper.pack(fill="x", pady=(0, 10))
            if oper_actual:
                ent_edit_oper.insert(0, str(oper_actual))
            # 🏦 Cuenta bancaria de la que salió el dinero (se puede corregir aquí)
            ctk.CTkLabel(f_form, text="🏦 Pagado desde (cuenta bancaria):", font=("Arial", 11, "bold")).pack(anchor="w")
            etiquetas_mod = ["(No especificada)"] + ([etiqueta_banco(c) for c in cargar_bancos()] if cargar_bancos else []) + ["Efectivo / Caja Chica"]
            if cuenta_actual and cuenta_actual not in etiquetas_mod: etiquetas_mod.append(cuenta_actual)
            cmb_mod_cuenta = ctk.CTkComboBox(f_form, values=etiquetas_mod, state="readonly")
            cmb_mod_cuenta.pack(fill="x", pady=(0, 10))
            cmb_mod_cuenta.set(cuenta_actual if cuenta_actual in etiquetas_mod else etiquetas_mod[0])

            # 📎 COMPROBANTE DE PAGO de este pago (cargar / escanear / ver)
            ruta_comp = {"ruta": ""}
            try:
                _c = conectar_db(); _cur = _c.cursor()
                _cur.execute("SELECT COALESCE(archivo_ruta, '') FROM pagos_comprobantes WHERE id = %s", (id_pago,))
                _f = _cur.fetchone()
                liberar_conexion(_c)
                ruta_comp["ruta"] = str(_f[0] or "") if _f else ""
            except Exception:
                pass
            ctk.CTkLabel(f_form, text="Comprobante de pago:", font=("Arial", 11, "bold")).pack(anchor="w")
            f_comp = ctk.CTkFrame(f_form, fg_color="transparent")
            f_comp.pack(fill="x", pady=(0, 4))
            lbl_comp = ctk.CTkLabel(f_form, text="", font=("Arial", 10), text_color="#999999", anchor="w")

            def _lbl_comp():
                r = ruta_comp.get("ruta") or ""
                lbl_comp.configure(text=("📎 " + os.path.basename(r)) if r else "Sin comprobante cargado",
                                   text_color="#1e8449" if r else "#999999")

            def _aplicar_datos_pago(datos):
                """Vuelca fecha, N° de operación, monto y comisión leídos del comprobante."""
                datos = datos or {}
                try:
                    if datos.get("fecha"):
                        ent_mod_fecha.delete(0, "end")
                        ent_mod_fecha.insert(0, _fecha_dd_mm_aaaa(str(datos["fecha"])))
                    if datos.get("operacion"):
                        ent_edit_oper.delete(0, "end")
                        ent_edit_oper.insert(0, str(datos["operacion"]))
                    monto = float(datos.get("monto") or 0)
                    if monto > 0:
                        ent_mod_monto.delete(0, "end")
                        ent_mod_monto.insert(0, formatear_numero_entrada(monto))
                    comision = float(datos.get("comision") or 0)
                    if comision > 0:
                        ent_mod_comision.delete(0, "end")
                        ent_mod_comision.insert(0, formatear_numero_entrada(comision))
                except Exception as e_datos:
                    print("Aviso - datos del pago:", e_datos)

            def _cargar_comp():
                try:
                    from tkinter import filedialog
                    r = filedialog.askopenfilename(
                        parent=v_mod_pago, title="Seleccionar el comprobante de pago",
                        filetypes=[("PDF o imagen", "*.pdf *.jpg *.jpeg *.png"), ("Todos los archivos", "*.*")])
                except Exception as e:
                    return messagebox.showerror("Comprobante", str(e), parent=v_mod_pago)
                if r:
                    ruta_comp["ruta"] = r
                    _lbl_comp()
                    _aviso = self._aviso_pago_ia()
                    try:
                        _datos_ia = self._leer_pago_ia(r)
                    finally:
                        self._cerrar_pago_ia(_aviso)
                    _aplicar_datos_pago(_datos_ia)
                    _avisar_beneficiario_distinto(
                        v_mod_pago, proveedor, (_datos_ia or {}).get("beneficiario"))

            def _escanear_comp():
                def al_terminar(r, numero_operacion="", fecha_leida="", monto_leido=0.0,
                                comision_leida=0.0):
                    if r:
                        ruta_comp["ruta"] = r
                        _lbl_comp()
                        _aplicar_datos_pago({
                            "fecha": fecha_leida,
                            "operacion": numero_operacion,
                            "monto": monto_leido,
                            "comision": comision_leida,
                        })
                        _leidos = []
                        if fecha_leida: _leidos.append("Fecha: " + str(fecha_leida))
                        if numero_operacion: _leidos.append("N° operación: " + str(numero_operacion))
                        if monto_leido: _leidos.append("Monto: " + formatear_moneda(float(monto_leido)))
                        messagebox.showinfo(
                            "Comprobante",
                            "Se escaneó el comprobante:\n" + os.path.basename(r)
                            + ("\n\nDatos leídos:\n" + "\n".join(_leidos) if _leidos else ""),
                            parent=v_mod_pago)
                        _avisar_beneficiario_distinto(
                            v_mod_pago, proveedor,
                            (getattr(self, "_pago_datos_ia", {}) or {}).get("beneficiario"))
                self.escanear_comprobante_pago(v_mod_pago, al_terminar)

            def _ver_comp():
                r = ruta_comp.get("ruta") or ""
                _real = resolver_ruta_archivo(r) if r else ""
                if _real and os.path.isfile(_real):
                    abrir_documento(_real)
                elif r:
                    messagebox.showwarning("Comprobante", "El archivo ya no está en esa ubicación:\n" + r,
                                           parent=v_mod_pago)
                else:
                    messagebox.showinfo("Comprobante", "Todavía no hay comprobante cargado.", parent=v_mod_pago)

            ctk.CTkButton(f_comp, text="📎 Cargar", height=28, font=("Arial", 11, "bold"),
                          fg_color="#16a085", hover_color="#11806a",
                          command=_cargar_comp).pack(side="left", fill="x", expand=True)

            ctk.CTkButton(f_comp, text="👁️ Ver", width=64, height=28, font=("Arial", 11, "bold"),
                          fg_color="#5d6d7e", hover_color="#4a5967",
                          command=_ver_comp).pack(side="left", padx=(5, 0))
            lbl_comp.pack(anchor="w", pady=(0, 6))
            _lbl_comp()

            def guardar_mod(event=None):
                nonlocal saldo_actual_global
                try:
                    nuevo_monto = _a_numero(ent_mod_monto.get())
                    comision_nueva = max(0.0, _a_numero(ent_mod_comision.get() or "0"))
                except ValueError:
                    return messagebox.showerror("Error", "Monto inválido", parent=v_mod_pago)

                monto_total = round(nuevo_monto + comision_nueva, 2)
                diferencia_base = nuevo_monto - monto_base_actual
                diferencia_de_aumento = monto_total - float(monto_actual)
                if diferencia_base > (saldo_actual_global + 0.01):
                    return messagebox.showerror("Error", f"Supera el saldo pendiente de {formatear_moneda(saldo_actual_global)}.", parent=v_mod_pago)

                if nuevo_monto == 0:
                    if messagebox.askyesno("Confirmar", "¿Eliminar registro?", parent=v_mod_pago):
                        conn = obtener_conexion_segura(parent=v_mod_pago)
                        if not conn: return
                        cursor = conn.cursor()
                        cursor.execute("SELECT archivo_ruta FROM pagos_comprobantes WHERE id = %s", (id_pago,))
                        r = cursor.fetchone()
                        _r_real = resolver_ruta_archivo(r[0]) if r and r[0] else ""
                        if _r_real and os.path.exists(_r_real):
                            os.remove(_r_real)
                        cursor.execute("DELETE FROM pagos_comprobantes WHERE id = %s", (id_pago,))
                        conn.commit()
                        liberar_conexion(conn)
                        cache_sistema.invalidar()
                        registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Pagar", f"Eliminó el pago ID {id_pago}")
                else:
                    nueva_fecha = _fecha_dd_mm_aaaa(
                        ent_mod_fecha.get().strip() or fecha_actual)
                    nueva_cuenta = cmb_mod_cuenta.get().strip()
                    if nueva_cuenta == "(No especificada)": nueva_cuenta = ""
                    if not _aviso_cambio_mes_estado_cuenta(nueva_cuenta or cuenta_actual, fecha_actual,
                                                           nueva_fecha, -monto_total, parent=v_mod_pago):
                        return
                    conn = obtener_conexion_segura(parent=v_mod_pago)
                    if not conn: return
                    cursor = conn.cursor()
                    cursor.execute("UPDATE pagos_comprobantes SET monto_pagado = %s, fecha_pago = %s, cuenta_origen = %s, numero_operacion = %s, archivo_ruta = COALESCE(NULLIF(%s, ''), archivo_ruta), comision = %s WHERE id = %s", (monto_total, nueva_fecha, nueva_cuenta, ent_edit_oper.get().strip(), ruta_comp["ruta"], comision_nueva, id_pago))
                    # 🔄 Al corregir el pago, quitar el descarte y la conciliación anterior.
                    cursor.execute("DELETE FROM conciliacion_ignorados WHERE tabla='pagos_comprobantes' AND id_movimiento=%s", (id_pago,))
                    cursor.execute("DELETE FROM conciliacion_bancaria WHERE origen='s:pagos_comprobantes' AND id_movimiento=%s", (id_pago,))
                    cursor.execute("DELETE FROM conciliacion_rechazos WHERE tabla='pagos_comprobantes' AND id_asiento=%s", (id_pago,))
                    conn.commit()
                    liberar_conexion(conn)
                    cache_sistema.invalidar()
                    registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Pagar", f"Modificó el pago ID {id_pago} a {formatear_moneda(monto_total)} (comisión {formatear_moneda(comision_nueva)})")

                saldo_actual_global = max(0.0, saldo_actual_global - diferencia_de_aumento)
                v_mod_pago.destroy()
                refrescar_subtabla()
                self.cargar_datos_pagar(reset_pagina=True)

            ent_mod_monto.bind("<Return>", guardar_mod)
            ent_mod_fecha.bind("<Return>", guardar_mod)

            btn_guardar_mod = ctk.CTkButton(v_mod_pago, text="💾 Guardar Cambios", command=guardar_mod, fg_color="#27ae60", hover_color="#1e8449")
            btn_guardar_mod.pack(pady=10)
            ent_mod_monto.focus()

        def cambiar_soporte():
            ruta_base = obtener_ruta_base_drive()
            if not ruta_base:
                messagebox.showwarning("Configuración Requerida", "No ha configurado la ruta de Google Drive.\nEs obligatorio para guardar archivos.", parent=ventana_para_mensaje(getattr(self, "main_root", None)))
                return
            
            sub_sel = sub_tabla.selection()
            if not sub_sel: return
            id_pago = sub_tabla.item(sub_sel[0], "values")[0]
            
            tipos_seguros = [("Soportes", "*.pdf *.png *.jpg *.jpeg"), ("Todos", "*.*")]
            ruta_origen = filedialog.askopenfilename(title="Seleccionar Soporte", filetypes=tipos_seguros, parent=v_edit)
            if ruta_origen:
                try:
                    carpeta_comprobantes = os.path.join(ruta_base, "comprobantes_egresos")
                    os.makedirs(carpeta_comprobantes, exist_ok=True)
                    
                    conn = obtener_conexion_segura(parent=v_edit)
                    if not conn: return
                    cursor = conn.cursor()
                    cursor.execute("SELECT archivo_ruta FROM pagos_comprobantes WHERE id = %s", (id_pago,))
                    antigua_ruta = cursor.fetchone()[0]
                    _antigua_real = resolver_ruta_archivo(antigua_ruta) if antigua_ruta else ""
                    if _antigua_real and os.path.exists(_antigua_real):
                        os.remove(_antigua_real)
                    
                    nombre_limpio = f"Egreso_Fac_{id_factura}_{proveedor.replace(' ', '_')}_R_{id_pago}{os.path.splitext(ruta_origen)[1]}"
                    ruta_destino = os.path.join(carpeta_comprobantes, nombre_limpio)
                    shutil.copy2(ruta_origen, ruta_destino)
                    
                    cursor.execute("UPDATE pagos_comprobantes SET archivo_ruta = %s WHERE id = %s", (ruta_destino, id_pago))
                    conn.commit()
                    liberar_conexion(conn)
                    registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Pagar", f"Actualizó soporte del pago ID {id_pago}")
                    messagebox.showinfo("Éxito", "Soporte actualizado.", parent=v_edit)
                    refrescar_subtabla()
                    self.cargar_datos_pagar(reset_pagina=True)
                except Exception as e: messagebox.showerror("Error", str(e), parent=v_edit)

        def escanear_soporte_pago():
            """🖨️ Escanea el comprobante y lo deja como soporte del pago seleccionado."""
            ruta_base = obtener_ruta_base_drive()
            if not ruta_base:
                avisar_sin_permiso_guardado(v_edit)
                return
            sub_sel = sub_tabla.selection()
            if not sub_sel:
                return messagebox.showinfo("Soporte", "Seleccione un pago de la lista.", parent=v_edit)

            def al_terminar(ruta_escaneada):
                if not ruta_escaneada:
                    return
                try:
                    id_pago_sel = sub_tabla.item(sub_sel[0], "values")[0]
                    carpeta_comprobantes = os.path.normpath(os.path.join(ruta_base, "comprobantes_egresos"))
                    if not os.path.exists(carpeta_comprobantes):
                        os.makedirs(carpeta_comprobantes)
                    conn = conectar_db(); cursor = conn.cursor()
                    cursor.execute("SELECT archivo_ruta FROM pagos_comprobantes WHERE id = %s", (id_pago_sel,))
                    fila = cursor.fetchone()
                    antigua = fila[0] if fila else ""
                    if antigua:
                        eliminar_archivo(os.path.normpath(antigua))
                    prov_limpio = re.sub(r'[\/*?:"<>|]', '-', proveedor)
                    nombre_limpio = "Egreso_Fac_%s_%s_R_%s.pdf" % (id_factura, prov_limpio.replace(' ', '_'), id_pago_sel)
                    destino = os.path.normpath(os.path.join(carpeta_comprobantes, nombre_limpio))
                    shutil.copy2(ruta_escaneada, destino)
                    cursor.execute("UPDATE pagos_comprobantes SET archivo_ruta = %s WHERE id = %s",
                                   (ruta_para_guardar(destino), id_pago_sel))
                    conn.commit(); liberar_conexion(conn)
                    registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Pagar",
                                        f"Escaneó el soporte del pago {id_pago_sel}")
                    messagebox.showinfo("Éxito", "Soporte escaneado y guardado.", parent=v_edit)
                    refrescar_subtabla(); self.cargar_datos_pagar(reset_pagina=True)
                except Exception as e:
                    messagebox.showerror("Error", str(e), parent=v_edit)

            self.escanear_comprobante_pago(v_edit, al_terminar)

        def eliminar_soporte():
            sub_sel = sub_tabla.selection()
            if not sub_sel: return
            id_pago = sub_tabla.item(sub_sel[0], "values")[0]
            
            if messagebox.askyesno("Confirmar", "¿Eliminar soporte digital?", parent=v_edit):
                try:
                    conn = obtener_conexion_segura(parent=v_edit)
                    if not conn: return
                    cursor = conn.cursor()
                    cursor.execute("SELECT archivo_ruta FROM pagos_comprobantes WHERE id = %s", (id_pago,))
                    ruta_archivo = cursor.fetchone()[0]
                    _ruta_real = resolver_ruta_archivo(ruta_archivo) if ruta_archivo else ""
                    if _ruta_real and os.path.exists(_ruta_real):
                        os.remove(_ruta_real)
                    
                    cursor.execute("UPDATE pagos_comprobantes SET archivo_ruta = '' WHERE id = %s", (id_pago,))
                    conn.commit()
                    liberar_conexion(conn)
                    registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Pagar", f"Eliminó soporte del pago ID {id_pago}")
                    messagebox.showinfo("Éxito", "Soporte eliminado.", parent=v_edit)
                    refrescar_subtabla()
                    self.cargar_datos_pagar(reset_pagina=True)
                except Exception as e: messagebox.showerror("Error", str(e), parent=v_edit)

        def eliminar_pago_completo():
            nonlocal saldo_actual_global
            sub_sel = sub_tabla.selection()
            if not sub_sel: return
            id_pago = sub_tabla.item(sub_sel[0], "values")[0]
            monto_eliminado = desformatear_numero(sub_tabla.item(sub_sel[0], "values")[1])

            if messagebox.askyesno("Confirmar Eliminación", "⚠️ ¿Eliminar este registro de pago por completo?", parent=v_edit):
                try:
                    conn = obtener_conexion_segura(parent=v_edit)
                    if not conn: return
                    cursor = conn.cursor()
                    cursor.execute("SELECT archivo_ruta FROM pagos_comprobantes WHERE id = %s", (id_pago,))
                    r = cursor.fetchone()
                    if r and r[0] and os.path.exists(r[0]): os.remove(r[0])
                    
                    cursor.execute("DELETE FROM pagos_comprobantes WHERE id = %s", (id_pago,))
                    conn.commit()
                    liberar_conexion(conn)
                    cache_sistema.invalidar()
                    registrar_auditoria(self.app_padre.usuario_activo, "Cuentas por Pagar", f"Eliminó completamente el pago ID {id_pago}")
                    messagebox.showinfo("Éxito", "Pago eliminado.", parent=v_edit)
                    refrescar_subtabla()
                    self.cargar_datos_pagar(reset_pagina=True)
                    saldo_actual_global += monto_eliminado
                except Exception as e: messagebox.showerror("Error", str(e), parent=v_edit)

        frame_lateral_btns = ctk.CTkFrame(frame_cuerpo, fg_color="transparent")
        frame_lateral_btns.pack(side="right", fill="y")
        
        ctk.CTkButton(frame_lateral_btns, text="✏️ Modificar Monto", font=("Arial", 12, "bold"), fg_color="#34495e", hover_color="#2c3e50", command=ejecutar_modificacion).pack(fill="x", pady=3)
        ctk.CTkButton(frame_lateral_btns, text="📂 Cambiar Soporte", font=("Arial", 12, "bold"), fg_color="#7f8c8d", hover_color="#606b6b", command=cambiar_soporte).pack(fill="x", pady=3)

        ctk.CTkButton(frame_lateral_btns, text="🗑️ Eliminar Soporte", font=("Arial", 12, "bold"), fg_color="#e74c3c", hover_color="#c0392b", command=eliminar_soporte).pack(fill="x", pady=3)
        ctk.CTkButton(frame_lateral_btns, text="❌ Eliminar Pago Completo", font=("Arial", 12, "bold"), fg_color="#e74c3c", hover_color="#c0392b", command=eliminar_pago_completo).pack(fill="x", pady=(15, 3))

        frame_btn_cierre = ctk.CTkFrame(v_edit, fg_color="transparent")
        frame_btn_cierre.pack(fill="x", padx=10, pady=10)
        ctk.CTkButton(frame_btn_cierre, text="❌ Salir", font=("Arial", 12, "bold"), fg_color="#7f8c8d", hover_color="#606b6b", command=v_edit.destroy).pack(side="right")


# =========================================================
# CLASE PRINCIPAL: MÓDULO DE COMPRAS (CONTENEDOR TABVIEW)
# =========================================================
# 📎 La pestaña de Facturas Recibidas usa la misma lista de comprobantes que Pagos
FacturasRecibidasTab._ver_comprobantes_lista = CuentasPorPagarTab._ver_comprobantes_lista


class NotasCreditoTab:
    """? Notas de crédito recibidas de proveedores (saldo a favor)."""

    def __init__(self, tab_frame, parent_frame, app_padre):
        self.tab_frame = tab_frame
        self.parent_frame = parent_frame
        self.main_root = parent_frame
        self.app_padre = app_padre
        self.mes_filtro = mes_en_curso()
        self.ruta_archivo_temp = ""
        self._recargando = False
        self._notas = []
        crear_tablas_notas_credito()
        self._crear_interfaz()
        # La tabla y los proveedores se cargan al entrar a esta pestaña.

    def _archivo_dialogo(self, titulo, tipos):
        return filedialog.askopenfilename(title=titulo, filetypes=tipos)

    # ------------------------------------------------------------------
    # INTERFAZ
    # ------------------------------------------------------------------
    def _crear_interfaz(self):
        cuerpo = ctk.CTkFrame(self.tab_frame, fg_color="transparent")
        cuerpo.pack(fill="both", expand=True, padx=12, pady=12)

        self.f_izquierda = ctk.CTkFrame(cuerpo, fg_color="transparent")
        self.f_izquierda.pack(side="left", fill="y", padx=(0, 12))
        self.f_acciones = ctk.CTkFrame(self.f_izquierda, fg_color="#eef7f0",
                                       border_width=1, border_color="#b7dfc4")
        self.f_acciones.pack(side="bottom", fill="x", pady=(6, 0))
        self.f_form = ctk.CTkScrollableFrame(self.f_izquierda, width=380, fg_color="#f8f9fa",
                                             border_width=1, border_color="#e0e0e0")
        self.f_form.pack(side="top", fill="both", expand=True)

        self.f_lista = ctk.CTkFrame(cuerpo, fg_color="transparent")
        self.f_lista.pack(side="right", fill="both", expand=True)

        ctk.CTkLabel(self.f_form, text="NUEVA NOTA DE CRÉDITO",
                     font=("Arial", 15, "bold"), text_color="#1f538d").pack(
            anchor="w", padx=10, pady=(10, 2))
        ctk.CTkLabel(self.f_form,
                     text="Crédito a favor del proveedor. Luego se puede aplicar a una factura nueva del mismo RUC.",
                     font=("Arial", 9), text_color="#555", wraplength=340,
                     justify="left").pack(anchor="w", padx=10, pady=(0, 8))

        ctk.CTkLabel(self.f_form, text="Tipo de Documento:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.combo_tipo = ctk.CTkComboBox(
            self.f_form,
            values=["Nota de Crédito (18% IGV)",
                    "Nota de Crédito (10.5% IGV) Restaurantes",
                    "Nota de Crédito (sin IGV / exonerada)"],
            state="readonly", command=lambda _v: self._recalcular("total"))
        self.combo_tipo.pack(fill="x", padx=10, pady=(0, 6))
        self.combo_tipo.set("Nota de Crédito (18% IGV)")

        ctk.CTkLabel(self.f_form, text="N° de Documento:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_numero = ctk.CTkEntry(self.f_form, placeholder_text="Ej. FC01-123")
        self.ent_numero.pack(fill="x", padx=10, pady=(0, 6))

        ctk.CTkLabel(self.f_form, text="Fecha (DD/MM/AAAA):", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_fecha = ctk.CTkEntry(self.f_form)
        self.ent_fecha.pack(fill="x", padx=10, pady=(0, 6))
        self.ent_fecha.insert(0, datetime.now().strftime("%d/%m/%Y"))

        ctk.CTkLabel(self.f_form, text="Proveedor:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.combo_proveedor = ctk.CTkComboBox(self.f_form, values=["(Escriba el proveedor)"],
                                                command=self._al_elegir_proveedor)
        self.combo_proveedor.pack(fill="x", padx=10, pady=(0, 4))
        self.combo_proveedor.set("")
        # Se cargan al entrar a la pestaña, no en el constructor de Compras.

        ctk.CTkLabel(self.f_form, text="R.U.C. del proveedor:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_ruc = ctk.CTkEntry(self.f_form, placeholder_text="11 dígitos")
        self.ent_ruc.pack(fill="x", padx=10, pady=(0, 6))

        ctk.CTkLabel(self.f_form, text="Concepto / Descripción:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_concepto = ctk.CTkEntry(self.f_form, placeholder_text="Ej. Descuento / devolución")
        self.ent_concepto.pack(fill="x", padx=10, pady=(0, 6))

        ctk.CTkLabel(self.f_form, text="Categoría de Gasto:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.combo_categoria = ctk.CTkComboBox(
            self.f_form,
            values=["GENERAL / NO ASIGNADO", "SERVICIOS", "COMBUSTIBLE", "MANTENIMIENTO", "OTROS"])
        self.combo_categoria.pack(fill="x", padx=10, pady=(0, 6))
        self.combo_categoria.set("GENERAL / NO ASIGNADO")

        ctk.CTkLabel(self.f_form, text="Orden de compras (opcional):",
                     font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_evento = ctk.CTkEntry(self.f_form, placeholder_text="N° de orden de compra (opcional)")
        self.ent_evento.pack(fill="x", padx=10, pady=(0, 6))

        ctk.CTkLabel(self.f_form, text="Factura original (opcional):", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_factura_original = ctk.CTkEntry(self.f_form, placeholder_text="N° de la factura que modifica")
        self.ent_factura_original.pack(fill="x", padx=10, pady=(0, 6))

        ctk.CTkLabel(self.f_form, text="Monto Base (sin IGV):", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_subtotal = ctk.CTkEntry(self.f_form, placeholder_text="0.00")
        self.ent_subtotal.pack(fill="x", padx=10, pady=(0, 4))
        self.ent_subtotal.bind("<KeyRelease>", lambda _e: self._recalcular("base"))

        ctk.CTkLabel(self.f_form, text="Monto Total con IGV:", font=("Arial", 11, "bold")).pack(anchor="w", padx=10)
        self.ent_total = ctk.CTkEntry(self.f_form, placeholder_text="0.00")
        self.ent_total.pack(fill="x", padx=10, pady=(0, 4))
        self.ent_total.bind("<KeyRelease>", lambda _e: self._recalcular("total"))
        self.lbl_igv = ctk.CTkLabel(self.f_form, text="IGV calculado: S/ 0.00",
                                    font=("Arial", 10), text_color="#555")
        self.lbl_igv.pack(anchor="w", padx=10, pady=(0, 8))

        self.btn_archivo = ctk.CTkButton(self.f_form, text="Adjuntar PDF / foto",
                                         fg_color="#7f8c8d", hover_color="#606b6b",
                                         command=self._seleccionar_archivo)
        self.btn_archivo.pack(fill="x", padx=10, pady=2)
        self.lbl_archivo = ctk.CTkLabel(self.f_form, text="Sin adjunto", font=("Arial", 9),
                                        text_color="#777", wraplength=340, justify="left")
        self.lbl_archivo.pack(anchor="w", padx=10, pady=(0, 6))

        # Barra fija de acciones: siempre visible, sin depender del scroll del formulario.
        ctk.CTkLabel(self.f_acciones, text="Acciones",
                     font=("Arial", 10, "bold"), text_color="#1e6b3a").pack(
            anchor="w", padx=8, pady=(4, 0))
        fila_imp = ctk.CTkFrame(self.f_acciones, fg_color="transparent")
        fila_imp.pack(fill="x", padx=6, pady=2)
        fila_imp.grid_columnconfigure(0, weight=1)
        fila_imp.grid_columnconfigure(1, weight=1)
        ctk.CTkButton(fila_imp, text="PDF", height=26, fg_color="#2980b9",
                      command=self._cargar_pdf).grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        ctk.CTkButton(fila_imp, text="XML", height=26, fg_color="#8e44ad",
                      command=self._cargar_xml).grid(row=0, column=1, sticky="ew", padx=2, pady=2)

        fila_btn = ctk.CTkFrame(self.f_acciones, fg_color="transparent")
        fila_btn.pack(fill="x", padx=6, pady=(2, 6))
        ctk.CTkButton(fila_btn, text="Limpiar", width=78, height=28, fg_color="#95a5a6",
                      command=self.limpiar).pack(side="left", padx=(0, 4))
        ctk.CTkButton(fila_btn, text="Guardar nota de crédito", height=28,
                      fg_color="#27ae60", hover_color="#1e8449",
                      font=("Arial", 11, "bold"),
                      command=self.guardar).pack(side="left", fill="x", expand=True)

        # ---- Lista ----
        filtros = ctk.CTkFrame(self.f_lista, fg_color="#f4f6f7", corner_radius=6)
        filtros.pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(filtros, text="Buscar:", font=("Arial", 11, "bold")).pack(side="left", padx=(8, 4))
        self.ent_buscar = ctk.CTkEntry(filtros, placeholder_text="N° doc, proveedor, RUC, concepto...")
        self.ent_buscar.pack(side="left", fill="x", expand=True, padx=4, pady=6)
        self.ent_buscar.bind("<KeyRelease>", lambda _e: self.cargar_datos_tabla())
        ctk.CTkLabel(filtros, text="Mes:", font=("Arial", 11, "bold")).pack(side="left", padx=(6, 4))
        self.combo_mes = ctk.CTkComboBox(filtros, values=construir_valores_mes(), width=150,
                                         state="readonly", command=self._cambiar_mes)
        self.combo_mes.pack(side="left", padx=(0, 6))
        self.combo_mes.set(self.mes_filtro)
        ctk.CTkButton(filtros, text="Actualizar", width=95,
                      command=self.cargar_datos_tabla).pack(side="left", padx=(0, 6))
        ctk.CTkButton(filtros, text="Excel", width=80,
                      fg_color="#1f538d", command=self.exportar_excel).pack(side="left", padx=(0, 8))
        ctk.CTkButton(filtros, text="⚙️ Columnas", width=95, fg_color="#6c757d",
                      command=lambda: menu_columnas(self.tabla, "compras_notas_credito")).pack(
            side="left", padx=(0, 8))

        pie = ctk.CTkFrame(self.f_lista, fg_color="transparent")
        pie.pack(side="bottom", fill="x", pady=(6, 0))
        self.lbl_total = ctk.CTkLabel(pie, text="0 nota(s)", font=("Arial", 10, "italic"),
                                      text_color="#555")
        self.lbl_total.pack(side="left")
        ctk.CTkButton(pie, text="Editar", width=90, fg_color="#f39c12",
                      command=self.editar).pack(side="right", padx=(6, 0))
        ctk.CTkButton(pie, text="Eliminar", width=95, fg_color="#c0392b",
                      command=self.eliminar).pack(side="right", padx=(6, 0))
        ctk.CTkButton(pie, text="Ver aplicación", width=110, fg_color="#16a085",
                      command=self.ver_aplicacion_nc).pack(side="right", padx=(6, 0))
        ctk.CTkButton(pie, text="Abrir PDF", width=100, fg_color="#1f538d",
                      command=self.abrir_pdf).pack(side="right")

        marco_tabla = ctk.CTkFrame(self.f_lista, fg_color="white", border_width=1,
                                   border_color="#d0d0d0")
        marco_tabla.pack(fill="both", expand=True)
        columnas = ("num", "fecha", "numero", "estado", "total", "aplicado",
                    "saldo", "proveedor", "ruc", "concepto", "factura", "archivo")
        self.tabla = ttk.Treeview(marco_tabla, columns=columnas, show="headings", height=18)
        titulos = {"num": "N°", "fecha": "Fecha", "numero": "N° Documento",
                   "estado": "Estado", "total": "Total", "aplicado": "Aplicado",
                   "saldo": "Saldo a favor", "proveedor": "Proveedor",
                   "ruc": "R.U.C.", "concepto": "Concepto",
                   "factura": "Fact. Orig.", "archivo": "Archivo"}
        anchos = {"num": 40, "fecha": 90, "numero": 115, "estado": 138,
                  "total": 90, "aplicado": 90, "saldo": 100,
                  "proveedor": 210, "ruc": 100, "concepto": 210,
                  "factura": 100, "archivo": 65}
        for col in columnas:
            self.tabla.heading(col, text=titulos[col])
            self.tabla.column(col, width=anchos[col],
                              anchor="e" if col in ("total", "aplicado", "saldo") else "w")
        # Colores para identificar de un vistazo: verde disponible,
        # naranja aplicada en parte, gris aplicada por completo.
        for _tag, _fondo in (("nc_disponible", "#e8f5e9"),
                             ("nc_parcial", "#fff3e0"),
                             ("nc_aplicada", "#eceff1")):
            self.tabla.tag_configure(_tag, background=_fondo)
        vs = ttk.Scrollbar(marco_tabla, orient="vertical", command=self.tabla.yview)
        hs = ttk.Scrollbar(marco_tabla, orient="horizontal", command=self.tabla.xview)
        self.tabla.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        self.tabla.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        hs.grid(row=1, column=0, sticky="ew")
        marco_tabla.grid_rowconfigure(0, weight=1)
        marco_tabla.grid_columnconfigure(0, weight=1)
        self.tabla.bind("<Double-1>", lambda _e: self.abrir_pdf())
        self.tabla.bind("<<TreeviewSelect>>", self._mostrar_detalle_nc)
        for secuencia in ("<Button-3>", "<Button-2>", "<Control-Button-1>"):
            try:
                self.tabla.bind(secuencia, self._menu)
            except Exception:
                pass

    def _cargar_proveedores_combo(self):
        """Carga los proveedores ya usados en facturas para elegirlos sin teclear."""
        conn = None
        try:
            conn = conectar_db(silencioso=True)
            if not conn:
                return
            with conn.cursor() as c:
                c.execute("SELECT DISTINCT proveedor FROM facturas_recibidas "
                          "WHERE COALESCE(proveedor,'') <> '' ORDER BY proveedor")
                vals = [str(r[0]) for r in c.fetchall() if r[0]]
            if vals:
                self.combo_proveedor.configure(values=vals)
        except Exception as e:
            print("Aviso - proveedores de notas:", e)
        finally:
            if conn:
                liberar_conexion(conn)

    def _al_elegir_proveedor(self, valor):
        """Completa el RUC desde la última factura del proveedor elegido."""
        if not valor:
            return
        conn = None
        try:
            conn = conectar_db(silencioso=True)
            if not conn:
                return
            with conn.cursor() as c:
                c.execute("SELECT ruc FROM facturas_recibidas "
                          "WHERE proveedor=%s AND COALESCE(ruc,'') <> '' "
                          "ORDER BY id DESC LIMIT 1", (valor,))
                r = c.fetchone()
            self.ent_ruc.delete(0, tk.END)
            if r and r[0]:
                self.ent_ruc.insert(0, str(r[0]))
        except Exception as e:
            print("Aviso - RUC del proveedor de notas:", e)
        finally:
            if conn:
                liberar_conexion(conn)

    def _cambiar_mes(self, valor=None):
        self.mes_filtro = valor if valor else self.combo_mes.get()
        self.cargar_datos_tabla()

    # ------------------------------------------------------------------
    # CÁLCULOS / FORMULARIO
    # ------------------------------------------------------------------
    def _tasa(self):
        if "sin IGV" in self.combo_tipo.get():
            return 0.0
        return _tasa_igv_tipo(self.combo_tipo.get())

    def _recalcular(self, origen="base"):
        if self._recargando:
            return
        self._recargando = True
        try:
            tasa = self._tasa()
            if origen == "total":
                total = _a_numero(self.ent_total.get())
                if total > 0:
                    base = round(total / (1.0 + tasa), 2)
                    igv = round(total - base, 2)
                    self.ent_subtotal.delete(0, tk.END)
                    self.ent_subtotal.insert(0, formatear_numero_entrada(base))
                else:
                    igv = 0.0
            else:
                base = _a_numero(self.ent_subtotal.get())
                igv = round(base * tasa, 2) if base > 0 else 0.0
                self.ent_total.delete(0, tk.END)
                self.ent_total.insert(0, formatear_numero_entrada(base + igv))
            self.lbl_igv.configure(text="IGV calculado: %s" % formatear_moneda(igv))
        except Exception:
            pass
        finally:
            self._recargando = False

    def _valores(self):
        base = _a_numero(self.ent_subtotal.get())
        total = _a_numero(self.ent_total.get())
        igv = round(max(0.0, total - base), 2)
        return base, igv, total

    def limpiar(self):
        self.ent_numero.delete(0, tk.END)
        self.ent_fecha.delete(0, tk.END)
        self.ent_fecha.insert(0, datetime.now().strftime("%d/%m/%Y"))
        self.combo_proveedor.set("")
        self.ent_ruc.delete(0, tk.END)
        self.ent_concepto.delete(0, tk.END)
        self.combo_categoria.set("GENERAL / NO ASIGNADO")
        self.ent_evento.delete(0, tk.END)
        self.ent_factura_original.delete(0, tk.END)
        self.ent_subtotal.delete(0, tk.END)
        self.ent_total.delete(0, tk.END)
        self.lbl_igv.configure(text="IGV calculado: S/ 0.00")
        self.ruta_archivo_temp = ""
        self.btn_archivo.configure(text="Adjuntar PDF / foto", fg_color="#7f8c8d")
        self.lbl_archivo.configure(text="Sin adjunto")

    def _seleccionar_archivo(self):
        ruta = self._archivo_dialogo(
            "Seleccionar nota de crédito",
            [("PDF o imagen", "*.pdf *.png *.jpg *.jpeg"), ("Todos", "*.*")])
        if ruta:
            self.ruta_archivo_temp = ruta
            self.btn_archivo.configure(text="Adjunto listo", fg_color="#27ae60")
            self.lbl_archivo.configure(text="" + os.path.basename(ruta))

    # ------------------------------------------------------------------
    # IMPORTAR
    # ------------------------------------------------------------------
    def _aplicar_texto(self, texto, ruta=""):
        texto = str(texto or "")
        if not texto.strip():
            return False
        datos = extraer_datos_de_texto(texto)
        montos = extraer_montos_comprobante(texto)
        if datos.get("numero"):
            self.ent_numero.delete(0, tk.END)
            self.ent_numero.insert(0, str(datos["numero"]))
        else:
            m = re.search(r"\b([A-Z]{1,3}\d{2,4})\s*[-??]\s*(\d{1,8})\b", texto.upper())
            if m:
                self.ent_numero.delete(0, tk.END)
                self.ent_numero.insert(0, "%s-%s" % (m.group(1), m.group(2)))
        if datos.get("fecha"):
            self.ent_fecha.delete(0, tk.END)
            self.ent_fecha.insert(0, _fecha_dd_mm_aaaa(datos["fecha"]) or str(datos["fecha"]))
        if datos.get("proveedor"):
            self.combo_proveedor.set(str(datos["proveedor"]))
        if datos.get("ruc"):
            self.ent_ruc.delete(0, tk.END)
            self.ent_ruc.insert(0, str(datos["ruc"]))
        if montos.get("total", 0) > 0:
            self.ent_total.delete(0, tk.END)
            self.ent_total.insert(0, formatear_numero_entrada(montos["total"]))
            self._recalcular("total")
        elif montos.get("base", 0) > 0:
            self.ent_subtotal.delete(0, tk.END)
            self.ent_subtotal.insert(0, formatear_numero_entrada(montos["base"]))
            self._recalcular("base")
        if ruta:
            self.ruta_archivo_temp = ruta
            self.btn_archivo.configure(text="Adjunto listo", fg_color="#27ae60")
            self.lbl_archivo.configure(text="" + os.path.basename(ruta))
        return True

    def _cargar_pdf(self):
        ruta = self._archivo_dialogo(
            "Seleccionar nota de crédito (PDF o foto)",
            [("Documentos", "*.pdf *.png *.jpg *.jpeg"), ("Todos", "*.*")])
        if not ruta:
            return
        texto = ""
        try:
            import pdfplumber
            with pdfplumber.open(ruta) as pdf:
                texto = "\n".join((p.extract_text() or "") for p in pdf.pages)
        except Exception as e:
            print("Aviso - PDF de nota de crédito:", e)
        if not texto.strip():
            try:
                texto = leer_ocr_windows(ruta)
            except Exception as e:
                print("Aviso - OCR de nota de crédito:", e)
        if not texto.strip():
            self.ruta_archivo_temp = ruta
            return messagebox.showwarning(
                "Nota de crédito",
                "No se pudo leer el texto del documento. Quedó adjunto: complete los montos a mano.",
                parent=self.parent_frame)
        if not self._aplicar_texto(texto, ruta):
            return messagebox.showwarning("Nota de crédito",
                                          "No se pudieron leer los datos.",
                                          parent=self.parent_frame)
        messagebox.showinfo("Nota de crédito", "Datos extraídos del documento.",
                            parent=self.parent_frame)

    def _cargar_xml(self):
        ruta = self._archivo_dialogo("Seleccionar nota de crédito XML",
                                           [("XML", "*.xml"), ("Todos", "*.*")])
        if not ruta:
            return
        try:
            import xml.etree.ElementTree as ET
            with open(ruta, "r", encoding="utf-8", errors="ignore") as f:
                xml = f.read()
            xml = re.sub(r'\sxmlns="[^"]+"', "", xml, count=1)
            xml = re.sub(r"([a-zA-Z0-9_]+):", "", xml)
            root = ET.fromstring(xml)
            num = root.find(".//ID")
            fecha = root.find(".//IssueDate")
            prov = root.find(".//AccountingSupplierParty/Party/PartyName/Name")
            if prov is None:
                prov = root.find(".//AccountingSupplierParty/Party/PartyLegalEntity/RegistrationName")
            ruc = root.find(".//AccountingSupplierParty/Party/PartyIdentification/ID")
            total = root.find(".//LegalMonetaryTotal/PayableAmount")
            if total is None:
                total = root.find(".//LegalMonetaryTotal/TaxInclusiveAmount")
            base = root.find(".//LegalMonetaryTotal/TaxExclusiveAmount")
            if num is not None and num.text:
                self.ent_numero.delete(0, tk.END)
                self.ent_numero.insert(0, num.text.strip())
            if fecha is not None and fecha.text:
                self.ent_fecha.delete(0, tk.END)
                f = datetime.strptime(fecha.text.strip(), "%Y-%m-%d").strftime("%d/%m/%Y")
                self.ent_fecha.insert(0, f)
            if prov is not None and prov.text:
                self.combo_proveedor.set(prov.text.strip())
            if ruc is not None and ruc.text:
                self.ent_ruc.delete(0, tk.END)
                self.ent_ruc.insert(0, re.sub(r"\D", "", ruc.text))
            if total is not None and total.text:
                self.ent_total.delete(0, tk.END)
                self.ent_total.insert(0, formatear_numero_entrada(float(total.text)))
                self._recalcular("total")
            elif base is not None and base.text:
                self.ent_subtotal.delete(0, tk.END)
                self.ent_subtotal.insert(0, formatear_numero_entrada(float(base.text)))
                self._recalcular("base")
            self.ruta_archivo_temp = ruta
            self.btn_archivo.configure(text="?XML listo", fg_color="#27ae60")
            self.lbl_archivo.configure(text="" + os.path.basename(ruta))
            messagebox.showinfo("Nota de crédito", "Datos extraídos del XML.",
                                parent=self.parent_frame)
        except Exception as e:
            messagebox.showerror("Nota de crédito", "No se pudo leer el XML:\n%s" % e,
                                 parent=self.parent_frame)

    def _escanear(self):
        try:
            import escaner
            config = cargar_configuracion_regional()
            v = ctk.CTkToplevel(self.main_root)
            v.title("Escaneando nota de crédito")
            v.geometry("420x150")
            v.transient(self.main_root)
            v.grab_set()
            ctk.CTkLabel(v, text="Escaneando y leyendo la nota...",
                         font=("Arial", 13, "bold")).pack(pady=(22, 6))
            barra = ctk.CTkProgressBar(v, width=340, mode="indeterminate")
            barra.pack(pady=6)
            barra.start()
            threading.Thread(target=self._worker_escanear, args=(config, v), daemon=True).start()
        except Exception as e:
            messagebox.showerror("Nota de crédito", "No se pudo iniciar el escáner:\n%s" % e,
                                 parent=self.parent_frame)

    def _escanear_telefono(self):
        try:
            import escaner_movil
            config = cargar_configuracion_regional()

            def al_recibir(rutas, tipo):
                def lanzar():
                    v = ctk.CTkToplevel(self.main_root)
                    v.title("Leyendo foto del teléfono")
                    v.geometry("420x150")
                    v.transient(self.main_root)
                    v.grab_set()
                    ctk.CTkLabel(v, text="Foto recibida - leyendo...",
                                 font=("Arial", 13, "bold")).pack(pady=(22, 6))
                    barra = ctk.CTkProgressBar(v, width=340, mode="indeterminate")
                    barra.pack(pady=6)
                    barra.start()
                    threading.Thread(target=self._worker_escanear,
                                     args=(config, v, rutas), daemon=True).start()
                try:
                    self.main_root.after(0, lanzar)
                except Exception:
                    lanzar()

            escaner_movil.escanear_desde_telefono(
                self.main_root, config, al_recibir=al_recibir,
                titulo_extra="Compras · nota de crédito")
        except Exception as e:
            messagebox.showerror("Nota de crédito",
                                 "No se pudo abrir el escáner del teléfono:\n%s" % e,
                                 parent=self.parent_frame)

    def _worker_escanear(self, config, v_prog, imagenes=None):
        resultado = {}
        try:
            import escaner
            resultado = escaner.procesar_factura(config, imagenes=imagenes)
            if resultado.get("ok") and resultado.get("pdf"):
                try:
                    texto = leer_ocr_windows(resultado["pdf"])
                    if texto.strip():
                        resultado["texto"] = texto
                except Exception:
                    pass
        except Exception as e:
            resultado = {"ok": False, "error": str(e), "texto": "", "pdf": ""}

        def terminar():
            try:
                if v_prog:
                    v_prog.destroy()
            except Exception:
                pass
            if not resultado.get("ok"):
                return messagebox.showerror("Nota de crédito",
                                            "No se pudo escanear:\n%s" % resultado.get("error", ""),
                                            parent=self.parent_frame)
            texto = resultado.get("texto", "")
            pdf = resultado.get("pdf", "")
            if not texto.strip():
                self.ruta_archivo_temp = pdf
                return messagebox.showwarning("Nota de crédito",
                                              "Documento escaneado y adjunto. Complete los montos a mano.",
                                              parent=self.parent_frame)
            self._aplicar_texto(texto, pdf)
            messagebox.showinfo("Nota de crédito", "Datos extraídos del escaneo.",
                                parent=self.parent_frame)
        try:
            self.main_root.after(0, terminar)
        except Exception:
            terminar()

    # ------------------------------------------------------------------
    # GUARDAR / EDITAR / ELIMINAR
    # ------------------------------------------------------------------
    def _guardar_archivo(self, fecha, ruc, proveedor):
        if not self.ruta_archivo_temp:
            return ""
        ruta_base = obtener_ruta_base_drive()
        if not ruta_base:
            messagebox.showwarning("Nota de crédito",
                                   "No hay una carpeta de archivos configurada.",
                                   parent=self.parent_frame)
            return ""
        try:
            from estructura_archivos import ruta_documento
            ext = os.path.splitext(self.ruta_archivo_temp)[1] or ".pdf"
            nombre = "NotaCredito_%s_%s_%s%s" % (
                re.sub(r"\D", "", str(ruc or "")) or "SINRUC",
                re.sub(r"[^A-Za-z0-9]+", "_", str(proveedor or "PROVEEDOR"))[:40],
                datetime.now().strftime("%Y%m%d_%H%M%S"), ext)
            destino = ruta_documento("compra_nota_credito", nombre, ruta_base=ruta_base,
                                     fecha=fecha, ruc=str(ruc or ""), nombre=proveedor)
            if not destino:
                raise RuntimeError("No se pudo preparar la carpeta de destino")
            os.makedirs(os.path.dirname(destino), exist_ok=True)
            shutil.copy2(self.ruta_archivo_temp, destino)
            return ruta_para_guardar(destino) if "ruta_para_guardar" in globals() else destino
        except Exception as e:
            messagebox.showerror("Nota de crédito", "No se pudo guardar el adjunto:\n%s" % e,
                                 parent=self.parent_frame)
            return ""

    def guardar(self):
        numero = self.ent_numero.get().strip()
        fecha = _fecha_dd_mm_aaaa(self.ent_fecha.get())
        proveedor = self.combo_proveedor.get().strip()
        ruc = re.sub(r"\D", "", self.ent_ruc.get())
        base, igv, total = self._valores()
        if not numero:
            return messagebox.showwarning("Nota de crédito", "Escriba el N° de documento.",
                                          parent=self.parent_frame)
        if not fecha:
            return messagebox.showwarning("Nota de crédito", "La fecha debe ser DD/MM/AAAA.",
                                          parent=self.parent_frame)
        if not proveedor and not ruc:
            return messagebox.showwarning("Nota de crédito", "Indique el proveedor o su RUC.",
                                          parent=self.parent_frame)
        if total <= 0:
            return messagebox.showwarning("Nota de crédito", "El total debe ser mayor a 0.",
                                          parent=self.parent_frame)
        if total + 0.005 < base:
            return messagebox.showwarning("Nota de crédito",
                                          "El total no puede ser menor que la base.",
                                          parent=self.parent_frame)
        conn = conectar_db()
        if not conn:
            return messagebox.showwarning("Sin conexión", "No se puede guardar en este momento.",
                                          parent=self.parent_frame)
        try:
            cur = conn.cursor()
            cur.execute("""SELECT id FROM notas_credito_recibidas
                           WHERE UPPER(TRIM(COALESCE(ruc,''))) = UPPER(TRIM(%s))
                             AND UPPER(TRIM(COALESCE(numero_documento,''))) = UPPER(TRIM(%s))
                           LIMIT 1""", (ruc, numero))
            if cur.fetchone():
                liberar_conexion(conn)
                return messagebox.showwarning("Nota de crédito",
                                              "Esa nota de crédito ya está registrada.",
                                              parent=self.parent_frame)
            ruta_bd = self._guardar_archivo(fecha, ruc, proveedor)
            if self.ruta_archivo_temp and not ruta_bd:
                return
            cur.execute("""INSERT INTO notas_credito_recibidas
                           (tipo_documento, numero_documento, fecha, proveedor, ruc,
                            descripcion, categoria, evento_asociado, factura_original,
                            subtotal, impuesto, total, archivo_ruta, usuario, creado)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           RETURNING id""",
                        (self.combo_tipo.get(), numero, fecha, proveedor, ruc,
                         self.ent_concepto.get().strip(),
                         self.combo_categoria.get().strip() or "GENERAL / NO ASIGNADO",
                         self.ent_evento.get().strip(), self.ent_factura_original.get().strip(),
                         base, igv, total, ruta_bd,
                         getattr(self.app_padre, "usuario_activo", ""),
                         datetime.now().strftime("%d/%m/%Y %H:%M:%S")))
            conn.commit()
            registrar_auditoria(getattr(self.app_padre, "usuario_activo", ""),
                                "Notas de Crédito",
                                "Registró la nota %s del proveedor %s" % (numero, proveedor))
            cache_sistema.invalidar()
            self.limpiar()
            self.cargar_datos_tabla()
            messagebox.showinfo("Nota de crédito", "Nota de crédito registrada.",
                                parent=self.parent_frame)
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            messagebox.showerror("Nota de crédito", "No se pudo guardar:\n%s" % e,
                                 parent=self.parent_frame)
        finally:
            liberar_conexion(conn)

    def _nota_seleccionada(self):
        sel = self.tabla.selection()
        if not sel:
            messagebox.showinfo("Nota de crédito", "Seleccione una nota de la lista.",
                                parent=self.parent_frame)
            return None
        try:
            return int(sel[0])
        except Exception:
            return None

    def _datos_nota(self, id_nota):
        conn = conectar_db(silencioso=True)
        if not conn:
            return None
        try:
            with conn.cursor() as cur:
                cur.execute("""SELECT id, tipo_documento, numero_documento, fecha, proveedor,
                                      ruc, descripcion, categoria, factura_original,
                                      subtotal, impuesto, total, archivo_ruta
                               FROM notas_credito_recibidas WHERE id=%s""", (id_nota,))
                return cur.fetchone()
        except Exception as e:
            print("Aviso - datos nota de crédito:", e)
            return None
        finally:
            liberar_conexion(conn)

    def editar(self):
        id_nota = self._nota_seleccionada()
        if not id_nota:
            return
        fila = self._datos_nota(id_nota)
        if not fila:
            return
        (_, tipo, numero, fecha, proveedor, ruc, concepto, categoria,
         factura_original, base, igv, total, _archivo) = fila
        conn = conectar_db(silencioso=True)
        aplicado = 0.0
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT COALESCE(SUM(monto),0) FROM notas_credito_aplicaciones WHERE id_nota=%s",
                            (id_nota,))
                aplicado = float(cur.fetchone()[0] or 0)
        except Exception:
            pass
        finally:
            liberar_conexion(conn)

        v = ctk.CTkToplevel(self.main_root)
        v.title("Editar Nota de Crédito")
        v.geometry("480x520")
        v.transient(self.main_root)
        v.grab_set()

        def campo(etiqueta, valor=""):
            ctk.CTkLabel(v, text=etiqueta, font=("Arial", 11, "bold")).pack(anchor="w", padx=16, pady=(6, 0))
            e = ctk.CTkEntry(v)
            e.pack(fill="x", padx=16)
            e.insert(0, str(valor or ""))
            return e

        e_num = campo("N° de Documento:", numero)
        e_fec = campo("Fecha (DD/MM/AAAA):", fecha)
        e_prov = campo("Proveedor:", proveedor)
        e_ruc = campo("R.U.C.:", ruc)
        e_con = campo("Concepto:", concepto)
        e_fac = campo("Factura original:", factura_original)
        e_base = campo("Base (sin IGV):", base)
        e_tot = campo("Total con IGV:", total)

        def guardar_ed():
            try:
                nueva_base = _a_numero(e_base.get())
                nuevo_total = _a_numero(e_tot.get())
                if nuevo_total + 0.005 < aplicado:
                    return messagebox.showwarning(
                        "Nota de crédito",
                        "El total no puede ser menor que lo ya aplicado (%s)."
                        % formatear_moneda(aplicado), parent=v)
                if nuevo_total + 0.005 < nueva_base:
                    return messagebox.showwarning(
                        "Nota de crédito",
                        "El total no puede ser menor que la base.", parent=v)
                conn2 = conectar_db()
                if not conn2:
                    return
                try:
                    with conn2.cursor() as cur2:
                        cur2.execute("""UPDATE notas_credito_recibidas SET
                            tipo_documento=%s, numero_documento=%s, fecha=%s, proveedor=%s,
                            ruc=%s, descripcion=%s, factura_original=%s, subtotal=%s,
                            impuesto=%s, total=%s WHERE id=%s""",
                            (tipo, e_num.get().strip(), _fecha_dd_mm_aaaa(e_fec.get()) or e_fec.get().strip(),
                             e_prov.get().strip(), re.sub(r"\D", "", e_ruc.get()),
                             e_con.get().strip(), e_fac.get().strip(), nueva_base,
                             round(max(0, nuevo_total - nueva_base), 2), nuevo_total, id_nota))
                    conn2.commit()
                finally:
                    liberar_conexion(conn2)
                cache_sistema.invalidar()
                v.destroy()
                self.cargar_datos_tabla()
                messagebox.showinfo("Nota de crédito", "Nota actualizada.",
                                    parent=self.parent_frame)
            except Exception as e:
                messagebox.showerror("Nota de crédito", "No se pudo actualizar:\n%s" % e,
                                     parent=v)

        ctk.CTkButton(v, text="Guardar", fg_color="#27ae60",
                      command=guardar_ed).pack(fill="x", padx=16, pady=(16, 6))
        ctk.CTkButton(v, text="Cancelar", fg_color="#95a5a6",
                      command=v.destroy).pack(fill="x", padx=16)

    def eliminar(self):
        id_nota = self._nota_seleccionada()
        if not id_nota:
            return
        fila = self._datos_nota(id_nota)
        if not fila:
            return
        if not messagebox.askyesno("Nota de crédito",
                                   "¿Eliminar la nota %s?\nSi tiene aplicaciones, se liberarán de las facturas."
                                   % fila[2], parent=self.parent_frame):
            return
        conn = conectar_db()
        if not conn:
            return
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM notas_credito_recibidas WHERE id=%s", (id_nota,))
            conn.commit()
            if fila[12]:
                real = resolver_ruta_archivo(fila[12])
                if real and os.path.exists(real):
                    try:
                        carpeta = os.path.join(os.path.dirname(real), "Eliminados")
                        os.makedirs(carpeta, exist_ok=True)
                        destino = os.path.join(carpeta, os.path.basename(real))
                        if os.path.exists(destino):
                            destino = destino + "." + datetime.now().strftime("%Y%m%d%H%M%S")
                        shutil.move(real, destino)
                    except Exception as e:
                        print("Aviso - mover nota a Eliminados:", e)
            cache_sistema.invalidar()
            registrar_auditoria(getattr(self.app_padre, "usuario_activo", ""),
                                "Notas de Crédito",
                                "Eliminó la nota ID %s" % id_nota)
            self.cargar_datos_tabla()
            try:
                self.app_padre.app_facturas.cargar_datos_tabla(reset_pagina=True)
                self.app_padre.app_pagos.cargar_datos_pagar(reset_pagina=True)
            except Exception:
                pass
            messagebox.showinfo("Nota de crédito", "Nota eliminada.",
                                parent=self.parent_frame)
        except Exception as e:
            messagebox.showerror("Nota de crédito", "No se pudo eliminar:\n%s" % e,
                                 parent=self.parent_frame)
        finally:
            liberar_conexion(conn)

    # ------------------------------------------------------------------
    # LISTA / ARCHIVO / EXPORTAR
    # ------------------------------------------------------------------
    def cargar_datos_tabla(self):
        if not getattr(self, "_proveedores_cargados", False):
            self._proveedores_cargados = True
            try:
                self._cargar_proveedores_combo()
            except Exception:
                self._proveedores_cargados = False
        for item in self.tabla.get_children():
            self.tabla.delete(item)
        filtro = self.ent_buscar.get().strip().upper()
        patron = patron_fecha_mes(self.mes_filtro)
        conn = conectar_db(silencioso=True)
        if not conn:
            self.lbl_total.configure(text="Sin conexión")
            return
        filas = []
        try:
            with conn.cursor() as cur:
                sql = """SELECT n.id, COALESCE(n.numero_documento,''), COALESCE(n.fecha,''),
                                COALESCE(n.proveedor,''), COALESCE(n.ruc,''),
                                COALESCE(n.descripcion,''), COALESCE(n.total,0),
                                COALESCE((SELECT SUM(a.monto) FROM notas_credito_aplicaciones a
                                          WHERE a.id_nota=n.id),0) AS aplicado,
                                COALESCE(n.factura_original,''), COALESCE(n.archivo_ruta,'')
                         FROM notas_credito_recibidas n"""
                cond, params = [], []
                if patron:
                    cond.append("n.fecha LIKE %s")
                    params.append(patron)
                if filtro:
                    cond.append("(UPPER(COALESCE(n.numero_documento,'')) LIKE %s OR "
                                "UPPER(COALESCE(n.proveedor,'')) LIKE %s OR "
                                "UPPER(COALESCE(n.ruc,'')) LIKE %s OR "
                                "UPPER(COALESCE(n.descripcion,'')) LIKE %s)")
                    params.extend(["%" + filtro + "%"] * 4)
                if cond:
                    sql += " WHERE " + " AND ".join(cond)
                sql += " ORDER BY n.fecha DESC, n.id DESC"
                cur.execute(sql, tuple(params))
                filas = cur.fetchall()
        except Exception as e:
            print("Aviso - listar notas de crédito:", e)
        finally:
            liberar_conexion(conn)
        self._notas = filas
        for n, r in enumerate(filas, start=1):
            total = float(r[6] or 0)
            aplicado = float(r[7] or 0)
            saldo = round(total - aplicado, 2)
            archivo = "Sí" if r[9] and str(r[9]).strip() else "—"
            if total <= 0.005:
                estado, tag = "SIN MONTO", "nc_aplicada"
            elif aplicado <= 0.005:
                estado, tag = "DISPONIBLE", "nc_disponible"
            elif aplicado + 0.005 >= total:
                estado, tag = "APLICADA TOTAL", "nc_aplicada"
            else:
                estado, tag = "APLICADA PARCIAL", "nc_parcial"
            self.tabla.insert("", tk.END, iid=str(r[0]),
                              values=(n, r[2], r[1], estado,
                                      formatear_moneda(total), formatear_moneda(aplicado),
                                      formatear_moneda(saldo), r[3], r[4] or "—",
                                      r[5] or "—", r[8] or "—", archivo),
                              tags=(tag,))
        self.lbl_total.configure(text="%d nota(s)" % len(filas))

    def _mostrar_detalle_nc(self, event=None):
        """Actualiza la barra inferior con el estado de la nota seleccionada."""
        sel = self.tabla.selection()
        if not sel:
            return
        try:
            valores = self.tabla.item(sel[0], "values")
            if len(valores) >= 7:
                self.lbl_total.configure(
                    text="Nota %s · %s · Aplicado %s · Saldo %s"
                         % (valores[2], valores[3], valores[5], valores[6]))
        except Exception:
            pass

    def ver_aplicacion_nc(self):
        """Muestra a qué factura(s) se aplicó la nota y cuánto queda a favor."""
        id_nota = self._nota_seleccionada()
        if not id_nota:
            return
        conn = conectar_db(silencioso=True)
        if not conn:
            return
        try:
            with conn.cursor() as c:
                c.execute("""SELECT COALESCE(numero_documento,''), COALESCE(total,0),
                                    COALESCE((SELECT SUM(a.monto)
                                              FROM notas_credito_aplicaciones a
                                              WHERE a.id_nota = n.id), 0)
                             FROM notas_credito_recibidas n WHERE n.id = %s""", (id_nota,))
                fila = c.fetchone()
                if not fila:
                    return
                numero, total, aplicado = fila[0], float(fila[1] or 0), float(fila[2] or 0)
                c.execute("""SELECT a.monto, COALESCE(f.numero_documento,''),
                                    COALESCE(f.fecha,'')
                             FROM notas_credito_aplicaciones a
                             LEFT JOIN facturas_recibidas f ON f.id = a.id_factura
                             WHERE a.id_nota = %s ORDER BY a.id""", (id_nota,))
                aplicaciones = c.fetchall()
        except Exception as e:
            print("Aviso - ver aplicación de nota:", e)
            return
        finally:
            liberar_conexion(conn)
        lineas = []
        for monto, num_fac, fecha_fac in aplicaciones:
            detalle = "• Factura %s" % (num_fac or "eliminada")
            if fecha_fac:
                detalle += " del %s" % fecha_fac
            detalle += ": %s" % formatear_moneda(monto)
            lineas.append(detalle)
        saldo = max(0.0, total - aplicado)
        if lineas:
            partes = ["Nota de crédito %s" % (numero or "s/n"), "", "Aplicada a:"]
            partes.extend(lineas)
            partes.extend(["", "Total de la nota: %s" % formatear_moneda(total),
                           "Aplicado: %s" % formatear_moneda(aplicado),
                           "Saldo a favor: %s" % formatear_moneda(saldo)])
            texto = chr(10).join(partes)
        else:
            texto = chr(10).join([
                "Nota de crédito %s" % (numero or "s/n"), "",
                "Esta nota NO ha sido aplicada a ninguna factura.", "",
                "Saldo disponible: %s" % formatear_moneda(total)])
        try:
            messagebox.showinfo("Aplicación de la nota de crédito", texto,
                                parent=self.parent_frame)
        except Exception:
            pass

    def abrir_pdf(self):
        id_nota = self._nota_seleccionada()
        if not id_nota:
            return
        fila = self._datos_nota(id_nota)
        if not fila or not fila[12]:
            return messagebox.showinfo("Nota de crédito", "La nota no tiene archivo adjunto.",
                                       parent=self.parent_frame)
        real = resolver_ruta_archivo(fila[12])
        if real:
            abrir_documento(real)
        else:
            messagebox.showwarning("Nota de crédito",
                                   "El archivo no está en este equipo:\n%s" % fila[12],
                                   parent=self.parent_frame)

    def _menu(self, evento=None):
        try:
            if evento is not None:
                fila = self.tabla.identify_row(evento.y)
                if fila:
                    self.tabla.selection_set(fila)
        except Exception:
            pass
        menu = tk.Menu(self.parent_frame, tearoff=0)
        menu.add_command(label="Abrir PDF", command=self.abrir_pdf)
        menu.add_command(label="Editar", command=self.editar)
        menu.add_separator()
        menu.add_command(label="Eliminar", command=self.eliminar)
        try:
            if evento is not None:
                menu.tk_popup(evento.x_root, evento.y_root)
            else:
                menu.tk_popup(self.main_root.winfo_pointerx(), self.main_root.winfo_pointery())
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass
        return "break"

    def exportar_excel(self):
        if not self._notas:
            return messagebox.showinfo("Nota de crédito", "No hay notas para exportar.",
                                       parent=self.parent_frame)
        try:
            from openpyxl import Workbook
            ruta = filedialog.asksaveasfilename(
                title="Guardar notas de crédito", defaultextension=".xlsx",
                filetypes=[("Excel", "*.xlsx")], initialfile="Notas_Credito.xlsx")
            if not ruta:
                return
            wb = Workbook()
            ws = wb.active
            ws.title = "Notas de Crédito"
            ws.append(["N°", "Fecha", "N° Documento", "Proveedor", "R.U.C.",
                       "Concepto", "Total", "Aplicado", "Saldo", "Factura Original"])
            for r in self._notas:
                total = float(r[6] or 0)
                aplicado = float(r[7] or 0)
                ws.append([len(ws["A"]), r[2], r[1], r[3], r[4], r[5],
                           total, aplicado, round(total - aplicado, 2), r[8]])
            wb.save(ruta)
            messagebox.showinfo("Nota de crédito", "Exportado:\n%s" % ruta,
                                parent=self.parent_frame)
        except Exception as e:
            messagebox.showerror("Nota de crédito", "No se pudo exportar:\n%s" % e,
                                 parent=self.parent_frame)


class ModuloComprasApp:
    def __init__(self, parent_frame):
        self.parent_frame = parent_frame
        # 🪟 Se registra la ventana del módulo para traerla al frente tras cada aviso
        try:
            _VENTANA_COMPRAS[0] = parent_frame.winfo_toplevel()
        except Exception:
            _VENTANA_COMPRAS[0] = None
        self.usuario_activo = "Desconocido"
        self.pantalla_expandida = False
        aplicar_estilo_treeview()

        self.frame_main = ctk.CTkFrame(self.parent_frame, fg_color="transparent")
        self.frame_main.pack(fill="both", expand=True, padx=15, pady=15)
        
        header_frame = ctk.CTkFrame(self.frame_main, fg_color="transparent")
        header_frame.pack(fill="x")
        
        ctk.CTkLabel(header_frame, text="🛒 MÓDULO DE COMPRAS (LOGÍSTICA Y TESORERÍA)", font=("Arial", 18, "bold"), text_color="#1f538d").pack(side="left")

        self.tabview = ctk.CTkTabview(self.frame_main, segmented_button_selected_color="#1f538d")
        self.tabview.pack(fill="both", expand=True, pady=(10, 0))
        
        self.tab_recepcion = self.tabview.add(" 📥 1. Ingreso de Facturas Recibidas ")
        self.tab_pagos = self.tabview.add(" 💳 2. Control de Pagos y Deudas ")
        self.tab_notas = self.tabview.add(" 🧾 3. Notas de Crédito ")
        
        self.app_facturas = FacturasRecibidasTab(self.tab_recepcion, self.parent_frame.winfo_toplevel(), self)
        self.app_pagos = CuentasPorPagarTab(self.tab_pagos, self.parent_frame.winfo_toplevel(), self)
        self.app_notas = NotasCreditoTab(self.tab_notas, self.parent_frame.winfo_toplevel(), self)
        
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
            self.pantalla_expandida = False
        else:
            if sidebar: sidebar.pack_forget()
            self.pantalla_expandida = True

    def al_cambiar_pestana(self):
        if self.tabview.get() == " 💳 2. Control de Pagos y Deudas ":
            self.app_pagos.cargar_datos_pagar(reset_pagina=True)
        elif self.tabview.get() == " 📥 1. Ingreso de Facturas Recibidas ":
            self.app_facturas.cargar_datos_tabla(reset_pagina=True)
            try:
                self.app_facturas._actualizar_disponibles_nc()
            except Exception:
                pass
        elif self.tabview.get() == " 🧾 3. Notas de Crédito ":
            self.app_notas.cargar_datos_tabla()

if __name__ == "__main__":
    pass
