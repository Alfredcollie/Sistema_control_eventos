"""📋 Cuentas por Cobrar / Pagar (solo consulta y exportación).

Muestra las facturas emitidas con saldo pendiente (por cobrar) y las facturas
recibidas con saldo pendiente (por pagar), con su vencimiento calculado como
fecha de la factura + días de crédito y los días que faltan para vencer.
"""
import os
import tkinter as tk
from datetime import datetime, timedelta
from tkinter import ttk, messagebox, filedialog

import customtkinter as ctk

from conexion import conectar_db, liberar_conexion

FAMILIA = "Segoe UI" if os.name == "nt" else "Helvetica"
FONDO = "#eef3f9"
AZUL = "#1f538d"
AZUL_HOVER = "#163b65"
VERDE = "#1e8449"
ROJO = "#c0392b"
NARANJA = "#b9770e"


def _parse_fecha(valor):
    """Devuelve datetime para dd/mm/aaaa o aaaa-mm-dd (o None)."""
    texto = str(valor or "").strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(texto[:10], fmt)
        except ValueError:
            continue
    return None


def _fecha_txt(dt):
    return dt.strftime("%d/%m/%Y") if dt else ""


def _monto(valor):
    """Formato peruano: S/ 1.234,56."""
    try:
        texto = "{:,.2f}".format(float(valor or 0))
    except (TypeError, ValueError):
        texto = "0.00"
    return "S/ " + texto.replace(",", "X").replace(".", ",").replace("X", ".")


def _dias_credito(valor):
    try:
        return max(0, int(round(float(valor or 0))))
    except (TypeError, ValueError):
        return 0


