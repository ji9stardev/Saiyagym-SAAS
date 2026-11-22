import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import time, timedelta
from threading import Barrier
from unittest import mock

from django.db import IntegrityError, close_old_connections, transaction
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone

from .context_processors import acceso_socio
from .models import (Cita, CompraTienda, DocumentoPaciente, HorarioOcupado,
                     Membresia, Pago, PedidoProducto, Plan, Producto, Usuario)
from .seguridad import (ConflictoCobro, cobrar, registrar_resultado,
                        socio_puede_acceder)
from .views import _confirmar_pago_mercadopago, _puede_ver_documento


class SeguridadFixtures:
    def setUp(self):
        super().setUp()
        self.hoy = timezone.localdate()
        self.socio = Usuario.objects.create_user("22222222-2", nombre="Socio")
        self.kine = Usuario.objects.create_user("11111111-1", rol=Usuario.Rol.KINESIOLOGO)
        self.plan = Plan.objects.create(nombre="Mensual", precio=20000)
        self.membresia = Membresia.objects.create(
            usuario=self.socio, plan=self.plan, fecha_inicio=self.hoy,
            fecha_fin=self.hoy + timedelta(days=30))
        self.pago = Pago.objects.create(membresia=self.membresia,
            periodo=self.hoy.strftime("%Y-%m"), monto=20000, fecha_vencimiento=self.hoy)
        self.producto = Producto.objects.create(nombre="Producto", precio=5000, stock=1)
        self.compra = CompraTienda.objects.create(usuario=self.socio, total=5000,
            metodo=CompraTienda.Metodo.MERCADO_PAGO)
        PedidoProducto.objects.create(usuario=self.socio, compra=self.compra,
            producto=self.producto, cantidad=1, precio_unitario=5000)
        self.datos = {"token": "token-prueba", "transaction_amount": 5000,
                      "external_reference": f"tienda-{self.compra.pk}"}

    def sdk(self, status="approved", payment_id=123):
        sdk = mock.Mock()
        sdk.payment.return_value.create.return_value = {
            "status": 201, "response": {"id": payment_id, "status": status}}
        return sdk


class MembresiasSegurasTests(SeguridadFixtures, TestCase):
    def test_pago_de_la_membresia_vigente_habilita_acceso(self):
        self.pago.estado = Pago.Estado.PAGADO
        self.pago.save()
        self.assertTrue(socio_puede_acceder(self.socio))
        request = mock.Mock(user=self.socio)
        self.assertTrue(acceso_socio(request)["puede_acceder_socio"])

    def test_vencida_no_habilita_aunque_su_estado_siga_activo(self):
        self.pago.estado = Pago.Estado.PAGADO
        self.pago.save()
        self.membresia.fecha_fin = self.hoy - timedelta(days=1)
        self.membresia.save()
        self.assertFalse(socio_puede_acceder(self.socio))

    def test_pago_antiguo_no_habilita_membresia_nueva(self):
        antigua = Membresia.objects.create(usuario=self.socio, plan=self.plan,
            fecha_inicio=self.hoy-timedelta(days=60), fecha_fin=self.hoy-timedelta(days=30))
        Pago.objects.create(membresia=antigua, periodo="2020-01", monto=20000,
            fecha_vencimiento=self.hoy, estado=Pago.Estado.PAGADO)
        self.assertFalse(socio_puede_acceder(self.socio))

    def test_membresia_futura_no_habilita(self):
        self.pago.estado = Pago.Estado.PAGADO
        self.pago.save()
        self.membresia.fecha_inicio = self.hoy + timedelta(days=1)
        self.membresia.save()
        self.assertFalse(socio_puede_acceder(self.socio))


