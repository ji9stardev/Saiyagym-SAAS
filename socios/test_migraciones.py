"""Ensaya la actualización con datos existentes y una credencial aún no exportada."""
import secrets

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings
from django.utils import timezone


class TransicionPrivacidadTests(TransactionTestCase):
    def test_exportacion_obligatoria_y_datos_preservados(self):
        anterior = [("socios", "0030_seguridad_cobros_agenda")]
        actual = MigrationExecutor(connection).loader.graph.leaf_nodes()
        token = secrets.token_urlsafe(40)
        publica = secrets.token_hex(20)
        executor = MigrationExecutor(connection)
        executor.migrate(anterior)
        try:
            apps = executor.loader.project_state(anterior).apps
            Config = apps.get_model("socios", "ConfiguracionSitio")
            Config.objects.create(pk=1, mercadopago_access_token=token, mercadopago_public_key=publica)
            socio = apps.get_model("socios", "Usuario").objects.create(rut="20000000-5", nombre="Prueba", rol="socio")
            plan = apps.get_model("socios", "Plan").objects.create(nombre="Mensual", precio=20000)
            membresia = apps.get_model("socios", "Membresia").objects.create(
                usuario=socio, plan=plan, fecha_inicio=timezone.localdate(), fecha_fin=timezone.localdate())
            pago = apps.get_model("socios", "Pago").objects.create(membresia=membresia, periodo="2026-11",
                monto=20000, fecha_vencimiento=timezone.localdate(), comprobante="comprobantes/antiguo.pdf")
            with override_settings(MERCADOPAGO_ACCESS_TOKEN="", MERCADOPAGO_PUBLIC_KEY=""):
                with self.assertRaises(RuntimeError):
                    MigrationExecutor(connection).migrate(actual)
            self.assertEqual(Config.objects.get(pk=1).mercadopago_access_token, token)
            with override_settings(MERCADOPAGO_ACCESS_TOKEN=token, MERCADOPAGO_PUBLIC_KEY=publica):
                MigrationExecutor(connection).migrate(actual)
            from .models import ConfiguracionSitio, Pago
            actualizado = Pago.objects.get(pk=pago.pk)
            self.assertEqual(actualizado.monto, 20000)
            self.assertEqual(actualizado.comprobante.name, "comprobantes/antiguo.pdf")
            self.assertNotIn("mercadopago_access_token", {f.name for f in ConfiguracionSitio._meta.fields})
        finally:
            # Restituye el esquema final incluso si falla alguna aserción.
            with override_settings(MERCADOPAGO_ACCESS_TOKEN=token, MERCADOPAGO_PUBLIC_KEY=publica):
                MigrationExecutor(connection).migrate(actual)
