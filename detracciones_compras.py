"""Depósitos de detracciones de compras al Banco de la Nación.

Un depósito (constancia) puede cubrir varias facturas. El dinero sale de una
cuenta bancaria de la empresa y se registra UN solo egreso en Banco.
"""

import os
import re
import math
import shutil
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import customtkinter as ctk
from datetime import datetime, date, timedelta

from conexion import conectar_db, liberar_conexion, registrar_auditoria
from app_paths import ruta_drive_configurada
try:
    from bancos import cargar_bancos, etiqueta_banco
except Exception:
    try:
        from config_nube import cargar_bancos
    except Exception:
        def cargar_bancos():
            return []

    def etiqueta_banco(cuenta):
        if isinstance(cuenta, dict):
            return " - ".join(str(x) for x in (cuenta.get("banco"), cuenta.get("cuenta")) if x).strip(" -")
        return str(cuenta or "")


# =========================================================
# Utilidades
# =========================================================
def _parse_fecha(valor):
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    texto = str(valor or "").strip()
    if not texto:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(texto, fmt).date()
        except ValueError:
            pass
    return None


def _fmt_fecha(valor):
    fec = _parse_fecha(valor)
    return fec.strftime("%d/%m/%Y") if fec else str(valor or "")


def _periodo(fecha):
    fec = _parse_fecha(fecha)
    return fec.strftime("%m/%Y") if fec else ""


def _periodo_legible(periodo):
    try:
        mes, anio = str(periodo).split("/")
        nombres = ("", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
                   "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre")
        return f"{nombres[int(mes)]} {anio}"
    except Exception:
        return str(periodo)


def redondear_detraccion(monto):
    """Redondeo del depósito SPOT: < 0.50 baja; >= 0.50 sube al sol.

    Ejemplos: 120.00→120, 102.48→102, 102.50→103, 124.90→125.
    """
    try:
        valor = float(monto or 0)
    except Exception:
        return 0.0
    if valor <= 0:
        return 0.0
    return float(math.floor(valor + 0.5))


def _a_numero(valor):
    texto = str(valor or "").strip().replace("S/", "").replace(" ", "")
    if not texto:
        return 0.0
    if "," in texto and "." in texto:
        if texto.rfind(",") > texto.rfind("."):
            texto = texto.replace(".", "").replace(",", ".")
        else:
            texto = texto.replace(",", "")
    else:
        texto = texto.replace(",", ".")
    try:
        return float(texto)
    except ValueError:
        return 0.0


