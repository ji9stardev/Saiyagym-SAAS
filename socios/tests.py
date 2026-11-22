from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.signals import request_finished
from django.db import close_old_connections
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .forms import PagoServicioKineForm, PerfilKinesiologoForm, normalizar_whatsapp
from .models import (
    Anamnesis, Cita, CompraTienda, DocumentoPaciente, Membresia, Producto, NotaProfesional, Pago, PagoServicioKine, PerfilKinesiologo, Plan,
    ContratacionServicio, EvaluacionFisica, EvaluacionNutricional, Ejercicio, MiembroEquipo, PlanNutricional, Rutina, SaldoSesionesKinesiologia, SesionKinesiologia, ServicioAdicional, Usuario,
)


class KinesiologiaTestBase(TestCase):
    def setUp(self):
        self.kine = Usuario.objects.create_user("11111111-1", "clave", nombre="Ana", apellido="Kine", rol=Usuario.Rol.KINESIOLOGO)
        self.socio = Usuario.objects.create_user("22222222-2", "clave", nombre="Juan", apellido="Socio")
        plan = Plan.objects.create(nombre="Mensual", precio=20000)
        hoy = date.today()
        membresia = Membresia.objects.create(usuario=self.socio, plan=plan, fecha_inicio=hoy, fecha_fin=hoy + timedelta(days=30))
        Pago.objects.create(membresia=membresia, periodo=hoy.strftime("%Y-%m"), monto=20000,
                            fecha_vencimiento=hoy, estado=Pago.Estado.PAGADO)
        PerfilKinesiologo.objects.create(profesional=self.kine, tarifa_sesion_individual=15000, tarifa_pack_5=65000)

    def crear_pago(self, sesiones=5, estado=PagoServicioKine.Estado.PENDIENTE):
        return PagoServicioKine.objects.create(
            cliente=self.socio, kinesiologo=self.kine, servicio_tipo=PagoServicioKine.TipoServicio.PACK_5,
            sesiones_otorgadas=sesiones, monto=65000, metodo_pago=PagoServicioKine.MetodoPago.EFECTIVO_DIRECTO,
            estado=estado,
        )

    def saldo(self):
        s = SaldoSesionesKinesiologia.objects.filter(cliente=self.socio, kinesiologo=self.kine).first()
        return s.sesiones_disponibles if s else 0


class AprobarRechazarPagoKineTests(KinesiologiaTestBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.kine)

    def test_aprobar_dos_veces_suma_sesiones_una_sola_vez(self):
        pago = self.crear_pago()
        url = reverse("pago_kine_aprobar", args=[pago.pk])
        self.client.post(url)
        self.client.post(url)
        self.assertEqual(self.saldo(), 5)

    def test_aprobar_pago_rechazado_no_suma(self):
        pago = self.crear_pago(estado=PagoServicioKine.Estado.RECHAZADO)
        self.client.post(reverse("pago_kine_aprobar", args=[pago.pk]))
        pago.refresh_from_db()
        self.assertEqual(pago.estado, PagoServicioKine.Estado.RECHAZADO)
        self.assertEqual(self.saldo(), 0)

    def test_no_se_puede_rechazar_pago_aprobado(self):
        pago = self.crear_pago()
        self.client.post(reverse("pago_kine_aprobar", args=[pago.pk]))
        self.client.post(reverse("pago_kine_rechazar", args=[pago.pk]))
        pago.refresh_from_db()
        self.assertEqual(pago.estado, PagoServicioKine.Estado.APROBADO)
        self.assertEqual(self.saldo(), 5)

    def test_rechazar_pendiente(self):
        pago = self.crear_pago()
        self.client.post(reverse("pago_kine_rechazar", args=[pago.pk]))
        pago.refresh_from_db()
        self.assertEqual(pago.estado, PagoServicioKine.Estado.RECHAZADO)


class SolicitarPagoKineTests(KinesiologiaTestBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.socio)

    def url(self, tipo, kine=None):
        return reverse("solicitar_pago_kine", args=[(kine or self.kine).pk, tipo])

    def test_pack_sin_precio_da_404(self):
        self.assertEqual(self.client.get(self.url("pack_10")).status_code, 404)
        resp = self.client.post(self.url("pack_10"), {"metodo_pago": "efectivo_directo"})
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(PagoServicioKine.objects.exists())

    def test_kinesiologo_inactivo_da_404(self):
        self.kine.activo = False
        self.kine.save()
        self.assertEqual(self.client.get(self.url("individual")).status_code, 404)

    def test_pago_con_precio_usa_tarifa(self):
        self.client.post(self.url("pack_5"), {"metodo_pago": "efectivo_directo"})
        pago = PagoServicioKine.objects.get()
        self.assertEqual(pago.monto, Decimal("65000"))
        self.assertEqual(pago.sesiones_otorgadas, 5)

    def test_servicios_no_crea_perfiles(self):
        otro = Usuario.objects.create_user("33333333-3", "clave", nombre="Sin", apellido="Tarifas", rol=Usuario.Rol.KINESIOLOGO)
        resp = self.client.get(reverse("servicios"))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(PerfilKinesiologo.objects.filter(profesional=otro).exists())


class PanelYSesionesKineTests(KinesiologiaTestBase):
    def setUp(self):
        super().setUp()
        SaldoSesionesKinesiologia.objects.create(cliente=self.socio, kinesiologo=self.kine, sesiones_disponibles=1)
        self.client.force_login(self.kine)

    def test_panel_lista_clientes_con_saldo(self):
        resp = self.client.get(reverse("panel_kinesiologo"))
        self.assertEqual(resp.context["total_clientes"], 1)
        self.assertContains(resp, reverse("pacientes_kinesiologo"))

    def test_pacientes_lista_con_ficha_y_alerta_de_pack(self):
        resp = self.client.get(reverse("pacientes_kinesiologo"))
        self.assertContains(resp, reverse("detalle_cliente_kinesiologo", args=[self.socio.pk]))
        fila = resp.context["filas"][0]
        self.assertEqual(fila["socio"], self.socio)
        self.assertIn("renovar", fila["claves"])

    def test_socio_no_entra_a_pacientes(self):
        self.client.force_login(self.socio)
        self.assertEqual(self.client.get(reverse("pacientes_kinesiologo")).status_code, 302)

    def test_registrar_sesion_descuenta_y_no_baja_de_cero(self):
        url = reverse("registrar_sesion_kine", args=[self.socio.pk])
        self.client.post(url, {"asistio": "on"})
        self.assertEqual(self.saldo(), 0)
        self.client.post(url, {"asistio": "on"})
        self.assertEqual(self.saldo(), 0)
        self.assertFalse(NotaProfesional.objects.exists())