class CobrosSegurosTests(SeguridadFixtures, TestCase):
    def test_importe_modificado_antes_del_cobro_no_envia_monto_obsoleto(self):
        CompraTienda.objects.filter(pk=self.compra.pk).update(total=6000)
        sdk = self.sdk()
        with self.assertRaises(ConflictoCobro):
            cobrar(self.compra, self.datos, sdk)
        sdk.payment.return_value.create.assert_not_called()

    def test_respuesta_aprobada_sin_identificador_no_confirma_pago(self):
        sdk = self.sdk(payment_id=None)
        with self.assertRaises(ValueError):
            cobrar(self.compra, self.datos, sdk)
        self.compra.refresh_from_db()
        self.assertEqual(self.compra.estado, CompraTienda.Estado.PENDIENTE_PAGO)
        self.assertTrue(self.compra.huella_cobro)

    def test_repetir_pago_aprobado_no_vuelve_a_cobrar(self):
        sdk = self.sdk()
        cobrar(self.compra, self.datos, sdk)
        cobrar(self.compra, self.datos, sdk)
        self.assertEqual(sdk.payment.return_value.create.call_count, 1)
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 0)

    def test_sin_stock_no_se_contacta_al_proveedor(self):
        Producto.objects.filter(pk=self.producto.pk).update(stock=0)
        sdk = self.sdk()
        with self.assertRaises(ConflictoCobro):
            cobrar(self.compra, self.datos, sdk)
        sdk.payment.return_value.create.assert_not_called()

    def test_timeout_reintenta_con_la_misma_clave_y_sin_reservar_dos_veces(self):
        sdk = self.sdk()
        sdk.payment.return_value.create.side_effect = [TimeoutError(),
            {"status": 201, "response": {"id": 123, "status": "approved"}}]
        with self.assertRaises(TimeoutError):
            cobrar(self.compra, self.datos, sdk)
        self.compra.refresh_from_db()
        self.assertTrue(self.compra.huella_cobro)
        cobrar(self.compra, self.datos, sdk)
        calls = sdk.payment.return_value.create.call_args_list
        self.assertEqual(calls[0].args[1].custom_headers, calls[1].args[1].custom_headers)
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 0)

    def test_timeout_bloquea_otra_tarjeta_y_cancelacion(self):
        sdk = self.sdk()
        sdk.payment.return_value.create.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            cobrar(self.compra, self.datos, sdk)
        with self.assertRaises(ConflictoCobro):
            cobrar(self.compra, {**self.datos, "token": "otro-token"}, sdk)
        self.client.force_login(self.socio)
        self.client.post(reverse("compra_cancelar", args=[self.compra.pk]))
        self.compra.refresh_from_db()
        self.assertEqual(self.compra.estado, CompraTienda.Estado.PENDIENTE_PAGO)
        self.assertTrue(self.compra.stock_descontado)

    def test_rechazo_libera_stock_y_permite_nuevo_intento(self):
        clave = self.compra.clave_cobro
        cobrar(self.compra, self.datos, self.sdk("rejected"))
        self.producto.refresh_from_db()
        self.compra.refresh_from_db()
        self.assertEqual(self.producto.stock, 1)
        self.assertNotEqual(self.compra.clave_cobro, clave)
        self.assertFalse(self.compra.huella_cobro)
        cobrar(self.compra, {**self.datos, "token": "otra-tarjeta"}, self.sdk())
        self.compra.refresh_from_db()
        self.assertEqual(self.compra.estado, CompraTienda.Estado.PAGADA)

    def test_error_de_validacion_del_proveedor_libera_reserva(self):
        sdk = self.sdk()
        sdk.payment.return_value.create.return_value = {"status": 400, "response": {"message": "invalid token"}}
        cobrar(self.compra, self.datos, sdk)
        self.compra.refresh_from_db()
        self.producto.refresh_from_db()
        self.assertFalse(self.compra.huella_cobro)
        self.assertEqual(self.producto.stock, 1)

    def test_pago_pendiente_no_admite_otro_cobro(self):
        sdk = self.sdk("in_process")
        cobrar(self.compra, self.datos, sdk)
        with self.assertRaises(ConflictoCobro):
            cobrar(self.compra, self.datos, sdk)
        self.assertEqual(sdk.payment.return_value.create.call_count, 1)

    def test_pago_de_membresia_no_se_cobra_dos_veces(self):
        sdk = self.sdk()
        datos = {"token": "t", "transaction_amount": 20000, "external_reference": str(self.pago.pk)}
        cobrar(self.pago, datos, sdk)
        cobrar(self.pago, datos, sdk)
        self.assertEqual(sdk.payment.return_value.create.call_count, 1)
        self.pago.refresh_from_db()
        self.assertEqual(self.pago.estado, Pago.Estado.PAGADO)

    def test_devolver_stock_con_instancia_obsoleta_no_duplica_inventario(self):
        self.compra.descontar_stock()
        copia = CompraTienda.objects.get(pk=self.compra.pk)
        self.compra.devolver_stock()
        copia.devolver_stock()
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 1)

    def test_confirmacion_sin_stock_no_marca_compra_pagada(self):
        Producto.objects.filter(pk=self.producto.pk).update(stock=0)
        with self.assertRaises(ConflictoCobro):
            registrar_resultado(self.compra, 123, "approved")
        self.compra.refresh_from_db()
        self.assertEqual(self.compra.estado, CompraTienda.Estado.PENDIENTE_PAGO)

    @mock.patch("socios.views._mercadopago_token", return_value="test")
    @mock.patch("socios.views.mercadopago.SDK")
    def test_webhook_rechaza_monto_y_moneda_incorrectos(self, sdk_class, _):
        info = {"id": 123, "status": "approved", "currency_id": "CLP",
            "transaction_amount": 1, "external_reference": str(self.pago.pk),
            "metadata": {"clave_cobro": str(self.pago.clave_cobro)}}
        sdk_class.return_value.payment.return_value.get.return_value = {"response": info}
        self.assertFalse(_confirmar_pago_mercadopago(123))
        info.update(transaction_amount=20000, currency_id="USD")
        self.assertFalse(_confirmar_pago_mercadopago(123))
        self.pago.refresh_from_db()
        self.assertEqual(self.pago.estado, Pago.Estado.PENDIENTE)

    @mock.patch("socios.views._mercadopago_token", return_value="test")
    @mock.patch("socios.views.mercadopago.SDK")
    def test_webhook_json_confirma_una_sola_vez(self, sdk_class, _):
        from .test_auditoria import cabeceras_webhook
        secreto = secrets.token_hex(32)
        cobrar(self.compra, self.datos, self.sdk("in_process"))
        self.compra.refresh_from_db()
        info = {"id": 123, "status": "approved", "currency_id": "CLP",
            "transaction_amount": 5000, "external_reference": f"tienda-{self.compra.pk}",
            "metadata": {"clave_cobro": str(self.compra.clave_cobro)}}
        sdk_class.return_value.payment.return_value.get.return_value = {"response": info}
        with self.settings(MERCADOPAGO_WEBHOOK_SECRET=secreto):
            for _ in range(2):
                response = self.client.post(reverse("mercadopago_webhook") + "?data.id=123",
                    data=json.dumps({"type": "payment", "data": {"id": "123"}}), content_type="application/json",
                    **cabeceras_webhook("123", secreto))
                self.assertEqual(response.status_code, 200)
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 0)
        self.compra.refresh_from_db()
        self.assertEqual(self.compra.estado, CompraTienda.Estado.PAGADA)

    @mock.patch("socios.views._mercadopago_token", return_value="test")
    @mock.patch("socios.views.mercadopago.SDK")
    def test_notificacion_vieja_no_cambia_el_intento_actual(self, sdk_class, _):
        clave_antigua = self.compra.clave_cobro
        cobrar(self.compra, self.datos, self.sdk("rejected"))
        self.compra.refresh_from_db()
        nueva = self.compra.clave_cobro
        sdk_class.return_value.payment.return_value.get.return_value = {"response": {
            "id": 123, "status": "rejected", "currency_id": "CLP", "transaction_amount": 5000,
            "external_reference": f"tienda-{self.compra.pk}", "metadata": {"clave_cobro": str(clave_antigua)}}}
        self.assertTrue(_confirmar_pago_mercadopago(123))
        self.compra.refresh_from_db()
        self.assertEqual(self.compra.clave_cobro, nueva)

    @mock.patch("socios.views._mercadopago_token", return_value="test")
    def test_json_y_cuotas_invalidas_devuelven_400(self, _):
        self.client.force_login(self.socio)
        for payload in ([], {"token": "t", "installments": "abc"}, {"token": "t", "installments": -1}):
            for url in (reverse("pago_mercadopago_procesar", args=[self.pago.pk]),
                        reverse("compra_pagar_procesar", args=[self.compra.pk])):
                self.assertEqual(self.client.post(url, data=json.dumps(payload), content_type="application/json").status_code, 400)


