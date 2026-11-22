"""Identificadores de acceso: RUT canónico y pase opaco firmado."""
import re
from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.core import signing
from django.core.exceptions import ValidationError
from django.db.models import Value
from django.db.models.functions import Replace, Upper
from .models import Usuario


def normalizar_rut(valor):
    limpio = re.sub(r"[.\s-]", "", valor or "").upper()
    if not re.fullmatch(r"[0-9]{7,8}[0-9K]", limpio):
        raise ValidationError("Escribe un RUT válido, por ejemplo 12.345.678-5.")
    cuerpo, digito = limpio[:-1], limpio[-1]
    suma = sum(int(n) * (2 + i % 6) for i, n in enumerate(reversed(cuerpo)))
    resto = 11 - suma % 11
    esperado = "0" if resto == 11 else "K" if resto == 10 else str(resto)
    if digito != esperado:
        raise ValidationError("El dígito verificador del RUT no es correcto.")
    return f"{int(cuerpo)}-{digito}"


def usuarios_con_rut(rut):
    limpio = re.sub(r"[.\s-]", "", rut).upper()
    return Usuario.objects.annotate(rut_limpio=Upper(Replace(Replace(Replace("rut", Value("."), Value("")), Value("-"), Value("")), Value(" "), Value("")))).filter(rut_limpio=limpio)


class RutValidoMixin:
    def clean_rut(self):
        rut = normalizar_rut(self.cleaned_data["rut"])
        existentes = usuarios_con_rut(rut)
        if getattr(self, "instance", None) and self.instance.pk:
            existentes = existentes.exclude(pk=self.instance.pk)
        if existentes.exists():
            raise ValidationError("Este RUT ya tiene una cuenta. Inicia sesión o recupera tu contraseña.")
        return rut


class LoginRutForm(AuthenticationForm):
    def clean_username(self):
        valor = self.cleaned_data["username"].strip()
        encontrados = list(usuarios_con_rut(valor)[:2])
        return encontrados[0].rut if len(encontrados) == 1 else valor


def crear_pase(usuario):
    return "SG1:" + signing.dumps(str(usuario.pase_id), salt="saiyagym.pase.v1")


def resolver_pase(token):
    try:
        pase_id = signing.loads(token.removeprefix("SG1:"), salt="saiyagym.pase.v1", max_age=300)
        return Usuario.objects.get(pase_id=pase_id, rol=Usuario.Rol.SOCIO)
    except (signing.BadSignature, ValueError, ValidationError, Usuario.DoesNotExist, Usuario.MultipleObjectsReturned):
        raise ValidationError("Pase inválido o vencido. Pide al socio que vuelva a abrir su QR.")