class FormulariosKineTests(TestCase):
    def test_tarifa_negativa_invalida(self):
        form = PerfilKinesiologoForm(data={"tarifa_sesion_individual": "-15000"})
        self.assertFalse(form.is_valid())
        self.assertIn("tarifa_sesion_individual", form.errors)

    def comprobante(self, nombre, contenido):
        return PagoServicioKineForm(
            data={"metodo_pago": "transferencia"},
            files={"comprobante_pago": SimpleUploadedFile(nombre, contenido)},
        )

    def test_rechaza_html(self):
        self.assertFalse(self.comprobante("comprobante.html", b"<script>alert(1)</script>").is_valid())

    def test_rechaza_html_disfrazado_de_png(self):
        self.assertFalse(self.comprobante("comprobante.png", b"<script>alert(1)</script>").is_valid())

    def test_acepta_pdf_y_png(self):
        self.assertTrue(self.comprobante("c.pdf", b"%PDF-1.4 contenido").is_valid())
        self.assertTrue(self.comprobante("c.png", b"\x89PNG\r\n\x1a\n" + b"0" * 20).is_valid())


class WhatsappProfesionalTests(TestCase):
    def setUp(self):
        self.nutri = Usuario.objects.create_user("44444444-4", "clave", nombre="Sofía", apellido="Nutri", rol=Usuario.Rol.NUTRICIONISTA)
        ServicioAdicional.objects.create(nombre="Nutricionista", precio=20000, rol_profesional=Usuario.Rol.NUTRICIONISTA)

    def test_normaliza_numero_chileno(self):
        self.assertEqual(normalizar_whatsapp("+56 9 1234 5678"), "56912345678")
        self.assertEqual(normalizar_whatsapp("9 1234 5678"), "56912345678")
        self.assertEqual(normalizar_whatsapp(""), "")

    def test_profesional_guarda_su_whatsapp_y_aparece_en_la_landing(self):
        self.client.force_login(self.nutri)
        resp = self.client.post(reverse("contacto_profesional"), {"whatsapp": "9 8765 4321"})
        self.assertRedirects(resp, reverse("contacto_profesional"))
        self.nutri.refresh_from_db()
        self.assertEqual(self.nutri.whatsapp, "56987654321")
        self.client.logout()
        self.assertContains(self.client.get(reverse("inicio")), "wa.me/56987654321")

    def test_numero_invalido_no_se_guarda(self):
        self.client.force_login(self.nutri)
        resp = self.client.post(reverse("contacto_profesional"), {"whatsapp": "123"})
        self.assertEqual(resp.status_code, 200)
        self.nutri.refresh_from_db()
        self.assertEqual(self.nutri.whatsapp, "")

    def test_socio_no_puede_entrar(self):
        socio = Usuario.objects.create_user("55555555-5", "clave", nombre="Juan", apellido="Socio")
        self.client.force_login(socio)
        self.assertEqual(self.client.get(reverse("contacto_profesional")).status_code, 302)


class CuentaMiembroEquipoTests(TestCase):
    def setUp(self):
        self.admin = Usuario.objects.create_user("10000000-8", "clave", nombre="Ad", apellido="Min", rol=Usuario.Rol.ADMIN)
        self.client.force_login(self.admin)

    def datos(self, **extra):
        return {"nombre": "Camila Rojas Soto", "cargo": "nutricionista", "rut": "12.345.678-5", "orden": 0, "activo": "on", **extra}

    def test_nutricionista_crea_cuenta_con_su_rol(self):
        resp = self.client.post(reverse("equipo_create"), self.datos(), follow=True)
        miembro = MiembroEquipo.objects.get()
        self.assertEqual(miembro.usuario.rut, "12345678-5")
        self.assertEqual(miembro.usuario.rol, Usuario.Rol.NUTRICIONISTA)
        self.assertEqual((miembro.usuario.nombre, miembro.usuario.apellido), ("Camila", "Rojas Soto"))
        aviso = [str(m) for m in resp.context["messages"] if "Contraseña" in str(m)][0]
        clave = aviso.split("Contraseña: ")[1].split(" ")[0]
        self.assertTrue(miembro.usuario.check_password(clave))

    def test_rut_obligatorio_para_kine(self):
        resp = self.client.post(reverse("equipo_create"), self.datos(cargo="kinesiologo", rut=""))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(MiembroEquipo.objects.exists())

    def test_personal_trainer_crea_cuenta_de_coach_y_exige_rut(self):
        resp = self.client.post(reverse("equipo_create"), self.datos(cargo="personal_trainer", rut=""))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(MiembroEquipo.objects.exists())
        self.client.post(reverse("equipo_create"), self.datos(cargo="personal_trainer"))
        self.assertEqual(MiembroEquipo.objects.get().usuario.rol, Usuario.Rol.COACH)

    def test_editar_no_duplica_y_ajusta_rol(self):
        self.client.post(reverse("equipo_create"), self.datos())
        miembro = MiembroEquipo.objects.get()
        self.client.post(reverse("equipo_update", args=[miembro.pk]), self.datos(cargo="kinesiologo"))
        miembro.refresh_from_db()
        self.assertEqual(Usuario.objects.filter(rut="12345678-5").count(), 1)
        self.assertEqual(miembro.usuario.rol, Usuario.Rol.KINESIOLOGO)

    def test_rut_repetido(self):
        resp = self.client.post(reverse("equipo_create"), self.datos(rut="10000000-8"))
        self.assertContains(resp, "Ya existe un usuario con ese RUT")


