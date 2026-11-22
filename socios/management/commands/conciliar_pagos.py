from django.core.management.base import BaseCommand, CommandError
from socios.conciliacion import MODELOS, ErrorConciliacion, conciliar_cobro
from socios.seguridad import ConflictoCobro


class Command(BaseCommand):
    help = "Verifica pagos contra el proveedor sin crear cobros ni devoluciones. Sin --aplicar solo cuenta candidatos."

    def add_arguments(self, parser):
        parser.add_argument("--tipo", choices=MODELOS, required=True)
        grupo = parser.add_mutually_exclusive_group(required=True)
        grupo.add_argument("--id", type=int)
        grupo.add_argument("--todos", action="store_true")
        parser.add_argument("--aplicar", action="store_true")

    def handle(self, *args, **options):
        qs = MODELOS[options["tipo"]].objects.exclude(huella_cobro="", mercadopago_payment_id="").order_by("pk")
        if options["id"] is not None:
            qs = qs.filter(pk=options["id"])
        self.stdout.write(f"Intentos seleccionados: {qs.count()}.")
        if not options["aplicar"]:
            self.stdout.write("Inspección local. Usa --aplicar para consultar al proveedor y conciliar el estado local.")
            return
        confirmados = inciertos = 0
        for objeto in qs.iterator(chunk_size=100):
            try:
                conciliar_cobro(objeto)
                confirmados += 1
            except (ErrorConciliacion, ConflictoCobro):
                inciertos += 1
        self.stdout.write(f"Conciliados: {confirmados}. Requieren revisión: {inciertos}.")
        if inciertos:
            raise CommandError("Hay cobros sin confirmación única; sus intentos y reservas se conservan.")
