"""Alcance de pacientes compartido por listas, fichas, agenda y documentos."""
from django.db.models import Q

from .models import (Cita, ContratacionServicio, EvaluacionNutricional,
                     NotaProfesional, PlanNutricional, SaldoSesionesKinesiologia,
                     SesionKinesiologia, Usuario)


def pacientes_del_profesional(usuario, rol=None):
    rol = rol or usuario.rol
    if usuario.rol not in (Usuario.Rol.KINESIOLOGO, Usuario.Rol.NUTRICIONISTA):
        return Usuario.objects.none()
    # Las subconsultas no cargan listas completas de IDs en Python.
    vinculos = Q(pk__in=ContratacionServicio.objects.filter(
        profesional=usuario, estado=ContratacionServicio.Estado.CONFIRMADO,
        servicio__rol_profesional=rol,
    ).values("usuario_id"))
    vinculos |= Q(pk__in=NotaProfesional.objects.filter(profesional=usuario).values("socio_id"))
    vinculos |= Q(pk__in=Cita.objects.filter(profesional=usuario, socio__isnull=False)
                 .exclude(estado__in=[Cita.Estado.CANCELADA, Cita.Estado.PENDIENTE]).values("socio_id"))
    if rol == Usuario.Rol.KINESIOLOGO:
        vinculos |= Q(pk__in=SaldoSesionesKinesiologia.objects.filter(kinesiologo=usuario).values("cliente_id"))
        vinculos |= Q(pk__in=SesionKinesiologia.objects.filter(kinesiologo=usuario).values("cliente_id"))
    elif rol == Usuario.Rol.NUTRICIONISTA:
        vinculos |= Q(pk__in=EvaluacionNutricional.objects.filter(profesional=usuario).values("socio_id"))
        vinculos |= Q(pk__in=PlanNutricional.objects.filter(profesional=usuario).values("socio_id"))
    return Usuario.objects.filter(vinculos, rol=Usuario.Rol.SOCIO).order_by("nombre", "apellido")


def profesional_vinculado(usuario, socio_id):
    return pacientes_del_profesional(usuario).filter(pk=socio_id).exists()