class AgregarEjercicioRutinaTests(TestCase):
    def setUp(self):
        self.socio = Usuario.objects.create_user("20000000-5", "clave", nombre="Ana", apellido="Socia")
        hoy = date.today()
        membresia = Membresia.objects.create(usuario=self.socio, plan=Plan.objects.create(nombre="Mensual", precio=20000),
                                             fecha_inicio=hoy, fecha_fin=hoy + timedelta(days=30))
        Pago.objects.create(membresia=membresia, periodo=hoy.strftime("%Y-%m"), monto=20000,
                            fecha_vencimiento=hoy, estado=Pago.Estado.PAGADO)
        self.client.force_login(self.socio)
        self.ejercicios = [Ejercicio.objects.create(nombre=f"Ejercicio {i}") for i in range(4)]

    def test_pagina_trae_boton_y_fila_plantilla(self):
        resp = self.client.get(reverse("mi_rutina_create"))
        self.assertContains(resp, 'id="agregarEjercicio"')
        self.assertContains(resp, "__prefix__")

    def test_guarda_fila_agregada_con_el_boton(self):
        resp = self.client.get(reverse("mi_rutina_create"))
        prefix = resp.context["formset"].prefix
        datos = {"nombre": "Full body", "objetivo": "",
                 f"{prefix}-TOTAL_FORMS": "4", f"{prefix}-INITIAL_FORMS": "0",
                 f"{prefix}-MIN_NUM_FORMS": "0", f"{prefix}-MAX_NUM_FORMS": "1000"}
        for i, ej in enumerate(self.ejercicios):
            datos.update({f"{prefix}-{i}-ejercicio": ej.pk, f"{prefix}-{i}-series": 3,
                          f"{prefix}-{i}-repeticiones": "12", f"{prefix}-{i}-descanso_segundos": 60,
                          f"{prefix}-{i}-orden": i})
        self.client.post(reverse("mi_rutina_create"), datos)
        self.assertEqual(Rutina.objects.get().items.count(), 4)


class SesionKinesiologiaTests(KinesiologiaTestBase):
    def setUp(self):
        super().setUp()
        self.saldo = SaldoSesionesKinesiologia.objects.create(cliente=self.socio, kinesiologo=self.kine, sesiones_disponibles=2)
        self.client.force_login(self.kine)
        self.url = reverse("registrar_sesion_kine", args=[self.socio.pk])

    def datos(self, **extra):
        base = {
            "asistio": "on", "dolor_antes": "6", "dolor_despues": "4",
            "subjetivo": "Menos dolor al subir escaleras", "objetivo": "Flexión mejora", "plan": "Progresar sentadilla",
            "tecnicas": ["Terapia manual", "Crioterapia"], "ejercicios_casa": "Puente 3x12\nSentadilla 3x10",
            "medicion_nombre_1": "Flexión rodilla (°)", "medicion_valor_1": "110",
        }
        base.update(extra)
        return base

    def test_sesion_se_guarda_y_descuenta_del_pack(self):
        resp = self.client.post(self.url, self.datos())
        self.assertRedirects(resp, reverse("evolucion_kine", args=[self.socio.pk]))
        sesion = SesionKinesiologia.objects.get()
        self.assertTrue(sesion.descontada)
        self.assertEqual(sesion.mediciones, [{"nombre": "Flexión rodilla (°)", "valor": 110.0}])
        self.assertEqual(sesion.tecnicas, ["Terapia manual", "Crioterapia"])
        self.assertEqual(sesion.ejercicios_lista, ["Puente 3x12", "Sentadilla 3x10"])
        self.saldo.refresh_from_db()
        self.assertEqual(self.saldo.sesiones_disponibles, 1)

    def test_ausencia_no_descuenta(self):
        datos = self.datos()
        datos.pop("asistio")
        self.client.post(self.url, datos)
        self.assertFalse(SesionKinesiologia.objects.get().descontada)
        self.saldo.refresh_from_db()
        self.assertEqual(self.saldo.sesiones_disponibles, 2)

    def test_medicion_sin_valor_es_error(self):
        resp = self.client.post(self.url, self.datos(medicion_valor_1=""))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(SesionKinesiologia.objects.exists())

    def test_evolucion_compara_con_sesion_anterior(self):
        self.client.post(self.url, self.datos())
        self.client.post(self.url, self.datos(dolor_despues="3", medicion_valor_1="118"))
        resp = self.client.get(reverse("evolucion_kine", args=[self.socio.pk]))
        self.assertEqual(resp.status_code, 200)
        ultima = resp.context["sesiones"][0]
        self.assertEqual(ultima.numero, 2)
        textos = {c["nombre"]: (c["texto"], c["tono"]) for c in ultima.cambios}
        self.assertEqual(textos["Flexión rodilla (°)"], ("+8 vs. sesión anterior", "bien"))
        self.assertEqual(textos["Dolor al terminar"], ("−1 vs. sesión anterior", "bien"))
        self.assertEqual(len(resp.context["graficos_mediciones"]), 1)

    def test_formulario_precarga_mediciones_anteriores(self):
        self.client.post(self.url, self.datos())
        resp = self.client.get(self.url)
        self.assertEqual(resp.context["form"]["medicion_nombre_1"].initial, "Flexión rodilla (°)")

    def test_socio_no_puede_registrar(self):
        self.client.force_login(self.socio)
        self.client.post(self.url, self.datos())
        self.assertFalse(SesionKinesiologia.objects.exists())


