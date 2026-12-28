# -*- coding: utf-8 -*-
"""Compatibilidad: genera un config_local.json SIN credenciales.

El instalador de Eventos ya no lleva contraseñas. Este nombre se conserva solo
para no romper comandos antiguos; el trabajo real lo hace el saneador.
"""
from preparar_config_local_build import main


if __name__ == "__main__":
    main()
