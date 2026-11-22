"""Regresiones de aislamiento, acceso físico, credenciales y límites compartidos."""
import hashlib
import hmac
import importlib
import io
import json
import secrets
import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .acceso import pacientes_del_profesional
from .forms import ConfiguracionSitioForm, MembresiaForm, SerieRegistradaForm
from .membresias import estado_acceso, registrar_asistencia
from .middleware import consumir_limite
from .models import (Asistencia, Cita, ContratacionServicio, Ejercicio, LimiteSolicitud,
                     Membresia, NotaProfesional, Pago, PagoServicioKine, Plan,
                     PlanNutricional, Rutina, RutinaEjercicio, SerieRegistrada,
                     ServicioAdicional, SesionEntrenamiento, Usuario)
from .views import HistorialEntrenamientosView


def cabeceras_webhook(payment_id, secreto):
    ts, request_id = "1742505638683", "solicitud-prueba"
    manifiesto = f"id:{payment_id};request-id:{request_id};ts:{ts};"
    firma = hmac.new(secreto.encode(), manifiesto.encode(), hashlib.sha256).hexdigest()
    return {"HTTP_X_SIGNATURE": f"ts={ts},v1={firma}", "HTTP_X_REQUEST_ID": request_id}


class AuditoriaBase(TestCase):
    def setUp(self):
        self.hoy = timezone.localdate()
        self.socio = Usuario.objects.create_user("20000000-5", nombre="Ana", codigo_socio="SG-10")
        self.otro = Usuario.objects.create_user("30000000-1", nombre="Otro")
        self.admin = Usuario.objects.create_user("10000000-8", nombre="Admin", rol=Usuario.Rol.ADMIN)
        self.coach = Usuario.objects.create_user("40000000-7", nombre="Coach", rol=Usuario.Rol.COACH)
        self.plan = Plan.objects.create(nombre="Mensual", precio=20000)
        self.membresia = Membresia.objects.create(usuario=self.socio, plan=self.plan,
            fecha_inicio=self.hoy, fecha_fin=self.hoy + timedelta(days=30))
        self.pago = Pago.objects.create(membresia=self.membresia, periodo=self.hoy.strftime("%Y-%m"),
            fecha_vencimiento=self.hoy, monto=20000, estado=Pago.Estado.PAGADO)


class AsistenciaTests(AuditoriaBase):
    def test_ingreso_por_codigo_y_reintento_cuentan_un_dia(self):
        self.client.force_login(self.admin)
        for _ in range(2):
            response = self.client.post(reverse("control_acceso"), {"codigo": "SG-10"})
            self.assertEqual(response.status_code, 302)
        self.assertEqual(Asistencia.objects.count(), 1)
        self.assertEqual(Asistencia.objects.get().registrada_por, self.admin)
        self.assertContains(self.client.get(reverse("control_acceso")), "Ana")

    def test_pase_qr_firmado_registra_ingreso(self):
        from .identidad import crear_pase
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(reverse("control_acceso"), {"codigo": crear_pase(self.socio)}).status_code, 302)
        self.assertEqual(Asistencia.objects.count(), 1)

    def test_socio_no_registra_su_propio_ingreso(self):
        self.client.force_login(self.socio)
        self.assertEqual(self.client.post(reverse("control_acceso"), {"codigo": "SG-10"}).status_code, 302)
        with self.assertRaises(PermissionError):
            registrar_asistencia(self.socio, self.socio)
        self.assertFalse(Asistencia.objects.exists())

    def test_estado_y_fechas_bloquean_ingreso(self):
        for cambios in ({"estado": "pausada"}, {"estado": "cancelada"},
                        {"fecha_fin": self.hoy - timedelta(days=1)},
                        {"fecha_inicio": self.hoy + timedelta(days=1)}):
            with self.subTest(cambios=cambios):
                Membresia.objects.filter(pk=self.membresia.pk).update(**cambios)
                self.assertFalse(registrar_asistencia(self.socio, self.admin)[0].permitido)
                Membresia.objects.filter(pk=self.membresia.pk).update(estado="activa", fecha_inicio=self.hoy,
                    fecha_fin=self.hoy + timedelta(days=30))
        self.assertFalse(Asistencia.objects.exists())

    def test_cuota_vencida_bloquea_aunque_otra_este_pagada(self):
        Pago.objects.create(membresia=self.membresia, periodo="2020-01", monto=20000,
                            fecha_vencimiento=self.hoy - timedelta(days=1))
        self.assertEqual(estado_acceso(self.socio).codigo, "morosidad")
        self.assertFalse(registrar_asistencia(self.socio, self.admin)[0].permitido)

    def test_cuenta_desactivada_bloquea_ingreso(self):
        Usuario.objects.filter(pk=self.socio.pk).update(activo=False)
        self.assertFalse(registrar_asistencia(self.socio, self.admin)[0].permitido)

    def test_historial_no_admite_filtro_ajeno(self):
        registrar_asistencia(self.socio, self.admin)
        self.client.force_login(self.otro)
        response = self.client.get(reverse("mis_asistencias"), {"usuario": self.socio.pk})
        self.assertEqual(list(response.context["asistencias"]), [])
        self.client.force_login(self.socio)
        self.assertContains(self.client.get(reverse("mis_asistencias")), "Mensual")

    def test_db_impide_dos_ingresos_el_mismo_dia(self):
        registrar_asistencia(self.socio, self.admin)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Asistencia.objects.create(usuario=self.socio, membresia=self.membresia,
                                       registrada_por=self.admin, fecha=self.hoy)

    def test_codigo_invalido_no_genera_500(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(reverse("control_acceso"), {"codigo": "<script>"}).status_code, 400)


