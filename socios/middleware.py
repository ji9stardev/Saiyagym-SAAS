"""Límites durables y respuestas privadas para sesiones autenticadas."""
import time

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse
from django.utils.cache import patch_cache_control
from django.utils.crypto import salted_hmac

from .auditoria import evento
from .models import LimiteSolicitud


def consumir_limite(identidad: str, maximo: int) -> int:
    """Devuelve los segundos de espera, o cero si queda cupo."""
    ahora = int(time.time())
    ventana = settings.RATE_LIMIT_WINDOW_SECONDS
    inicio = ahora - ahora % ventana
    clave = salted_hmac("solicitudes", identidad, algorithm="sha256").hexdigest()
    with transaction.atomic():
        limite, _ = LimiteSolicitud.objects.get_or_create(clave=clave)
        limite = LimiteSolicitud.objects.select_for_update().get(pk=limite.pk)
        if limite.inicio != inicio:
            limite.inicio, limite.intentos = inicio, 0
        if limite.intentos >= maximo:
            return inicio + ventana - ahora
        limite.intentos += 1
        limite.save(update_fields=["inicio", "intentos"])
    return 0


class ProteccionSolicitudesMiddleware:
    AUTH = {"login", "admin:login", "registro", "registro_paso2", "recuperar_contrasena", "recuperar_nueva"}
    PAGOS = {"pago_mercadopago_procesar", "compra_pagar_procesar", "conciliar_cobro"}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        actor = request.user if request.user.is_authenticated else None
        response = self.get_response(request)
        ruta = getattr(request, "resolver_match", None)
        if request.user.is_authenticated or (ruta and ruta.view_name in self.AUTH):
            patch_cache_control(response, private=True, no_store=True)
        if actor and request.method == "POST" and actor.rol != "socio":
            from .models import EventoAuditoria
            EventoAuditoria.objects.create(actor=actor, rol=actor.rol,
                accion=(ruta.view_name if ruta else "solicitud")[:80],
                ruta=("/" + ruta.route)[:255] if ruta else "/", estado_http=response.status_code)
        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.method != "POST":
            return None
        nombre = request.resolver_match.view_name
        limites = []
        # REMOTE_ADDR debe configurarse en el proxy de confianza. No confiar en XFF del cliente.
        ip = request.META.get("REMOTE_ADDR", "desconocida")
        if nombre in self.AUTH:
            limites.append((f"auth-ip:{ip}", settings.RATE_LIMIT_AUTH_IP))
            cuenta = request.POST.get("username") or request.POST.get("rut") or request.POST.get("email")
            if cuenta:
                import re
                identidad = re.sub(r"[.\s-]", "", cuenta).casefold() if "@" not in cuenta else cuenta.strip().casefold()
                limites.append((f"auth-cuenta:{identidad}", settings.RATE_LIMIT_AUTH_ACCOUNT))
        elif nombre in self.PAGOS:
            identidad = f"usuario:{request.user.pk}" if request.user.is_authenticated else f"ip:{ip}"
            limites.append((f"pago:{identidad}", settings.RATE_LIMIT_PAYMENT))
        for identidad, maximo in limites:
            espera = consumir_limite(identidad, maximo)
            if espera:
                evento("limite_solicitudes", resultado="bloqueado")
                response = HttpResponse(
                    "Demasiados intentos. Espera unos minutos antes de volver a intentar.",
                    status=429, content_type="text/plain; charset=utf-8",
                )
                response["Retry-After"] = str(espera)
                response["Cache-Control"] = "no-store"
                return response
        return None
