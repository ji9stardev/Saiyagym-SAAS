import time

from django.core.management.base import BaseCommand
from socios.models import LimiteSolicitud


class Command(BaseCommand):
    help = "Elimina contadores de solicitudes con más de un día; ejecutar diariamente."

    def handle(self, *args, **options):
        cantidad, _ = LimiteSolicitud.objects.filter(inicio__lt=int(time.time()) - 86400).delete()
        self.stdout.write(f"Contadores vencidos eliminados: {cantidad}.")