class AislamientoProfesionalTests(AuditoriaBase):
    def setUp(self):
        super().setUp()
        self.nutri = Usuario.objects.create_user("50000000-2", rol=Usuario.Rol.NUTRICIONISTA)
        self.otra_nutri = Usuario.objects.create_user("60000000-0", rol=Usuario.Rol.NUTRICIONISTA)
        self.servicio = ServicioAdicional.objects.create(nombre="Nutrición", precio=20000, rol_profesional="nutricionista")
        self.contrato = ContratacionServicio.objects.create(usuario=self.socio, servicio=self.servicio, estado="confirmado")

    def test_contrato_sin_asignacion_no_expone_paciente(self):
        self.client.force_login(self.nutri)
        self.assertFalse(pacientes_del_profesional(self.nutri).exists())
        for nombre in ("panel_nutricionista", "pacientes_nutricionista", "agenda_nutricionista"):
            self.assertNotContains(self.client.get(reverse(nombre)), "Ana")
        self.assertEqual(self.client.get(reverse("detalle_cliente_nutricionista", args=[self.socio.pk])).status_code, 404)

    def test_admin_asigna_y_solo_profesional_asignado_accede(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("contratacion_marcar_confirmado", args=[self.contrato.pk]), {"profesional": self.nutri.pk})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(pacientes_del_profesional(self.nutri).filter(pk=self.socio.pk).exists())
        self.assertFalse(pacientes_del_profesional(self.otra_nutri).filter(pk=self.socio.pk).exists())
        self.client.force_login(self.nutri)
        self.assertContains(self.client.get(reverse("detalle_cliente_nutricionista", args=[self.socio.pk])), "Ana")

    def test_rol_incompatible_no_se_asigna(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("contratacion_marcar_confirmado", args=[self.contrato.pk]), {"profesional": self.coach.pk})
        self.assertEqual(response.status_code, 404)
        self.contrato.refresh_from_db()
        self.assertIsNone(self.contrato.profesional_id)

    def test_no_se_autoasigna_desde_agenda(self):
        self.client.force_login(self.nutri)
        self.client.post(reverse("agenda_nutricionista"), {"accion": "agendar", "socio": self.socio.pk,
            "fecha": self.hoy.isoformat(), "hora": "10:00"})
        self.assertFalse(Cita.objects.exists())

    def test_vinculo_no_expone_notas_ni_pautas_de_otro_profesional(self):
        for profesional in (self.nutri, self.otra_nutri):
            Cita.objects.create(profesional=profesional, socio=self.socio, fecha=self.hoy)
        NotaProfesional.objects.create(profesional=self.otra_nutri, socio=self.socio, texto="NOTA-PRIVADA-OTRA")
        PlanNutricional.objects.create(profesional=self.otra_nutri, socio=self.socio, kcal_meta=1800, recomendaciones="PAUTA-PRIVADA-OTRA")
        self.client.force_login(self.nutri)
        response = self.client.get(reverse("detalle_cliente_nutricionista", args=[self.socio.pk]))
        self.assertNotContains(response, "NOTA-PRIVADA-OTRA")
        self.assertIsNone(response.context["plan_vigente"])


