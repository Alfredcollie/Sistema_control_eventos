# -*- coding: utf-8 -*-
"""Cliente de la API segura de Eventos para la app de escritorio.

No guarda contraseñas ni credenciales de base en disco. El token de sesión y
las credenciales temporales viven únicamente en la memoria del proceso.
"""
from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.request
from typing import Any, Optional

try:
    import certifi
    _CA = certifi.where()
except Exception:
    _CA = None

API_URL = os.environ.get("FLOTA_API_URL", "https://api-flota-blackcube.onrender.com").rstrip("/")
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_token: str = ""
_sesion: dict[str, Any] = {}


class ErrorConexion(Exception):
    """No se pudo llegar a la API (sin internet, servidor dormido, timeout)."""


class ErrorAPI(Exception):
    """La API respondió con error (credenciales, sesión vencida, etc.)."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = int(status_code)
        self.detail = str(detail or "")


def _contexto_ssl():
    if _CA and os.path.exists(_CA):
        try:
            return ssl.create_default_context(cafile=_CA)
        except Exception:
            pass
    return ssl.create_default_context()


def _solicitar(
    ruta: str,
    datos: Optional[dict[str, Any]] = None,
    *,
    usar_token: bool = True,
    timeout: float = 60.0,
) -> dict[str, Any]:
    url = API_URL + ruta
    cuerpo = None
    cabeceras = {
        "Accept": "application/json",
        "User-Agent": _USER_AGENT,
    }
    if datos is not None:
        cuerpo = json.dumps(datos, ensure_ascii=False).encode("utf-8")
        cabeceras["Content-Type"] = "application/json; charset=utf-8"
    if usar_token:
        if not _token:
            raise ErrorAPI(401, "No hay una sesión de escritorio iniciada.")
        cabeceras["Authorization"] = "Bearer " + _token
    peticion = urllib.request.Request(url, data=cuerpo, headers=cabeceras)
    try:
        with urllib.request.urlopen(peticion, timeout=timeout, context=_contexto_ssl()) as resp:
            crudo = resp.read().decode("utf-8")
            return json.loads(crudo) if crudo else {}
    except urllib.error.HTTPError as e:
        detalle = ""
        try:
            crudo_err = e.read().decode("utf-8", "replace")
            try:
                obj = json.loads(crudo_err)
                detalle = str(obj.get("detail") or obj.get("error") or crudo_err)
            except Exception:
                detalle = crudo_err
        except Exception:
            detalle = ""
        raise ErrorAPI(e.code, detalle[:1000] or f"Error HTTP {e.code}") from e
    except Exception as e:
        raise ErrorConexion(f"No se pudo conectar con la API de Flota: {e}") from e


def configurar_sesion(token: str, info: Optional[dict[str, Any]] = None) -> None:
    global _token, _sesion
    _token = str(token or "").strip()
    _sesion = dict(info or {})


def cerrar_sesion() -> None:
    global _token, _sesion
    _token = ""
    _sesion = {}


def hay_sesion() -> bool:
    return bool(_token)


def info_sesion() -> dict[str, Any]:
    return dict(_sesion)


def login_escritorio(usuario: str, clave: str, timeout: float = 80.0) -> dict[str, Any]:
    """Valida contra la API y deja la sesión configurada en memoria."""
    datos = _solicitar(
        "/eventos/escritorio/login/",
        {"usuario": str(usuario or "").strip().lower(), "clave": str(clave or "")},
        usar_token=False,
        timeout=timeout,
    )
    token = str(datos.get("token") or "")
    if not token:
        raise ErrorAPI(502, "La API no devolvió una sesión válida.")
    configurar_sesion(token, {k: v for k, v in datos.items() if k not in ("token", "db")})
    return datos


def verificar_licencia(hwid: str, software: str, timeout: float = 30.0) -> dict[str, Any]:
    return _solicitar(
        "/eventos/escritorio/licencia/verificar/",
        {"hwid": str(hwid or ""), "software": str(software or "")},
        usar_token=True,
        timeout=timeout,
    )


def generar_gemini(
    modelo: str,
    contenidos: list[dict[str, Any]],
    configuracion: Optional[dict[str, Any]] = None,
    timeout: float = 45.0,
) -> str:
    datos = {
        "modelo": str(modelo or ""),
        "contenidos": contenidos,
        "config": dict(configuracion or {}),
    }
    respuesta = _solicitar("/eventos/escritorio/ia/generar/", datos, usar_token=True, timeout=timeout)
    return str(respuesta.get("texto") or "")

def enviar_nubefact(payload: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
    """Envía el comprobante a la API; ella lo reenvía a Nubefact con su token."""
    return _solicitar(
        "/eventos/escritorio/nubefact/emitir/",
        {"payload": payload},
        usar_token=True,
        timeout=timeout,
    )

