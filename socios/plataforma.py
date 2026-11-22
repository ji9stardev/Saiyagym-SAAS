"""Vistas específicas de recepción, entrenamiento y operación administrativa."""
import csv
from datetime import timedelta
from django import forms
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.generic import TemplateView, View, ListView, UpdateView
from .identidad import crear_pase
from .membresias import estado_acceso
from .models import (Asistencia, Cita, EventoAuditoria, Membresia, Pago, Rutina,
                     SesionEntrenamiento, Usuario)
from .permisos import (AdminRequiredMixin, EntrenadorRequiredMixin,
                       RecepcionRequiredMixin, es_admin, socios_del_operador)


class MiPaseView(LoginRequiredMixin, View):
    def get(self, request):
        if request.user.rol != Usuario.Rol.SOCIO:
            return HttpResponseForbidden()
        response = JsonResponse({'token':crear_pase(request.user), 'vence_en':300})
        response['Cache-Control'] = 'no-store'
        return response


class RecepcionView(RecepcionRequiredMixin, TemplateView):
    template_name = 'socios/recepcion.html'

    def get_context_data(self, **kwargs):
        c = super().get_context_data(**kwargs)
        q = self.request.GET.get('q', '').strip()
        socios = Usuario.objects.filter(rol=Usuario.Rol.SOCIO)
        if q:
            socios = socios.filter(Q(rut__icontains=q)|Q(codigo_socio__icontains=q)|Q(nombre__icontains=q)|Q(apellido__icontains=q))
        c.update(q=q, socios=socios.order_by('nombre')[:30],
            ingresos_hoy=Asistencia.objects.filter(fecha=timezone.localdate()).count(),
            citas=Cita.objects.filter(fecha=timezone.localdate(), socio__isnull=False).exclude(estado=Cita.Estado.CANCELADA).select_related('socio','profesional'),
            pendientes=Pago.objects.filter(estado__in=[Pago.Estado.PENDIENTE, Pago.Estado.ATRASADO, Pago.Estado.RECHAZADO]).count())
        return c


class SocioOperativoView(RecepcionRequiredMixin, TemplateView):
    template_name = 'socios/socio_operativo.html'

    def get_context_data(self, **kwargs):
        c = super().get_context_data(**kwargs)
        socio = get_object_or_404(Usuario, pk=self.kwargs['pk'], rol=Usuario.Rol.SOCIO)
        c.update(socio=socio, acceso=estado_acceso(socio), membresias=socio.membresias.select_related('plan').order_by('-fecha_inicio'),
            pagos=Pago.objects.filter(membresia__usuario=socio).select_related('membresia'),
            asistencias=socio.asistencias.all()[:20],
            citas=socio.citas.filter(fecha__gte=timezone.localdate()).exclude(estado=Cita.Estado.CANCELADA).select_related('profesional'))
        return c


class CobroRecepcionForm(forms.Form):
    metodo = forms.ChoiceField(choices=[('efectivo','Efectivo'),('transferencia','Transferencia verificada')],widget=forms.Select(attrs={'class':'form-select'}))
    confirmar = forms.BooleanField(label='Confirmo que recibí y verifiqué el importe indicado.')


class CobroRecepcionView(RecepcionRequiredMixin, View):
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not (es_admin(request.user) or request.user.puede_registrar_cobros):
            return HttpResponseForbidden('Administración debe autorizarte para registrar cobros.')
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, pk):
        return render(request, 'socios/cobro_recepcion.html', {'pago':get_object_or_404(Pago, pk=pk),'form':CobroRecepcionForm()})

    @transaction.atomic
    def post(self, request, pk):
        pago = get_object_or_404(Pago.objects.select_for_update(), pk=pk)
        form = CobroRecepcionForm(request.POST)
        if pago.huella_cobro or pago.mercadopago_payment_id:
            return HttpResponse('Existe un cobro en línea. Espera su confirmación.', status=409)
        if pago.estado == Pago.Estado.PAGADO:
            messages.info(request, 'Este pago ya estaba registrado.')
            return redirect('socio_operativo', pk=pago.membresia.usuario_id)
        if form.is_valid():
            pago.estado, pago.fecha_pago, pago.metodo_pago = Pago.Estado.PAGADO, timezone.localdate(), form.cleaned_data['metodo']
            pago.save(update_fields=['estado','fecha_pago','metodo_pago'])
            messages.success(request, 'Cobro registrado correctamente.')
            return redirect('socio_operativo', pk=pago.membresia.usuario_id)
        return render(request, 'socios/cobro_recepcion.html', {'pago':pago,'form':form})


