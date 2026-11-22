import io
import json
import secrets
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.core.management import call_command
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from .conciliacion import ErrorConciliacion, conciliar_cobro, confirmar_info
from .membresias import estado_acceso
from .middleware import ProteccionSolicitudesMiddleware
from .models import CompraTienda, EventoAuditoria, Pago, Usuario
from .seguridad import ConflictoCobro, cobrar, registrar_resultado
from .test_seguridad import SeguridadFixtures


class ConciliacionTests(SeguridadFixtures, TestCase):
    def respuesta(self, objeto, estado="approved", **extra):
        tienda = isinstance(objeto, CompraTienda)
        return {"id": 123, "status": estado, "currency_id": "CLP",
                "external_reference": f"tienda-{objeto.pk}" if tienda else str(objeto.pk),
                "transaction_amount": float(objeto.total if tienda else objeto.monto),
                "metadata": {"clave_cobro": str(objeto.clave_cobro)}, **extra}

    def test_reembolso_revoca_acceso_y_no_se_convierte_en_morosidad(self):
        registrar_resultado(self.pago, 123, "approved")
        self.assertTrue(estado_acceso(self.socio).permitido)
        confirmar_info(self.pago, 123, self.respuesta(self.pago, "refunded"))
        self.pago.refresh_from_db()
        self.assertEqual(self.pago.estado, Pago.Estado.REEMBOLSADO)
        self.assertEqual(self.pago.monto_reembolsado, 20000)
        self.pago.fecha_vencimiento = timezone.localdate() - timedelta(days=1)
        self.pago.save()
        self.assertEqual(self.pago.estado, Pago.Estado.REEMBOLSADO)
        self.assertEqual(estado_acceso(self.socio).codigo, "revision_pago")

    def test_reembolso_de_una_cuota_bloquea_aunque_haya_otro_pago(self):
        registrar_resultado(self.pago, 123, "approved")
        Pago.objects.create(membresia=self.membresia, periodo="2020-01", monto=20000,
                            estado=Pago.Estado.PAGADO, fecha_vencimiento=timezone.localdate())
        registrar_resultado(self.pago, 123, "refunded")
        self.assertFalse(estado_acceso(self.socio).permitido)

    def test_reembolso_parcial_requiere_revision_y_no_otro_cobro(self):
        registrar_resultado(self.pago, 123, "approved", reembolsado=Decimal("1000"))
        self.pago.refresh_from_db()
        self.assertEqual(self.pago.estado, Pago.Estado.REVISION)
        with self.assertRaises(ConflictoCobro):
            cobrar(self.pago, {}, self.sdk())

    def test_reembolso_total_posterior_a_uno_parcial(self):
        registrar_resultado(self.pago, 123, "approved", reembolsado=Decimal("1000"))
        confirmar_info(self.pago, 123, self.respuesta(self.pago, "refunded"))
        self.pago.refresh_from_db()
        self.assertEqual(self.pago.estado, Pago.Estado.REEMBOLSADO)
        self.assertEqual(self.pago.monto_reembolsado, self.pago.monto)

    def test_reembolso_no_se_ofrece_como_cuota_por_pagar(self):
        registrar_resultado(self.pago, 123, "refunded")
        self.client.force_login(self.socio)
        response = self.client.get(reverse("mi_cuenta"))
        self.assertIsNone(response.context["proximo_pago"])
        self.assertContains(response, "Ver estado")
        self.pago.refresh_from_db()
        self.assertFalse(self.pago.admite_cobro_manual)

    def test_reportes_separan_reembolso_de_deuda_e_ingreso(self):
        registrar_resultado(self.pago, 123, "refunded")
        admin = Usuario.objects.create_user("99999999-9", rol=Usuario.Rol.ADMIN)
        self.client.force_login(admin)
        response = self.client.get(reverse("reportes"))
        periodo = response.context["periodos"][0]
        self.assertEqual(periodo["reembolsado"], self.pago.monto)
        self.assertIsNone(periodo["cobrado"])
        self.assertIsNone(periodo["pendiente"])

    def test_compra_en_disputa_no_aparece_por_entregar_ni_se_entrega(self):
        registrar_resultado(self.compra, 123, "approved")
        registrar_resultado(self.compra, 123, "in_mediation")
        admin = Usuario.objects.create_user("99999999-9", rol=Usuario.Rol.ADMIN)
        self.client.force_login(admin)
        response = self.client.get(reverse("pedido_list"))
        self.assertNotIn(self.compra, response.context["compras"])
        self.client.post(reverse("pedido_marcar_entregado", args=[self.compra.pk]))
        self.compra.refresh_from_db()
        self.assertEqual(self.compra.estado, CompraTienda.Estado.PAGADA)

    def test_compra_sin_entregar_reembolsada_libera_stock_una_vez(self):
        registrar_resultado(self.compra, 123, "approved")
        for _ in range(2):
            registrar_resultado(self.compra, 123, "refunded")
        self.compra.refresh_from_db()
        self.producto.refresh_from_db()
        self.assertEqual(self.compra.estado, CompraTienda.Estado.CANCELADA)
        self.assertEqual(self.producto.stock, 1)
        self.assertFalse(self.compra.stock_descontado)

    def test_producto_entregado_no_reaparece_por_reembolso(self):
        registrar_resultado(self.compra, 123, "approved")
        CompraTienda.objects.filter(pk=self.compra.pk).update(estado=CompraTienda.Estado.ENTREGADA)
        registrar_resultado(self.compra, 123, "refunded")
        self.compra.refresh_from_db()
        self.producto.refresh_from_db()
        self.assertEqual(self.compra.estado, CompraTienda.Estado.ENTREGADA)
        self.assertEqual(self.producto.stock, 0)

    def test_contracargo_impide_entrega(self):
        registrar_resultado(self.compra, 123, "approved")
        registrar_resultado(self.compra, 123, "charged_back")
        self.compra.refresh_from_db()
        self.assertFalse(self.compra.por_entregar)
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 0)

    def test_estado_antiguo_no_rehabilita_cobro_reembolsado(self):
        registrar_resultado(self.pago, 123, "approved")
        registrar_resultado(self.pago, 123, "refunded")
        registrar_resultado(self.pago, 123, "approved")
        self.pago.refresh_from_db()
        self.assertEqual(self.pago.estado, Pago.Estado.REEMBOLSADO)

    def test_disputa_solo_se_resuelve_con_confirmacion_mas_reciente(self):
        ahora = timezone.now()
        registrar_resultado(self.pago, 123, "approved", actualizado=ahora)
        registrar_resultado(self.pago, 123, "in_mediation", actualizado=ahora + timedelta(minutes=1))
        registrar_resultado(self.pago, 123, "approved", actualizado=ahora)
        self.pago.refresh_from_db()
        self.assertEqual(self.pago.estado, Pago.Estado.REVISION)
        registrar_resultado(self.pago, 123, "approved", actualizado=ahora + timedelta(minutes=2))
        self.pago.refresh_from_db()
        self.assertEqual(self.pago.estado, Pago.Estado.PAGADO)

    def test_recupera_timeout_por_referencia_e_intento_sin_cobrar(self):
        Pago.objects.filter(pk=self.pago.pk).update(huella_cobro="a" * 64)
        self.pago.refresh_from_db()
        sdk = mock.Mock()
        info = self.respuesta(self.pago)
        sdk.payment.return_value.search.return_value = {"status": 200, "response": {"results": [info]}}
        sdk.payment.return_value.get.return_value = {"status": 200, "response": info}
        actualizado = conciliar_cobro(self.pago, sdk)
        self.assertEqual(actualizado.estado, Pago.Estado.PAGADO)
        sdk.payment.return_value.create.assert_not_called()

    def test_busqueda_vacia_conserva_intento_y_reserva(self):
        self.compra.descontar_stock()
        CompraTienda.objects.filter(pk=self.compra.pk).update(huella_cobro="b" * 64)
        self.compra.refresh_from_db()
        sdk = mock.Mock()
        sdk.payment.return_value.search.return_value = {"status": 200, "response": {"results": []}}
        with self.assertRaises(ErrorConciliacion):
            conciliar_cobro(self.compra, sdk)
        self.compra.refresh_from_db()
        self.assertTrue(self.compra.huella_cobro)
        self.assertTrue(self.compra.stock_descontado)

    def test_respuesta_de_otro_pago_no_se_aplica(self):
        with self.assertRaises(ErrorConciliacion):
            confirmar_info(self.pago, 123, self.respuesta(self.pago, external_reference="otro"))
        self.pago.refresh_from_db()
        self.assertEqual(self.pago.estado, Pago.Estado.PENDIENTE)

    @mock.patch("socios.conciliacion.mercadopago.SDK")
    def test_comando_sin_aplicar_no_contacta_proveedor(self, sdk):
        Pago.objects.filter(pk=self.pago.pk).update(huella_cobro="a" * 64)
        call_command("conciliar_pagos", tipo="membresia", id=self.pago.pk, stdout=io.StringIO())
        sdk.assert_not_called()

    def test_socio_y_recepcion_no_acceden_a_conciliacion(self):
        recepcion = Usuario.objects.create_user("33333333-3", rol=Usuario.Rol.RECEPCIONISTA)
        for usuario in (self.socio, recepcion):
            self.client.force_login(usuario)
            self.assertEqual(self.client.get(reverse("conciliacion")).status_code, 302)
        admin = Usuario.objects.create_user("99999999-9", rol=Usuario.Rol.ADMIN)
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse("conciliacion")), "Verificar un cobro")

    def test_socio_ve_estado_revision_en_lugar_de_otro_formulario_de_cobro(self):
        registrar_resultado(self.pago, 123, "refunded")
        self.client.force_login(self.socio)
        self.assertContains(self.client.get(reverse("seleccionar_pago", args=[self.pago.pk])), "Reembolsado")

    @mock.patch("socios.views._mercadopago_token", return_value="prueba")
    @mock.patch("socios.views.mercadopago.SDK")
    def test_webhook_firmado_aplica_reembolso(self, sdk, token):
        from .test_auditoria import cabeceras_webhook
        registrar_resultado(self.pago, 123, "approved")
        sdk.return_value.payment.return_value.get.return_value = {"status": 200, "response": self.respuesta(self.pago, "refunded")}
        secreto = secrets.token_hex(32)
        with self.settings(MERCADOPAGO_WEBHOOK_SECRET=secreto):
            response = self.client.post(reverse("mercadopago_webhook") + "?data.id=123",
                data=json.dumps({"type": "payment", "data": {"id": "123"}}), content_type="application/json",
                **cabeceras_webhook("123", secreto))
        self.assertEqual(response.status_code, 200)
        self.pago.refresh_from_db()
        self.assertEqual(self.pago.estado, Pago.Estado.REEMBOLSADO)

    def test_is_staff_no_concede_acceso_a_comprobantes_ajenos(self):
        profesional = Usuario.objects.create_user("33333333-3", rol=Usuario.Rol.NUTRICIONISTA, is_staff=True)
        self.client.force_login(profesional)
        response = self.client.get(reverse("comprobante_ver", args=["membresia", self.pago.pk]))
        self.assertEqual(response.status_code, 404)

    def test_auditoria_no_almacena_tokens_en_ruta(self):
        admin = Usuario.objects.create_user("99999999-9", rol=Usuario.Rol.ADMIN)
        request = RequestFactory().post("/recuperar/u/token-privado/")
        request.user = admin
        request.resolver_match = SimpleNamespace(view_name="recuperar_nueva", route="recuperar/<uidb64>/<token>/")
        ProteccionSolicitudesMiddleware(lambda request: HttpResponse())(request)
        self.assertNotIn("token-privado", EventoAuditoria.objects.get().ruta)