class ModuloCuentasApp(ctk.CTkFrame):
    """Ventana interna del módulo Cuentas por Cobrar / Pagar."""

    def __init__(self, parent, usuario="Sistema"):
        super().__init__(parent, fg_color=FONDO)
        self.usuario = usuario
        self.pack(fill="both", expand=True)
        self.filas_cobrar = []
        self.filas_pagar = []
        self._todo_cobrar = []
        self._todo_pagar = []

        self._construir_encabezado()
        self._construir_tarjetas()
        self.tabview = ctk.CTkTabview(self, fg_color=FONDO,
                                      segmented_button_selected_color=AZUL,
                                      segmented_button_selected_hover_color=AZUL_HOVER)
        self.tabview.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        self.tab_view_cobrar = self.tabview.add("Por cobrar")
        self.tab_view_pagar = self.tabview.add("Por pagar")
        self._construir_tabla(self.tab_view_cobrar, "cobrar")
        self._construir_tabla(self.tab_view_pagar, "pagar")
        self.actualizar()

    # ------------------------------------------------------------------ UI
    def _construir_encabezado(self):
        cab = ctk.CTkFrame(self, fg_color="transparent")
        cab.pack(fill="x", padx=16, pady=(12, 6))
        ctk.CTkLabel(cab, text="📋 Cuentas por Cobrar / Pagar",
                     font=(FAMILIA, 22, "bold"), text_color=AZUL).pack(side="left")
        ctk.CTkButton(cab, text="🔄 Actualizar", width=120, fg_color=AZUL,
                      hover_color=AZUL_HOVER, command=self.actualizar).pack(side="right", padx=(6, 0))
        ctk.CTkLabel(cab, text="Solo facturas con saldo pendiente · vencimiento = fecha + días de crédito",
                     font=(FAMILIA, 11), text_color="#566573").pack(side="right", padx=12)

    def _construir_tarjetas(self):
        marco = ctk.CTkFrame(self, fg_color="transparent")
        marco.pack(fill="x", padx=14, pady=(0, 8))
        self.tarjetas = {}
        for clave, titulo, color in (("cobrar", "Por cobrar", VERDE),
                                     ("pagar", "Por pagar", ROJO),
                                     ("neto", "Neto (cobrar − pagar)", AZUL)):
            f = ctk.CTkFrame(marco, fg_color="white", corner_radius=10,
                             border_width=1, border_color="#d6e2ef")
            f.pack(side="left", fill="x", expand=True, padx=(0, 8))
            ctk.CTkLabel(f, text=titulo, font=(FAMILIA, 11, "bold"),
                         text_color="#566573").pack(anchor="w", padx=12, pady=(8, 0))
            lbl = ctk.CTkLabel(f, text="—", font=(FAMILIA, 20, "bold"),
                               text_color=color)
            lbl.pack(anchor="w", padx=12, pady=(0, 8))
            self.tarjetas[clave] = lbl

    def _construir_tabla(self, contenedor, tipo):
        barra = ctk.CTkFrame(contenedor, fg_color="transparent")
        barra.pack(fill="x", padx=4, pady=(2, 6))
        ctk.CTkLabel(barra, text="🔎 Buscar:", font=(FAMILIA, 11, "bold")).pack(side="left")
        entrada = ctk.CTkEntry(barra, placeholder_text="documento, cliente/proveedor, descripción...",
                               width=360)
        entrada.pack(side="left", padx=(6, 12))
        solo_vencidas = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(barra, text="Solo vencidas", variable=solo_vencidas,
                        font=(FAMILIA, 11)).pack(side="left")
        contador = ctk.CTkLabel(barra, text="", font=(FAMILIA, 11), text_color="#566573")
        contador.pack(side="right")

        if tipo == "cobrar":
            columnas = ("fecha", "vencimiento", "dias_credito", "dias",
                        "documento", "entidad", "descripcion",
                        "total", "pagado", "saldo", "estado")
            titulos = ("Fecha", "Vencimiento", "Días crédito", "Días por vencer",
                       "N° Documento", "Cliente", "Descripción",
                       "Total", "Cobrado", "Saldo", "Estado")
            anchos = (88, 92, 90, 100, 110, 210, 250, 100, 100, 100, 90)
        else:
            columnas = ("fecha", "vencimiento", "dias_credito", "dias",
                        "documento", "entidad", "descripcion",
                        "total", "pagado", "saldo", "estado")
            titulos = ("Fecha", "Vencimiento", "Días crédito", "Días por vencer",
                       "N° Documento", "Proveedor", "Descripción",
                       "Total", "Pagado", "Saldo", "Estado")
            anchos = (88, 92, 90, 100, 110, 210, 250, 100, 100, 100, 90)

        marco_tabla = ctk.CTkFrame(contenedor, fg_color="white", corner_radius=8)
        marco_tabla.pack(fill="both", expand=True, padx=4, pady=(0, 4))
        tabla = ttk.Treeview(marco_tabla, columns=columnas, show="headings", height=14)
        for col, titulo, ancho in zip(columnas, titulos, anchos):
            tabla.heading(col, text=titulo, anchor="center" if col not in ("entidad", "descripcion") else "w")
            tabla.column(col, width=ancho, anchor="center" if col not in ("entidad", "descripcion") else "w",
                         stretch=col in ("entidad", "descripcion"))
        tabla.tag_configure("vencida", foreground=ROJO)
        tabla.tag_configure("por_vencer", foreground=NARANJA)
        tabla.tag_configure("vigente", foreground="#1e6f3e")
        vs = ttk.Scrollbar(marco_tabla, orient="vertical", command=tabla.yview)
        hs = ttk.Scrollbar(marco_tabla, orient="horizontal", command=tabla.xview)
        tabla.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        tabla.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        vs.pack(side="right", fill="y", pady=4)
        hs.pack(side="bottom", fill="x", padx=4)

        pie = ctk.CTkFrame(contenedor, fg_color="transparent")
        pie.pack(fill="x", padx=4, pady=(4, 2))
        total_lbl = ctk.CTkLabel(pie, text="", font=(FAMILIA, 12, "bold"), text_color=AZUL)
        total_lbl.pack(side="left")
        ctk.CTkButton(pie, text="📤 Exportar Excel", width=140, fg_color="#27ae60",
                      hover_color="#1e8449", command=lambda: self._exportar(tipo)).pack(side="right")

        if tipo == "cobrar":
            self.tabla_cobrar, self.total_cobrar_lbl, self.contador_cobrar = tabla, total_lbl, contador
            self.var_vencidas_cobrar = solo_vencidas
            entrada.bind("<KeyRelease>", lambda _e: self._pintar("cobrar"))
            solo_vencidas.trace_add("write", lambda *_: self._pintar("cobrar"))
            self.buscar_cobrar = entrada
        else:
            self.tabla_pagar, self.total_pagar_lbl, self.contador_pagar = tabla, total_lbl, contador
            self.var_vencidas_pagar = solo_vencidas
            entrada.bind("<KeyRelease>", lambda _e: self._pintar("pagar"))
            solo_vencidas.trace_add("write", lambda *_: self._pintar("pagar"))
            self.buscar_pagar = entrada

    # ---------------------------------------------------------------- datos
    def actualizar(self):
        try:
            conn = conectar_db(silencioso=True)
            if not conn:
                raise RuntimeError("Sin conexión a la base de datos.")
            try:
                with conn.cursor() as cur:
                    self._todo_cobrar = self._leer_cobrar(cur)
                    self._todo_pagar = self._leer_pagar(cur)
                conn.rollback()
            finally:
                liberar_conexion(conn)
        except Exception as error:
            messagebox.showerror("Cuentas por Cobrar / Pagar",
                                 "No se pudieron cargar las cuentas:\n%s" % error, parent=self)
            return
        self._pintar("cobrar")
        self._pintar("pagar")
        total_c = sum(f["saldo"] for f in self._todo_cobrar)
        total_p = sum(f["saldo"] for f in self._todo_pagar)
        self.tarjetas["cobrar"].configure(
            text="%s  ·  %d" % (_monto(total_c), len(self._todo_cobrar)))
        self.tarjetas["pagar"].configure(
            text="%s  ·  %d" % (_monto(total_p), len(self._todo_pagar)))
        self.tarjetas["neto"].configure(text=_monto(total_c - total_p))

    def _leer_cobrar(self, cur):
        cur.execute("""
            SELECT f.id, f.fecha, COALESCE(f.numero_documento, ''),
                   COALESCE(f.cliente, ''), COALESCE(f.descripcion, ''),
                   COALESCE(f.total, 0), COALESCE(f.impuesto, 0),
                   COALESCE(f.det_monto, 0), COALESCE(f.dias_credito, 0),
                   COALESCE(f.tipo_documento, ''), 0,
                   COALESCE((SELECT SUM(p.monto_pagado
                                        + COALESCE(p.impuestos_deducibles, 0))
                             FROM pagos_clientes p WHERE p.id_factura = f.id), 0)
            FROM facturas_emitidas f
            ORDER BY f.fecha, f.id
        """)
        return self._procesar(cur.fetchall(), cobrar=True)

    def _leer_pagar(self, cur):
        notas = {}
        try:
            cur.execute("SELECT to_regclass('public.notas_credito_aplicaciones')")
            if cur.fetchone()[0]:
                cur.execute("SAVEPOINT notas_credito")
                try:
                    cur.execute("SELECT id_factura, SUM(monto) FROM notas_credito_aplicaciones "
                                "GROUP BY id_factura")
                    notas = {int(a): float(b or 0) for a, b in cur.fetchall()}
                    cur.execute("RELEASE SAVEPOINT notas_credito")
                except Exception:
                    cur.execute("ROLLBACK TO SAVEPOINT notas_credito")
                    notas = {}
        except Exception:
            notas = {}
        cur.execute("""
            SELECT f.id, f.fecha, COALESCE(f.numero_documento, ''),
                   COALESCE(f.proveedor, ''), COALESCE(f.descripcion, ''),
                   COALESCE(f.total, 0), COALESCE(f.impuesto, 0),
                   COALESCE(f.det_monto, 0), COALESCE(f.dias_credito, 0),
                   COALESCE(f.tipo_documento, ''), COALESCE(f.delivery, 0),
                   COALESCE((SELECT SUM(p.monto_pagado)
                             FROM pagos_comprobantes p WHERE p.id_factura = f.id), 0)
            FROM facturas_recibidas f
            ORDER BY f.fecha, f.id
        """)
        return self._procesar(cur.fetchall(), cobrar=False, notas=notas)

    def _procesar(self, filas, cobrar, notas=None):
        notas = notas or {}
        hoy = datetime.now().date()
        salida = []
        for r in filas:
            (idf, fecha, numero, entidad, descripcion, total, impuesto,
             detraccion, dias_credito, tipo_doc, delivery, pagado, *resto) = list(r) + [0]
            total = float(total or 0)
            impuesto = float(impuesto or 0)
            detraccion = float(detraccion or 0)
            delivery = float(delivery or 0)
            pagado = float(pagado or 0)
            if not cobrar:
                pagado += float(notas.get(int(idf), 0) or 0)
            # Mismo criterio que Ventas/Compras: al neto se descuenta la
            # detracción y, en recibos de restaurante, también el impuesto.
            neto = total - detraccion
            if "Recibo" in str(tipo_doc) and "8%" in str(tipo_doc):
                neto -= impuesto
            if not cobrar:
                neto += delivery
            saldo = round(max(0.0, neto - pagado), 2)
            if saldo <= 0.009:
                continue
            fecha_dt = _parse_fecha(fecha)
            dias_credito = _dias_credito(dias_credito)
            vencimiento = (fecha_dt + timedelta(days=dias_credito)) if fecha_dt else None
            dias = (vencimiento.date() - hoy).days if vencimiento else 0
            if dias < 0:
                estado, tag = "Vencida", "vencida"
            elif dias == 0:
                estado, tag = "Vence hoy", "por_vencer"
            elif dias <= 7:
                estado, tag = "Por vencer", "por_vencer"
            else:
                estado, tag = "Vigente", "vigente"
            salida.append({
                "id": idf,
                "fecha": _fecha_txt(fecha_dt),
                "vencimiento": _fecha_txt(vencimiento),
                "dias_credito": dias_credito,
                "dias": dias,
                "documento": str(numero or ""),
                "entidad": str(entidad or ""),
                "descripcion": str(descripcion or ""),
                "total": round(total, 2),
                "pagado": round(pagado, 2),
                "saldo": saldo,
                "estado": estado,
                "tag": tag,
            })
        salida.sort(key=lambda f: (_parse_fecha(f["vencimiento"]) or datetime.max, f["documento"]))
        return salida

    # ---------------------------------------------------------------- pintar
    def _pintar(self, tipo):
        if tipo == "cobrar":
            tabla, todo, entrada, var = (self.tabla_cobrar, self._todo_cobrar,
                                         self.buscar_cobrar, self.var_vencidas_cobrar)
            total_lbl, contador = self.total_cobrar_lbl, self.contador_cobrar
        else:
            tabla, todo, entrada, var = (self.tabla_pagar, self._todo_pagar,
                                         self.buscar_pagar, self.var_vencidas_pagar)
            total_lbl, contador = self.total_pagar_lbl, self.contador_pagar
        texto = str(entrada.get() or "").strip().lower()
        solo_vencidas = bool(var.get())
        filas = []
        for f in todo:
            if solo_vencidas and f["dias"] >= 0:
                continue
            if texto:
                campo = " ".join((f["documento"], f["entidad"], f["descripcion"])).lower()
                if texto not in campo:
                    continue
            filas.append(f)
        for item in tabla.get_children():
            tabla.delete(item)
        for f in filas:
            tabla.insert("", "end", values=(
                f["fecha"], f["vencimiento"], f["dias_credito"], f["dias"],
                f["documento"], f["entidad"], f["descripcion"],
                _monto(f["total"]), _monto(f["pagado"]), _monto(f["saldo"]),
                f["estado"]), tags=(f["tag"],))
        total = sum(f["saldo"] for f in filas)
        total_lbl.configure(text="Total: %s   ·   %d factura(s)" % (_monto(total), len(filas)))
        contador.configure(text="%d de %d" % (len(filas), len(todo)))

    # --------------------------------------------------------------- exportar
    def _exportar(self, tipo):
        filas = self._todo_cobrar if tipo == "cobrar" else self._todo_pagar
        if not filas:
            return messagebox.showinfo("Exportar", "No hay datos para exportar.", parent=self)
        nombre = "cuentas_por_cobrar_%s.xlsx" % datetime.now().strftime("%Y%m%d_%H%M")
        if tipo == "pagar":
            nombre = "cuentas_por_pagar_%s.xlsx" % datetime.now().strftime("%Y%m%d_%H%M")
        ruta = filedialog.asksaveasfilename(
            parent=self, title="Guardar reporte", defaultextension=".xlsx",
            initialfile=nombre, filetypes=[("Excel", "*.xlsx"), ("CSV", "*.csv")])
        if not ruta:
            return
        cabeceras = ["Fecha", "Vencimiento", "Días crédito", "Días por vencer",
                     "N° Documento", "Cliente" if tipo == "cobrar" else "Proveedor",
                     "Descripción", "Total", "Cobrado" if tipo == "cobrar" else "Pagado",
                     "Saldo", "Estado"]
        try:
            if ruta.lower().endswith(".csv"):
                import csv
                with open(ruta, "w", newline="", encoding="utf-8-sig") as fh:
                    w = csv.writer(fh)
                    w.writerow(cabeceras)
                    for f in filas:
                        w.writerow([f["fecha"], f["vencimiento"], f["dias_credito"],
                                    f["dias"], f["documento"], f["entidad"],
                                    f["descripcion"], f["total"], f["pagado"],
                                    f["saldo"], f["estado"]])
            else:
                from openpyxl import Workbook
                from openpyxl.styles import Font, PatternFill
                wb = Workbook()
                ws = wb.active
                ws.title = "Por cobrar" if tipo == "cobrar" else "Por pagar"
                ws.append(cabeceras)
                for c in ws[1]:
                    c.font = Font(bold=True, color="FFFFFF")
                    c.fill = PatternFill("solid", fgColor="1F538D")
                for f in filas:
                    ws.append([f["fecha"], f["vencimiento"], f["dias_credito"],
                               f["dias"], f["documento"], f["entidad"],
                               f["descripcion"], f["total"], f["pagado"],
                               f["saldo"], f["estado"]])
                ws.append(["", "", "", "", "", "", "TOTAL",
                           sum(f["total"] for f in filas),
                           sum(f["pagado"] for f in filas),
                           sum(f["saldo"] for f in filas), ""])
                for c in ws[ws.max_row]:
                    c.font = Font(bold=True)
                ws.freeze_panes = "A2"
                for col, ancho in zip("ABCDEFGHIJK", (12, 12, 11, 13, 16, 30, 45, 14, 14, 14, 12)):
                    ws.column_dimensions[col].width = ancho
                wb.save(ruta)
            messagebox.showinfo("Exportar", "Reporte guardado en:\n%s" % ruta, parent=self)
        except Exception as error:
            messagebox.showerror("Exportar", "No se pudo guardar:\n%s" % error, parent=self)
