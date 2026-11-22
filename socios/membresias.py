"""Regla única para acceso al gimnasio, entrenamientos y avisos del socio."""
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import Asistencia, Membresia, Pago, Usuario


@dataclass(frozen=True)
class EstadoAcceso:
    permitido: bool
    codigo: str
    mensaje: str
    membresia: Membresia | None = None


def estado_acceso(usuario: Usuario) -> EstadoAcceso:
    if not usuario.activo or usuario.rol != Usuario.Rol.SOCIO:
        return EstadoAcceso(False, "inactivo", "La cuenta no está habilitada como socio.")
    hoy = timezone.localdate()
    membresias = usuario.membresias.select_related("plan").order_by("-fecha_fin", "-pk")
    vigentes = membresias.filter(estado=Membresia.Estado.ACTIVA, fecha_inicio__lte=hoy, fecha_fin__gte=hoy)
    deuda = Pago.objects.filter(
        Q(estado__in=[Pago.Estado.REEMBOLSADO, Pago.Estado.REVISION])
        | (~Q(estado=Pago.Estado.PAGADO) & Q(fecha_vencimiento__lt=hoy))
    ).values("membresia_id")
    pagadas = Pago.objects.filter(estado=Pago.Estado.PAGADO).values("membresia_id")
    habilitada = vigentes.filter(pk__in=pagadas).exclude(pk__in=deuda).first()
    if habilitada:
        return EstadoAcceso(True, "habilitado", "Membresía vigente y pagos al día.", habilitada)
    vigente = vigentes.first()
    if vigente:
        if vigente.pagos.filter(estado__in=[Pago.Estado.REEMBOLSADO, Pago.Estado.REVISION]).exists():
            return EstadoAcceso(False, "revision_pago", "Hay un reembolso o una disputa de pago. Consulta en recepción.", vigente)
        morosa = Pago.objects.filter(membresia=vigente, fecha_vencimiento__lt=hoy).exclude(estado=Pago.Estado.PAGADO).exists()
        return EstadoAcceso(False, "morosidad" if morosa else "pendiente",
                            "Hay un pago vencido pendiente." if morosa else "Falta confirmar el pago de esta membresía.", vigente)
    ultima = membresias.first()
    if not ultima:
        return EstadoAcceso(False, "sin_membresia", "No tiene una membresía registrada.")
    return EstadoAcceso(False, ultima.estado_efectivo.lower(), f"Membresía {ultima.estado_efectivo.lower()}.", ultima)


@transaction.atomic
def registrar_asistencia(usuario: Usuario, operador: Usuario):
    if not operador.is_active or operador.rol not in (Usuario.Rol.ADMIN, Usuario.Rol.RECEPCIONISTA):
        raise PermissionError("El usuario no puede registrar ingresos.")
    # Serializa dobles clics; la restricción de la base cubre otros escritores.
    usuario = Usuario.objects.select_for_update().get(pk=usuario.pk)
    estado = estado_acceso(usuario)
    if not estado.permitido:
        return estado, None, False
    asistencia, creada = Asistencia.objects.get_or_create(
        usuario=usuario, fecha=timezone.localdate(),
        defaults={"membresia": estado.membresia, "registrada_por": operador},
    )
    return estado, asistencia, creada
