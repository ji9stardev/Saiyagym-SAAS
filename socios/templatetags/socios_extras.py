import re

from django import template

register = template.Library()

ESTADO_COLORS = {
    "activa": "success",
    "pagado": "success",
    "entregado": "success",
    "confirmado": "success",
    "vencida": "danger",
    "atrasado": "danger",
    "pendiente": "warning",
    "solicitado": "warning",
    "cancelada": "secondary",
    "cancelado": "secondary",
    "rechazado": "danger",
    "reembolso": "secondary",
    "revision": "warning",
}

YOUTUBE_ID_RE = re.compile(r"(?:v=|youtu\.be/|embed/)([\w-]{11})")

GRUPO_ICONS = {
    "piernas": "bi-lightning-charge",
    "espalda": "bi-arrows-collapse",
    "pecho": "bi-heart",
    "brazos": "bi-lightning",
    "hombros": "bi-triangle",
    "core": "bi-shield",
    "cardio": "bi-heart-pulse",
    "cuerpo_completo": "bi-person-arms-up",
}


@register.filter
def estado_color(estado):
    """Maps a Membresia/Pago estado code to a Bootstrap color name."""
    return ESTADO_COLORS.get(estado, "secondary")


@register.filter
def initials(usuario):
    """Returns up to 2 uppercase initials from a Usuario's nombre/apellido."""
    parts = [p for p in [getattr(usuario, "nombre", ""), getattr(usuario, "apellido", "")] if p]
    if not parts:
        return "?"
    return "".join(p[0] for p in parts).upper()[:2]


@register.filter(name="abs")
def abs_value(value):
    try:
        return abs(value)
    except TypeError:
        return value


@register.filter
def clp(monto):
    """Formats a number as Chilean pesos with thousands separators, e.g. 25.000."""
    try:
        value = int(round(float(monto)))
    except (TypeError, ValueError):
        return monto
    return f"{value:,}".replace(",", ".")


@register.filter
def grupo_icon(grupo_muscular):
    """Maps a Ejercicio.grupo_muscular code to a Bootstrap Icons class name."""
    return GRUPO_ICONS.get(grupo_muscular, "bi-dot")


@register.filter
def duracion_legible(delta):
    """Formats a timedelta as '1h 12min' or '45 min'."""
    if not hasattr(delta, "total_seconds"):
        return "—"
    segundos = max(0, int(delta.total_seconds()))
    if segundos < 60:
        return f"{max(1, segundos)} s" if delta.total_seconds() > 0 else "Sin tiempo registrado"
    total_minutos = segundos // 60
    horas, minutos = divmod(total_minutos, 60)
    if horas:
        return f"{horas}h {minutos}min"
    return f"{minutos} min"


@register.filter
def rut_formato(rut):
    """Formats a RUT string like '12345678-9' as '12.345.678-9' for display only (storage stays untouched)."""
    if not rut:
        return rut
    clean = re.sub(r"[^0-9kK]", "", rut).upper()
    if len(clean) < 2:
        return rut
    dv, body = clean[-1], clean[:-1]
    if not body.isdigit():
        return rut
    grupos = []
    while len(body) > 3:
        grupos.insert(0, body[-3:])
        body = body[:-3]
    grupos.insert(0, body)
    return ".".join(grupos) + "-" + dv


@register.filter
def youtube_embed(url):
    """Converts a YouTube watch/share URL into an embeddable URL, or '' if not recognized."""
    if not url:
        return ""
    match = YOUTUBE_ID_RE.search(url)
    if not match:
        return ""
    return f"https://www.youtube.com/embed/{match.group(1)}"


@register.filter
def whatsapp_numero(telefono):
    """Deja solo los dígitos de un teléfono para armar un enlace wa.me; a un celular
    chileno de 9 dígitos le antepone 56."""
    digitos = re.sub(r"\D", "", telefono or "")
    if len(digitos) == 9 and digitos.startswith("9"):
        digitos = "56" + digitos
    return digitos


@register.filter
def get_item(diccionario, clave):
    """Lee un diccionario con una clave variable: {{ en_carrito|get_item:producto.pk }}."""
    try:
        return diccionario.get(clave)
    except AttributeError:
        return None


@register.filter
def con_signo(valor):
    """Un cambio con su signo y coma decimal: 1.25 → "+1,3", -0.4 → "−0,4", 0 → "="."""
    if valor is None or valor == "":
        return ""
    try:
        numero = round(float(valor), 1)
    except (TypeError, ValueError):
        return valor
    if numero == 0:
        return "="
    texto = f"{abs(numero):.1f}".rstrip("0").rstrip(".").replace(".", ",")
    return ("+" if numero > 0 else "−") + texto
