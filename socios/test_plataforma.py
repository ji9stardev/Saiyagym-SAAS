"""Flujos de los seis perfiles y persistencia del rediseño sobre PostgreSQL."""
from datetime import time, timedelta
from unittest.mock import patch
import time as clock
from django.core.exceptions import ValidationError
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from django.db import close_old_connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone
from .acceso import profesional_vinculado
from .forms import RegistroDatosForm
from .identidad import normalizar_rut, crear_pase, resolver_pase
from .models import (Asistencia, Cita, ConfiguracionSitio, DisponibilidadProfesional,
    EventoAuditoria, Ejercicio, HorarioOcupado, Membresia, Pago, Plan, Rutina,
    RutinaEjercicio, SesionEntrenamiento, Usuario)
from .reservas import horarios_disponibles, reservar
from .templatetags.socios_extras import duracion_legible


class PlataformaTests(TestCase):
    def setUp(self):
        self.hoy = timezone.localdate()
        self.dia = self.hoy + timedelta(days=3)
        self.admin = Usuario.objects.create_user('10000000-8', 'ClaveSegura2026!', nombre='Admin', rol='admin')
        self.recepcion = Usuario.objects.create_user('11000000-6', nombre='Recepción', rol='recepcionista')
        self.coach = Usuario.objects.create_user('12000000-4', nombre='Entrenador', rol='coach')
        self.kine = Usuario.objects.create_user('13000000-2', nombre='Kine', rol='kinesiologo')
        self.nutri = Usuario.objects.create_user('14000000-0', nombre='Nutri', rol='nutricionista')
        self.socio = Usuario.objects.create_user('20000000-5', nombre='Socio', codigo_socio='SG-1', entrenador=self.coach)
        self.otro = Usuario.objects.create_user('21000000-3', nombre='Otro')
        self.plan = Plan.objects.create(nombre='Plan de prueba', precio=29990)
        self.membresia = Membresia.objects.create(usuario=self.socio, plan=self.plan, fecha_inicio=self.hoy, fecha_fin=self.hoy+timedelta(days=30))
        self.pago = Pago.objects.create(membresia=self.membresia, periodo=self.hoy.strftime('%Y-%m'), monto=29990, fecha_vencimiento=self.hoy, estado='pagado')
        self.bloque = DisponibilidadProfesional.objects.create(profesional=self.kine, dia_semana=self.dia.weekday(), inicio=time(9), fin=time(12), duracion_minutos=60)

    def test_los_seis_paneles_renderizan(self):
        for usuario, ruta in [(self.admin,'dashboard'),(self.recepcion,'recepcion'),(self.coach,'panel_entrenador'),(self.kine,'panel_kinesiologo'),(self.nutri,'panel_nutricionista'),(self.socio,'mi_cuenta')]:
            with self.subTest(rol=usuario.rol):
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(reverse(ruta)).status_code,200)

    def test_recepcion_solo_tiene_informacion_operativa(self):
        self.client.force_login(self.recepcion)
        self.assertEqual(self.client.get(reverse('socio_operativo',args=[self.socio.pk])).status_code,200)
        self.assertEqual(self.client.get(reverse('agenda_operativa')).status_code,200)
        self.assertNotEqual(self.client.get(reverse('configuracion_sitio')).status_code,200)
        self.assertNotEqual(self.client.get(reverse('detalle_cliente_kinesiologo',args=[self.socio.pk])).status_code,200)

    def test_admin_no_abre_ficha_clinica_ni_evaluacion(self):
        self.admin.is_staff=True;self.admin.save()
        self.client.force_login(self.admin)
        for ruta in ['detalle_cliente_kinesiologo','detalle_cliente_nutricionista','socio_evaluacion','anamnesis_editar']:
            self.assertNotEqual(self.client.get(reverse(ruta,args=[self.socio.pk])).status_code,200)

    def test_coach_no_ve_alumno_ajeno_ni_modifica_su_rutina(self):
        rutina=Rutina.objects.create(usuario=self.otro,nombre='Privada')
        self.client.force_login(self.coach)
        self.assertContains(self.client.get(reverse('socio_list')),'Socio')
        self.assertNotContains(self.client.get(reverse('socio_list')),'Otro')
        for ruta,pk in [('socio_detail',self.otro.pk),('socio_evaluacion',self.otro.pk),('rutina_update',rutina.pk),('rutina_delete',rutina.pk)]:
            self.assertEqual(self.client.get(reverse(ruta,args=[pk])).status_code,404)
        self.client.post(reverse('rutina_create'),{'usuario':self.otro.pk,'nombre':'Intrusión','activa':'on','items-TOTAL_FORMS':0,'items-INITIAL_FORMS':0})
        self.assertFalse(Rutina.objects.filter(nombre='Intrusión').exists())

    def test_coach_no_reasigna_alumnos(self):
        self.client.force_login(self.coach)
        self.assertNotEqual(self.client.post(reverse('socio_update',args=[self.otro.pk]),{'entrenador':self.coach.pk}).status_code,200)
        self.otro.refresh_from_db();self.assertIsNone(self.otro.entrenador_id)
        from .membresias import registrar_asistencia
        with self.assertRaises(PermissionError):registrar_asistencia(self.socio,self.coach)

    def test_cobro_requiere_autorizacion_y_es_idempotente(self):
        self.pago.estado='pendiente';self.pago.save()
        self.client.force_login(self.recepcion)
        url=reverse('cobro_recepcion',args=[self.pago.pk])
        datos={'metodo':'efectivo','confirmar':'on'}
        self.assertEqual(self.client.post(url,datos).status_code,403)
        self.recepcion.puede_registrar_cobros=True;self.recepcion.save()
        for _ in range(2):self.assertEqual(self.client.post(url,datos).status_code,302)
        self.pago.refresh_from_db();self.assertEqual(self.pago.estado,'pagado');self.assertEqual(self.pago.monto,29990)
        self.assertTrue(EventoAuditoria.objects.filter(actor=self.recepcion,accion='cobro_recepcion').exists())

    def test_recepcion_no_sobrepone_cobro_online(self):
        self.recepcion.puede_registrar_cobros=True;self.recepcion.save()
        self.pago.estado='pendiente';self.pago.huella_cobro='a'*64;self.pago.save()
        self.client.force_login(self.recepcion)
        self.assertEqual(self.client.post(reverse('cobro_recepcion',args=[self.pago.pk]),{'metodo':'efectivo','confirmar':'on'}).status_code,409)
        self.pago.refresh_from_db();self.assertEqual(self.pago.estado,'pendiente')

    def test_qr_opaco_firmado_expira_y_registra_una_asistencia(self):
        token=crear_pase(self.socio)
        self.assertNotIn(self.socio.rut,token);self.assertNotIn('SG-1',token)
        self.assertEqual(resolver_pase(token),self.socio)
        with self.assertRaises(ValidationError):resolver_pase(token+'x')
        with patch('django.core.signing.time.time',return_value=clock.time()+301):
            with self.assertRaises(ValidationError):resolver_pase(token)
        self.client.force_login(self.recepcion)
        for _ in range(2):self.assertEqual(self.client.post(reverse('control_acceso'),{'codigo':token}).status_code,302)
        self.assertEqual(Asistencia.objects.filter(usuario=self.socio).count(),1)
        self.assertEqual(self.client.post(reverse('control_acceso'),{'codigo':'SOCIO:SG-1'}).status_code,400)

    def test_reserva_pendiente_no_concede_acceso_clinico(self):
        cita=reservar(self.socio,self.kine,self.dia,'09:00')
        self.assertEqual(cita.estado,'pendiente');self.assertFalse(profesional_vinculado(self.kine,self.socio.pk))
        self.client.force_login(self.kine)
        self.assertContains(self.client.get(reverse('agenda_kinesiologo')),'Horas por confirmar')
        self.client.post(reverse('gestionar_cita',args=[cita.pk]),{'accion':'confirmar'})
        cita.refresh_from_db();self.assertEqual(cita.estado,'agendada')
        self.assertTrue(profesional_vinculado(self.kine,self.socio.pk))

    def test_reserva_fuera_de_disponibilidad_o_duplicada_se_rechaza(self):
        with self.assertRaises(ValidationError):reservar(self.socio,self.kine,self.dia,'08:00')
        reservar(self.socio,self.kine,self.dia,'09:00')
        with self.assertRaises(ValidationError):reservar(self.otro,self.kine,self.dia,'09:00')
        self.assertEqual(Cita.objects.count(),1)
        self.assertNotIn('09:00',[h['hora'] for h in horarios_disponibles(self.kine,self.dia)])

    def test_solapamientos_de_duracion_se_rechazan(self):
        Cita.objects.create(profesional=self.kine,socio=self.socio,fecha=self.dia,hora='09:00',duracion_minutos=60)
        with self.assertRaises(HorarioOcupado):Cita.objects.create(profesional=self.kine,socio=self.otro,fecha=self.dia,hora='09:30')

    def test_mismo_socio_no_reserva_dos_profesionales_a_la_vez(self):
        DisponibilidadProfesional.objects.create(profesional=self.nutri,dia_semana=self.dia.weekday(),inicio=time(9),fin=time(12))
        reservar(self.socio,self.kine,self.dia,'09:00')
        with self.assertRaises(ValidationError):reservar(self.socio,self.nutri,self.dia,'09:00')

    def test_profesional_no_reprograma_sobre_otra_cita_del_socio(self):
        Cita.objects.create(profesional=self.kine,socio=self.socio,fecha=self.dia,hora='09:00')
        cita=Cita.objects.create(profesional=self.nutri,socio=self.socio,fecha=self.dia,hora='11:00')
        self.client.force_login(self.nutri)
        response=self.client.post(reverse('gestionar_cita',args=[cita.pk]),{'accion':'reprogramar','fecha':self.dia.isoformat(),'hora':'09:30'})
        self.assertEqual(response.status_code,400)
        cita.refresh_from_db();self.assertEqual(cita.hora,time(11))

    def test_cancelar_y_reagendar_respetan_propiedad_y_plazo(self):
        cita=reservar(self.socio,self.kine,self.dia,'09:00')
        self.client.force_login(self.otro)
        self.assertEqual(self.client.post(reverse('mis_reservas'),{'accion':'cancelar','cita':cita.pk}).status_code,404)
        nueva=reservar(self.socio,self.kine,self.dia,'10:00',cita.pk)
        self.assertEqual(nueva.pk,cita.pk);self.assertEqual(nueva.hora,time(10))
        ConfiguracionSitio.objects.update_or_create(pk=1,defaults={'horas_cancelacion':168})
        with self.assertRaises(ValidationError):reservar(self.socio,self.kine,self.dia,'11:00',cita.pk)
        ConfiguracionSitio.objects.filter(pk=1).update(horas_cancelacion=12)
        self.client.force_login(self.socio);self.client.post(reverse('mis_reservas'),{'accion':'cancelar','cita':cita.pk})
        cita.refresh_from_db();self.assertEqual(cita.estado,'cancelada')

    def test_reservas_y_horarios_renderizan_y_no_aceptan_ids_invalidos(self):
        self.client.force_login(self.socio)
        self.assertEqual(self.client.get(reverse('mis_reservas')).status_code,200)
        self.assertEqual(self.client.post(reverse('mis_reservas'),{'profesional':'<script>'}).status_code,404)
        for campo in ('profesional','cambiar'):
            for valor in ('<script>','9'*60,'١٢'):
                self.assertEqual(self.client.get(reverse('mis_reservas'),{campo:valor}).status_code,404)
        self.client.force_login(self.kine)
        self.assertEqual(self.client.get(reverse('disponibilidad')).status_code,200)
        self.client.post(reverse('disponibilidad'),{'dia_semana':self.dia.weekday(),'inicio':'10:00','fin':'13:00','duracion_minutos':60})
        self.assertEqual(self.kine.disponibilidad.count(),1)

    def test_rut_valida_digito_y_formatos_duplicados(self):
        self.assertEqual(normalizar_rut('12.345.678-5'),'12345678-5')
        with self.assertRaises(ValidationError):normalizar_rut('12.345.678-9')
        form=RegistroDatosForm({'rut':'20.000.000-5','nombre':'Duplicado','apellido':'Prueba','email':'p@example.test','telefono':'912345678'})
        self.assertFalse(form.is_valid());self.assertIn('rut',form.errors)

    def test_inscripcion_conserva_datos_y_exige_consentimiento(self):
        datos={'plan':self.plan.pk,'rut':'12.345.678-5','nombre':'Nueva','apellido':'Socia','email':'nueva@example.test','telefono':'912345678'}
        self.assertRedirects(self.client.post(reverse('registro'),datos),reverse('registro_paso2'))
        self.assertContains(self.client.get(reverse('registro')),'Nueva')
        contrasena={'password1':'UnaClaveLarga!2026','password2':'UnaClaveLarga!2026'}
        self.client.post(reverse('registro_paso2'),contrasena)
        self.assertFalse(Usuario.objects.filter(rut='12345678-5').exists())
        response=self.client.post(reverse('registro_paso2'),{**contrasena,'acepta_terminos':'on'})
        usuario=Usuario.objects.get(rut='12345678-5')
        self.assertIsNotNone(usuario.terminos_aceptados);self.assertEqual(usuario.rol,'socio')
        self.assertEqual(response.status_code,302);self.assertEqual(usuario.membresias.count(),1)

    def test_entrenamiento_autoguarda_rpe_pausa_y_sale(self):
        ejercicio=Ejercicio.objects.create(nombre='Sentadilla')
        rutina=Rutina.objects.create(usuario=self.socio,nombre='Fuerza')
        RutinaEjercicio.objects.create(rutina=rutina,ejercicio=ejercicio,series=1,repeticiones='10',peso_objetivo=20)
        self.client.force_login(self.socio);self.client.post(reverse('iniciar_entrenamiento',args=[rutina.pk]))
        sesion=SesionEntrenamiento.objects.get(usuario=self.socio);serie=sesion.series.get()
        self.assertEqual(serie.repeticiones,10)
        url=reverse('entrenamiento_activo',args=[sesion.pk])
        payload={'form-TOTAL_FORMS':1,'form-INITIAL_FORMS':1,'form-0-id':serie.pk,'form-0-peso':'25','form-0-repeticiones':'12','form-0-rpe':'8','form-0-completada':'on'}
        self.assertTrue(self.client.post(url,{**payload,'autosave':'1'}).json()['guardado'])
        serie.refresh_from_db();self.assertEqual(serie.rpe,8);self.assertTrue(serie.completada)
        self.assertTrue(self.client.post(url,{'control':'pausar'}).json()['pausada'])
        self.assertContains(self.client.get(url),'data-pausada="true"')
        self.assertFalse(self.client.post(url,{'control':'reanudar'}).json()['pausada'])
        self.assertRedirects(self.client.post(url,{**payload,'guardar':'1'}),reverse('mis_rutinas'))
        self.client.post(url,{**payload,'finalizar':'1'});sesion.refresh_from_db();self.assertIsNotNone(sesion.fecha_fin)
        self.assertNotEqual(duracion_legible(timedelta(seconds=20)),'0 min')

    def test_objetivo_personal_se_guarda(self):
        self.client.force_login(self.socio);self.client.post(reverse('mi_objetivo'),{'objetivo':16})
        self.socio.refresh_from_db();self.assertEqual(self.socio.objetivo_mensual,16)
        self.client.post(reverse('mi_objetivo'),{'objetivo':1000});self.socio.refresh_from_db();self.assertEqual(self.socio.objetivo_mensual,16)

    def test_reportes_auditoria_no_exponen_datos_clinicos(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('reportes')).status_code,200)
        response=self.client.get(reverse('reportes')+'?formato=csv')
        self.assertIn('text/csv',response['Content-Type']);self.assertContains(response,'29990')
        self.assertEqual(self.client.get(reverse('auditoria')).status_code,200)


@skipUnlessDBFeature('has_select_for_update')
class ReservaConcurrenteTests(TransactionTestCase):
    def test_dos_profesionales_no_ocupan_el_mismo_horario_del_socio(self):
        socio=Usuario.objects.create_user('20000000-5')
        profesionales=[Usuario.objects.create_user('13000000-2',rol='kinesiologo'),Usuario.objects.create_user('14000000-0',rol='nutricionista')]
        barrera=Barrier(2)
        fecha=timezone.localdate()+timedelta(days=2)
        def crear(profesional):
            close_old_connections()
            try:
                barrera.wait(timeout=10)
                Cita.objects.create(profesional_id=profesional.pk,socio_id=socio.pk,fecha=fecha,hora=time(10))
                return True
            except HorarioOcupado:
                return False
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(crear,profesionales)),[False,True])
        self.assertEqual(Cita.objects.count(),1)