class FichaPacienteTests(KinesiologiaTestBase):
    def setUp(self):
        super().setUp()
        Cita.objects.create(profesional=self.kine, socio=self.socio, fecha=timezone.localdate())
        self.client.force_login(self.kine)
        self.url = reverse("detalle_cliente_kinesiologo", args=[self.socio.pk])

    def test_pestanas_se_muestran(self):
        for tab in ("resumen", "consulta", "historial"):
            resp = self.client.get(self.url + "?tab=" + tab)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.context["tab"], tab)
        self.assertNotIn("plan", dict(resp.context["pestanas"]))

    def test_registrar_consulta_con_recomendaciones_y_hora(self):
        resp = self.client.post(self.url + "?tab=consulta", {
            "tipo": "control", "texto": "Dolor de hombro", "tecnicas": ["Terapia manual"],
            "que_se_hizo": "Movilización", "recomendaciones": "Hielo 10 min\nPausas activas",
            "recomendaciones_visibles": "on", "proxima_cita": "2030-01-15", "proxima_cita_hora": "10:30",
        })
        self.assertRedirects(resp, self.url + "?tab=historial")
        nota = NotaProfesional.objects.get()
        self.assertEqual(nota.recomendaciones_lista, ["Hielo 10 min", "Pausas activas"])
        self.assertEqual(nota.tecnicas, ["Terapia manual"])
        self.assertEqual(nota.proxima_cita_hora.strftime("%H:%M"), "10:30")
        self.assertFalse(EvaluacionFisica.objects.exists())

    def test_evaluacion_opcional_se_guarda_si_tiene_peso(self):
        self.client.post(self.url + "?tab=consulta", {"tipo": "control", "texto": "Control", "eval-peso_kg": "70.5"})
        self.assertEqual(EvaluacionFisica.objects.get().peso_kg, Decimal("70.5"))

    def test_hora_sin_dia_es_error(self):
        resp = self.client.post(self.url + "?tab=consulta", {"tipo": "control", "texto": "x", "proxima_cita_hora": "10:00"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(NotaProfesional.objects.exists())

    def test_horario_ocupado_aparece_en_la_agenda(self):
        Cita.objects.create(profesional=self.kine, socio=self.socio, fecha=date.today() + timedelta(days=3), hora="11:00")
        Cita.objects.create(profesional=self.kine, fecha=date.today() + timedelta(days=3), hora="13:00", motivo="Almuerzo")
        resp = self.client.get(self.url + "?tab=consulta")
        self.assertIn("11:00", resp.context["ocupados_json"])
        self.assertIn("13:00", resp.context["ocupados_json"])

    def test_socio_ve_recomendaciones_visibles(self):
        NotaProfesional.objects.create(profesional=self.kine, socio=self.socio, texto="x", recomendaciones="Hielo diario")
        NotaProfesional.objects.create(profesional=self.kine, socio=self.socio, texto="y", recomendaciones="Secreta",
                                       recomendaciones_visibles=False)
        self.client.force_login(self.socio)
        resp = self.client.get(reverse("mi_cuenta"))
        self.assertContains(resp, "Hielo diario")
        self.assertNotContains(resp, "Secreta")


class PlanNutricionalTests(TestCase):
    def setUp(self):
        self.nutri = Usuario.objects.create_user("44444444-4", "clave", nombre="Sofía", apellido="Nutri", rol=Usuario.Rol.NUTRICIONISTA)
        self.socio = Usuario.objects.create_user("20000000-5", "clave", nombre="Ana", apellido="Socia")
        Cita.objects.create(profesional=self.nutri, socio=self.socio, fecha=timezone.localdate())
        self.client.force_login(self.nutri)
        self.url = reverse("detalle_cliente_nutricionista", args=[self.socio.pk])

    def test_nutricionista_tiene_pestana_plan(self):
        resp = self.client.get(self.url + "?tab=plan")
        self.assertEqual(resp.context["tab"], "plan")

    def test_guardar_plan_y_socio_lo_ve(self):
        datos = {"tipo_form": "plan", "kcal_meta": "1800", "proteinas_meta": "110", "recomendaciones": "Agua 2 litros",
                 "p_cereales_0": "2", "p_carnes_2": "3", "menu_0": "Pan integral con huevo"}
        resp = self.client.post(self.url + "?tab=plan", datos)
        self.assertRedirects(resp, self.url + "?tab=plan")
        plan = PlanNutricional.objects.get()
        self.assertEqual(plan.porciones["cereales"], [2, 0, 0, 0, 0])
        self.assertEqual(plan.totales(), {"kcal": 2 * 140 + 3 * 65, "proteinas": 2 * 3 + 3 * 11})
        self.client.force_login(self.socio)
        resp = self.client.get(reverse("mi_plan_nutricional"))
        self.assertContains(resp, "Pan integral con huevo")
        self.assertContains(resp, "1800")

    def test_kine_no_puede_guardar_plan(self):
        kine = Usuario.objects.create_user("11111111-1", "clave", nombre="K", apellido="K", rol=Usuario.Rol.KINESIOLOGO)
        self.client.force_login(kine)
        resp = self.client.post(reverse("detalle_cliente_kinesiologo", args=[self.socio.pk]), {"tipo_form": "plan", "kcal_meta": "1800"})
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(PlanNutricional.objects.exists())


class EvaluacionNutricionalTests(TestCase):
    def setUp(self):
        self.nutri = Usuario.objects.create_user("44444444-4", "clave", nombre="Sofía", apellido="Nutri", rol=Usuario.Rol.NUTRICIONISTA)
        self.socio = Usuario.objects.create_user("20000000-5", "clave", nombre="Ana", apellido="Socia", telefono="+56 9 1111 2222")
        servicio = ServicioAdicional.objects.create(nombre="Nutrición", precio=20000, rol_profesional=Usuario.Rol.NUTRICIONISTA)
        ContratacionServicio.objects.create(usuario=self.socio, servicio=servicio, profesional=self.nutri, estado=ContratacionServicio.Estado.CONFIRMADO)
        self.client.force_login(self.nutri)
        self.url = reverse("detalle_cliente_nutricionista", args=[self.socio.pk])

    def datos(self, **extra):
        base = {
            "tipo_form": "evaluacion", "tipo": "inicial", "objetivo": "bajar_grasa", "motivo": "Bajar grasa",
            "peso_kg": "68.4", "talla_cm": "163", "cintura_cm": "78", "cadera_cm": "101",
            "sexo": "F", "edad": "29", "factor_actividad": "1.550", "ajuste_calorico": "-15",
            "r24_hora_0": "07:30", "r24_detalle_0": "Pan con mantequilla", "frec_verduras": "3",
            "pliegue_triceps": "14", "pliegue_abdominal": "21",
        }
        base.update(extra)
        return base

    def test_evaluacion_calcula_requerimiento_e_indices(self):
        resp = self.client.post(self.url + "?tab=evaluacion", self.datos())
        self.assertRedirects(resp, self.url + "?tab=plan")
        ev = EvaluacionNutricional.objects.get()
        # Mifflin mujer: 10*68.4 + 6.25*163 - 5*29 - 161 = 1396.75; ×1.55 ×0.85
        self.assertEqual(ev.kcal_meta, round(1396.75 * 1.55 * 0.85))
        self.assertEqual(ev.proteinas_g, round(1.8 * 68.4))
        self.assertEqual(ev.imc, 25.7)
        self.assertEqual(ev.icc, 0.77)
        self.assertEqual(ev.suma_pliegues, 35.0)
        self.assertEqual(ev.recordatorio_24h, [{"tiempo": "Desayuno", "hora": "07:30", "detalle": "Pan con mantequilla"}])
        self.assertEqual(ev.frecuencia_consumo, {"verduras": 3})

    def test_plan_se_precarga_con_la_meta_de_la_evaluacion(self):
        self.client.post(self.url + "?tab=evaluacion", self.datos())
        resp = self.client.get(self.url + "?tab=plan")
        ev = EvaluacionNutricional.objects.get()
        self.assertEqual(resp.context["plan_form"].initial["kcal_meta"], ev.kcal_meta)

    def test_seguimiento_compara_controles(self):
        self.client.post(self.url + "?tab=evaluacion", self.datos())
        self.client.post(self.url + "?tab=evaluacion", self.datos(tipo="control", peso_kg="66.0", adherencia="80"))
        resp = self.client.get(self.url + "?tab=seguimiento")
        peso = next(r for r in resp.context["resumen_seguimiento"] if r["nombre"] == "Peso")
        self.assertEqual((peso["diff"], peso["tono"]), (-2.4, "bien"))

    def test_panel_avisa_pauta_por_enviar_y_control_vencido(self):
        self.client.post(self.url + "?tab=evaluacion", self.datos())
        NotaProfesional.objects.create(profesional=self.nutri, socio=self.socio, texto="x",
                                       proxima_cita=date.today() - timedelta(days=4))
        NotaProfesional.objects.filter(socio=self.socio).update(fecha=timezone.now() - timedelta(days=10))
        EvaluacionNutricional.objects.update(fecha=timezone.now() - timedelta(days=10))
        resp = self.client.get(reverse("panel_nutricionista"))
        self.assertEqual([p["socio"] for p in resp.context["pautas_por_enviar"]], [self.socio])
        self.assertEqual(resp.context["controles_vencidos"][0]["dias"], 4)

    def test_kine_no_puede_registrar_evaluacion_nutricional(self):
        kine = Usuario.objects.create_user("11111111-1", "clave", nombre="K", apellido="K", rol=Usuario.Rol.KINESIOLOGO)
        self.client.force_login(kine)
        resp = self.client.post(reverse("detalle_cliente_kinesiologo", args=[self.socio.pk]), self.datos())
        self.assertEqual(resp.status_code, 404)


class ContrasenaTests(TestCase):
    def setUp(self):
        self.socio = Usuario.objects.create_user("20000000-5", "ClaveVieja123", nombre="Ana", apellido="Socia", email="ana@correo.cl")

    def test_cambiar_contrasena(self):
        self.client.force_login(self.socio)
        resp = self.client.post(reverse("cambiar_contrasena"), {
            "old_password": "ClaveVieja123", "new_password1": "Gimnasio#2026x", "new_password2": "Gimnasio#2026x",
        })
        self.assertEqual(resp.status_code, 302)
        self.socio.refresh_from_db()
        self.assertTrue(self.socio.check_password("Gimnasio#2026x"))

    def test_recuperar_por_correo_flujo_completo(self):
        from django.core import mail
        resp = self.client.post(reverse("recuperar_contrasena"), {"email": "ANA@correo.cl"})
        self.assertRedirects(resp, reverse("recuperar_enviado"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("20000000-5", mail.outbox[0].body)
        enlace = next(l for l in mail.outbox[0].body.split() if "/recuperar-contrasena/" in l)
        ruta = enlace.split("://", 1)[1].split("/", 1)[1]
        resp = self.client.get("/" + ruta, follow=True)
        url_form = resp.redirect_chain[-1][0]
        resp = self.client.post(url_form, {"new_password1": "Gimnasio#2026x", "new_password2": "Gimnasio#2026x"})
        self.assertRedirects(resp, reverse("recuperar_listo"))
        self.socio.refresh_from_db()
        self.assertTrue(self.socio.check_password("Gimnasio#2026x"))

    def test_correo_de_usuario_inactivo_no_recibe_enlace(self):
        from django.core import mail
        self.socio.activo = False
        self.socio.save()
        self.client.post(reverse("recuperar_contrasena"), {"email": "ana@correo.cl"})
        self.assertEqual(len(mail.outbox), 0)

    def test_admin_genera_contrasena_nueva(self):
        admin = Usuario.objects.create_user("10000000-8", "clave", nombre="Ad", apellido="Min", rol=Usuario.Rol.ADMIN)
        self.client.force_login(admin)
        resp = self.client.post(reverse("restablecer_contrasena", args=[self.socio.pk]), follow=True)
        aviso = [str(m) for m in resp.context["messages"] if "Nueva contraseña" in str(m)][0]
        clave = aviso.split(": ")[1].split(" ")[0]
        self.socio.refresh_from_db()
        self.assertTrue(self.socio.check_password(clave))

    def test_socio_no_puede_restablecer_a_otro(self):
        otro = Usuario.objects.create_user("30000000-1", "clave", nombre="Otro", apellido="Socio")
        self.client.force_login(self.socio)
        self.client.post(reverse("restablecer_contrasena", args=[otro.pk]))
        otro.refresh_from_db()
        self.assertTrue(otro.check_password("clave"))


class PacientesNutricionistaTests(TestCase):
    def test_alertas_sin_evaluacion_y_pauta_por_enviar(self):
        nutri = Usuario.objects.create_user("44444444-4", "clave", nombre="Sofía", apellido="Nutri", rol=Usuario.Rol.NUTRICIONISTA)
        servicio = ServicioAdicional.objects.create(nombre="Nutrición", precio=20000, rol_profesional=Usuario.Rol.NUTRICIONISTA)
        nueva = Usuario.objects.create_user("20000000-5", "clave", nombre="Ana", apellido="Nueva")
        evaluada = Usuario.objects.create_user("30000000-1", "clave", nombre="Bea", apellido="Evaluada")
        for socio in (nueva, evaluada):
            ContratacionServicio.objects.create(usuario=socio, servicio=servicio, profesional=nutri, estado=ContratacionServicio.Estado.CONFIRMADO)
        EvaluacionNutricional.objects.create(socio=evaluada, profesional=nutri, peso_kg=Decimal("60"))
        self.client.force_login(nutri)
        resp = self.client.get(reverse("pacientes_nutricionista"))
        claves = {f["socio"].nombre: f["claves"] for f in resp.context["filas"]}
        self.assertIn("sin_eval", claves["Ana"])
        self.assertIn("pauta", claves["Bea"])


class AgendaTests(KinesiologiaTestBase):
    def setUp(self):
        super().setUp()
        SaldoSesionesKinesiologia.objects.create(cliente=self.socio, kinesiologo=self.kine, sesiones_disponibles=3)
        self.client.force_login(self.kine)
        self.url = reverse("agenda_kinesiologo")
        self.manana = timezone.localdate() + timedelta(days=1)

    def test_agendar_y_no_permitir_doble_reserva(self):
        datos = {"accion": "agendar", "socio": self.socio.pk, "fecha": self.manana.isoformat(), "hora": "10:00"}
        self.client.post(self.url, datos)
        self.client.post(self.url, {"accion": "bloquear", "fecha": self.manana.isoformat(), "hora": "10:00"})
        self.assertEqual(Cita.objects.count(), 1)
        self.assertEqual(Cita.objects.get().socio, self.socio)

    def test_no_agenda_socio_que_no_es_paciente(self):
        otro = Usuario.objects.create_user("33333333-3", "clave", nombre="Otro", apellido="Socio")
        self.client.post(self.url, {"accion": "agendar", "socio": otro.pk, "fecha": self.manana.isoformat(), "hora": "10:00"})
        self.assertFalse(Cita.objects.exists())

    def test_marcar_estado_y_desbloquear(self):
        cita = Cita.objects.create(profesional=self.kine, socio=self.socio, fecha=self.manana)
        bloqueo = Cita.objects.create(profesional=self.kine, fecha=self.manana, motivo="Almuerzo")
        self.client.post(self.url, {"accion": "estado", "cita": cita.pk, "estado": "no_asistio"})
        self.client.post(self.url, {"accion": "eliminar", "cita": bloqueo.pk})
        cita.refresh_from_db()
        self.assertEqual(cita.estado, Cita.Estado.NO_ASISTIO)
        self.assertFalse(Cita.objects.filter(pk=bloqueo.pk).exists())

    def test_otro_profesional_no_puede_tocar_la_cita(self):
        otro_kine = Usuario.objects.create_user("44444444-4", "clave", nombre="Beto", apellido="Kine", rol=Usuario.Rol.KINESIOLOGO)
        cita = Cita.objects.create(profesional=self.kine, socio=self.socio, fecha=self.manana)
        self.client.force_login(otro_kine)
        resp = self.client.post(self.url, {"accion": "estado", "cita": cita.pk, "estado": "cancelada"})
        self.assertEqual(resp.status_code, 404)

    def test_sesion_con_proxima_cita_queda_en_la_agenda_y_hoy_se_marca_atendida(self):
        hoy = Cita.objects.create(profesional=self.kine, socio=self.socio, fecha=timezone.localdate())
        self.client.post(reverse("registrar_sesion_kine", args=[self.socio.pk]), {
            "asistio": "on", "proxima_cita": self.manana.isoformat(), "proxima_cita_hora": "09:00",
        })
        hoy.refresh_from_db()
        self.assertEqual(hoy.estado, Cita.Estado.ATENDIDA)
        nueva = Cita.objects.get(fecha=self.manana)
        self.assertEqual(nueva.hora.strftime("%H:%M"), "09:00")
        resp = self.client.get(self.url + f"?semana={self.manana.isoformat()}")
        self.assertContains(resp, "Juan Socio")


class TiendaOnlineTests(TestCase):
    def setUp(self):
        self.socio = Usuario.objects.create_user("22222222-2", "clave", nombre="Juan", apellido="Socio", email="juan@x.cl")
        self.admin = Usuario.objects.create_user("99999999-9", "clave", nombre="Ad", apellido="Min", rol=Usuario.Rol.ADMIN)
        self.proteina = Producto.objects.create(nombre="Proteína", precio=25000, stock=3)
        self.shaker = Producto.objects.create(nombre="Shaker", precio=5000, stock=10)
        self.client.force_login(self.socio)

    def agregar(self, producto, veces=1, accion="sumar"):
        for _ in range(veces):
            self.client.post(reverse("carrito_actualizar", args=[producto.pk]), {"accion": accion})

    def test_carrito_no_supera_el_stock(self):
        self.agregar(self.proteina, 5)
        self.assertEqual(self.client.session["carrito"], {str(self.proteina.pk): 3})

    def test_pagar_al_retirar_reserva_stock_y_vacia_carrito(self):
        self.agregar(self.proteina, 2)
        self.agregar(self.shaker)
        self.client.post(reverse("carrito"), {"metodo": "retiro"})
        compra = CompraTienda.objects.get()
        self.assertEqual(compra.estado, CompraTienda.Estado.PAGA_AL_RETIRAR)
        self.assertEqual(compra.total, 55000)
        self.assertEqual(compra.items.count(), 2)
        self.proteina.refresh_from_db()
        self.assertEqual(self.proteina.stock, 1)
        self.assertEqual(self.client.session["carrito"], {})

    def test_cancelar_devuelve_stock(self):
        self.agregar(self.proteina, 2)
        self.client.post(reverse("carrito"), {"metodo": "retiro"})
        compra = CompraTienda.objects.get()
        self.client.post(reverse("compra_cancelar", args=[compra.pk]))
        compra.refresh_from_db()
        self.proteina.refresh_from_db()
        self.assertEqual(compra.estado, CompraTienda.Estado.CANCELADA)
        self.assertEqual(self.proteina.stock, 3)

    @mock.patch("socios.views._mercadopago_public_key", return_value="pk")
    @mock.patch("socios.views._mercadopago_token", return_value="tk")
    @mock.patch("socios.views.mercadopago.SDK")
    def test_pago_con_tarjeta_aprobado_descuenta_stock(self, sdk, *_):
        sdk.return_value.payment.return_value.create.return_value = {"response": {"id": 123, "status": "approved"}}
        self.agregar(self.proteina)
        resp = self.client.post(reverse("carrito"), {"metodo": "mercadopago"})
        compra = CompraTienda.objects.get()
        self.assertRedirects(resp, reverse("compra_pagar", args=[compra.pk]))
        self.proteina.refresh_from_db()
        self.assertEqual(self.proteina.stock, 3)  # aún no paga: no se descuenta
        resp = self.client.post(reverse("compra_pagar_procesar", args=[compra.pk]), data='{"token": "t"}', content_type="application/json")
        self.assertEqual(resp.json()["status"], "approved")
        compra.refresh_from_db()
        self.proteina.refresh_from_db()
        self.assertEqual(compra.estado, CompraTienda.Estado.PAGADA)
        self.assertEqual(compra.mercadopago_payment_id, "123")
        self.assertEqual(self.proteina.stock, 2)
        self.assertEqual(sdk.return_value.payment.return_value.create.call_args[0][0]["external_reference"], f"tienda-{compra.pk}")

    def test_otro_socio_no_puede_pagar_ni_cancelar_mi_compra(self):
        self.agregar(self.shaker)
        self.client.post(reverse("carrito"), {"metodo": "retiro"})
        compra = CompraTienda.objects.get()
        otro = Usuario.objects.create_user("33333333-3", "clave", nombre="Otro", apellido="Socio")
        self.client.force_login(otro)
        self.assertEqual(self.client.post(reverse("compra_cancelar", args=[compra.pk])).status_code, 404)

    def test_admin_entrega_compra_pagada_al_retirar(self):
        self.agregar(self.shaker)
        self.client.post(reverse("carrito"), {"metodo": "retiro"})
        compra = CompraTienda.objects.get()
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("pedido_list")), "Cobrar y entregar")
        self.client.post(reverse("pedido_marcar_entregado", args=[compra.pk]))
        compra.refresh_from_db()
        self.assertEqual(compra.estado, CompraTienda.Estado.ENTREGADA)
        self.assertIsNotNone(compra.fecha_pago)


class DocumentosPacienteTests(KinesiologiaTestBase):
    PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64

    def setUp(self):
        super().setUp()
        Cita.objects.create(profesional=self.kine, socio=self.socio, fecha=timezone.localdate())
        self.client.force_login(self.kine)
        self.url = reverse("detalle_cliente_kinesiologo", args=[self.socio.pk])

    def tearDown(self):
        for d in DocumentoPaciente.objects.all():
            d.archivo.delete(save=False)

    @staticmethod
    def cerrar(resp):
        """Cierra el archivo entregado (en Windows uno abierto no se puede borrar) sin que
        la señal de fin de petición cierre la conexión a la base de datos del test."""
        request_finished.disconnect(close_old_connections)
        try:
            resp.close()
        finally:
            request_finished.connect(close_old_connections)
        return resp

    def subir(self, *archivos, tipo="examen"):
        return self.client.post(self.url, {"tipo_form": "documentos", "tipo_documento": tipo, "nota": "Rx rodilla", "archivos": list(archivos)})

    def test_sube_varios_y_quedan_fuera_de_media(self):
        resp = self.subir(SimpleUploadedFile("rx.png", self.PNG, "image/png"),
                          SimpleUploadedFile("informe.pdf", b"%PDF-1.4 hola", "application/pdf"))
        self.assertRedirects(resp, self.url + "?tab=documentos")
        self.assertEqual(DocumentoPaciente.objects.count(), 2)
        doc = DocumentoPaciente.objects.get(nombre="rx")
        self.assertTrue(doc.es_imagen)
        self.assertIn("privado", doc.archivo.path.replace("\\", "/").split("/"))

    def test_rechaza_archivo_disfrazado(self):
        resp = self.subir(SimpleUploadedFile("foto.png", b"<html><script>alert(1)</script>", "image/png"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "no parece ser una imagen")
        self.assertFalse(DocumentoPaciente.objects.exists())

    def test_permisos_para_ver_y_borrar(self):
        self.subir(SimpleUploadedFile("rx.png", self.PNG, "image/png"))
        doc = DocumentoPaciente.objects.get()
        ver = reverse("documento_ver", args=[doc.pk])
        resp = self.cerrar(self.client.get(ver))
        self.assertEqual(resp["Content-Type"], "image/png")
        self.client.force_login(self.socio)  # el propio paciente puede verlo
        self.assertEqual(self.cerrar(self.client.get(ver)).status_code, 200)
        otro = Usuario.objects.create_user("33333333-3", "clave", nombre="Otro", apellido="Socio")
        self.client.force_login(otro)
        self.assertEqual(self.client.get(ver).status_code, 404)
        self.assertEqual(self.client.post(reverse("documento_eliminar", args=[doc.pk])).status_code, 404)
        self.client.force_login(self.kine)
        self.client.post(reverse("documento_eliminar", args=[doc.pk]))
        self.assertFalse(DocumentoPaciente.objects.exists())

    def test_eva_vacia_no_registra_dolor(self):
        SaldoSesionesKinesiologia.objects.create(cliente=self.socio, kinesiologo=self.kine, sesiones_disponibles=1)
        self.client.post(reverse("registrar_sesion_kine", args=[self.socio.pk]), {"asistio": "on", "dolor_antes": "", "dolor_despues": "3"})
        sesion = SesionKinesiologia.objects.get()
        self.assertIsNone(sesion.dolor_antes)
        self.assertEqual(sesion.dolor_despues, 3)


class CoachTests(TestCase):
    def setUp(self):
        self.coach = Usuario.objects.create_user("12121212-1", "clave", nombre="Coti", apellido="Coach", rol=Usuario.Rol.COACH)
        self.kine = Usuario.objects.create_user("11111111-1", "clave", nombre="Ana", apellido="Kine", rol=Usuario.Rol.KINESIOLOGO)
        self.socio = Usuario.objects.create_user("22222222-2", "clave", nombre="Juan", apellido="Socio", entrenador=self.coach)
        self.client.force_login(self.coach)

    def test_ve_el_panel_sin_finanzas(self):
        resp = self.client.get(reverse("panel_entrenador"))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Ingresos del mes")
        self.assertNotContains(resp, reverse("pago_list"))
        self.assertContains(resp, "Tu equipo")
        self.assertEqual(self.client.get(reverse("socio_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("socio_detail", args=[self.socio.pk])).status_code, 200)

    def test_no_entra_a_finanzas_ni_configuracion(self):
        for nombre in ("pago_list", "pagos_pendientes", "plan_list", "producto_list", "pedido_list",
                       "configuracion_sitio", "personal_list", "equipo_list", "servicio_list"):
            resp = self.client.get(reverse(nombre))
            self.assertRedirects(resp, reverse("panel_entrenador"), msg_prefix=nombre)

    def test_no_ve_ni_toca_cuentas_del_personal(self):
        self.assertEqual(self.client.get(reverse("socio_detail", args=[self.kine.pk])).status_code, 404)
        clave = self.kine.password
        self.assertRedirects(self.client.post(reverse("restablecer_contrasena", args=[self.kine.pk])), reverse("panel_entrenador"))
        self.kine.refresh_from_db()
        self.assertEqual(self.kine.password, clave)

    def test_login_lo_lleva_al_dashboard(self):
        self.client.logout()
        resp = self.client.post(reverse("login"), {"username": "12121212-1", "password": "clave"})
        self.assertRedirects(resp, reverse("panel_entrenador"))

    def test_cargo_personal_trainer_crea_cuenta_de_coach(self):
        admin = Usuario.objects.create_user("99999999-9", "clave", nombre="Ad", apellido="Min", rol=Usuario.Rol.ADMIN)
        self.client.force_login(admin)
        self.client.post(reverse("equipo_create"), {"nombre": "Pedro Trainer", "cargo": "personal_trainer", "rut": "13131313-1",
                                                    "descripcion": "", "orden": 0, "activo": "on"})
        self.assertEqual(Usuario.objects.get(rut="13131313-1").rol, Usuario.Rol.COACH)


class EvaluacionCoachTests(TestCase):
    def setUp(self):
        self.coach = Usuario.objects.create_user("12121212-1", "clave", nombre="Coti", apellido="Coach", rol=Usuario.Rol.COACH)
        self.socio = Usuario.objects.create_user("22222222-2", "clave", nombre="Juan", apellido="Socio", entrenador=self.coach)
        self.client.force_login(self.coach)

    def medir(self, fecha, **datos):
        base = {"fecha": fecha, "altura_cm": "150", "peso_kg": "58.8"}
        base.update(datos)
        return self.client.post(reverse("evaluacion_fisica_nueva", args=[self.socio.pk]), base)

    def test_anamnesis_se_guarda_y_avisa_lesion(self):
        resp = self.client.post(reverse("anamnesis_editar", args=[self.socio.pk]), {
            "sexo": "F", "profesion": "Administrativa", "tiene_alergias": "False", "patologias": "Ninguna",
            "lesiones": "Artrosis en cadera derecha", "primera_vez_gimnasio": "False", "actividad_fisica": "bajo",
            "horas_trabajo": "8", "comidas_dia": "4", "frutas_verduras": "moderado", "alcohol": "False",
            "fuma": "True", "fuma_cantidad": "Cajetilla", "alimentacion_sana": "si",
        })
        self.assertRedirects(resp, reverse("socio_evaluacion", args=[self.socio.pk]))
        anamnesis = Anamnesis.objects.get(socio=self.socio)
        self.assertTrue(anamnesis.fuma)
        self.assertFalse(anamnesis.tiene_alergias)
        self.assertEqual(anamnesis.alertas, [("Lesión", "Artrosis en cadera derecha")])
        self.assertEqual(anamnesis.actualizada_por, self.coach)

    def test_tabla_muestra_la_mejora(self):
        self.medir("2026-09-19", grasa_porcentaje="45.0", musculo_porcentaje="20.5", grasa_visceral="8")
        self.medir("2026-10-19", peso_kg="57.0", grasa_porcentaje="43.2", musculo_porcentaje="21.9", grasa_visceral="8")
        resp = self.client.get(reverse("socio_evaluacion", args=[self.socio.pk]))
        filas = {f["nombre"]: f["celdas"] for f in resp.context["filas"]}
        self.assertEqual(filas["% Graso"][1]["delta"], Decimal("-1.8"))
        self.assertEqual(filas["% Graso"][1]["tono"], "bien")
        self.assertEqual(filas["% Muscular"][1]["tono"], "bien")
        self.assertEqual(filas["Peso"][1]["tono"], "neutro")
        self.assertEqual(filas["IMC"][0]["valor"], Decimal("26.1"))
        resumen = {r["nombre"]: r for r in resp.context["resumen"]}
        self.assertEqual(resumen["Peso"]["delta"], Decimal("-1.8"))
        self.assertNotIn("Visceral", resumen)  # sin cambio, no se lista

    def test_socio_ve_su_progreso(self):
        self.medir("2026-09-19", grasa_porcentaje="45.0")
        self.medir("2026-10-19", grasa_porcentaje="43.2")
        plan = Plan.objects.create(nombre="Mensual", precio=20000)
        hoy = date.today()
        m = Membresia.objects.create(usuario=self.socio, plan=plan, fecha_inicio=hoy, fecha_fin=hoy + timedelta(days=30))
        Pago.objects.create(membresia=m, periodo=hoy.strftime("%Y-%m"), monto=1, fecha_vencimiento=hoy, estado=Pago.Estado.PAGADO)
        self.client.force_login(self.socio)
        resp = self.client.get(reverse("historial_entrenamientos"))
        self.assertContains(resp, "Desde la primera medición")
        self.assertContains(resp, "−1,8")
        self.assertNotContains(resp, reverse("evaluacion_fisica_editar", args=[EvaluacionFisica.objects.first().pk]))

    def test_nutri_parte_con_lo_medido_por_el_coach(self):
        self.medir(date.today().isoformat(), grasa_porcentaje="43.2", edad_biologica="53")
        Anamnesis.objects.create(socio=self.socio, sexo="F", alergias="Penicilina", tiene_alergias=True)
        nutri = Usuario.objects.create_user("77777777-7", "clave", nombre="Nati", apellido="Nutri", rol=Usuario.Rol.NUTRICIONISTA)
        Cita.objects.create(profesional=nutri, socio=self.socio, fecha=timezone.localdate())
        self.client.force_login(nutri)
        resp = self.client.get(reverse("detalle_cliente_nutricionista", args=[self.socio.pk]) + "?tab=evaluacion")
        inicial = resp.context["eval_nutri_form"].initial
        self.assertEqual(inicial["peso_kg"], Decimal("58.8"))
        self.assertEqual(inicial["talla_cm"], Decimal("150.0"))
        self.assertEqual(inicial["edad_metabolica"], 53)
        self.assertEqual(inicial["alergias"], "Penicilina")
        self.assertContains(resp, "Penicilina")