def _easter(year):
    """Algoritmo de Computus (Meeus) para calcular el Domingo de Pascua."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _feriados_fijos_peru(anio):
    """Feriados oficiales de Perú (Ley 31822) + Semana Santa móvil."""
    e = _easter(anio)
    return {
        date(anio, 1, 1): "Año Nuevo",
        e - timedelta(days=3): "Jueves Santo",
        e - timedelta(days=2): "Viernes Santo",
        date(anio, 5, 1): "Día del Trabajo",
        date(anio, 6, 29): "San Pedro y San Pablo",
        date(anio, 7, 28): "Fiestas Patrias",
        date(anio, 7, 29): "Fiestas Patrias",
        date(anio, 8, 30): "Santa Rosa de Lima",
        date(anio, 10, 8): "Combate de Angamos",
        date(anio, 11, 1): "Todos los Santos",
        date(anio, 12, 8): "Inmaculada Concepción",
        date(anio, 12, 25): "Navidad",
    }


def _quinto_dia_habil_siguiente(fecha_factura):
    """5.° día hábil del mes siguiente a la fecha de la factura."""
    fec = _parse_fecha(fecha_factura)
    if not fec:
        return None
    if fec.month == 12:
        anio, mes = fec.year + 1, 1
    else:
        anio, mes = fec.year, fec.month + 1
    dia = date(anio, mes, 1)
    feriados = set()
    try:
        feriados = set(_feriados_fijos_peru(anio) or [])
    except Exception:
        feriados = set()
    contados = 0
    while contados < 5:
        if dia.weekday() < 5 and dia not in feriados:
            contados += 1
            if contados == 5:
                return dia
        dia += timedelta(days=1)
    return dia


def _pagos_de_factura(conn, id_factura):
    try:
        with conn.cursor() as c:
            c.execute("SELECT fecha FROM pagos_comprobantes WHERE id_factura=%s", (id_factura,))
            return [f for f in (_parse_fecha(r[0]) for r in c.fetchall()) if f]
    except Exception:
        return []


def _vencimiento(fecha_factura, pagos):
    """Vence el mismo día del pago al proveedor si fue en el mes de la factura;
    si no, el 5.° día hábil del mes siguiente."""
    fec = _parse_fecha(fecha_factura)
    if not fec:
        return None
    del_mes = [p for p in pagos if p.year == fec.year and p.month == fec.month]
    if del_mes:
        return min(del_mes)
    return _quinto_dia_habil_siguiente(fec)


# =========================================================
# Base de datos
# =========================================================
def crear_tablas(conn):
    with conn.cursor() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS detraccion_pagos (
                id SERIAL PRIMARY KEY,
                fecha VARCHAR(20) NOT NULL,
                monto NUMERIC NOT NULL DEFAULT 0,
                constancia VARCHAR(120) DEFAULT '',
                banco VARCHAR(120) DEFAULT '',
                cuenta VARCHAR(255) DEFAULT '',
                archivo TEXT DEFAULT '',
                observacion TEXT DEFAULT '',
                usuario VARCHAR(120) DEFAULT '',
                creado VARCHAR(30) DEFAULT '',
                id_movimiento INTEGER DEFAULT 0
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS detraccion_pago_detalle (
                id SERIAL PRIMARY KEY,
                id_pago INTEGER NOT NULL,
                id_factura INTEGER NOT NULL,
                monto NUMERIC NOT NULL DEFAULT 0,
                estado VARCHAR(30) DEFAULT '',
                UNIQUE (id_pago, id_factura)
            )
        """)
        c.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS detraccion_pagos_constancia_uq
            ON detraccion_pagos (UPPER(TRIM(constancia)))
            WHERE TRIM(constancia) <> ''
        """)
        # La tabla bancaria ya existe; se asegura la base por si Impuestos se abre
        # antes que Banco en una instalación nueva.
        c.execute("""
            CREATE TABLE IF NOT EXISTS conciliacion_bancaria (
                id SERIAL PRIMARY KEY,
                banco VARCHAR(255),
                cuenta VARCHAR(255),
                fecha VARCHAR(20),
                descripcion TEXT,
                monto NUMERIC,
                tipo VARCHAR(20),
                origen VARCHAR(30),
                estado VARCHAR(20) DEFAULT 'pendiente'
            )
        """)
    conn.commit()


def _abrir_conexion():
    conn = conectar_db(silencioso=True)
    if conn:
        crear_tablas(conn)
    return conn


def pendientes_detraccion():
    """Facturas con detracción aún no aplicada a un depósito."""
    conn = _abrir_conexion()
    if not conn:
        return []
    filas = []
    try:
        with conn.cursor() as c:
            c.execute("""
                SELECT f.id, f.fecha, f.proveedor, f.numero_documento, COALESCE(f.ruc,''),
                       COALESCE(f.det_monto,0), COALESCE(SUM(d.monto),0)
                FROM facturas_recibidas f
                LEFT JOIN detraccion_pago_detalle d ON d.id_factura = f.id
                WHERE COALESCE(f.det_monto,0) > 0.005
                GROUP BY f.id, f.fecha, f.proveedor, f.numero_documento, f.ruc, f.det_monto
                ORDER BY f.fecha ASC, f.id ASC
            """)
            for (idf, fecha, prov, doc, ruc, det, pagado) in c.fetchall():
                det_exacta = float(det or 0)
                det = redondear_detraccion(det_exacta)
                pagado = float(pagado or 0)
                pendiente = round(det - pagado, 2)
                if pendiente <= 0.005:
                    continue
                pagos = _pagos_de_factura(conn, idf)
                vence = _vencimiento(fecha, pagos)
                hoy = date.today()
                if vence is None:
                    estado = "SIN VENCIMIENTO"
                elif hoy > vence:
                    estado = "VENCIDO"
                else:
                    estado = "POR VENCER"
                filas.append({
                    "id": int(idf), "fecha": _fmt_fecha(fecha),
                    "periodo": _periodo(fecha), "proveedor": str(prov or ""),
                    "doc": str(doc or ""), "ruc": str(ruc or ""),
                    "detraccion": round(det, 2),
                    "detraccion_exacta": round(det_exacta, 2),
                    "pagado": round(pagado, 2),
                    "pendiente": pendiente, "vence": vence,
                    "vence_txt": _fmt_fecha(vence), "estado": estado,
                })
    except Exception as e:
        print("[Detracciones] pendientes:", e)
    finally:
        liberar_conexion(conn)
    return filas


def historial_depositos():
    """Depósitos registrados (cabecera + facturas + egreso bancario)."""
    conn = _abrir_conexion()
    filas = []
    if conn:
        try:
            with conn.cursor() as c:
                c.execute("""
                    SELECT p.id, p.fecha, p.monto, p.constancia, p.banco, p.cuenta,
                           p.archivo, p.id_movimiento, COUNT(d.id), COALESCE(SUM(d.monto),0)
                    FROM detraccion_pagos p
                    LEFT JOIN detraccion_pago_detalle d ON d.id_pago = p.id
                    GROUP BY p.id, p.fecha, p.monto, p.constancia, p.banco, p.cuenta,
                             p.archivo, p.id_movimiento
                    ORDER BY p.fecha DESC, p.id DESC
                """)
                for (idp, fecha, monto, constancia, banco, cuenta, archivo,
                     idmov, nfact, aplicado) in c.fetchall():
                    filas.append({
                        "id": int(idp), "fecha": _fmt_fecha(fecha),
                        "monto": float(monto or 0), "constancia": str(constancia or ""),
                        "banco": str(banco or ""), "cuenta": str(cuenta or ""),
                        "archivo": str(archivo or ""), "id_movimiento": int(idmov or 0),
                        "facturas": int(nfact or 0), "aplicado": float(aplicado or 0),
                    })
        except Exception as e:
            print("[Detracciones] historial:", e)
        finally:
            liberar_conexion(conn)
    return filas


def resumen_periodo(periodo):
    """Total, pagado y pendiente de las facturas de ese periodo."""
    conn = _abrir_conexion()
    total = pagado = 0.0
    if conn:
        try:
            with conn.cursor() as c:
                c.execute("""
                    SELECT f.fecha, COALESCE(f.det_monto,0), COALESCE(SUM(d.monto),0)
                    FROM facturas_recibidas f
                    LEFT JOIN detraccion_pago_detalle d ON d.id_factura = f.id
                    WHERE COALESCE(f.det_monto,0) > 0.005
                    GROUP BY f.id, f.fecha, f.det_monto
                """)
                for fecha, det, pag in c.fetchall():
                    if _periodo(fecha) == str(periodo):
                        total += redondear_detraccion(float(det or 0))
                        pagado += float(pag or 0)
        except Exception as e:
            print("[Detracciones] resumen:", e)
        finally:
            liberar_conexion(conn)
    return {"total": round(total, 2), "pagado": round(pagado, 2),
            "pendiente": round(max(0.0, total - pagado), 2)}


# =========================================================
# Lectura del comprobante de depósito (OCR primero, IA después)
# =========================================================
def _fecha_constancia(texto):
    """Fecha de la constancia, corrigiendo confusiones típicas del OCR (8↔0)."""
    texto = str(texto or "")
    for m in re.finditer(r"(?<!\d)(\d{1,2})\s*[/\-]\s*(\d{1,2})\s*[/\-]\s*(\d{2,4})(?!\d)", texto):
        dia, mes, anio = m.group(1), m.group(2), m.group(3)
        variantes = [(dia, mes, anio)]
        # 85/12/2826 -> 05/12/2026; 2826 -> 2026
        variantes.append((dia.replace("8", "0"), mes, anio.replace("8", "0")))
        for d, ms, a in variantes:
            try:
                d_i, m_i, a_i = int(d), int(ms), int(a)
                if a_i < 100:
                    a_i += 2000
                fec = date(a_i, m_i, d_i)
                return fec.strftime("%d/%m/%Y")
            except Exception:
                continue
    return ""


def _monto_constancia(texto):
    """Monto total de una constancia SPOT/BN, sin confundirlo con el Lote.

    En la constancia aparecen números como 25015 (Lote) y 7869106196
    (operación); el importe real está después de «Monto total» y tiene
    decimales (ej. 4976.0).
    """
    texto = str(texto or "")
    etiquetas = (r"MONTO\s+TOTAL", r"IMPORTE\s+TOTAL", r"TOTAL\s+DEP[ÓO]SITO")
    for etiqueta in etiquetas:
        for m in reversed(list(re.finditer(etiqueta, texto, re.IGNORECASE))):
            bloque = texto[m.end():m.end() + 700]
            # El OCR a veces lee el cero decimal como letra O: "4976. O".
            bloque = bloque.replace("O", "0").replace("o", "0")
            # No unir números de líneas distintas (10\n4976 no es 104976).
            bloque = re.sub(r"(?<=\d)[ \t]+(?=\d)", "", bloque)
            bloque = re.sub(r"([.,])[ \t]+(?=\d)", r"\1", bloque)
            candidatos = []
            for nm in re.finditer(
                    r"(?<!\d)(?:\d{1,3}(?:[.,]\d{3})+|\d{1,6})[.,]\d{1,2}(?!\d)",
                    bloque):
                valor = _a_numero(nm.group(0))
                if valor > 0:
                    candidatos.append(valor)
            if candidatos:
                return candidatos[0]
            # Si el OCR perdió los decimales: último número razonable del bloque
            # (el Lote está antes de la etiqueta; aquí ya no debería aparecer).
            numeros = []
            for nm in re.finditer(r"(?<![\d/])(\d{2,7})(?![\d/])", bloque):
                numeros.append(_a_numero(nm.group(1)))
            if numeros:
                return numeros[-1]
    return 0.0


def _guardar_soporte_en_drive(ruta, constancia="", fecha=""):
    """Copia la constancia a la carpeta local sincronizada con Rclone/Drive."""
    ruta = str(ruta or "").strip()
    if not ruta or not os.path.isfile(ruta):
        return ""
    try:
        base = str(ruta_drive_configurada() or "").strip()
    except Exception:
        base = ""
    if not base:
        return ruta
    try:
        destino_dir = os.path.join(base, "constancias_detraccion")
        os.makedirs(destino_dir, exist_ok=True)
        ext = os.path.splitext(ruta)[1] or ".pdf"
        nombre = "Constancia_Detraccion_%s_%s%s" % (
            re.sub(r"[^0-9A-Za-z_-]+", "", str(constancia or "s_n")),
            _parse_fecha(fecha).strftime("%Y%m%d") if _parse_fecha(fecha) else datetime.now().strftime("%Y%m%d"),
            ext)
        destino = os.path.join(destino_dir, nombre)
        if os.path.abspath(ruta) != os.path.abspath(destino):
            shutil.copy2(ruta, destino)
        return destino
    except Exception as e:
        print("[Detracciones] no se pudo copiar el soporte al Drive local:", e)
        return ruta


def _leer_comprobante(ruta):
    datos = {"fecha": "", "monto": 0.0, "constancia": "", "fuente": "", "texto": ""}
    try:
        import modulo_compras as mc
    except Exception as e:
        print("[Detracciones] no se pudo cargar el lector:", e)
        return datos
    texto = ""
    # OCR directo del motor del sistema: en las constancias SPOT lee mejor el
    # N° de operación que el OCR con variantes de Flota.
    try:
        import escaner as _esc
        texto = _esc.texto_de_resultados(_esc.ocr_paginas([ruta])) or ""
    except Exception as e:
        print("[Detracciones] OCR directo:", e)
    if not texto.strip():
        try:
            texto = mc.leer_ocr_windows(ruta) or ""
        except Exception as e:
            print("[Detracciones] OCR:", e)
    datos["texto"] = texto
    if texto.strip():
        try:
            fecha = _fecha_constancia(texto) or mc.extraer_fecha_comprobante(texto) or ""
        except Exception:
            fecha = ""
        # 🌐 En una constancia SPOT el Lote (25015) no es el monto.
        try:
            monto = _monto_constancia(texto)
        except Exception:
            monto = 0.0
        if monto <= 0:
            try:
                monto = float(mc.monto_del_comprobante(texto) or 0)
            except Exception:
                monto = 0.0
        try:
            num = mc.extraer_numero_operacion(texto) or ""
        except Exception:
            num = ""
        if not num:
            m = re.search(r"(?:CONSTANCIA|OPERACI[ÓO]N|DEP[ÓS]ITO|N[°º])\D{0,40}"
                          r"(\d{5,20})", texto, re.IGNORECASE)
            num = m.group(1) if m else ""
        if not monto:
            m = re.search(r"(?:TOTAL|IMPORTE|MONTO|DEP[ÓS]ITO)\D{0,40}"
                          r"(?:S/\.?|SI|S1)?\s*([\d.,]+)", texto, re.IGNORECASE)
            if m:
                monto = _a_numero(m.group(1))
        if fecha or monto > 0 or num:
            datos.update({"fecha": fecha, "monto": monto, "constancia": num,
                          "fuente": "OCR"})
            if fecha and num and monto > 0:
                return datos
    # 🤖 IA de respaldo
    try:
        import ia_gemini
        res = ia_gemini.leer_comprobante_pago(ruta, timeout_ms=15000)
        d = res.get("datos") or {}
        if d:
            fecha = d.get("fecha") or datos["fecha"]
            monto = float(d.get("monto") or datos["monto"] or 0)
            num = d.get("operacion") or datos["constancia"]
            if fecha or monto > 0 or num:
                datos.update({"fecha": fecha, "monto": monto,
                              "constancia": num, "fuente": "IA"})
    except Exception as e:
        print("[Detracciones] IA:", e)
    return datos


# =========================================================
# Ventana
# =========================================================
def abrir_ventana(parent, usuario="", al_guardar=None):
    try:
        parent = parent.winfo_toplevel()
    except Exception:
        pass
    v = ctk.CTkToplevel(parent)
    v.title("Depósitos de detracciones de compras — Banco de la Nación")
    v.geometry("1000x720")
    try:
        v.transient(parent)
        v.grab_set()
        v.lift()
        v.focus_force()
    except Exception:
        pass

    estado = {"soporte": "", "datos": [], "seleccionados": set(), "bancos": []}
    try:
        estado["bancos"] = cargar_bancos() or []
    except Exception:
        estado["bancos"] = []
    etiquetas = [etiqueta_banco(b) for b in estado["bancos"]]

    ctk.CTkLabel(v, text="🏛️ Depósitos de detracciones de compras (Banco de la Nación)",
                 font=("Arial", 15, "bold"), text_color="#1f538d").pack(pady=(12, 4))
    ctk.CTkLabel(v, text="Un depósito puede cubrir varias facturas. Se registrará UN solo egreso bancario.",
                 font=("Arial", 10), text_color="#555555").pack(pady=(0, 8))

    f_cab = ctk.CTkFrame(v, fg_color="#f8f9fa", border_width=1, border_color="#cccccc")
    f_cab.pack(fill="x", padx=14, pady=(0, 8))
    f1 = ctk.CTkFrame(f_cab, fg_color="transparent")
    f1.pack(fill="x", padx=10, pady=(8, 2))
    ctk.CTkLabel(f1, text="Fecha del depósito:", font=("Arial", 10, "bold")).pack(side="left")
    ent_fecha = ctk.CTkEntry(f1, width=110)
    ent_fecha.pack(side="left", padx=(6, 16))
    ent_fecha.insert(0, datetime.now().strftime("%d/%m/%Y"))
    ctk.CTkLabel(f1, text="Monto total del depósito (S/):", font=("Arial", 10, "bold")).pack(side="left")
    ent_monto = ctk.CTkEntry(f1, width=110)
    ent_monto.pack(side="left", padx=(6, 16))
    ctk.CTkLabel(f1, text="N° constancia / operación:", font=("Arial", 10, "bold")).pack(side="left")
    ent_constancia = ctk.CTkEntry(f1, width=150)
    ent_constancia.pack(side="left", padx=(6, 0))

    f2 = ctk.CTkFrame(f_cab, fg_color="transparent")
    f2.pack(fill="x", padx=10, pady=(2, 8))
    ctk.CTkLabel(f2, text="Cuenta bancaria que paga:", font=("Arial", 10, "bold")).pack(side="left")
    cmb_cuenta = ctk.CTkComboBox(f2, values=etiquetas or ["(Sin cuentas configuradas)"],
                                 state="readonly", width=310)
    cmb_cuenta.pack(side="left", padx=(6, 12))
    if etiquetas:
        cmb_cuenta.set(etiquetas[0])
    btn_cargar = ctk.CTkButton(f2, text="📎 Cargar comprobante", width=150, height=28,
                               fg_color="#16a085", hover_color="#11806a",
                               command=lambda: _cargar_archivo())
    btn_cargar.pack(side="left", padx=(0, 6))
    btn_escanear = ctk.CTkButton(f2, text="🖨️ Escanear", width=120, height=28,
                                 fg_color="#8e44ad", hover_color="#71368a",
                                 command=lambda: _escanear())
    btn_escanear.pack(side="left")
    btn_telefono = ctk.CTkButton(f2, text="📱 Teléfono", width=110, height=28,
                                 fg_color="#2980b9", hover_color="#1f618d",
                                 command=lambda: _escanear_telefono())
    btn_telefono.pack(side="left", padx=(6, 0))
    lbl_fuente = ctk.CTkLabel(f_cab, text="Sin comprobante escaneado", font=("Arial", 9),
                              text_color="#777777")
    lbl_fuente.pack(anchor="w", padx=10, pady=(0, 6))

    f_filtro = ctk.CTkFrame(v, fg_color="transparent")
    f_filtro.pack(fill="x", padx=14, pady=(2, 2))
    ctk.CTkLabel(f_filtro, text="Facturas con detracción pendiente — Periodo:",
                 font=("Arial", 11, "bold")).pack(side="left")
    cmb_periodo = ctk.CTkComboBox(f_filtro, values=["Todos"], state="readonly", width=110)
    cmb_periodo.pack(side="left", padx=(8, 12))
    cmb_periodo.set("Todos")
    ctk.CTkLabel(f_filtro, text="Haz clic en ☐ para incluir la factura.",
                 font=("Arial", 9), text_color="#666666").pack(side="left")
    lbl_sel = ctk.CTkLabel(f_filtro, text="Seleccionado: S/ 0.00   ·   Depósito: S/ 0.00   ·   Diferencia: S/ 0.00",
                           font=("Arial", 10, "bold"), text_color="#1f538d")
    lbl_sel.pack(side="right")

    f_tabla = ctk.CTkFrame(v, fg_color="transparent")
    f_tabla.pack(fill="both", expand=True, padx=14, pady=(2, 4))
    cols = ("sel", "fecha", "periodo", "proveedor", "doc", "det", "pagado", "pendiente", "vence", "estado")
    tree = ttk.Treeview(f_tabla, columns=cols, show="headings", height=12)
    for c, t, w in (
        ("sel", "Sel", 38), ("fecha", "Fecha fac.", 82), ("periodo", "Periodo", 62),
        ("proveedor", "Proveedor", 210), ("doc", "Documento", 110),
        ("det", "Detracción", 82), ("pagado", "Pagado", 78),
        ("pendiente", "Pendiente", 82), ("vence", "Vence", 82),
        ("estado", "Estado", 100)):
        tree.heading(c, text=t)
        tree.column(c, width=w, anchor="w" if c in ("proveedor", "doc", "estado") else "center")
    vs = ttk.Scrollbar(f_tabla, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=vs.set)
    tree.pack(side="left", fill="both", expand=True)
    vs.pack(side="right", fill="y")
    tree.tag_configure("vencido", foreground="#c0392b")

    f_obs = ctk.CTkFrame(v, fg_color="transparent")
    f_obs.pack(fill="x", padx=14, pady=(0, 2))
    ctk.CTkLabel(f_obs, text="Observación:", font=("Arial", 10, "bold")).pack(side="left")
    ent_obs = ctk.CTkEntry(f_obs, placeholder_text="Opcional: detalle del depósito, banco, lote...")
    ent_obs.pack(side="left", fill="x", expand=True, padx=(6, 0))

    f_btn = ctk.CTkFrame(v, fg_color="transparent")
    f_btn.pack(fill="x", padx=14, pady=(6, 12))
    ctk.CTkButton(f_btn, text="📋 Historial", height=40, width=110, font=("Arial", 11, "bold"),
                  fg_color="#5d6d7e", hover_color="#4a5967",
                  command=lambda: _ver_historial()).pack(side="left", padx=(0, 8))
    ctk.CTkButton(f_btn, text="💾 Guardar depósito y crear egreso bancario", height=40,
                  font=("Arial", 12, "bold"), fg_color="#27ae60", hover_color="#1e8449",
                  command=lambda: _guardar()).pack(side="left", fill="x", expand=True)
    ctk.CTkButton(f_btn, text="Cancelar", height=40, width=130, fg_color="#7f8c8d",
                  hover_color="#606b6b", command=v.destroy).pack(side="left", padx=(8, 0))

    mapa_bancos = {}
    for b in estado["bancos"]:
        mapa_bancos[etiqueta_banco(b)] = b

    def _recalcular(*_a):
        monto_dep = _a_numero(ent_monto.get())
        suma = sum(r["pendiente"] for r in estado["datos"]
                   if r["id"] in estado["seleccionados"])
        dif = round(monto_dep - suma, 2)
        color = "#c0392b" if dif < -0.01 else ("#27ae60" if abs(dif) <= 0.01 else "#b9770e")
        lbl_sel.configure(
            text=f"Seleccionado: S/ {suma:,.2f}   ·   Depósito: S/ {monto_dep:,.2f}   ·   Diferencia: S/ {dif:,.2f}",
            text_color=color)

    def _refrescar_tabla():
        tree.delete(*tree.get_children())
        filtro = cmb_periodo.get()
        # 🧹 Al cambiar de periodo se limpian las selecciones que quedaron
        #    ocultas de otro mes; así el total mostrado es el que se ve.
        #    Para mezclar meses, use el filtro «Todos».
        ids_validos = {r["id"] for r in estado["datos"]}
        estado["seleccionados"] &= ids_validos
        if filtro and filtro != "Todos":
            ids_filtro = {r["id"] for r in estado["datos"]
                          if r["periodo"] == filtro}
            estado["seleccionados"] &= ids_filtro
        for r in estado["datos"]:
            if filtro and filtro != "Todos" and r["periodo"] != filtro:
                continue
            marca = "☑" if r["id"] in estado["seleccionados"] else "☐"
            tags = ("vencido",) if r["estado"] == "VENCIDO" else ()
            tree.insert("", "end", iid=str(r["id"]), tags=tags, values=(
                marca, r["fecha"], r["periodo"], r["proveedor"], r["doc"],
                f"{r['detraccion']:.2f}", f"{r['pagado']:.2f}",
                f"{r['pendiente']:.2f}", r["vence_txt"], r["estado"]))
        _recalcular()

    def _toggle(event):
        row = tree.identify_row(event.y)
        if not row:
            return
        idf = int(row)
        if idf in estado["seleccionados"]:
            estado["seleccionados"].remove(idf)
            tree.set(row, "sel", "☐")
        else:
            estado["seleccionados"].add(idf)
            tree.set(row, "sel", "☑")
        _recalcular()
        return "break"

    tree.bind("<Button-1>", _toggle)

    def _cargar_pendientes():
        estado["datos"] = pendientes_detraccion()
        periodos = sorted({r["periodo"] for r in estado["datos"] if r["periodo"]},
                          key=lambda p: (p.split("/")[1], p.split("/")[0]), reverse=True)
        cmb_periodo.configure(values=["Todos"] + periodos)
        _refrescar_tabla()

    def _cargar_archivo():
        ruta = filedialog.askopenfilename(
            parent=v,
            title="Comprobante de depósito de detracción",
            filetypes=[("PDF o imagen", "*.pdf *.png *.jpg *.jpeg"), ("Todos", "*.*")])
        if ruta:
            _aplicar_comprobante(ruta)

    def _aplicar_comprobante(ruta):
        estado["soporte"] = ruta
        lbl_fuente.configure(text="Leyendo comprobante...", text_color="#b9770e")
        v.update_idletasks()
        datos = _leer_comprobante(ruta)
        if datos.get("fecha"):
            ent_fecha.delete(0, tk.END)
            ent_fecha.insert(0, _fmt_fecha(datos["fecha"]))
        if datos.get("monto", 0) > 0:
            ent_monto.delete(0, tk.END)
            ent_monto.insert(0, f"{datos['monto']:.2f}")
        if datos.get("constancia"):
            ent_constancia.delete(0, tk.END)
            ent_constancia.insert(0, str(datos["constancia"]))
        fuente = datos.get("fuente") or "sin lectura"
        lbl_fuente.configure(
            text=f"📎 {os.path.basename(ruta)}   ·   {fuente}   ·   Fecha: {datos.get('fecha') or '-'}   ·   "
                 f"Monto: {datos.get('monto') or 0:.2f}   ·   Constancia: {datos.get('constancia') or '-'}",
            text_color="#1e8449" if (datos.get("monto") or 0) > 0 else "#b9770e")
        if not datos.get("monto") and not datos.get("constancia"):
            messagebox.showwarning(
                "Comprobante",
                "No se pudo leer el monto ni el N° de constancia. Complete los datos a mano.",
                parent=v)
        _recalcular()

    def _escanear():
        try:
            import escaner as _esc
            import modulo_compras as mc
            cfg = mc.cargar_configuracion_regional()
            datos_esc = _esc.config_escaner(cfg)
            res = mc._escanear_con_progreso(
                v, "el comprobante de depósito", _esc, _esc.carpeta_escaneos(cfg),
                dispositivo=datos_esc.get("escaner_dispositivo", ""),
                dpi=datos_esc.get("escaner_dpi", "300"),
                color=datos_esc.get("escaner_color", "Escala de grises"),
                origen=datos_esc.get("escaner_origen", "Cristal (una página a la vez)"),
                paginas=1,
                optimizar=str(datos_esc.get("escaner_optimizar", "Sí")).lower().startswith("s"),
                modo=datos_esc.get("escaner_modo", "Automático (sin ventanas)"))
            pags = [p for p in (res.get("paginas") or []) if os.path.exists(str(p))]
            if not pags:
                messagebox.showerror("Escáner", "No se pudo escanear:\n%s"
                                     % (res.get("error") or "sin detalle"), parent=v)
                return
            pdf = os.path.join(os.path.dirname(pags[0]),
                               "Constancia_Detraccion_%s.pdf" % datetime.now().strftime("%Y%m%d_%H%M%S"))
            _esc.imagenes_a_pdf(pags, pdf)
            _aplicar_comprobante(pdf)
        except Exception as e:
            messagebox.showerror("Escáner", "No se pudo escanear:\n%s" % e, parent=v)

    def _ver_historial():
        datos = historial_depositos()
        if not datos:
            return messagebox.showinfo("Historial", "Todavía no hay depósitos registrados.", parent=v)
        h = ctk.CTkToplevel(v)
        h.title("Depósitos de detracciones registrados")
        h.geometry("900x430")
        try:
            h.transient(v)
            h.grab_set()
        except Exception:
            pass
        ctk.CTkLabel(h, text="Depósitos registrados", font=("Arial", 14, "bold"),
                     text_color="#1f538d").pack(pady=(10, 6))
        f = ctk.CTkFrame(h, fg_color="transparent")
        f.pack(fill="both", expand=True, padx=12, pady=(0, 10))
        cols = ("fecha", "constancia", "monto", "facturas", "aplicado", "banco", "mov")
        t = ttk.Treeview(f, columns=cols, show="headings")
        for c, tit, w in (("fecha", "Fecha", 85), ("constancia", "Constancia", 130),
                          ("monto", "Monto", 90), ("facturas", "Facturas", 70),
                          ("aplicado", "Aplicado", 90), ("banco", "Banco / cuenta", 280),
                          ("mov", "Egreso", 70)):
            t.heading(c, text=tit)
            t.column(c, width=w, anchor="center" if c != "banco" else "w")
        ys = ttk.Scrollbar(f, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=ys.set)
        t.pack(side="left", fill="both", expand=True)
        ys.pack(side="right", fill="y")
        for r in datos:
            t.insert("", "end", values=(r["fecha"], r["constancia"] or "s/n",
                                        f"{r['monto']:.2f}", r["facturas"],
                                        f"{r['aplicado']:.2f}",
                                        " - ".join(x for x in (r["banco"], r["cuenta"]) if x),
                                        "Sí" if r["id_movimiento"] else "No"))
        ctk.CTkButton(h, text="Cerrar", width=120, command=h.destroy).pack(pady=(0, 10))

    def _escanear_telefono():
        """📱 Escanear la constancia con el teléfono, igual que en los otros módulos."""
        try:
            import escaner_movil as _movil
            import modulo_compras as mc
            _movil.escanear_reusando_flujo(
                parent=v,
                config=mc.cargar_configuracion_regional(),
                funcion=_escanear,
                etiqueta="Impuestos · constancia de detracción")
        except Exception as e:
            messagebox.showerror("Escáner por teléfono", str(e), parent=v)

    def _guardar():
        fecha_dep = _parse_fecha(ent_fecha.get())
        if not fecha_dep:
            return messagebox.showerror("Fecha", "Ingrese una fecha válida dd/mm/aaaa.", parent=v)
        monto = _a_numero(ent_monto.get())
        if monto <= 0:
            return messagebox.showerror("Monto", "Ingrese el monto total del depósito.", parent=v)
        if not estado["seleccionados"]:
            return messagebox.showerror("Facturas", "Marque al menos una factura.", parent=v)
        seleccion = [r for r in estado["datos"] if r["id"] in estado["seleccionados"]]
        suma = round(sum(r["pendiente"] for r in seleccion), 2)
        if suma > monto + 0.01:
            return messagebox.showerror(
                "Monto excedido",
                "La suma de las facturas seleccionadas (S/ %.2f) supera el depósito (S/ %.2f)."
                % (suma, monto), parent=v)
        if abs(suma - monto) > 0.01:
            return messagebox.showerror(
                "No coincide",
                "La suma seleccionada (S/ %.2f) no coincide con el depósito (S/ %.2f).\n\n"
                "Marque/desmarque facturas hasta que coincida." % (suma, monto), parent=v)
        etiqueta_cuenta = cmb_cuenta.get().strip()
        if not etiqueta_cuenta or etiqueta_cuenta not in mapa_bancos:
            return messagebox.showerror(
                "Cuenta bancaria",
                "Seleccione la cuenta bancaria desde la que se pagó el depósito.", parent=v)
        cuenta = mapa_bancos[etiqueta_cuenta]
        if isinstance(cuenta, dict):
            banco_nombre = str(cuenta.get("banco") or "")
            cuenta_numero = str(cuenta.get("cuenta") or "")
        else:
            banco_nombre, _, cuenta_numero = str(cuenta or "").partition(" - ")
        extemp = [r for r in seleccion if r["vence"] and fecha_dep > r["vence"]]
        if extemp:
            detalle = "\n".join("• %s — %s — vencía %s" % (r["doc"], r["proveedor"], r["vence_txt"])
                                for r in extemp[:8])
            if not messagebox.askyesno(
                    "Detracción extemporánea",
                    "Hay %d factura(s) con depósito posterior al plazo:\n\n%s\n\n"
                    "Se guardará como EXTEMPORÁNEO (solo advertencia). ¿Continuar?"
                    % (len(extemp), detalle), parent=v):
                return
        constancia = ent_constancia.get().strip()
        soporte_drive = _guardar_soporte_en_drive(estado.get("soporte"), constancia,
                                                   _fmt_fecha(fecha_dep))
        conn = _abrir_conexion()
        if not conn:
            return messagebox.showerror("Sin conexión", "No hay conexión a la base de datos.", parent=v)
        try:
            with conn.cursor() as c:
                if constancia:
                    c.execute("SELECT id FROM detraccion_pagos WHERE UPPER(TRIM(constancia))=%s LIMIT 1",
                              (constancia.upper(),))
                    if c.fetchone():
                        raise ValueError("Ya existe un depósito con esa constancia.")
                c.execute("""
                    INSERT INTO detraccion_pagos
                    (fecha, monto, constancia, banco, cuenta, archivo, observacion, usuario, creado)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id
                """, (_fmt_fecha(fecha_dep), monto, constancia,
                      banco_nombre, cuenta_numero,
                      soporte_drive, ent_obs.get().strip(), usuario,
                      datetime.now().strftime("%d/%m/%Y %H:%M:%S")))
                id_pago = int(c.fetchone()[0])
                for r in seleccion:
                    est = "EXTEMPORANEO" if (r["vence"] and fecha_dep > r["vence"]) else "OPORTUNO"
                    c.execute("""
                        INSERT INTO detraccion_pago_detalle (id_pago, id_factura, monto, estado)
                        VALUES (%s,%s,%s,%s)
                    """, (id_pago, r["id"], r["pendiente"], est))
                desc = ("Detracción compras — Constancia %s — %d factura(s)"
                        % (constancia or "s/n", len(seleccion)))
                c.execute("""
                    INSERT INTO conciliacion_bancaria
                    (banco, cuenta, fecha, descripcion, monto, tipo, origen, estado)
                    VALUES (%s,%s,%s,%s,%s,'egreso','manual','pendiente')
                    RETURNING id
                """, (banco_nombre, cuenta_numero,
                      _fmt_fecha(fecha_dep), desc, -monto))
                id_mov = int(c.fetchone()[0])
                c.execute("UPDATE detraccion_pagos SET id_movimiento=%s WHERE id=%s", (id_mov, id_pago))
            conn.commit()
            try:
                registrar_auditoria(usuario, "Detracciones compras",
                                    f"Depósito {constancia or 's/n'} S/ {monto:.2f} ({len(seleccion)} facturas)")
            except Exception:
                pass
            messagebox.showinfo(
                "Depósito registrado",
                "Depósito guardado correctamente.\n\n"
                f"Facturas: {len(seleccion)}\nMonto: S/ {monto:.2f}\n"
                f"Egreso bancario: {'sí' if id_mov else 'no'}", parent=v)
            if callable(al_guardar):
                try:
                    al_guardar()
                except Exception:
                    pass
            v.destroy()
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            messagebox.showerror("No se pudo guardar", str(e), parent=v)
        finally:
            liberar_conexion(conn)

    cmb_periodo.configure(command=lambda _v=None: _refrescar_tabla())
    _cargar_pendientes()
    ent_monto.bind("<KeyRelease>", _recalcular)
    return v
