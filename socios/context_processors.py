from .membresias import estado_acceso
from .models import ConfiguracionSitio, Pago, PagoServicioKine, Usuario
from .permisos import es_admin, es_coach, es_recepcion


def configuracion_sitio(request):
    """Makes the site configuration (name, logo, contact, etc.) available to every template."""
    return {"config_sitio": ConfiguracionSitio.get_solo()}


def acceso_socio(request):
    """For a logged-in socio, exposes whether they've unlocked rutinas/progreso/servicios
    (active membership + at least one completed payment), so shared templates like the
    member nav tabs can show a locked state instead of silently redirecting on click."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or user.rol != Usuario.Rol.SOCIO:
        return {}
    estado = getattr(request, "estado_acceso_socio", None) or estado_acceso(user)
    request.estado_acceso_socio = estado
    return {"puede_acceder_socio": estado.permitido, "estado_acceso_socio": estado}


def pendientes_admin(request):
    """Counts shown as badges in the sidebars: payments awaiting review for admins,
    and a kinesiólogo's own payments awaiting approval. ver_finanzas separa al admin
    del coach, que usa el mismo panel pero sin pagos, tienda ni configuración."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    permisos = {"es_admin": es_admin(user), "es_coach": es_coach(user), "es_recepcion": es_recepcion(user),
        "puede_cobrar": es_admin(user) or (es_recepcion(user) and user.puede_registrar_cobros)}
    if user.rol == Usuario.Rol.KINESIOLOGO:
        return {**permisos, "pagos_kine_pendientes_nav": PagoServicioKine.objects.filter(
            kinesiologo=user, estado=PagoServicioKine.Estado.PENDIENTE
        ).count()}
    if es_admin(user):
        return {**permisos, "ver_finanzas": True, "pagos_pendientes_nav": Pago.objects.filter(estado=Pago.Estado.PENDIENTE).count()}
    return permisos
