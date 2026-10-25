from .models import ConfiguracionSitio, Membresia, Pago, PagoServicioKine, Usuario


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
    tiene_membresia_activa = Membresia.objects.filter(usuario=user, estado=Membresia.Estado.ACTIVA).exists()
    ha_pagado = Pago.objects.filter(membresia__usuario=user, estado=Pago.Estado.PAGADO).exists()
    return {"puede_acceder_socio": tiene_membresia_activa and ha_pagado}


def pendientes_admin(request):
    """Counts shown as badges in the sidebars: payments awaiting review for admins,
    and a kinesiólogo's own payments awaiting approval. ver_finanzas separa al admin
    del coach, que usa el mismo panel pero sin pagos, tienda ni configuración."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    if user.rol == Usuario.Rol.KINESIOLOGO:
        return {"pagos_kine_pendientes_nav": PagoServicioKine.objects.filter(
            kinesiologo=user, estado=PagoServicioKine.Estado.PENDIENTE
        ).count()}
    if user.rol == Usuario.Rol.ADMIN or user.is_staff:
        return {"ver_finanzas": True, "pagos_pendientes_nav": Pago.objects.filter(estado=Pago.Estado.PENDIENTE).count()}
    return {}
