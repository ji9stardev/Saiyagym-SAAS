"""Consulta al proveedor y concilia el estado local; nunca crea cobros o devoluciones."""
import uuid

import mercadopago
from django.conf import settings
from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.generic import ListView, View
from mercadopago.config import RequestOptions

from .auditoria import evento
from .models import CompraTienda, EstadoPasarela, Pago
from .permisos import AdminRequiredMixin
from .seguridad import ConflictoCobro, datos_pago_validos, detalle_resultado, registrar_resultado

MODELOS = {"membresia": Pago, "tienda": CompraTienda}


class ErrorConciliacion(Exception):
    pass


def confirmar_info(objeto, payment_id, info):
    tienda = isinstance(objeto, CompraTienda)
    referencia = f"tienda-{objeto.pk}" if tienda else str(objeto.pk)
    monto = objeto.total if tienda else objeto.monto
    if not isinstance(info, dict) or info.get("status") not in EstadoPasarela.values:
        raise ErrorConciliacion("El proveedor no devolvió un estado de pago válido.")
    if str(info.get("id")) != str(payment_id) or not datos_pago_validos(info, referencia, monto):
        raise ErrorConciliacion("La respuesta no coincide con el importe, moneda o referencia del cobro.")
    metadata = info.get("metadata") or {}
    clave = metadata.get("clave_cobro") if isinstance(metadata, dict) else None
    if clave:
        try:
            clave = uuid.UUID(str(clave))
        except ValueError:
            raise ErrorConciliacion("El identificador del intento no es válido.") from None
        if clave != objeto.clave_cobro:
            return False
    elif str(objeto.mercadopago_payment_id) != str(payment_id):
        raise ErrorConciliacion("El pago no está vinculado al intento local.")
    registrar_resultado(objeto, payment_id, info["status"], clave=clave, **detalle_resultado(info))
    return True


def conciliar_cobro(objeto, sdk=None):
    if sdk is None:
        if not settings.MERCADOPAGO_ACCESS_TOKEN:
            raise ErrorConciliacion("La conexión de pagos no está configurada.")
        sdk = mercadopago.SDK(settings.MERCADOPAGO_ACCESS_TOKEN)
    opciones = RequestOptions(connection_timeout=10.0, max_retries=0)
    payment_id = objeto.mercadopago_payment_id
    try:
        if not payment_id:
            if not objeto.huella_cobro:
                raise ErrorConciliacion("No hay un intento de pago en línea para consultar.")
            referencia = f"tienda-{objeto.pk}" if isinstance(objeto, CompraTienda) else str(objeto.pk)
            candidatos = {}
            # Búsqueda acotada; si queda incompleta no se deduce que el pago falló.
            for pagina in range(10):
                resultado = sdk.payment().search({"external_reference": referencia, "limit": 100, "offset": pagina * 100}, opciones)
                respuesta = resultado.get("response")
                if resultado.get("status") != 200 or not isinstance(respuesta, dict) or not isinstance(respuesta.get("results"), list):
                    raise ErrorConciliacion("No se pudo verificar el intento. Se conserva su reserva.")
                for pago in respuesta["results"]:
                    metadata = pago.get("metadata") or {}
                    if isinstance(metadata, dict) and str(metadata.get("clave_cobro", "")).lower() == str(objeto.clave_cobro):
                        if pago.get("id"):
                            candidatos[str(pago["id"])] = pago
                if len(respuesta["results"]) < 100:
                    break
            else:
                raise ErrorConciliacion("La búsqueda no pudo completarse. Revisa este cobro en el proveedor.")
            if len(candidatos) != 1:
                raise ErrorConciliacion("No hay un resultado único confirmado. Conservamos el intento para evitar un cobro duplicado.")
            payment_id = next(iter(candidatos))
        resultado = sdk.payment().get(payment_id, opciones)
        if resultado.get("status") != 200:
            raise ErrorConciliacion("El proveedor no pudo confirmar el estado. Intenta más tarde.")
        if not confirmar_info(objeto, payment_id, resultado.get("response")):
            raise ErrorConciliacion("La respuesta corresponde a un intento anterior. Actualiza la consulta.")
    except (ErrorConciliacion, ConflictoCobro):
        raise
    except Exception:
        evento("conciliacion", resultado="consulta_incierta")
        raise ErrorConciliacion("No pudimos consultar al proveedor. El estado local se conserva.") from None
    objeto.refresh_from_db()
    evento("conciliacion", resultado="consultado")
    return objeto


class ConciliacionListView(AdminRequiredMixin, ListView):
    template_name = "socios/conciliacion.html"
    context_object_name = "cobros"
    paginate_by = 25

    def get_queryset(self):
        self.tipo = self.request.GET.get("tipo", "membresia")
        if self.tipo not in MODELOS:
            raise Http404
        qs = MODELOS[self.tipo].objects.exclude(huella_cobro="", mercadopago_payment_id="")
        return qs.select_related("membresia__usuario" if self.tipo == "membresia" else "usuario").order_by("-pk")

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "tipo": self.tipo}


class ConciliarCobroView(AdminRequiredMixin, View):
    def post(self, request, tipo, pk):
        if tipo not in MODELOS:
            raise Http404
        objeto = get_object_or_404(MODELOS[tipo], pk=pk)
        try:
            objeto = conciliar_cobro(objeto)
        except (ErrorConciliacion, ConflictoCobro) as error:
            messages.error(request, str(error))
        else:
            messages.success(request, f"Estado consultado: {objeto.get_estado_pasarela_display()}.")
        return redirect(reverse("conciliacion") + f"?tipo={tipo}")
