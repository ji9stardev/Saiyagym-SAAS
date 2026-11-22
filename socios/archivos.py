"""Descarga autorizada de comprobantes, incluidos los anteriores a la migración."""
from pathlib import Path

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.views import View

from .models import Pago, PagoServicioKine, Usuario
from .permisos import es_admin


def archivo_privado(campo):
    if not campo:
        raise Http404
    # Durante la transición se puede leer el archivo antiguo, siempre con permisos.
    for raiz in (settings.PRIVATE_ROOT, settings.MEDIA_ROOT):
        raiz = Path(raiz).resolve()
        ruta = (raiz / campo.name).resolve()
        if not ruta.is_relative_to(raiz):
            raise Http404
        try:
            archivo = ruta.open("rb")
        except FileNotFoundError:
            continue
        response = FileResponse(archivo, as_attachment=True, filename=ruta.name)
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = "default-src 'none'; sandbox"
        return response
    raise Http404


class ComprobanteVerView(LoginRequiredMixin, View):
    def get(self, request, pk, tipo):
        admin = es_admin(request.user)
        if tipo == "membresia":
            pagos = Pago.objects.all()
            if not admin:
                pagos = pagos.filter(membresia__usuario=request.user)
            campo = get_object_or_404(pagos, pk=pk).comprobante
        elif tipo == "kinesiologia":
            from django.db.models import Q
            pagos = PagoServicioKine.objects.all()
            if not admin:
                pagos = pagos.filter(Q(cliente=request.user) | Q(kinesiologo=request.user))
            campo = get_object_or_404(pagos, pk=pk).comprobante_pago
        else:
            raise Http404
        return archivo_privado(campo)


def medio_privado_bloqueado(request, **kwargs):
    raise Http404
