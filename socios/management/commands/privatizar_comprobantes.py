"""Copia verificada antes de retirar cada archivo del directorio público."""
import hashlib
import shutil
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from socios.models import Pago, PagoServicioKine


def digest(ruta):
    with ruta.open("rb") as archivo:
        return hashlib.file_digest(archivo, "sha256").digest()


class Command(BaseCommand):
    help = "Inspecciona comprobantes públicos; --aplicar los traslada a privado con verificación SHA256."

    def add_arguments(self, parser):
        parser.add_argument("--aplicar", action="store_true")

    def handle(self, *args, **options):
        publico = Path(settings.MEDIA_ROOT).resolve()
        privado = Path(settings.PRIVATE_ROOT).resolve()
        if privado == publico or privado.is_relative_to(publico):
            raise CommandError("PRIVATE_ROOT debe estar fuera de MEDIA_ROOT.")
        nombres = set()
        for modelo, campo in ((Pago, "comprobante"), (PagoServicioKine, "comprobante_pago")):
            nombres.update(modelo.objects.exclude(**{campo: ""}).exclude(**{f"{campo}__isnull": True})
                           .values_list(campo, flat=True))
        # Incluye reemplazos antiguos que ya no tienen referencia en la base.
        for carpeta in ("comprobantes", "comprobantes_kine"):
            raiz = publico / carpeta
            if raiz.exists():
                nombres.update(p.relative_to(publico).as_posix() for p in raiz.rglob("*") if p.is_file())
        nombres = {Path(nombre).as_posix() for nombre in nombres}
        pendientes = []
        for nombre in sorted(nombres):
            origen, destino = (publico / nombre).resolve(), (privado / nombre).resolve()
            if not origen.is_relative_to(publico) or not destino.is_relative_to(privado):
                raise CommandError("Ruta fuera de los directorios permitidos. No se continuará.")
            if not origen.is_file():
                if not destino.is_file():
                    raise CommandError("Hay un comprobante referenciado que falta en ambos directorios.")
                continue
            if destino.exists() and digest(origen) != digest(destino):
                raise CommandError("Hay archivos distintos con el mismo nombre. Resuelve el conflicto antes de continuar.")
            pendientes.append((origen, destino))
        self.stdout.write(f"Comprobantes públicos pendientes: {len(pendientes)}.")
        if not options["aplicar"]:
            self.stdout.write("Inspección completada. Usa --aplicar en mantenimiento, con respaldo previo.")
            return
        for origen, destino in pendientes:
            destino.parent.mkdir(parents=True, exist_ok=True)
            if not destino.exists():
                # x impide sobrescribir un archivo creado concurrentemente.
                with origen.open("rb") as entrada, destino.open("xb") as salida:
                    shutil.copyfileobj(entrada, salida)
            if digest(origen) != digest(destino):
                raise CommandError("Falló la verificación; el original público se conserva.")
            origen.unlink()
        self.stdout.write(self.style.SUCCESS(f"Trasladados y verificados: {len(pendientes)}."))
