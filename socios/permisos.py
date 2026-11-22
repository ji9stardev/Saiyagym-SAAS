"""Permisos de administración y operación compartidos entre módulos."""
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.shortcuts import redirect
from django.urls import reverse_lazy

from .models import Usuario


def es_admin(usuario) -> bool:
    return usuario.is_authenticated and usuario.rol == Usuario.Rol.ADMIN


def es_coach(usuario) -> bool:
    return usuario.is_authenticated and usuario.rol == Usuario.Rol.COACH


def es_recepcion(usuario):
    return usuario.is_authenticated and usuario.rol == Usuario.Rol.RECEPCIONISTA


def socios_del_operador(usuario):
    socios = Usuario.objects.filter(rol=Usuario.Rol.SOCIO)
    if es_admin(usuario) or es_recepcion(usuario):
        return socios
    return socios.filter(entrenador=usuario) if es_coach(usuario) else socios.none()


class RecepcionRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return es_admin(self.request.user) or es_recepcion(self.request.user)


class EntrenadorRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return es_coach(self.request.user) or es_admin(self.request.user)


class AdminRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    login_url = reverse_lazy("login")
    permite_coach = False
    permite_recepcion = False

    def test_func(self):
        usuario = self.request.user
        return es_admin(usuario) or (self.permite_coach and es_coach(usuario)) or (self.permite_recepcion and es_recepcion(usuario))

    def handle_no_permission(self):
        if es_coach(self.request.user):
            messages.warning(self.request, "Esa sección es solo para administración.")
            return redirect("panel_entrenador")
        if es_recepcion(self.request.user):
            return redirect("recepcion")
        if self.request.user.is_authenticated:
            return redirect("mi_cuenta")
        return super().handle_no_permission()
