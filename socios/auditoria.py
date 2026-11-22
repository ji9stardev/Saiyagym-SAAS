"""Eventos estructurados sin cuerpos, credenciales ni datos personales."""
import json
import logging

logger = logging.getLogger("socios.auditoria")


def evento(nombre: str, *, resultado: str) -> None:
    logger.info(json.dumps({"evento": nombre, "resultado": resultado}))
