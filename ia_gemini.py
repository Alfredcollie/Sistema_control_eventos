# -*- coding: utf-8 -*-
"""LECTURA DE COMPROBANTES CON IA (GOOGLE GEMINI) — MÓDULO DE COMPRAS.

Lee facturas, boletas, recibos por honorarios y tickets (foto del teléfono,
PDF o escaneo de la multifuncional) y devuelve los datos ya normalizados para
el formulario de Compras:

    tipo_documento, numero, fecha, proveedor, ruc,
    cliente_nombre, cliente_ruc, subtotal, igv, total, recargo, ...

La clave NUNCA va escrita en el código. Se busca, en este orden:
    1) Variable de entorno GEMINI_API_KEY
    2) configuracion.json / config_local.json -> "gemini_api_key"
    3) Llavero del sistema (servicio ControlEventos, usuario GEMINI_API_KEY)

Es el mismo esquema que usa la API del App Grifo (api-flota-blackcube):
modelo "gemini-flash-latest" con respaldos automáticos y respuesta JSON.

Compatible con Windows y macOS (Intel y Apple Silicon).
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import time
import unicodedata

# --- Modelos: los mismos que usa el App Grifo (API en Render) ---
# ⚡ Primero el modelo "lite" (responde más rápido); si el resultado queda
# incompleto se prueba el modelo grande. Se puede cambiar en Configuración General.
MODELO_POR_DEFECTO = "gemini-3.5-flash-lite"
MODELOS_RESPALDO = (
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
    "gemini-3.6-flash",
)
SERVICIO_LLAVERO = "ControlEventos"
CLAVE_LLAVERO = "GEMINI_API_KEY"
_CLAVE_SESION_API = "__SESION_SEGURA_API_EVENTOS__"

# Resultado de la última lectura (para diagnóstico desde la interfaz)
ULTIMO_ERROR = ""
ULTIMO_MODELO = ""


# =========================================================
# 🔑 CLAVE DE LA API
# =========================================================
def _leer_config(config=None):
    """Configuración local del programa (la misma que usa Compras)."""
    if isinstance(config, dict) and config:
        return config
    datos = {}
    try:
        from app_paths import cargar_config_local
        datos.update(cargar_config_local() or {})
    except Exception:
        # Flota guarda su configuración en app_paths.CONFIG_FILE (no tiene
        # cargar_config_local): se lee ese archivo directamente.
        try:
            from app_paths import CONFIG_FILE as _CONFIG_FILE
            if os.path.exists(str(_CONFIG_FILE)):
                with open(str(_CONFIG_FILE), "r", encoding="utf-8-sig") as f:
                    datos.update(json.load(f) or {})
        except Exception:
            pass
    # Respaldo: config_local.json que viene con el programa (build). Solo rellena
    # las claves que el usuario no tenga configuradas; su configuración manda.
    rutas_base = []
    try:
        from app_paths import BASE_DIR as _BASE_DIR
        rutas_base.append(os.path.join(str(_BASE_DIR), "config_local.json"))
    except Exception:
        pass
    rutas_base.append(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "config_local.json"))
    for ruta in rutas_base:
        try:
            if not os.path.exists(ruta):
                continue
            with open(ruta, "r", encoding="utf-8-sig") as f:
                base = json.load(f) or {}
            for clave, valor in base.items():
                if clave not in datos or datos[clave] in (None, ""):
                    datos[clave] = valor
        except Exception:
            continue
    return datos


def _clave_del_llavero():
    try:
        import keyring
        valor = keyring.get_password(SERVICIO_LLAVERO, CLAVE_LLAVERO)
        return str(valor or "").strip()
    except Exception:
        return ""


def _sesion_api_activa():
    try:
        import api_cliente
        return bool(api_cliente.hay_sesion())
    except Exception:
        return False


def obtener_clave(config=None):
    """Devuelve (clave, origen). Clave vacía si no está configurada."""
    if _sesion_api_activa():
        return _CLAVE_SESION_API, "API de Eventos (sesión segura)"
    clave = str(os.environ.get("GEMINI_API_KEY", "") or "").strip()
    if clave:
        return clave, "variable de entorno GEMINI_API_KEY"
    cfg = _leer_config(config)
    for nombre in ("gemini_api_key", "ia_gemini_api_key", "GEMINI_API_KEY"):
        valor = str(cfg.get(nombre) or "").strip()
        if valor:
            return valor, "Configuración General"
    valor = _clave_del_llavero()
    if valor:
        return valor, "llavero del sistema"
    return "", ""


def guardar_clave_en_llavero(clave):
    """Guarda la clave en el llavero del sistema (Windows/macOS)."""
    try:
        import keyring
        clave = str(clave or "").strip()
        if not clave:
            try:
                keyring.delete_password(SERVICIO_LLAVERO, CLAVE_LLAVERO)
            except Exception:
                pass
            return True
        keyring.set_password(SERVICIO_LLAVERO, CLAVE_LLAVERO, clave)
        return True
    except Exception as e:
        print("[IA Gemini] No se pudo guardar la clave en el llavero:", e)
        return False


def clave_enmascarada(clave=None, config=None):
    """Clave para mostrar en pantalla sin revelarla completa."""
    valor = str(clave if clave is not None else obtener_clave(config)[0] or "")
    if valor == _CLAVE_SESION_API:
        return "Administrada por la API de Eventos"
    if not valor:
        return "(sin configurar)"
    if len(valor) <= 12:
        return valor[:3] + "***"
    return valor[:6] + "…" + valor[-4:]


def clave_valida(clave):
    """Validación superficial del formato (la definitiva la da Google)."""
    texto = str(clave or "").strip()
    if texto == _CLAVE_SESION_API:
        return True
    if len(texto) < 24:
        return False
    if not re.match(r"^[A-Za-z0-9._\-]+$", texto):
        return False
    return texto.startswith(("AIza", "AQ.", "AQ_", "ya29.")) or len(texto) >= 30


# =========================================================
# 🤖 CLIENTE Y MODELOS
# =========================================================
# ⚡ El cliente se reutiliza entre lecturas: crear uno nuevo en cada escaneo
#    agrega conexión/TLS y demora. La clave y el timeout identifican el cliente.
_CLIENTES = {}


def _serializar_contenido(contents):
    """Convierte los tipos del SDK de Google al formato JSON de nuestra API."""
    piezas = []
    iterable = contents if isinstance(contents, (list, tuple)) else [contents]
    for item in iterable:
        if isinstance(item, str):
            piezas.append({"tipo": "texto", "texto": item})
            continue
        texto = getattr(item, "text", None)
        if texto:
            piezas.append({"tipo": "texto", "texto": str(texto)})
        inline = getattr(item, "inline_data", None)
        if inline is not None:
            datos = getattr(inline, "data", None)
            mime = getattr(inline, "mime_type", None) or "image/jpeg"
            if isinstance(datos, str):
                datos_b64 = datos
            elif isinstance(datos, (bytes, bytearray)):
                datos_b64 = base64.b64encode(bytes(datos)).decode("ascii")
            else:
                datos_b64 = ""
            if datos_b64:
                piezas.append({"tipo": "imagen", "mime_type": str(mime), "data_base64": datos_b64})
            continue
        if isinstance(item, dict) and "texto" in item:
            piezas.append({"tipo": "texto", "texto": str(item.get("texto") or "")})
    return piezas


def _serializar_configuracion(configuracion):
    if configuracion is None:
        return {}
    if isinstance(configuracion, dict):
        return dict(configuracion)
    try:
        return configuracion.model_dump(mode="json", exclude_none=True)
    except Exception:
        try:
            return configuracion.model_dump(exclude_none=True)
        except Exception:
            return {}


class _RespuestaGeminiRemota:
    def __init__(self, texto):
        self.text = str(texto or "")


class _ModelosGeminiRemotos:
    def __init__(self, cliente):
        self._cliente = cliente

    def generate_content(self, model=None, contents=None, config=None, **kwargs):
        if kwargs:
            raise RuntimeError("Argumento de Gemini no soportado por la sesión segura: " + ", ".join(kwargs))
        import api_cliente
        piezas = _serializar_contenido(contents)
        if not piezas:
            raise RuntimeError("La solicitud de IA no contiene texto ni imágenes.")
        tiempo = max(5.0, min(120.0, float(self._cliente.timeout_ms) / 1000.0))
        texto = api_cliente.generar_gemini(
            modelo=str(model or ""),
            contenidos=piezas,
            configuracion=_serializar_configuracion(config),
            timeout=tiempo,
        )
        return _RespuestaGeminiRemota(texto)

    def list(self):
        return []


class _ClienteGeminiRemoto:
    def __init__(self, timeout_ms=25000):
        self.timeout_ms = int(timeout_ms)
        self.models = _ModelosGeminiRemotos(self)


def crear_cliente(clave, timeout_ms=25000):
    """Cliente de Google Gemini con timeout acotado (cacheado).

    ⚡ Una sola tentativa por modelo: si un modelo se cuelga, se pasa al
    siguiente en vez de esperar un reintento largo (eso era lo que hacía que
    un escaneo tardara más de un minuto).
    """
    llave = (str(clave), int(timeout_ms))
    cliente = _CLIENTES.get(llave)
    if cliente is not None:
        return cliente
    if str(clave) == _CLAVE_SESION_API:
        cliente = _ClienteGeminiRemoto(timeout_ms)
        _CLIENTES[llave] = cliente
        return cliente
    from google import genai
    from google.genai import types
    try:
        opciones = types.HttpOptions(
            timeout=int(timeout_ms),
            retry_options=types.HttpRetryOptions(attempts=1),
        )
        cliente = genai.Client(api_key=str(clave), http_options=opciones)
    except Exception:
        cliente = genai.Client(api_key=str(clave))
    _CLIENTES[llave] = cliente
    return cliente


# ⚙️ Configuración de generación: salida JSON, temperatura 0 y (si el modelo lo
#    admite) "thinking" apagado. Para leer un comprobante no hace falta razonar.
_CONFIGURACIONES = {}
# Modelos que no aceptan "thinking", que no aceptan nada de configuración o que
# ya respondieron sin ella: se recuerdan para no repetir el intento fallido.
_MODELOS_SIN_THINKING = set()
_MODELOS_SIN_CONFIG = set()


def _configuracion_generacion(con_thinking=True):
    llave = "thinking" if con_thinking else "json"
    if llave in _CONFIGURACIONES:
        return _CONFIGURACIONES[llave]
    try:
        from google.genai import types
        opciones = {
            "temperature": 0,
            "response_mime_type": "application/json",
            "max_output_tokens": 1200,
        }
        if con_thinking:
            thinking = getattr(types, "ThinkingConfig", None)
            if thinking is not None:
                try:
                    opciones["thinking_config"] = thinking(thinking_budget=0)
                except Exception:
                    pass
        _CONFIGURACIONES[llave] = types.GenerateContentConfig(**opciones)
    except Exception as e:
        print("[IA Gemini] Aviso - configuración de generación:", e)
        _CONFIGURACIONES[llave] = None
    return _CONFIGURACIONES[llave]


def _error_de_configuracion(detalle):
    """True si el error parece venir de opciones de generación (no de la clave/red)."""
    detalle = str(detalle or "").lower()
    return any(marca in detalle for marca in (
        "thinking", "response_mime", "response mime", "temperature",
        "max_output", "invalid_argument", "invalid argument", "invalid",
        "unknown", "unsupported", "unexpected"))


def _generar(cliente, modelo, contents):
    """Llama al modelo con la configuración rápida y se adapta si no la acepta."""
    if modelo in _MODELOS_SIN_CONFIG:
        return cliente.models.generate_content(model=modelo, contents=contents)
    con_thinking = modelo not in _MODELOS_SIN_THINKING
    configuracion = _configuracion_generacion(con_thinking)
    if configuracion is not None:
        try:
            return cliente.models.generate_content(
                model=modelo, contents=contents, config=configuracion)
        except Exception as e:
            if not _error_de_configuracion(e):
                raise
            # El modelo no aceptó el "thinking": se reintenta conservando el
            # modo JSON y la temperatura, que sí suelen estar soportados.
            if con_thinking:
                _MODELOS_SIN_THINKING.add(modelo)
                configuracion_json = _configuracion_generacion(False)
                if configuracion_json is not None:
                    try:
                        return cliente.models.generate_content(
                            model=modelo, contents=contents, config=configuracion_json)
                    except Exception as e2:
                        if not _error_de_configuracion(e2):
                            raise
                        _MODELOS_SIN_CONFIG.add(modelo)
                else:
                    _MODELOS_SIN_CONFIG.add(modelo)
            else:
                _MODELOS_SIN_CONFIG.add(modelo)
    return cliente.models.generate_content(model=modelo, contents=contents)


def _modelos(config=None):
    """Modelos a probar, en orden y sin repetidos."""
    cfg = _leer_config(config)
    candidatos = []
    for nombre in (
        str(cfg.get("gemini_modelo") or "").strip(),
        str(os.environ.get("GEMINI_MODELO", "") or "").strip(),
        str(os.environ.get("GEMINI_MODELOS_RESPALDO", "") or "").strip(),
        MODELO_POR_DEFECTO,
        *MODELOS_RESPALDO,
    ):
        if not nombre:
            continue
        for trozo in re.split(r"[,;]", nombre):
            trozo = trozo.strip()
            if trozo and trozo not in candidatos:
                candidatos.append(trozo)
    return candidatos


def _modelos_descubiertos(cliente):
    """Modelos 'flash' que la clave tenga disponibles (una consulta cacheada)."""
    if cliente is None:
        return []
    try:
        nombres = []
        for modelo in cliente.models.list():
            nombre = (getattr(modelo, "name", "") or "").replace("models/", "").strip()
            if nombre and "flash" in nombre and not any(
                    x in nombre for x in ("tts", "image", "audio", "embed", "aqa", "live")):
                nombres.append(nombre)
            if len(nombres) >= 6:
                break
        return nombres
    except Exception:
        return []


# =========================================================
# 🖼️ IMÁGENES DEL COMPROBANTE
# =========================================================
def _imagen_casi_blanca(imagen, umbral=248, proporcion=0.995):
    """True si la imagen es prácticamente blanca (foto vacía o página en blanco).

    Evita gastar 4 llamadas a la IA (y casi un minuto) cuando la foto salió en
    blanco o la página no tiene contenido.
    """
    try:
        gris = imagen.convert("L").resize((120, 120))
        pixeles = list(gris.getdata())
        if not pixeles:
            return False
        claros = sum(1 for p in pixeles if p >= umbral)
        return (claros / float(len(pixeles))) >= proporcion
    except Exception:
        return False


def _limitar_imagen(imagen, maximo=2000):
    """Reduce la imagen si supera el lado máximo (sin borrar el texto pequeño)."""
    try:
        from PIL import Image
        ancho, alto = imagen.size
        if max(ancho, alto) > maximo:
            escala = maximo / float(max(ancho, alto))
            imagen = imagen.resize((max(1, int(ancho * escala)),
                                    max(1, int(alto * escala))), Image.LANCZOS)
        return imagen
    except Exception:
        return imagen


def _preparar_foto(datos, mime="image/jpeg"):
    """Foto del teléfono: orientación correcta y tamaño razonable (sin borrar detalles)."""
    try:
        from PIL import Image, ImageOps
        imagen = Image.open(io.BytesIO(datos))
        imagen = ImageOps.exif_transpose(imagen).convert("RGB")
        imagen = _limitar_imagen(imagen, 2000)
        salida = io.BytesIO()
        imagen.save(salida, format="JPEG", quality=90)
        return salida.getvalue(), "image/jpeg"
    except Exception:
        return datos, mime


def paginas_como_imagenes(ruta, max_paginas=3):
    """Devuelve [(bytes, mime), ...] del PDF o de la foto. Nunca lanza.

    Se envía JPEG de 200 ppp (máx. 2000 px de lado): pesa mucho menos que el PNG
    y Gemini lo procesa más rápido, manteniendo legibles los importes y el N°.
    """
    ruta = str(ruta or "").strip()
    if not ruta or not os.path.exists(ruta):
        return [], "No se encontró el archivo: %s" % ruta
    extension = os.path.splitext(ruta)[1].lower()
    if extension in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"):
        try:
            with open(ruta, "rb") as archivo:
                contenido = archivo.read()
        except Exception as e:
            return [], "No se pudo leer la imagen: %s" % e
        mime = "image/jpeg"
        if extension == ".png":
            mime = "image/png"
        elif extension == ".webp":
            mime = "image/webp"
        try:
            from PIL import Image
            if _imagen_casi_blanca(Image.open(io.BytesIO(contenido))):
                return [], ("La imagen está en blanco o no se ve el comprobante. "
                            "Vuelva a tomar la foto con buena luz y el documento completo.")
        except Exception:
            pass
        contenido, mime = _preparar_foto(contenido, mime)
        return [(contenido, mime)], ""

    try:
        import fitz  # PyMuPDF
    except Exception as e:
        return [], "Falta PyMuPDF para leer el PDF: %s" % e

    imagenes = []
    try:
        documento = fitz.open(ruta)
        try:
            total = min(max(1, int(max_paginas or 1)), int(documento.page_count))
            for indice in range(total):
                pagina = documento[indice]
                pix = pagina.get_pixmap(dpi=200)
                try:
                    from PIL import Image
                    imagen = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    if _imagen_casi_blanca(imagen):
                        continue          # página en blanco: no se manda a la IA
                    imagen = _limitar_imagen(imagen, 2000)
                    salida = io.BytesIO()
                    imagen.save(salida, format="JPEG", quality=90)
                    imagenes.append((salida.getvalue(), "image/jpeg"))
                except Exception:
                    # Respaldo: PNG nativo si la conversión a JPEG fallara.
                    imagenes.append((pix.tobytes("png"), "image/png"))
        finally:
            documento.close()
    except Exception as e:
        return [], "No se pudo convertir el PDF en imágenes: %s" % e
    if not imagenes:
        return [], "El PDF no tiene páginas legibles (están en blanco o no tienen el comprobante)."
    return imagenes, ""


# =========================================================
# 🧠 PROMPT
# =========================================================
PROMPT = (
    "Eres un experto lector OCR de comprobantes de pago peruanos: facturas, "
    "boletas de venta, recibos por honorarios y tickets. La imagen puede ser una "
    "foto de teléfono, un PDF o un escaneo; puede estar torcida o algo borrosa. "
    "Devuelve SOLO un JSON válido, sin markdown ni texto adicional, con estas "
    "claves exactas:\n"
    '- "tipo": "factura", "boleta", "recibo_honorarios", "nota_credito" u "otro".\n'
    '- "titulo": título literal del documento (ej. "FACTURA ELECTRÓNICA", '
    '"BOLETA DE VENTA", "RECIBO POR HONORARIOS"); si no se ve, "".\n'
    '- "serie": serie del documento tal como está impresa (ej. "F001", "B001", "E001").\n'
    '- "correlativo": número correlativo EXACTAMENTE como está impreso, sin agregar ceros (ej. "166").\n'
    '- "numero_documento": serie y correlativo juntos como están impresos (ej. "E001-166").\n'
    '- "fecha": fecha de EMISIÓN en DD/MM/AAAA. Si no se ve, "".\n'
    '- "dias_credito": número de días de crédito (0 si es contado; 30, 60, 90, etc. si indica crédito). Si no se ve, 0.\n'
    '- "ruc_proveedor": los 11 dígitos del RUC del EMISOR (proveedor). Si no se ve, "".\n'
    '- "proveedor": razón social del EMISOR tal como está impresa. Si no se ve, "".\n'
    '- "ruc_cliente": los 11 dígitos del RUC del RECEPTOR o ADQUIRIENTE (la empresa compradora). Si no se ve, "".\n'
    '- "cliente": razón social del RECEPTOR o ADQUIRIENTE. Si no se ve, "".\n'
    '- "total": importe TOTAL a pagar CON IGV incluido, número decimal (ej. 1180.00). Si no se ve, 0.\n'
    '- "subtotal": valor de venta GRAVADO SIN IGV (Op. Gravada), número decimal. Si no se ve, 0.\n'
    '- "op_gravada": importe de la Operación Gravada (base que sí lleva IGV). Si no se ve, 0.\n'
    '- "op_exonerada": importe de la Operación Exonerada (parte que NO lleva IGV). Si no se ve, 0.\n'
    '- "igv": importe del IGV, número decimal. Si no se ve, 0.\n'
    '- "igv_porcentaje": 18, 10.5, 10 o 0, según el comprobante (restaurantes pueden usar 10.5 o 10).\n'
    '- "recargo_consumo": importe del recargo al consumo si está impreso, si no 0.\n'
    '- "retencion": importe de la retención (recibo por honorarios), si no 0.\n'
    '- "retencion_porcentaje": 8 si el recibo por honorarios indica retención del 8%, si no 0.\n'
    '- "neto_recibido": importe del "Total Neto Recibido" en un recibo por honorarios, si no 0.\n'
    '- "detraccion": importe de la detracción si está impreso (ej. 377.60), si no 0.\n'
    '- "detraccion_porcentaje": 10 (o el % impreso) si el documento tiene detracción, si no 0.\n'
    '- "moneda": "PEN" o "USD".\n'
    '- "confianza": número de 0 a 1 con tu seguridad en la lectura.\n'
    "Reglas obligatorias:\n"
    "- NO inventes datos. Si un campo no se ve, déjalo vacío o 0.\n"
    "- Los montos van como número con punto decimal, sin símbolo de moneda ni comas de miles.\n"
    "- El N° de documento NO se completa con ceros: cópialo exactamente como está impreso.\n"
    "- La fecha debe ser la de EMISIÓN, no la de vencimiento ni la de pago.\n"
    "- Si dice «Crédito a 30 días», «Plazo 30 días», «30 días» o similar, extrae 30 en \"dias_credito\"; "
    "si dice «Contado» o no se ve, 0.\n"
    "- El RUC del proveedor es el del EMISOR (membrete, arriba); el del cliente es el del RECEPTOR.\n"
    "- Si el documento es una factura, el total incluye IGV. Si es boleta, el total es el importe "
    "cobrado. Si es recibo por honorarios, el total es el importe por honorarios ANTES de la "
    "retención (el que figura como \"Total por honorarios\" o \"Importe total\"), y la retención "
    "va aparte en \"retencion\".\n"
    "- Si el N° de documento empieza con 'E' o el documento dice «RECIBO POR HONORARIOS», "
    "el tipo es \"recibo_honorarios\", aunque tenga una tabla que parezca factura. En un "
    "recibo por honorarios el IGV es 0.\n"
    "- En un recibo por honorarios, el rótulo impreso «Retención (8%) I.R.» NO significa que "
    "se haya retenido. Usa el importe de esa línea: si dice S/ 0.00 (o «(0.00)»), la retención "
    "es 0 y el tipo es «Recibo por Honorarios (Sin Retención)»; si el importe es mayor a 0, "
    "la retención es 8%. También puedes comparar el «Total Neto Recibido» con el «Total por "
    "honorarios».\n"
    "- En una factura, la tasa de IGV se deduce de los importes: IGV / subtotal. Si la tasa "
    "es 10%, el tipo es «Factura (10% IGV)»; si es 10.5%, «Factura (10.5% IGV) Restaurantes»; "
    "si es 18%, «Factura (18% IGV)». No asumas 10.5% solo porque el proveedor sea restaurante.\n"
    "- El TÍTULO manda sobre el número: si el documento dice «FACTURA ELECTRÓNICA», es factura "
    "aunque su número empiece con E. Solo es recibo por honorarios si el título dice «RECIBO "
    "POR HONORARIOS» o si sus conceptos son honorarios.\n"
    "- Si el documento muestra «Detracción» con un porcentaje (por ejemplo 10.00%) y un monto "
    "(por ejemplo S/ 377.60), extrae ese porcentaje en \"detraccion_porcentaje\" y el monto en "
    "\"detraccion\".\n"
    "- Si dice «Operación sujeta a detracción» sin porcentaje, usa 12% y calcula el monto sobre el total. "
    "La retención del 8% de un recibo por honorarios NO es detracción.\n"
    "- No confundas el número de resolución de autorización, el código de barras ni el N° de orden "
    "con el N° del comprobante."
)

PROMPT_PAGO = (
    "Eres un lector OCR de comprobantes de pago peruanos: constancias de transferencia, "
    "vouchers de depósito, comprobantes de pago, capturas de banca móvil (Yape/Plin) y cheques. "
    "La imagen puede ser una foto de teléfono, un PDF o un escaneo; puede estar torcida o algo borrosa. "
    "Devuelve SOLO un JSON válido, sin markdown ni texto adicional, con estas claves exactas:\n"
    '- "tipo": "transferencia", "deposito", "pago", "yape", "plin", "cheque" u "otro".\n'
    '- "fecha": fecha de la OPERACIÓN en DD/MM/AAAA. Si no se ve, "".\n'
    '- "monto": importe transferido/pagado SIN la comisión, número decimal (ej. 3271.00). Si no se ve, 0.\n'
    '- "comision": comisión o ITF impresa, número decimal (ej. 4.80). Si no se ve, 0.\n'
    '- "total_cobrado": importe total debitado si el comprobante lo muestra (transferencia + comisión), '
    "número decimal. Si no se ve, 0.\n"
    '- "operacion": número de operación / transacción / referencia / constancia, tal como está impreso, '
    "sin agregar ceros (ej. \"06893632\"). Si no se ve, \"\".\n"
    '- "referencia": número de comprobante / transferencia / documento si aparece con una etiqueta '
    'distinta de "operación"; si no, "".\n'
    '- "beneficiario": nombre de la persona o empresa a la que se ENVIÓ/TRANSFIRIÓ '
    "(«Enviado a», «Beneficiario», «Destinatario»). Si no se ve, \"\".\n"
    '- "ordenante": nombre de quien ENVÍA/PAGA («Desde», «Ordenante», «Remitente», '
    "«Pagador»). Si no se ve, \"\". No pongas números de cuenta ni el banco.\n"
    '- "titular": nombre del TITULAR de la cuenta o del comprobante («Titular», '
    "«Titular de la cuenta»). NO lo confundas con «Pagado a»/«Beneficiario». Si no se ve, \"\".\n"
    '- "banco": banco o entidad (ej. "BCP", "BBVA", "INTERBANK"). Si no se ve, "".\n'
    '- "cuenta_origen": cuenta de origen si se ve. Si no, "".\n'
    '- "cuenta_destino": cuenta de destino si se ve. Si no, "".\n'
    '- "moneda": "PEN" o "USD".\n'
    '- "confianza": número de 0 a 1 con tu seguridad en la lectura.\n'
    "Reglas obligatorias:\n"
    "- NO inventes datos. Si un campo no se ve, déjalo vacío o 0.\n"
    "- Si el comprobante muestra un «Total cobrado» que incluye la comisión, el monto es el "
    "importe transferido SIN la comisión y la comisión va aparte en \"comision\".\n"
    "- Verifica la comisión: si ves «Comisión» y «Total cobrado», debe cumplirse "
    "comisión = total cobrado - monto. Usa esa diferencia exacta y no confundas "
    "la comisión con otros números pequeños del voucher.\n"
    "- Los montos van como número con punto decimal, sin símbolo de moneda ni comas de miles.\n"
    "- La fecha debe ser la de la OPERACIÓN, no la de impresión ni la de vencimiento.\n"
    "- El número de operación NO se completa con ceros: cópialo exactamente como está impreso.\n"
    "- No confundas el número de cuenta, el código de barras ni el RUC con el número de operación."
)


# =========================================================
# 🔢 NORMALIZACIÓN
# =========================================================
def _sin_acentos(texto):
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in texto if not unicodedata.combining(c))


def _monto(valor):
    """Convierte a float tolerando S/, comas y puntos de miles."""
    if valor is None:
        return 0.0
    if isinstance(valor, (int, float)):
        try:
            return round(float(valor), 2)
        except Exception:
            return 0.0
    texto = str(valor).strip()
    if not texto:
        return 0.0
    texto = (texto.replace("S/", "").replace("s/", "").replace("$", "")
             .replace(" ", "").replace("\u00a0", ""))
    texto = texto.replace("O", "0").replace("o", "0")
    texto = re.sub(r"[^0-9.,\-]", "", texto)
    if not texto or not re.search(r"\d", texto):
        return 0.0
    negativo = texto.startswith("-")
    texto = texto.lstrip("-")
    if "," in texto and "." in texto:
        if texto.rfind(",") > texto.rfind("."):
            texto = texto.replace(".", "").replace(",", ".")
        else:
            texto = texto.replace(",", "")
    elif "," in texto:
        partes = texto.split(",")
        if len(partes) == 2 and len(partes[1]) == 3 and partes[0] == "0":
            texto = "0." + partes[1]                # 0,105 -> 0.105
        elif len(partes) == 2 and len(partes[1]) == 3 and 1 <= len(partes[0]) <= 3:
            texto = "".join(partes)                 # 1,180 -> 1180
        elif len(partes) == 2 and 1 <= len(partes[1]) <= 2:
            texto = partes[0] + "." + partes[1]     # 1180,50 -> 1180.50
        else:
            texto = "".join(partes)
    elif texto.count(".") > 1:
        partes = texto.split(".")
        texto = "".join(partes[:-1]) + "." + partes[-1]
    try:
        numero = float(texto)
    except Exception:
        digitos = re.sub(r"\D", "", texto)
        numero = float(digitos) if digitos else 0.0
    if negativo:
        numero = -numero
    return round(numero, 2)


def _fecha(valor):
    """Devuelve DD/MM/AAAA (o '' si no se pudo)."""
    texto = str(valor or "").strip()
    if not texto:
        return ""
    m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", texto)
    if m:
        anio, mes, dia = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mes <= 12 and 1 <= dia <= 31:
            return "%02d/%02d/%04d" % (dia, mes, anio)
    m = re.search(r"(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{2,4})", texto)
    if m:
        dia, mes, anio = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if anio < 100:
            anio += 2000
        if 1 <= mes <= 12 and 1 <= dia <= 31:
            return "%02d/%02d/%04d" % (dia, mes, anio)
    meses = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
             "julio": 7, "agosto": 8, "setiembre": 9, "septiembre": 9, "octubre": 10,
             "noviembre": 11, "diciembre": 12}
    m = re.search(r"(\d{1,2})\s*(?:de\s+)?([A-Za-zÁÉÍÓÚáéíóú]+)\s*(?:de(?:l)?\s+)?(\d{4})",
                  texto, re.IGNORECASE)
    if m and _sin_acentos(m.group(2)).lower() in meses:
        dia = int(m.group(1))
        if 1 <= dia <= 31:
            return "%02d/%02d/%04d" % (dia, meses[_sin_acentos(m.group(2)).lower()],
                                       int(m.group(3)))
    return ""


def _serie_ocr(serie):
    """Corrige letras que el OCR confunde con dígitos (EOOI -> E001)."""
    tabla = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "|": "1",
                           "S": "5", "Z": "2", "G": "6", "A": "4", "T": "7", "B": "8"})
    serie = re.sub(r"[^A-Z0-9]", "", str(serie or "").upper())
    if not serie:
        return ""
    return serie[:1] + serie[1:].translate(tabla) if len(serie) > 1 else serie


def _variantes_numero_en_texto(texto):
    """N° de comprobante impresos en un texto OCR (para comparar con la IA)."""
    salida = []
    patron = re.compile(r"\b([EFB][A-Z0-9]{3})\s*[-\u2013\u2014.:]?\s*(\d{1,12})\b")
    for m in patron.finditer(str(texto or "").upper()):
        serie = _serie_ocr(m.group(1))
        correlativo = m.group(2)
        salida.append((serie, correlativo))
    return salida


def _numero_documento(crudo, texto_ocr=""):
    """N° completo, conservando los ceros y la forma impresa.

    Prioriza el texto OCR (lo que está impreso) cuando coincide con la IA; así
    una factura que dice E001-166 no se convierte en E001-00000166.
    """
    numero = str(crudo.get("numero_documento") or "").strip().upper()
    numero = numero.replace("\u2013", "-").replace("\u2014", "-").replace("_", "-")
    numero = re.sub(r"\s+", " ", numero).strip()
    serie_ia = _serie_ocr(crudo.get("serie"))
    correlativo_ia = re.sub(r"\D", "", str(crudo.get("correlativo") or ""))

    # Dos fuentes: el N° completo y la serie/correlativo por separado.
    candidatos = []
    m = re.fullmatch(r"([A-Z0-9]{1,5})\s*[-\u2013\u2014.:]\s*([0-9]{1,12})", numero)
    if not m:
        m = re.fullmatch(r"([A-Z0-9]{4})\s*([0-9]{1,12})", numero)
    if m:
        candidatos.append((_serie_ocr(m.group(1)), m.group(2)))
    if serie_ia and correlativo_ia:
        candidatos.append((serie_ia, correlativo_ia))
    if not candidatos:
        return numero

    # Si las dos fuentes son el mismo comprobante, se usa el correlativo MÁS
    # CORTO: así E001-166 no se convierte en E001-00000166 (la IA a veces
    # agrega ceros que no están impresos).
    serie, correlativo = candidatos[0]
    if len(candidatos) > 1:
        serie_b, correlativo_b = candidatos[1]
        try:
            mismo = (serie[:1] == serie_b[:1] and int(correlativo) == int(correlativo_b))
        except Exception:
            mismo = False
        if mismo:
            if len(correlativo_b) < len(correlativo):
                serie, correlativo = serie_b, correlativo_b

    # ¿El texto OCR muestra el mismo correlativo con menos ceros? Se usa ese.
    try:
        valor = int(correlativo)
    except Exception:
        valor = None
    if valor is not None:
        for serie_txt, correlativo_txt in _variantes_numero_en_texto(texto_ocr):
            try:
                if int(correlativo_txt) == valor and serie_txt[:1] == serie[:1]:
                    if len(correlativo_txt) < len(correlativo):
                        correlativo = correlativo_txt
                    break
            except Exception:
                continue
    return "%s-%s" % (serie, correlativo)


def _tipo_programa(crudo, numero, texto_ocr=""):
    """Tipo de documento con los nombres exactos que usa el módulo de Compras."""
    tipo = _sin_acentos(str(crudo.get("tipo") or "")).lower()
    texto = _sin_acentos(str(texto_ocr or "")).lower()
    igv_pct = _monto(crudo.get("igv_porcentaje"))
    recargo = _monto(crudo.get("recargo_consumo"))
    total = _monto(crudo.get("total"))
    base = _monto(crudo.get("subtotal"))
    igv = _monto(crudo.get("igv"))

    es_restaurante = (recargo > 0 or abs(igv_pct - 10.5) < 0.6
                      or "restaurante" in texto
                      or "recargo al consumo" in texto)
    # Si no dijo el porcentaje, se deduce del IGV leído.
    if not es_restaurante and base > 0 and igv > 0 and abs(igv / base - 0.105) <= 0.012:
        es_restaurante = True

    numero_txt = str(numero or "").upper().strip()
    titulo = _sin_acentos(str(crudo.get("titulo") or "")).lower()
    detraccion = _monto(crudo.get("detraccion"))
    # 🧾 El TÍTULO manda sobre la serie: hay facturas con número E (ej. E001-410)
    #    y también recibos por honorarios con serie E. La detracción solo existe
    #    en facturas, así que también es una señal fuerte.
    titulo_factura = "factura" in titulo
    titulo_boleta = "boleta" in titulo
    titulo_rh = ("honorario" in titulo
                 or "recibo por honorarios" in titulo
                 or "recibo de honorarios" in titulo)
    # 📄 Si el texto real del PDF/OCR trae el título, manda sobre la IA.
    texto_rh = ("recibo por honorarios" in texto
                or "recibo de honorarios" in texto)
    texto_factura = ("factura electronica" in texto or "factura" in texto)
    if texto_rh:
        titulo_rh, titulo_factura = True, False
    elif texto_factura:
        titulo_factura, titulo_rh = True, False
    if titulo_rh:
        es_recibo_honorarios = True
    elif titulo_factura or titulo_boleta or detraccion > 0:
        es_recibo_honorarios = False
    elif ("honorario" in tipo
          or "recibo por honorarios" in texto
          or "recibo de honorarios" in texto):
        es_recibo_honorarios = True
    elif numero_txt.startswith("E"):
        # Sin título y sin detracción: la serie E se trata como recibo por
        # honorarios (comportamiento anterior para los RH escaneados).
        es_recibo_honorarios = True
    else:
        es_recibo_honorarios = False
    if es_recibo_honorarios:
        retencion = _monto(crudo.get("retencion"))
        neto = _monto(crudo.get("neto_recibido"))
        total_rh = _monto(crudo.get("total"))
        # 🧾 El formato del RH trae impreso «Retención (8%) I.R.» aunque el
        #    importe sea 0.00. La retención real se reconoce por el importe
        #    retenido o por la diferencia entre el total y el neto recibido.
        if retencion <= 0 and neto > 0 and total_rh > 0:
            diferencia = round(total_rh - neto, 2)
            if diferencia > 0.01:
                retencion = diferencia
        if retencion > 0:
            return "Recibo por Honorarios (8% Retención)"
        return "Recibo por Honorarios (Sin Retención)"
    if "boleta" in tipo or numero_txt.startswith("B") or titulo_boleta:
        # 🧾 Hay boletas con IGV (18%) y boletas sin IGV. Se decide por los
        #    importes impresos, no solo por el título.
        if igv > 0.01 or (base > 0 and igv > 0 and (igv / base) > 0.05):
            return "Boleta (18% IGV)"
        return "Boleta (Sin IGV)"
    if "factura" in tipo or numero_txt.startswith("F") or titulo_factura or detraccion > 0:
        # 🧮 La tasa real se deduce de los importes impresos (IGV / base), no
        #    solo del rubro del proveedor: hay restaurantes con 10%, 10.5% o 18%.
        tasa_doc = 0.0
        if base > 0 and igv > 0:
            tasa_doc = (igv / base) * 100.0
        elif igv_pct > 0:
            tasa_doc = igv_pct
        if abs(tasa_doc - 10.0) <= 0.25:
            return "Factura (10% IGV)"
        if es_restaurante or abs(tasa_doc - 10.5) <= 0.6:
            return "Factura (10.5% IGV) Restaurantes"
        return "Factura (18% IGV)"
    return "Factura (18% IGV)"


def normalizar_datos(crudo, texto_ocr=""):
    """Convierte el JSON de la IA al formato que usa el formulario de Compras."""
    crudo = crudo or {}
    numero = _numero_documento(crudo, texto_ocr)
    tipo_documento = _tipo_programa(crudo, numero, texto_ocr)

    total = _monto(crudo.get("total"))
    subtotal = _monto(crudo.get("subtotal"))
    igv = _monto(crudo.get("igv"))
    recargo = _monto(crudo.get("recargo_consumo"))
    op_exonerada = _monto(crudo.get("op_exonerada"))
    op_gravada = _monto(crudo.get("op_gravada"))
    if op_gravada > 0:
        subtotal = op_gravada
    es_factura = (tipo_documento.startswith("Factura")
                  or (tipo_documento.startswith("Boleta") and "18%" in tipo_documento))
    tasa = 0.105 if "10.5%" in tipo_documento else (
        0.10 if "10%" in tipo_documento else 0.18)

    # 🧮 El programa calcula la base y el IGV a partir del TOTAL con IGV.
    #    La Op. Exonerada no lleva IGV: se resta antes de calcular la base.
    if es_factura:
        if total <= 0 and subtotal > 0:
            total = round(subtotal + op_exonerada + igv, 2)
        if total > 0:
            if (op_exonerada > 0 and subtotal > 0 and igv > 0
                    and abs(subtotal + igv + op_exonerada - total) <= 0.10):
                pass          # base gravada + IGV + exonerada = total impreso
            elif subtotal > 0 and igv > 0 and op_exonerada <= 0 \
                    and abs(subtotal + igv - total) <= 0.10:
                pass
            elif op_exonerada > 0:
                base = round((total - op_exonerada - recargo) / (1.0 + tasa), 2)
                subtotal, igv = base, round(total - op_exonerada - base - recargo, 2)
            elif subtotal > 0 and abs(subtotal * (1.0 + tasa) - total) <= 0.10:
                igv = round(total - subtotal, 2)
            else:
                # 🍽️ En restaurantes el total incluye el recargo al consumo (no
                #    gravado): la base se deduce quitando primero ese recargo.
                base = round((total - recargo) / (1.0 + tasa), 2) if recargo > 0 \
                    else round(total / (1.0 + tasa), 2)
                subtotal, igv = base, round(total - base - recargo, 2)
        elif subtotal > 0:
            total = round(subtotal + igv + op_exonerada, 2)
    else:
        if total <= 0 and subtotal > 0:
            total = subtotal + op_exonerada
        subtotal, igv = total - op_exonerada, 0.0

    proveedor = " ".join(str(crudo.get("proveedor") or "").split()).strip()
    cliente = " ".join(str(crudo.get("cliente") or "").split()).strip()
    ruc_proveedor = re.sub(r"\D", "", str(crudo.get("ruc_proveedor") or ""))
    ruc_cliente = re.sub(r"\D", "", str(crudo.get("ruc_cliente") or ""))
    titulo = " ".join(str(crudo.get("titulo") or "").split()).strip()
    detraccion = _monto(crudo.get("detraccion"))
    detraccion_pct = _monto(crudo.get("detraccion_porcentaje"))
    tipo_crudo = _sin_acentos(str(crudo.get("tipo") or "")).lower()
    no_soportado = "nota" in tipo_crudo or "credito" in tipo_crudo

    datos = {
        "tipo_documento": ("Nota de Crédito" if no_soportado else tipo_documento),
        "numero": numero,
        "fecha": _fecha(crudo.get("fecha")),
        "dias_credito": int(_monto(crudo.get("dias_credito"))),
        "proveedor": proveedor,
        "ruc": ruc_proveedor,
        "cliente_nombre": cliente,
        "cliente_ruc": ruc_cliente,
        "subtotal": round(subtotal, 2),
        "igv": round(igv, 2),
        "total": round(total, 2),
        "op_gravada": round(subtotal, 2),
        "op_exonerada": round(op_exonerada, 2),
        "recargo": round(recargo, 2),
        "titulo": titulo,
        "detraccion": round(detraccion, 2),
        "detraccion_porcentaje": round(detraccion_pct, 2),
        "moneda": str(crudo.get("moneda") or "PEN").strip().upper()[:3],
        "confianza": _monto(crudo.get("confianza")),
        "fuente": "IA Gemini",
        "fecha_texto": str(crudo.get("fecha") or "").strip(),
        "no_soportado": no_soportado,
        "motivo_no_soportado": ("Es una nota de crédito: regístrela en Compras → "
                                "Notas de Crédito." if no_soportado else ""),
    }
    return datos


def _numero_operacion(valor):
    """N° de operación limpio (sin el rótulo «OPERACIÓN:», conservando sus ceros)."""
    texto = str(valor or "").strip()
    texto = re.sub(
        r"^(?:N[°ºo.]?\s*|NRO\.?\s*|NUMERO\s+|NÚMERO\s+|OPERACI[OÓ]N\s*|"
        r"TRANSACCI[OÓ]N\s*|REFERENCIA\s*|CONSTANCIA\s*)\s*[:\-]?\s*",
        "", texto, flags=re.IGNORECASE)
    texto = texto.strip(" :-.")
    texto = re.sub(r"\s+", "", texto)
    return texto


def normalizar_pago(crudo, texto_ocr=""):
    """Convierte el JSON de la IA de un comprobante de pago al formato de los módulos."""
    crudo = crudo or {}
    datos = {
        "tipo": _sin_acentos(str(crudo.get("tipo") or "")).strip().lower(),
        "fecha": _fecha(crudo.get("fecha")),
        "monto": _monto(crudo.get("monto")),
        "comision": _monto(crudo.get("comision")),
        "total_cobrado": _monto(crudo.get("total_cobrado")),
        "operacion": _numero_operacion(crudo.get("operacion")),
        "referencia": _numero_operacion(
            crudo.get("referencia") or crudo.get("numero_comprobante")
            or crudo.get("comprobante") or crudo.get("numero_documento") or ""),
        "beneficiario": " ".join(str(crudo.get("beneficiario") or "").split()).strip(),
        "ordenante": " ".join(str(crudo.get("ordenante") or "").split()).strip(),
        "titular": " ".join(str(crudo.get("titular") or "").split()).strip(),
        "banco": str(crudo.get("banco") or "").strip(),
        "cuenta_origen": str(crudo.get("cuenta_origen") or "").strip(),
        "cuenta_destino": str(crudo.get("cuenta_destino") or "").strip(),
        "moneda": str(crudo.get("moneda") or "PEN").strip().upper()[:3],
        "confianza": _monto(crudo.get("confianza")),
        "fuente": "IA Gemini",
        "texto": texto_ocr,
    }
    # 🧮 Si el voucher imprime «Total cobrado», la comisión SIEMPRE es la
    #    diferencia con el monto transferido. Esto corrige lecturas erróneas
    #    de la comisión (ej. 4.80 leído como 4.24) cuando el total es 112.56.
    try:
        if (datos["monto"] > 0
                and datos["total_cobrado"] > datos["monto"]):
            datos["comision"] = round(datos["total_cobrado"] - datos["monto"], 2)
    except Exception:
        pass
    return datos


def _pago_completo(datos):
    """True si ya tiene fecha, monto y N° de operación."""
    if not datos:
        return False
    try:
        monto = float(datos.get("monto") or 0)
    except Exception:
        monto = 0.0
    return bool(str(datos.get("fecha") or "").strip()
                and monto > 0
                and str(datos.get("operacion") or "").strip())


def _puntaje_pago(datos):
    """Puntaje para quedarse con la mejor lectura de un comprobante de pago."""
    if not datos:
        return -1
    puntos = 0
    if str(datos.get("fecha") or "").strip():
        puntos += 3
    try:
        if float(datos.get("monto") or 0) > 0:
            puntos += 4
    except Exception:
        pass
    if str(datos.get("operacion") or "").strip():
        puntos += 3
    if str(datos.get("banco") or "").strip():
        puntos += 1
    try:
        puntos += int(float(datos.get("confianza") or 0) * 5)
    except Exception:
        pass
    return puntos


# =========================================================
# 🚀 LECTURA
# =========================================================
def _json_de_texto(texto):
    """Extrae el primer objeto JSON de la respuesta del modelo."""
    limpio = str(texto or "").strip()
    limpio = re.sub(r"^```(?:json)?\s*", "", limpio, flags=re.IGNORECASE)
    limpio = re.sub(r"\s*```$", "", limpio)
    try:
        datos = json.loads(limpio)
        return datos if isinstance(datos, dict) else None
    except Exception:
        pass
    m = re.search(r"\{.*\}", limpio, re.DOTALL)
    if m:
        try:
            datos = json.loads(m.group(0))
            return datos if isinstance(datos, dict) else None
        except Exception:
            return None
    return None


def _resultado_completo(datos):
    """True si la lectura tiene los datos mínimos para no probar otro modelo."""
    if not datos:
        return False
    if datos.get("no_soportado"):
        return True
    if not str(datos.get("numero") or "").strip():
        return False
    if not str(datos.get("fecha") or "").strip():
        return False
    try:
        if float(datos.get("total") or 0) <= 0:
            return False
    except Exception:
        return False
    if len(re.sub(r"\D", "", str(datos.get("ruc") or ""))) != 11:
        return False
    # Si la IA declaró poca confianza, se prueba el modelo grande antes de aceptar.
    try:
        confianza = float(datos.get("confianza") or 0)
        if confianza and confianza < 0.40:
            return False
    except Exception:
        pass
    return True


def _puntaje_datos(datos):
    """Puntaje para quedarse con la mejor lectura cuando ninguna está completa."""
    if not datos:
        return -1
    puntos = 0
    for clave, peso in (("numero", 4), ("fecha", 3), ("proveedor", 2),
                        ("ruc", 3), ("cliente_nombre", 2), ("cliente_ruc", 3)):
        if str(datos.get(clave) or "").strip():
            puntos += peso
    try:
        if float(datos.get("total") or 0) > 0:
            puntos += 4
        puntos += int(float(datos.get("confianza") or 0) * 5)
    except Exception:
        pass
    return puntos


def leer_comprobante(ruta, config=None, max_paginas=3, cliente=None,
                     timeout_ms=25000, texto_ocr=""):
    """Lee un comprobante con Gemini y devuelve un dict con 'ok' y 'datos'.

    'cliente' es opcional y sirve para las pruebas (un objeto con
    models.generate_content). En producción se crea solo con la clave.
    """
    global ULTIMO_ERROR, ULTIMO_MODELO
    ULTIMO_ERROR, ULTIMO_MODELO = "", ""
    inicio = time.time()

    def _cerrar(res):
        res["segundos"] = round(max(0.0, time.time() - inicio), 1)
        return res

    ruta = str(ruta or "").strip()
    resultado = {"ok": False, "datos": None, "crudo": None, "texto": "",
                 "modelo": "", "origen_clave": "", "error": "",
                 "clave_configurada": False, "segundos": 0.0, "modelo_segundos": 0.0}
    if not ruta or not os.path.exists(ruta):
        resultado["error"] = "No se encontró el archivo: %s" % ruta
        ULTIMO_ERROR = resultado["error"]
        return _cerrar(resultado)

    cfg = _leer_config(config)
    clave, origen = obtener_clave(cfg)
    resultado["clave_configurada"] = bool(clave)
    resultado["origen_clave"] = origen
    if cliente is None and not clave:
        resultado["error"] = (
            "Falta la clave de Google Gemini (GEMINI_API_KEY).\n"
            "Configúrela en Ajustes → Configuración General (sección IA) "
            "o en la variable de entorno GEMINI_API_KEY.")
        ULTIMO_ERROR = resultado["error"]
        return _cerrar(resultado)

    # 📷 Primero se prepara la imagen: si está en blanco o no se puede leer, se
    #    responde de inmediato sin crear el cliente ni llamar a Google.
    imagenes, error_imagen = paginas_como_imagenes(ruta, max_paginas=max_paginas)
    if not imagenes:
        resultado["error"] = error_imagen or "No se pudo preparar el documento."
        ULTIMO_ERROR = resultado["error"]
        return _cerrar(resultado)

    if cliente is None:
        try:
            cliente = crear_cliente(clave, timeout_ms=timeout_ms)
        except Exception as e:
            resultado["error"] = "No se pudo iniciar Google Gemini: %s" % e
            ULTIMO_ERROR = resultado["error"]
            return _cerrar(resultado)
    else:
        resultado["clave_configurada"] = True

    try:
        from google.genai import types
        partes = [types.Part.from_bytes(data=datos, mime_type=mime)
                  for datos, mime in imagenes]
    except Exception as e:
        resultado["error"] = "No se pudo preparar la imagen para la IA: %s" % e
        ULTIMO_ERROR = resultado["error"]
        return _cerrar(resultado)

    errores = []
    modelos = _modelos(cfg)
    mejor = None  # (puntaje, modelo, datos, crudo, texto, segundos)
    deadline = time.time() + 12.0
    abortar_por_clave = False
    fallos_sin_datos = 0

    def _considerar(modelo, datos, crudo, texto, segundos):
        """Guarda la mejor lectura incompleta para no perder el resultado."""
        nonlocal mejor
        puntaje = _puntaje_datos(datos)
        if mejor is None or puntaje > mejor[0]:
            mejor = (puntaje, modelo, datos, crudo, texto, segundos)

    for modelo in modelos:
        if time.time() > deadline - 3:
            errores.append("tiempo máximo de lectura alcanzado")
            break
        _t_modelo = time.time()
        try:
            respuesta = _generar(cliente, modelo, [PROMPT] + partes)
            texto = (getattr(respuesta, "text", "") or "").strip()
            if not texto:
                errores.append("%s: respuesta vacía" % modelo)
                fallos_sin_datos += 1
                if fallos_sin_datos >= 2:
                    break
                continue
            crudo = _json_de_texto(texto)
            if not crudo:
                errores.append("%s: la IA no devolvió un JSON válido" % modelo)
                fallos_sin_datos += 1
                if fallos_sin_datos >= 2:
                    break
                continue
            datos = normalizar_datos(crudo, texto_ocr=texto_ocr)
            datos["texto"] = texto_ocr
            segundos = round(max(0.0, time.time() - _t_modelo), 1)
            if _resultado_completo(datos):
                ULTIMO_MODELO = modelo
                resultado.update({
                    "ok": True,
                    "datos": datos,
                    "crudo": crudo,
                    "texto": texto,
                    "modelo": modelo,
                    "error": "",
                    "modelo_segundos": segundos,
                })
                return _cerrar(resultado)
            # Si el modelo no leyó NADA (foto borrosa o imagen que no es un
            # comprobante), no se insiste con todos los modelos: con dos
            # intentos sin datos se corta.
            if _puntaje_datos(datos) < 4:
                fallos_sin_datos += 1
                errores.append("%s: sin datos legibles" % modelo)
                if fallos_sin_datos >= 2:
                    break
                continue
            fallos_sin_datos = 0
            errores.append("%s: datos incompletos" % modelo)
            _considerar(modelo, datos, crudo, texto, segundos)
        except Exception as e:
            detalle_error = str(e)
            errores.append("%s: %s" % (modelo, detalle_error[:180]))
            # ⏱️ Si el modelo no respondió a tiempo, otro modelo grande
            #    probablemente también se cuelgue: se corta para no esperar
            #    otro minuto.
            if any(marca in detalle_error.lower() for marca in (
                    "504", "deadline_exceeded", "deadline exceeded",
                    "timeout", "timed out")):
                break
            # 🔑 Si la clave es inválida o no tiene permiso, no se prueban más
            #    modelos: se corta y se usa el OCR del sistema de inmediato.
            if any(marca in detalle_error for marca in (
                    "401", "UNAUTHENTICATED", "API key not valid", "API_KEY_INVALID",
                    "PERMISSION_DENIED", "403")):
                abortar_por_clave = True
                break
            # Dos modelos seguidos sin datos (errores/vacíos): se corta.
            fallos_sin_datos += 1
            if fallos_sin_datos >= 2:
                break

    # Solo si ninguna lectura quedó completa, se prueban los modelos que la
    # clave tenga disponibles (una sola consulta, cacheada).
    if (cliente is not None and not abortar_por_clave
            and mejor is not None and mejor[0] < 12 and time.time() < deadline - 3):
        for modelo in _modelos_descubiertos(cliente):
            if modelo in modelos:
                continue
            if time.time() > deadline - 3:
                errores.append("tiempo máximo de lectura alcanzado")
                break
            try:
                _t_modelo = time.time()
                respuesta = _generar(cliente, modelo, [PROMPT] + partes)
                texto = (getattr(respuesta, "text", "") or "").strip()
                crudo = _json_de_texto(texto)
                if not crudo:
                    errores.append("%s: sin JSON" % modelo)
                    fallos_sin_datos += 1
                    if fallos_sin_datos >= 2:
                        break
                    continue
                datos = normalizar_datos(crudo, texto_ocr=texto_ocr)
                datos["texto"] = texto_ocr
                segundos = round(max(0.0, time.time() - _t_modelo), 1)
                if _resultado_completo(datos):
                    ULTIMO_MODELO = modelo
                    resultado.update({
                        "ok": True,
                        "datos": datos,
                        "crudo": crudo,
                        "texto": texto,
                        "modelo": modelo,
                        "error": "",
                        "modelo_segundos": segundos,
                    })
                    return _cerrar(resultado)
                fallos_sin_datos = 0
                _considerar(modelo, datos, crudo, texto, segundos)
            except Exception as e:
                detalle_error = str(e)
                errores.append("%s: %s" % (modelo, detalle_error[:180]))
                if any(marca in detalle_error.lower() for marca in (
                        "504", "deadline_exceeded", "deadline exceeded",
                        "timeout", "timed out")):
                    break
                if any(marca in detalle_error for marca in (
                        "401", "UNAUTHENTICATED", "API key not valid", "API_KEY_INVALID",
                        "PERMISSION_DENIED", "403")):
                    break
                fallos_sin_datos += 1
                if fallos_sin_datos >= 2:
                    break

    # Si no hubo una lectura completa pero sí una aceptable, se usa esa
    # (mejor que devolver vacío y perder lo escaneado).
    if mejor is not None:
        _, modelo, datos, crudo, texto, segundos = mejor
        ULTIMO_MODELO = modelo
        resultado.update({
            "ok": True,
            "datos": datos,
            "crudo": crudo,
            "texto": texto,
            "modelo": modelo,
            "error": "",
            "modelo_segundos": segundos,
            "incompleto": True,
        })
        return _cerrar(resultado)

    resultado["detalle_error"] = " | ".join(errores[-4:])
    resultado["error"] = ("No se pudo leer el comprobante con IA (foto borrosa, torcida o en blanco). "
                          "Se usará el OCR del sistema.")
    ULTIMO_ERROR = resultado["error"]
    return _cerrar(resultado)


def leer_comprobante_pago(ruta, config=None, max_paginas=1, cliente=None,
                          timeout_ms=20000, texto_ocr=""):
    """Lee un comprobante de pago (transferencia, depósito, voucher) con Gemini.

    Devuelve fecha, monto SIN comisión, comisión y N° de operación normalizados.
    """
    global ULTIMO_ERROR, ULTIMO_MODELO
    ULTIMO_ERROR, ULTIMO_MODELO = "", ""
    inicio = time.time()

    def _cerrar(res):
        res["segundos"] = round(max(0.0, time.time() - inicio), 1)
        return res

    ruta = str(ruta or "").strip()
    resultado = {"ok": False, "datos": None, "crudo": None, "texto": "",
                 "modelo": "", "origen_clave": "", "error": "",
                 "clave_configurada": False, "segundos": 0.0, "modelo_segundos": 0.0}
    if not ruta or not os.path.exists(ruta):
        resultado["error"] = "No se encontró el archivo: %s" % ruta
        ULTIMO_ERROR = resultado["error"]
        return _cerrar(resultado)

    cfg = _leer_config(config)
    clave, origen = obtener_clave(cfg)
    resultado["clave_configurada"] = bool(clave)
    resultado["origen_clave"] = origen
    if cliente is None and not clave:
        resultado["error"] = (
            "Falta la clave de Google Gemini (GEMINI_API_KEY).\n"
            "Configúrela en Ajustes → Configuración General (sección IA) "
            "o en la variable de entorno GEMINI_API_KEY.")
        ULTIMO_ERROR = resultado["error"]
        return _cerrar(resultado)

    imagenes, error_imagen = paginas_como_imagenes(ruta, max_paginas=max_paginas)
    if not imagenes:
        resultado["error"] = error_imagen or "No se pudo preparar el comprobante."
        ULTIMO_ERROR = resultado["error"]
        return _cerrar(resultado)

    if cliente is None:
        try:
            cliente = crear_cliente(clave, timeout_ms=timeout_ms)
        except Exception as e:
            resultado["error"] = "No se pudo iniciar Google Gemini: %s" % e
            ULTIMO_ERROR = resultado["error"]
            return _cerrar(resultado)
    else:
        resultado["clave_configurada"] = True

    try:
        from google.genai import types
        partes = [types.Part.from_bytes(data=datos, mime_type=mime)
                  for datos, mime in imagenes]
    except Exception as e:
        resultado["error"] = "No se pudo preparar la imagen para la IA: %s" % e
        ULTIMO_ERROR = resultado["error"]
        return _cerrar(resultado)

    errores = []
    mejor = None
    fallos_sin_datos = 0
    deadline = time.time() + 24.0

    def _considerar(modelo, datos, crudo, texto, segundos):
        nonlocal mejor
        puntaje = _puntaje_pago(datos)
        if mejor is None or puntaje > mejor[0]:
            mejor = (puntaje, modelo, datos, crudo, texto, segundos)

    # ⚡ Para comprobantes de pago se prueba primero el modelo que respondió
    #    bien y rápido en las pruebas reales; los 503 de los modelos lite no
    #    deben consumir toda la espera.
    modelos = list(_modelos(cfg))
    preferido = "gemini-3.6-flash"
    if preferido in modelos:
        modelos.remove(preferido)
    modelos.insert(0, preferido)

    for modelo in modelos:
        if time.time() > deadline - 3:
            errores.append("tiempo máximo de lectura alcanzado")
            break
        _t_modelo = time.time()
        try:
            respuesta = _generar(cliente, modelo, [PROMPT_PAGO] + partes)
            texto = (getattr(respuesta, "text", "") or "").strip()
            if not texto:
                errores.append("%s: respuesta vacía" % modelo)
                fallos_sin_datos += 1
                if fallos_sin_datos >= 2:
                    break
                continue
            crudo = _json_de_texto(texto)
            if not crudo:
                errores.append("%s: la IA no devolvió un JSON válido" % modelo)
                fallos_sin_datos += 1
                if fallos_sin_datos >= 2:
                    break
                continue
            datos = normalizar_pago(crudo, texto_ocr=texto_ocr)
            segundos = round(max(0.0, time.time() - _t_modelo), 1)
            if _pago_completo(datos):
                ULTIMO_MODELO = modelo
                resultado.update({
                    "ok": True, "datos": datos, "crudo": crudo, "texto": texto,
                    "modelo": modelo, "error": "", "modelo_segundos": segundos,
                })
                return _cerrar(resultado)
            if _puntaje_pago(datos) >= 4:
                fallos_sin_datos = 0
                errores.append("%s: datos incompletos" % modelo)
                _considerar(modelo, datos, crudo, texto, segundos)
            else:
                errores.append("%s: sin datos legibles" % modelo)
                fallos_sin_datos += 1
                if fallos_sin_datos >= 2:
                    break
        except Exception as e:
            detalle_error = str(e)
            errores.append("%s: %s" % (modelo, detalle_error[:180]))
            # 429/RESOURCE_EXHAUSTED: la cuota de ese modelo ya se agotó.
            #   No tiene sentido seguir esperando otros modelos (el usuario
            #   necesita el OCR de inmediato). Se sale y se usa el OCR.
            if any(marca in detalle_error.upper() for marca in (
                    "429", "RESOURCE_EXHAUSTED", "QUOTA")):
                break
            # 503/UNAVAILABLE es saturación temporal del modelo: se pasa al
            # siguiente sin gastar la lectura ni el tiempo de espera.
            if any(marca in detalle_error.upper() for marca in (
                    "503", "UNAVAILABLE", "HIGH DEMAND", "OVERLOADED")):
                continue
            if any(marca in detalle_error.lower() for marca in (
                    "504", "deadline_exceeded", "deadline exceeded",
                    "timeout", "timed out")):
                break
            if any(marca in detalle_error for marca in (
                    "401", "UNAUTHENTICATED", "API key not valid", "API_KEY_INVALID",
                    "PERMISSION_DENIED", "403")):
                break
            fallos_sin_datos += 1
            if fallos_sin_datos >= 2:
                break

    if mejor is not None:
        _, modelo, datos, crudo, texto, segundos = mejor
        ULTIMO_MODELO = modelo
        resultado.update({
            "ok": True, "datos": datos, "crudo": crudo, "texto": texto,
            "modelo": modelo, "error": "", "modelo_segundos": segundos,
            "incompleto": True,
        })
        return _cerrar(resultado)

    resultado["detalle_error"] = " | ".join(errores[-4:])
    resultado["error"] = ("No se pudo leer el comprobante de pago con IA "
                          "(foto borrosa, torcida o en blanco). Se usará el OCR del sistema.")
    ULTIMO_ERROR = resultado["error"]
    return _cerrar(resultado)


# =========================================================
# 🩺 DIAGNÓSTICO / PRUEBA DE CONEXIÓN
# =========================================================
def probar_conexion(config=None, cliente=None, timeout_ms=30000):
    """Comprueba que la clave funcione y devuelve (ok, detalle)."""
    cfg = _leer_config(config)
    clave, origen = obtener_clave(cfg)
    if cliente is None and not clave:
        return False, ("No hay GEMINI_API_KEY configurada. Agréguela en "
                       "Configuración General o en la variable de entorno.")
    try:
        if cliente is None:
            cliente = crear_cliente(clave, timeout_ms=timeout_ms)
        errores = []
        for modelo in _modelos(cfg):
            try:
                respuesta = cliente.models.generate_content(
                    model=modelo, contents="Responde solo con la palabra OK")
                texto = (getattr(respuesta, "text", "") or "").strip()
                if texto:
                    return True, "Conexión correcta con %s (%s)." % (modelo, origen or "clave")
                errores.append("%s: respuesta vacía" % modelo)
            except Exception as e:
                detalle_error = str(e)
                errores.append("%s: %s" % (modelo, detalle_error[:140]))
                if any(marca in detalle_error for marca in (
                        "401", "UNAUTHENTICATED", "API key not valid", "API_KEY_INVALID",
                        "PERMISSION_DENIED", "403")):
                    break
        return False, "No se pudo conectar: " + " | ".join(errores[-4:])
    except Exception as e:
        return False, "No se pudo iniciar Gemini: %s" % e


def diagnostico(config=None):
    """Datos para mostrar en Configuración General."""
    cfg = _leer_config(config)
    clave, origen = obtener_clave(cfg)
    version = ""
    try:
        import google.genai as _genai
        version = getattr(_genai, "__version__", "")
    except Exception as e:
        version = "no instalado (%s)" % e
    return {
        "clave_configurada": bool(clave),
        "clave": clave_enmascarada(clave),
        "origen": origen or "(sin configurar)",
        "modelos": _modelos(cfg),
        "google_genai": version,
        "ultimo_error": ULTIMO_ERROR,
        "ultimo_modelo": ULTIMO_MODELO,
    }


if __name__ == "__main__":
    # Prueba rápida desde la consola:  python ia_gemini.py "ruta_del_comprobante.pdf"
    import sys
    print("Diagnóstico:", json.dumps(diagnostico(), ensure_ascii=False, indent=2))
    if len(sys.argv) > 1:
        salida = leer_comprobante(sys.argv[1])
        print(json.dumps(salida, ensure_ascii=False, indent=2, default=str))