class DocumentosSegurosTests(SeguridadFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.doc = DocumentoPaciente.objects.create(socio=self.socio, subido_por=self.kine,
            nombre="Examen", archivo="documentos/no-se-abre.pdf")
        self.otro = Usuario.objects.create_user("33333333-3", rol=Usuario.Rol.KINESIOLOGO)

    def test_profesional_sin_relacion_no_ve_archivo_ni_metadatos(self):
        self.assertFalse(_puede_ver_documento(self.otro, self.doc))
        self.client.force_login(self.otro)
        self.assertEqual(self.client.get(reverse("documento_ver", args=[self.doc.pk])).status_code, 404)
        response = self.client.get(reverse("detalle_cliente_kinesiologo", args=[self.socio.pk]))
        self.assertEqual(response.status_code, 404)

    def test_no_puede_crear_nota_o_sesion_para_autoasignarse_un_paciente(self):
        from .models import NotaProfesional, SesionKinesiologia
        self.client.force_login(self.otro)
        for url, datos in (
            (reverse("detalle_cliente_kinesiologo", args=[self.socio.pk]), {"tipo": "control", "texto": "x"}),
            (reverse("registrar_sesion_kine", args=[self.socio.pk]), {"asistio": "on"}),
        ):
            self.assertEqual(self.client.post(url, datos).status_code, 404)
        self.assertFalse(NotaProfesional.objects.filter(profesional=self.otro).exists())
        self.assertFalse(SesionKinesiologia.objects.filter(kinesiologo=self.otro).exists())
        self.assertFalse(_puede_ver_documento(self.otro, self.doc))

    def test_autor_y_paciente_conservan_acceso_administrador_no(self):
        admin = Usuario.objects.create_user("99999999-9", rol=Usuario.Rol.ADMIN)
        self.assertFalse(_puede_ver_documento(admin, self.doc))
        for usuario in (self.kine, self.socio):
            self.assertTrue(_puede_ver_documento(usuario, self.doc))

    def test_cita_vincula_profesional_y_paciente(self):
        Cita.objects.create(profesional=self.otro, socio=self.socio, fecha=self.hoy)
        self.assertTrue(_puede_ver_documento(self.otro, self.doc))

    def test_profesional_sin_relacion_no_sube_documentos(self):
        self.client.force_login(self.otro)
        response = self.client.post(reverse("detalle_cliente_kinesiologo", args=[self.socio.pk]), {"tipo_form": "documentos"})
        self.assertEqual(response.status_code, 404)


class AgendaSeguraTests(SeguridadFixtures, TestCase):
    def test_reactivar_cita_cancelada_no_ocupa_hora_reservada(self):
        cancelada = Cita.objects.create(profesional=self.kine, socio=self.socio,
            fecha=self.hoy, hora=time(10), estado=Cita.Estado.CANCELADA)
        Cita.objects.create(profesional=self.kine, fecha=self.hoy, hora=time(10))
        self.client.force_login(self.kine)
        response = self.client.post(reverse("agenda_kinesiologo"),
            {"accion": "estado", "cita": cancelada.pk, "estado": Cita.Estado.AGENDADA})
        self.assertEqual(response.status_code, 302)
        cancelada.refresh_from_db()
        self.assertEqual(cancelada.estado, Cita.Estado.CANCELADA)

    def test_base_de_datos_impide_duplicados_aun_sin_save(self):
        Cita.objects.create(profesional=self.kine, fecha=self.hoy, hora=time(10))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Cita.objects.bulk_create([Cita(profesional=self.kine, fecha=self.hoy, hora=time(10))])

    def test_consulta_con_conflicto_revierte_registro_y_descuento_de_sesion(self):
        from .models import SaldoSesionesKinesiologia, SesionKinesiologia
        saldo = SaldoSesionesKinesiologia.objects.create(cliente=self.socio, kinesiologo=self.kine, sesiones_disponibles=2)
        manana = self.hoy + timedelta(days=1)
        Cita.objects.create(profesional=self.kine, fecha=manana, hora=time(10))
        self.client.force_login(self.kine)
        response = self.client.post(reverse("registrar_sesion_kine", args=[self.socio.pk]),
            {"asistio": "on", "proxima_cita": manana.isoformat(), "proxima_cita_hora": "10:00"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(SesionKinesiologia.objects.exists())
        saldo.refresh_from_db()
        self.assertEqual(saldo.sesiones_disponibles, 2)


@skipUnlessDBFeature("has_select_for_update")
class ConcurrenciaSeguraTests(SeguridadFixtures, TransactionTestCase):
    def paralelo(self, funcion):
        barrera = Barrier(2)
        def ejecutar(_):
            close_old_connections()
            try:
                barrera.wait(timeout=10)
                return funcion()
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(ejecutar, range(2)))

    def test_dos_reservas_simultaneas_no_venden_la_ultima_unidad_dos_veces(self):
        otra = CompraTienda.objects.create(usuario=self.socio, total=5000, metodo=CompraTienda.Metodo.AL_RETIRAR)
        PedidoProducto.objects.create(usuario=self.socio, compra=otra, producto=self.producto, cantidad=1, precio_unitario=5000)
        barrera = Barrier(2)
        def reservar(compra_id):
            close_old_connections()
            try:
                barrera.wait(timeout=10)
                return CompraTienda.objects.get(pk=compra_id).descontar_stock()
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = list(pool.map(reservar, [self.compra.pk, otra.pk]))
        self.assertEqual(sorted(resultados), [False, True])
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 0)

    def test_devoluciones_simultaneas_reponen_solo_una_vez(self):
        self.compra.descontar_stock()
        def devolver():
            compra = CompraTienda.objects.get(pk=self.compra.pk)
            compra.devolver_stock()
        self.paralelo(devolver)
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 1)

    def test_dos_citas_simultaneas_solo_reservan_una_hora(self):
        def agendar():
            try:
                Cita.objects.create(profesional_id=self.kine.pk, fecha=self.hoy, hora=time(10))
                return True
            except HorarioOcupado:
                return False
        self.assertEqual(sorted(self.paralelo(agendar)), [False, True])
        self.assertEqual(Cita.objects.count(), 1)

    def test_cobros_simultaneos_comparten_clave_y_reservan_una_vez(self):
        llamadas = []
        proveedor = Barrier(2)
        sdk = self.sdk()
        def crear(datos, opciones):
            llamadas.append(opciones.custom_headers["x-idempotency-key"])
            proveedor.wait(timeout=10)
            return {"status": 201, "response": {"id": 123, "status": "approved"}}
        sdk.payment.return_value.create.side_effect = crear
        self.paralelo(lambda: cobrar(CompraTienda.objects.get(pk=self.compra.pk), self.datos, sdk))
        self.assertEqual(len(llamadas), 2)
        self.assertEqual(llamadas[0], llamadas[1])
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 0)
        self.compra.refresh_from_db()
        self.assertEqual(self.compra.estado, CompraTienda.Estado.PAGADA)

    def test_dos_ingresos_simultaneos_registran_una_asistencia(self):
        from .membresias import registrar_asistencia
        from .models import Asistencia
        admin = Usuario.objects.create_user("99999999-9", rol=Usuario.Rol.ADMIN)
        Pago.objects.filter(pk=self.pago.pk).update(estado=Pago.Estado.PAGADO)
        resultados = self.paralelo(lambda: registrar_asistencia(self.socio, admin)[2])
        self.assertEqual(sorted(resultados), [False, True])
        self.assertEqual(Asistencia.objects.count(), 1)

    def test_limite_compartido_no_permite_dos_cupos_simultaneos(self):
        from .middleware import consumir_limite
        with mock.patch("socios.middleware.time.time", return_value=1000):
            resultados = self.paralelo(lambda: consumir_limite("misma-cuenta", 1))
        self.assertEqual(sum(r == 0 for r in resultados), 1)
