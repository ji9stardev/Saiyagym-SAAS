"""Disponibilidad y reservas: la agenda se valida y persiste en el servidor."""
from datetime import date, datetime, timedelta
from django import forms
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views import View
from .models import Cita, ConfiguracionSitio, DisponibilidadProfesional, HorarioOcupado, Usuario
from .permisos import es_admin, es_coach


def profesionales():
    return Usuario.objects.filter(activo=True, rol__in=[Usuario.Rol.KINESIOLOGO, Usuario.Rol.NUTRICIONISTA]).order_by('rol', 'nombre')


def id_valido(valor):
    valor = str(valor or '')
    if not valor.isascii() or not valor.isdecimal() or len(valor) > 18 or int(valor) < 1:
        raise Http404
    return int(valor)


def fecha_elegida(valor):
    try:
        return date.fromisoformat(valor)
    except (TypeError, ValueError):
        return timezone.localdate()


def horarios_disponibles(profesional, fecha, excluir=None):
    if fecha < timezone.localdate() or fecha > timezone.localdate() + timedelta(days=60):
        return []
    ocupadas = list(Cita.objects.filter(profesional=profesional, fecha=fecha).exclude(estado=Cita.Estado.CANCELADA).exclude(pk=excluir))
    slots = {}
    for bloque in profesional.disponibilidad.filter(activa=True, dia_semana=fecha.weekday()):
        inicio = timezone.make_aware(datetime.combine(fecha, bloque.inicio))
        limite = timezone.make_aware(datetime.combine(fecha, bloque.fin))
        duracion = timedelta(minutes=bloque.duracion_minutos)
        while inicio + duracion <= limite:
            fin = inicio + duracion
            libre = inicio > timezone.now()
            for cita in ocupadas:
                if cita.hora is None:
                    libre = False
                    break
                desde = timezone.make_aware(datetime.combine(fecha, cita.hora))
                hasta = desde + timedelta(minutes=cita.duracion_minutos)
                if inicio < hasta and fin > desde:
                    libre = False
                    break
            if libre:
                slots[inicio.strftime('%H:%M')] = bloque.duracion_minutos
            inicio = fin
    return [{'hora': hora, 'duracion': minutos} for hora, minutos in sorted(slots.items())]


@transaction.atomic
def reservar(socio, profesional, fecha, hora, cita_id=None):
    if socio.rol != Usuario.Rol.SOCIO or not socio.activo:
        raise ValidationError('Solo los socios activos pueden solicitar una hora.')
    Cita.bloquear_agenda(profesional.pk, socio.pk)
    profesional = get_object_or_404(profesionales(), pk=profesional.pk)
    cita = None
    if cita_id:
        cita = get_object_or_404(Cita.objects.select_for_update(), pk=id_valido(cita_id), socio=socio, profesional=profesional)
        if not cita.puede_cambiar_socio:
            raise ValidationError('El plazo para modificar esta cita terminó. Contacta al profesional.')
    slots = {s['hora']:s['duracion'] for s in horarios_disponibles(profesional, fecha, excluir=cita_id)}
    if hora not in slots:
        raise ValidationError('Ese horario ya no está disponible. Elige otra hora.')
    inicio = datetime.strptime(hora, '%H:%M').time()
    desde = inicio.hour * 60 + inicio.minute
    hasta = desde + slots[hora]
    for otra in Cita.objects.filter(socio=socio, fecha=fecha, hora__isnull=False).exclude(estado=Cita.Estado.CANCELADA).exclude(pk=cita_id):
        otro_inicio = otra.hora.hour * 60 + otra.hora.minute
        if desde < otro_inicio + otra.duracion_minutos and hasta > otro_inicio:
            raise ValidationError('Ya tienes otra cita en ese horario. Elige una hora diferente.')
    if not cita:
        cita = Cita(socio=socio, profesional=profesional)
    cita.fecha = fecha
    cita.hora = datetime.strptime(hora, '%H:%M').time()
    cita.duracion_minutos = slots[hora]
    cita.estado = Cita.Estado.PENDIENTE
    cita.motivo = 'Reserva solicitada por el socio'
    cita.save()
    return cita