class ComprobantesPrivadosTests(AuditoriaBase):
    def setUp(self):
        super().setUp()
        self.directorio = tempfile.TemporaryDirectory()
        self.addCleanup(self.directorio.cleanup)
        self.raiz = Path(self.directorio.name)
        override = override_settings(MEDIA_ROOT=self.raiz / "publico", PRIVATE_ROOT=self.raiz / "privado")
        override.enable()
        self.addCleanup(override.disable)
        self.pago.comprobante = "comprobantes/prueba.pdf"
        self.pago.save()
        archivo = settings.PRIVATE_ROOT / self.pago.comprobante.name
        archivo.parent.mkdir(parents=True)
        archivo.write_bytes(b"%PDF-1.4 prueba")

    def test_solo_dueno_o_admin_descargan(self):
        url = reverse("comprobante_ver", args=["membresia", self.pago.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        for usuario in (self.otro, self.coach):
            self.client.force_login(usuario)
            self.assertEqual(self.client.get(url).status_code, 404)
        for usuario in (self.socio, self.admin):
            self.client.force_login(usuario)
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertIn("no-store", response["Cache-Control"])
            self.assertTrue(response["Content-Disposition"].startswith("attachment"))
            # El cliente de Django cierra el archivo al consumir el iterador.
            self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.4 prueba")

    def test_privado_no_esta_disponible_por_media(self):
        self.assertEqual(self.client.get("/media/comprobantes/prueba.pdf").status_code, 404)

    def test_traslado_verifica_y_es_repetible(self):
        privado = settings.PRIVATE_ROOT / self.pago.comprobante.name
        publico = settings.MEDIA_ROOT / self.pago.comprobante.name
        publico.parent.mkdir(parents=True)
        publico.write_bytes(privado.read_bytes())
        call_command("privatizar_comprobantes", stdout=io.StringIO())
        self.assertTrue(publico.exists())
        for _ in range(2):
            call_command("privatizar_comprobantes", aplicar=True, stdout=io.StringIO())
        self.assertFalse(publico.exists())
        self.assertEqual(privado.read_bytes(), b"%PDF-1.4 prueba")

    def test_conflicto_no_sobrescribe_ni_elimina(self):
        publico = settings.MEDIA_ROOT / self.pago.comprobante.name
        publico.parent.mkdir(parents=True)
        publico.write_bytes(b"otro archivo")
        with self.assertRaises(CommandError):
            call_command("privatizar_comprobantes", aplicar=True, stdout=io.StringIO())
        self.assertEqual(publico.read_bytes(), b"otro archivo")


class WebhookYCredencialesTests(AuditoriaBase):
    def setUp(self):
        super().setUp()
        self.secreto = secrets.token_hex(32)
        override = override_settings(MERCADOPAGO_WEBHOOK_SECRET=self.secreto)
        override.enable()
        self.addCleanup(override.disable)

    @mock.patch("socios.views._confirmar_pago_mercadopago", return_value=True)
    @mock.patch("socios.views._mercadopago_token", return_value="prueba")
    def test_sin_firma_o_id_alterado_no_contacta_proveedor(self, token, confirmar):
        for headers in ({}, cabeceras_webhook("999", self.secreto),
                        {"HTTP_X_SIGNATURE": "ts=123,v1=" + "é" * 64, "HTTP_X_REQUEST_ID": "prueba"}):
            response = self.client.post(reverse("mercadopago_webhook") + "?data.id=123&type=payment",
                data="{}", content_type="application/json", **headers)
            self.assertEqual(response.status_code, 403)
        confirmar.assert_not_called()

    @mock.patch("socios.views._confirmar_pago_mercadopago", return_value=True)
    @mock.patch("socios.views._mercadopago_token", return_value="prueba")
    def test_firma_correcta_y_cuerpo_coherente(self, token, confirmar):
        response = self.client.post(reverse("mercadopago_webhook") + "?data.id=123",
            data=json.dumps({"type": "payment", "data": {"id": "123"}}), content_type="application/json",
            **cabeceras_webhook("123", self.secreto))
        self.assertEqual(response.status_code, 200)
        confirmar.assert_called_once_with("123")

    @mock.patch("socios.views._confirmar_pago_mercadopago")
    def test_cuerpo_con_id_distinto_se_rechaza(self, confirmar):
        response = self.client.post(reverse("mercadopago_webhook") + "?data.id=123",
            data=json.dumps({"type": "payment", "data": {"id": "456"}}), content_type="application/json",
            **cabeceras_webhook("123", self.secreto))
        self.assertEqual(response.status_code, 400)
        confirmar.assert_not_called()

    def test_credenciales_no_son_campos_de_configuracion(self):
        self.assertNotIn("mercadopago_access_token", ConfiguracionSitioForm().fields)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("configuracion_sitio"))
        self.assertNotContains(response, self.secreto)

    def test_migracion_no_elimina_credenciales_sin_exportarlas(self):
        migracion = importlib.import_module("socios.migrations.0031_privacidad_y_asignacion")
        apps, schema = mock.Mock(), mock.Mock()
        apps.get_model.return_value.objects.using.return_value.all.return_value = [
            SimpleNamespace(mercadopago_access_token=self.secreto, mercadopago_public_key="")]
        with override_settings(MERCADOPAGO_ACCESS_TOKEN=""), self.assertRaises(RuntimeError):
            migracion.verificar_credenciales_exportadas(apps, schema)
        with override_settings(MERCADOPAGO_ACCESS_TOKEN=self.secreto):
            migracion.verificar_credenciales_exportadas(apps, schema)


class LimitesYFormulariosTests(AuditoriaBase):
    @override_settings(RATE_LIMIT_AUTH_ACCOUNT=2)
    def test_login_limita_por_cuenta_aunque_cambie_ip(self):
        for i in range(2):
            response = self.client.post(reverse("login"), {"username": "sin-cuenta", "password": "invalida"}, REMOTE_ADDR=f"10.0.0.{i}")
            self.assertEqual(response.status_code, 200)
        response = self.client.post(reverse("login"), {"username": "sin-cuenta", "password": "invalida"}, REMOTE_ADDR="10.0.0.3")
        self.assertEqual(response.status_code, 429)
        self.assertGreater(int(response["Retry-After"]), 0)
        self.assertFalse(LimiteSolicitud.objects.filter(clave__contains="sin-cuenta").exists())

    @override_settings(RATE_LIMIT_AUTH_IP=1, RATE_LIMIT_AUTH_ACCOUNT=100)
    def test_no_confia_en_x_forwarded_for(self):
        self.client.post(reverse("login"), {"username": "uno"})
        response = self.client.post(reverse("login"), {"username": "dos"}, HTTP_X_FORWARDED_FOR="8.8.8.8")
        self.assertEqual(response.status_code, 429)

    @mock.patch("socios.middleware.time.time", return_value=1000)
    def test_limite_expira(self, reloj):
        self.assertEqual(consumir_limite("prueba", 1), 0)
        self.assertGreater(consumir_limite("prueba", 1), 0)
        reloj.return_value = 2000
        self.assertEqual(consumir_limite("prueba", 1), 0)

    def test_csrf_en_registro_y_checkin(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(reverse("login"), {}).status_code, 403)
        client.force_login(self.admin)
        self.assertEqual(client.post(reverse("control_acceso"), {"codigo": "SG-10"}).status_code, 403)
        self.assertFalse(Asistencia.objects.exists())

    def test_pago_confirmado_no_admite_cambio_de_metodo(self):
        self.client.force_login(self.socio)
        for nombre in ("pago_efectivo", "pago_transferencia"):
            self.assertEqual(self.client.post(reverse(nombre, args=[self.pago.pk])).status_code, 409)

    def test_fechas_invertidas_se_rechazan(self):
        form = MembresiaForm(data={"usuario": self.socio.pk, "plan": self.plan.pk, "estado": "activa",
                                  "fecha_inicio": self.hoy, "fecha_fin": self.hoy - timedelta(days=1)})
        self.assertFalse(form.is_valid())
        self.assertIn("fecha_fin", form.errors)

    def test_plan_malformado_no_genera_500(self):
        self.assertEqual(self.client.get(reverse("registro"), {"plan": "no-es-numero"}).status_code, 200)

    def test_registro_con_datos_personales_no_es_cacheable(self):
        self.assertIn("no-store", self.client.get(reverse("registro"))["Cache-Control"])


class EntrenamientoAuditoriaTests(AuditoriaBase):
    def setUp(self):
        super().setUp()
        self.ejercicio = Ejercicio.objects.create(nombre="Sentadilla")
        self.rutina = Rutina.objects.create(usuario=self.socio, nombre="Fuerza")
        RutinaEjercicio.objects.create(rutina=self.rutina, ejercicio=self.ejercicio, series=3)
        self.client.force_login(self.socio)

    def test_doble_inicio_reutiliza_sesion_y_no_duplica_series(self):
        for _ in range(2):
            self.client.post(reverse("iniciar_entrenamiento", args=[self.rutina.pk]))
        self.assertEqual(SesionEntrenamiento.objects.count(), 1)
        self.assertEqual(SerieRegistrada.objects.count(), 3)

    def test_finalizar_guarda_rpe_y_muestra_historial(self):
        self.client.post(reverse("iniciar_entrenamiento", args=[self.rutina.pk]))
        sesion = SesionEntrenamiento.objects.get()
        series = list(sesion.series.all())
        datos = {"form-TOTAL_FORMS": "3", "form-INITIAL_FORMS": "3", "form-MAX_NUM_FORMS": "1000", "finalizar": "1"}
        for i, serie in enumerate(series):
            datos.update({f"form-{i}-id": str(serie.pk), f"form-{i}-peso": "50", f"form-{i}-repeticiones": "8",
                          f"form-{i}-rpe": "7", f"form-{i}-completada": "on"})
        response = self.client.post(reverse("entrenamiento_activo", args=[sesion.pk]), datos)
        self.assertRedirects(response, reverse("detalle_entrenamiento", args=[sesion.pk]))
        sesion.refresh_from_db()
        self.assertIsNotNone(sesion.fecha_fin)
        self.assertEqual(sesion.series.filter(rpe=7).count(), 3)
        self.assertContains(self.client.get(reverse("historial_entrenamientos")), "Fuerza")

    def test_otro_socio_no_puede_iniciar_rutina_ajena(self):
        self.rutina.usuario = self.otro
        self.rutina.save()
        self.assertEqual(self.client.post(reverse("iniciar_entrenamiento", args=[self.rutina.pk])).status_code, 404)

    def test_rpe_y_peso_se_validan_en_servidor(self):
        for rpe in (0, 11):
            self.assertFalse(SerieRegistradaForm(data={"peso": 10, "repeticiones": 5, "rpe": rpe}).is_valid())
        self.assertFalse(SerieRegistradaForm(data={"peso": -1, "repeticiones": 5}).is_valid())
        self.assertTrue(SerieRegistradaForm(data={"peso": 10, "repeticiones": 5, "rpe": 8}).is_valid())

    def test_historial_calcula_metricas_en_una_consulta(self):
        for _ in range(3):
            sesion = SesionEntrenamiento.objects.create(usuario=self.socio, nombre_rutina="Fuerza", fecha_fin=timezone.now())
            SerieRegistrada.objects.create(sesion=sesion, ejercicio=self.ejercicio, peso=10, repeticiones=5, completada=True)
            SerieRegistrada.objects.create(sesion=sesion, ejercicio=self.ejercicio, peso=20, repeticiones=5, completada=False)
        view = HistorialEntrenamientosView()
        view.request = SimpleNamespace(user=self.socio)
        with self.assertNumQueries(1):
            for sesion in view.get_queryset():
                self.assertEqual(sesion.series_completadas, 1)
                self.assertEqual(sesion.volumen_total, 50)