class AgendaOperativaView(RecepcionRequiredMixin, TemplateView):
    template_name = 'socios/agenda_operativa.html'

    def get_context_data(self, **kwargs):
        from .reservas import fecha_elegida
        c = super().get_context_data(**kwargs)
        fecha = fecha_elegida(self.request.GET.get('fecha'))
        c.update(fecha=fecha, citas=Cita.objects.filter(fecha=fecha).select_related('socio','profesional'),
            anterior=fecha-timedelta(days=1), siguiente=fecha+timedelta(days=1))
        return c


class PanelEntrenadorView(EntrenadorRequiredMixin, TemplateView):
    template_name = 'socios/panel_entrenador.html'

    def get_context_data(self, **kwargs):
        c = super().get_context_data(**kwargs)
        alumnos = socios_del_operador(self.request.user)
        c.update(alumnos=alumnos.annotate(total_rutinas=Count('rutinas', filter=Q(rutinas__activa=True),distinct=True)).order_by('nombre'),
            sesiones=SesionEntrenamiento.objects.filter(usuario__in=alumnos,fecha_fin__isnull=False).select_related('usuario')[:10],
            sesiones_semana=SesionEntrenamiento.objects.filter(usuario__in=alumnos,fecha_fin__isnull=False,fecha_inicio__gte=timezone.now()-timedelta(days=7)).count(),
            rutinas=Rutina.objects.filter(usuario__in=alumnos,activa=True).count())
        return c


class PersonalUpdateForm(forms.ModelForm):
    class Meta:
        model = Usuario
        fields = ['nombre','apellido','email','telefono','activo','puede_registrar_cobros']

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'form-check-input' if isinstance(field.widget, forms.CheckboxInput) else 'form-control'


class PersonalUpdateView(AdminRequiredMixin, UpdateView):
    form_class = PersonalUpdateForm
    template_name = 'socios/personal_editar.html'
    success_url = '/personal/'

    def get_queryset(self):
        return Usuario.objects.exclude(rol=Usuario.Rol.SOCIO)


class AuditoriaView(AdminRequiredMixin, ListView):
    model = EventoAuditoria
    context_object_name = 'eventos'
    template_name = 'socios/auditoria.html'
    paginate_by = 40

    def get_queryset(self):
        return super().get_queryset().select_related('actor')


class ReportesView(AdminRequiredMixin, TemplateView):
    template_name = 'socios/reportes.html'

    def get_context_data(self, **kwargs):
        c = super().get_context_data(**kwargs)
        c.update(periodos=Pago.objects.values('periodo').annotate(
            cobrado=Sum('monto',filter=Q(estado=Pago.Estado.PAGADO)),
            pendiente=Sum('monto',filter=Q(estado__in=[Pago.Estado.PENDIENTE, Pago.Estado.ATRASADO, Pago.Estado.RECHAZADO])),
            reembolsado=Sum('monto_reembolsado'), revision=Sum('monto',filter=Q(estado=Pago.Estado.REVISION)),
            total=Count('id')).order_by('-periodo')[:24])
        return c

    def get(self,request,*args,**kwargs):
        if request.GET.get('formato') == 'csv':
            response=HttpResponse(content_type='text/csv; charset=utf-8')
            response['Content-Disposition']='attachment; filename="saiyagym-ingresos.csv"'
            response.write('\ufeff')
            writer=csv.writer(response)
            writer.writerow(['Periodo','Cobrado confirmado CLP','Pendiente CLP','Reembolsado CLP','En revision CLP','Pagos'])
            for fila in self.get_context_data()['periodos']:
                periodo = fila['periodo']
                if periodo.startswith(('=', '+', '-', '@', '\t', '\r', '\n')):
                    periodo = "'" + periodo
                writer.writerow([periodo,fila['cobrado'] or 0,fila['pendiente'] or 0,fila['reembolsado'] or 0,fila['revision'] or 0,fila['total']])
            return response
        return super().get(request,*args,**kwargs)


class ObjetivoView(LoginRequiredMixin, View):
    def post(self,request):
        valor=request.POST.get('objetivo','')
        if request.user.rol == Usuario.Rol.SOCIO and valor.isdecimal() and 1 <= int(valor) <= 31:
            request.user.objetivo_mensual=int(valor)
            request.user.save(update_fields=['objetivo_mensual'])
            messages.success(request,'Tu objetivo mensual está actualizado.')
        else:
            messages.error(request,'Elige un objetivo de 1 a 31 días.')
        return redirect('mi_cuenta')