class ReservasView(LoginRequiredMixin, View):
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and request.user.rol != Usuario.Rol.SOCIO:
            return HttpResponseForbidden('Esta sección es personal del socio.')
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        todos = profesionales()
        elegido = request.GET.get('profesional', '')
        profesional = get_object_or_404(todos, pk=id_valido(elegido)) if elegido else todos.first()
        fecha = fecha_elegida(request.GET.get('fecha'))
        cambio = request.GET.get('cambiar', '')
        cita = get_object_or_404(Cita, pk=id_valido(cambio), socio=request.user) if cambio else None
        if cita:
            profesional = cita.profesional
        return render(request, 'socios/reservas.html', {
            'profesionales':todos, 'profesional':profesional, 'fecha':fecha, 'cambio':cita,
            'horarios':horarios_disponibles(profesional, fecha, excluir=cita.pk if cita else None) if profesional else [],
            'proximas_citas':Cita.objects.filter(socio=request.user, fecha__gte=timezone.localdate()).exclude(estado=Cita.Estado.CANCELADA).select_related('profesional'),
            'historial_citas':Cita.objects.filter(socio=request.user).filter(Q(fecha__lt=timezone.localdate()) | Q(estado=Cita.Estado.CANCELADA)).select_related('profesional').order_by('-fecha')[:20],
            'politica_horas':ConfiguracionSitio.get_solo().horas_cancelacion,
        })

    def post(self, request):
        try:
            if request.POST.get('accion') == 'cancelar':
                with transaction.atomic():
                    cita = get_object_or_404(Cita, pk=id_valido(request.POST.get('cita')), socio=request.user)
                    Cita.bloquear_agenda(cita.profesional_id, cita.socio_id)
                    cita = Cita.objects.select_for_update().get(pk=cita.pk)
                    if not cita.puede_cambiar_socio:
                        raise ValidationError('El plazo para cancelar terminó. Contacta al profesional.')
                    cita.estado = Cita.Estado.CANCELADA
                    cita.save(update_fields=['estado'])
                messages.success(request, 'Cita cancelada. El horario vuelve a estar disponible.')
            else:
                profesional = get_object_or_404(profesionales(), pk=id_valido(request.POST.get('profesional')))
                try:
                    fecha = date.fromisoformat(request.POST.get('fecha', ''))
                except ValueError:
                    raise ValidationError('Selecciona una fecha válida.')
                reservar(request.user, profesional, fecha, request.POST.get('hora'), request.POST.get('cita') or None)
                messages.success(request, 'Solicitud enviada. El profesional confirmará tu hora en su agenda.')
        except (ValidationError, HorarioOcupado) as exc:
            messages.error(request, ' '.join(exc.messages) if hasattr(exc,'messages') else str(exc))
        return redirect('mis_reservas')


class ProfesionalPropioMixin(LoginRequiredMixin, UserPassesTestMixin):
    login_url = reverse_lazy("login")

    def test_func(self):
        return self.request.user.rol in (Usuario.Rol.KINESIOLOGO, Usuario.Rol.NUTRICIONISTA) or es_admin(self.request.user)

    def handle_no_permission(self):
        if not self.request.user.is_authenticated:
            return super().handle_no_permission()
        messages.warning(self.request, "Esta sección es exclusiva para kinesiólogos, nutricionistas y administración.")
        if es_coach(self.request.user):
            return redirect("panel_entrenador")
        if getattr(self.request.user, "rol", None) == Usuario.Rol.SOCIO:
            return redirect("mis_reservas")
        return redirect("dashboard")


