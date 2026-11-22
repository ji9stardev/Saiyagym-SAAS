"""Control de acceso por código/RUT y consulta personal de asistencia."""
from datetime import timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Q
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.generic import ListView, View

from .membresias import registrar_asistencia
from .models import Asistencia, Membresia, Usuario
from .permisos import AdminRequiredMixin
from .identidad import resolver_pase, usuarios_con_rut


class IngresoForm(forms.Form):
    codigo = forms.CharField(
        max_length=250, label="Código de socio, RUT o pase QR",
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "off", "autofocus": True}),
    )

    def clean_codigo(self):
        codigo = self.cleaned_data["codigo"].strip()
        if not codigo or (not codigo.startswith("SG1:") and len(codigo) > 20):
            raise forms.ValidationError("El código no es válido.")
        return codigo


class ControlAccesoView(AdminRequiredMixin, View):
    permite_recepcion = True

    def contexto(self, form):
        hoy = timezone.localdate()
        asistencias = Asistencia.objects.filter(fecha=hoy).select_related("usuario", "registrada_por")
        return {
            "ultimo_ingreso": Asistencia.objects.filter(pk=self.request.session.get("ultimo_ingreso"), fecha=hoy).select_related("usuario", "membresia__plan").first(),
            "form": form, "ingresos": asistencias[:100], "total_hoy": asistencias.count(),
            "por_vencer": Membresia.objects.filter(
                estado=Membresia.Estado.ACTIVA, usuario__activo=True, usuario__rol=Usuario.Rol.SOCIO,
                fecha_inicio__lte=hoy, fecha_fin__range=(hoy, hoy + timedelta(days=7)),
            ).select_related("usuario", "plan").order_by("fecha_fin")[:30],
        }

    def get(self, request):
        return render(request, "socios/control_acceso.html", self.contexto(IngresoForm()))

    def post(self, request):
        request.session.pop("ultimo_ingreso", None)
        form = IngresoForm(request.POST)
        if form.is_valid():
            codigo = form.cleaned_data["codigo"]
            if codigo.startswith("SG1:"):
                try:
                    socios = [resolver_pase(codigo)]
                except forms.ValidationError as exc:
                    form.add_error("codigo", exc)
                    return render(request, "socios/control_acceso.html", self.contexto(form), status=400)
            else:
                socios = list(Usuario.objects.filter(rol=Usuario.Rol.SOCIO).filter(
                    Q(codigo_socio__iexact=codigo) | Q(pk__in=usuarios_con_rut(codigo))
                )[:2])
            if len(socios) != 1:
                form.add_error("codigo", "No se encontró un socio único. Revisa el código o usa su RUT.")
            else:
                socio = socios[0]
                estado, asistencia, creada = registrar_asistencia(socio, request.user)
                if estado.permitido:
                    texto = "Ingreso registrado" if creada else "Su ingreso de hoy ya estaba registrado"
                    messages.success(request, f"{texto}: {socio.nombre} {socio.apellido}.")
                    request.session["ultimo_ingreso"] = asistencia.pk
                    return redirect("control_acceso")
                form.add_error("codigo", f"{socio.nombre}: {estado.mensaje}")
        return render(request, "socios/control_acceso.html", self.contexto(form), status=400)


class MisAsistenciasView(LoginRequiredMixin, ListView):
    template_name = "socios/mis_asistencias.html"
    context_object_name = "asistencias"
    paginate_by = 30

    def get_queryset(self):
        return Asistencia.objects.filter(usuario=self.request.user).select_related("membresia__plan")