class DisponibilidadForm(forms.ModelForm):
    class Meta:
        model = DisponibilidadProfesional
        fields = ['dia_semana', 'inicio', 'fin', 'duracion_minutos']
        labels = {
            'dia_semana': 'Día de la semana',
            'inicio': 'Hora de inicio',
            'fin': 'Hora de término',
            'duracion_minutos': 'Duración por sesión',
        }
        widgets = {
            'inicio': forms.TimeInput(attrs={'type': 'time', 'class': 'form-control'}),
            'fin': forms.TimeInput(attrs={'type': 'time', 'class': 'form-control'}),
            'dia_semana': forms.Select(attrs={'class': 'form-select'}),
            'duracion_minutos': forms.Select(attrs={'class': 'form-select'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'form-select' if isinstance(field.widget, forms.Select) else 'form-control'


class DisponibilidadView(ProfesionalPropioMixin, View):
    def _get_profesional(self, request):
        if es_admin(request.user):
            pro_id = request.GET.get('profesional') or request.POST.get('profesional')
            if pro_id:
                pro = Usuario.objects.filter(pk=id_valido(pro_id), rol__in=(Usuario.Rol.KINESIOLOGO, Usuario.Rol.NUTRICIONISTA)).first()
                if pro:
                    return pro
            rol = request.GET.get('rol') or request.POST.get('rol')
            if rol in (Usuario.Rol.KINESIOLOGO, Usuario.Rol.NUTRICIONISTA):
                pro = Usuario.objects.filter(rol=rol, activo=True).first()
                if pro:
                    return pro
            return profesionales().first() or request.user
        return request.user

    def contexto(self, request, form, profesional):
        bloques = profesional.disponibilidad.filter(activa=True).order_by('dia_semana', 'inicio')
        pros = list(profesionales()) if es_admin(request.user) else None
        return {
            'form': form,
            'bloques': bloques,
            'profesional_actual': profesional,
            'profesionales_lista': pros,
            'es_admin': es_admin(request.user),
        }

    def get(self, request):
        pro = self._get_profesional(request)
        return render(request, 'socios/disponibilidad.html', self.contexto(request, DisponibilidadForm(), pro))

    @transaction.atomic
    def post(self, request):
        pro = self._get_profesional(request)
        Usuario.objects.select_for_update().get(pk=pro.pk)
        if request.POST.get('eliminar'):
            bloque = get_object_or_404(DisponibilidadProfesional, pk=id_valido(request.POST['eliminar']), profesional=pro)
            bloque.activa = False
            bloque.save(update_fields=['activa'])
            messages.success(request, f'Disponibilidad retirada. Las citas existentes se conservan.')
            url = reverse('disponibilidad')
            if es_admin(request.user):
                url += f'?profesional={pro.pk}'
            return redirect(url)
        form = DisponibilidadForm(request.POST, instance=DisponibilidadProfesional(profesional=pro))
        if form.is_valid():
            b = form.instance
            if pro.disponibilidad.filter(activa=True, dia_semana=b.dia_semana, inicio__lt=b.fin, fin__gt=b.inicio).exists():
                form.add_error(None, 'Este bloque se superpone con otro horario ya publicado para este día.')
            else:
                form.save()
                messages.success(request, f'Horario publicado correctamente para {pro.nombre}. Tus socios ya pueden solicitar una hora.')
                url = reverse('disponibilidad')
                if es_admin(request.user):
                    url += f'?profesional={pro.pk}'
                return redirect(url)
        return render(request, 'socios/disponibilidad.html', self.contexto(request, form, pro))


class GestionCitaView(ProfesionalPropioMixin, View):
    def get(self, request, pk):
        cita = get_object_or_404(Cita, pk=pk)
        if not (es_admin(request.user) or cita.profesional_id == request.user.pk):
            raise Http404
        return render(request, 'socios/reprogramar_cita.html', {'cita':cita})

    @transaction.atomic
    def post(self, request, pk):
        cita = get_object_or_404(Cita, pk=pk)
        if not (es_admin(request.user) or cita.profesional_id == request.user.pk):
            raise Http404
        Cita.bloquear_agenda(cita.profesional_id, cita.socio_id)
        cita = Cita.objects.select_for_update().get(pk=cita.pk)
        accion = request.POST.get('accion')
        if accion == 'reprogramar' and cita.estado in (Cita.Estado.AGENDADA, Cita.Estado.PENDIENTE):
            try:
                fecha = date.fromisoformat(request.POST.get('fecha', ''))
                hora = datetime.strptime(request.POST.get('hora', ''), '%H:%M').time()
                if timezone.make_aware(datetime.combine(fecha, hora)) <= timezone.now():
                    raise ValueError()
                cita.fecha, cita.hora = fecha, hora
                cita.save(update_fields=['fecha', 'hora'])
                messages.success(request, 'Cita reprogramada. El cambio ya aparece en la cuenta del socio.')
            except (ValueError, HorarioOcupado):
                return render(request, 'socios/reprogramar_cita.html', {'cita':cita, 'error':'Elige una fecha futura y un horario que no esté ocupado.'}, status=400)
        elif accion in ('confirmar', 'cancelar') and cita.estado in (Cita.Estado.AGENDADA, Cita.Estado.PENDIENTE):
            cita.estado = Cita.Estado.AGENDADA if accion == 'confirmar' else Cita.Estado.CANCELADA
            try:
                cita.save(update_fields=['estado'])
                messages.success(request, f'Cita {cita.get_estado_display().lower()}.')
            except HorarioOcupado:
                messages.error(request, 'Existe otra cita en ese horario. Reprograma la solicitud antes de confirmarla.')
        else:
            messages.error(request, 'Esta cita ya no admite esa acción.')
        return redirect('agenda_' + request.user.rol)
