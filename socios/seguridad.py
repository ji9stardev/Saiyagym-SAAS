"""Shared access rules and durable, idempotent payment attempts."""
import hashlib
import hmac
import json
import uuid
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from mercadopago.config import RequestOptions
from .acceso import profesional_vinculado
from .membresias import estado_acceso

from .models import CompraTienda, Pago


def socio_puede_acceder(usuario):
    return estado_acceso(usuario).permitido


def firma_webhook_valida(request, payment_id) -> bool:
    """Verifica el manifiesto documentado por Mercado Pago, con comparación constante.

    data.id proviene de la URL firmada, nunca del cuerpo. Las reentregas legítimas
    conservan su firma; la idempotencia del cobro evita aplicar efectos repetidos.
    """
    secreto = settings.MERCADOPAGO_WEBHOOK_SECRET
    request_id = request.headers.get("x-request-id", "")
    partes = {}
    for parte in request.headers.get("x-signature", "").split(","):
        clave, separador, valor = parte.strip().partition("=")
        if separador:
            if clave in partes:
                return False
            partes[clave] = valor
    ts, firma = partes.get("ts", ""), partes.get("v1", "")
    if not (secreto and payment_id and request_id and ts.isascii() and ts.isdigit()
            and len(firma) == 64 and all(c in "0123456789abcdef" for c in firma)):
        return False
    manifiesto = f"id:{str(payment_id).lower()};request-id:{request_id};ts:{ts};"
    esperada = hmac.new(secreto.encode(), manifiesto.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperada, firma)


class ConflictoCobro(Exception):
    pass


def datos_pago_validos(info, referencia, monto):
    try:
        return (str(info.get("external_reference")) == str(referencia)
                and info.get("currency_id") == "CLP"
                and Decimal(str(info.get("transaction_amount"))) == Decimal(monto))
    except (InvalidOperation, ValueError, TypeError):
        return False


def cobrar(objeto, datos, sdk):
    """Commit a stable key BEFORE contacting the provider. Never store card data.

    On uncertain results only an identical retry is allowed. A definitive rejection
    releases reservations and permits a new attempt. Pending payments stay blocked
    until the provider confirms their outcome.
    """
    modelo = type(objeto)
    tienda = isinstance(objeto, CompraTienda)
    huella = hashlib.sha256(json.dumps(datos, sort_keys=True).encode()).hexdigest()
    with transaction.atomic():
        actual = modelo.objects.select_for_update().get(pk=objeto.pk)
        if actual.estado_pasarela in ("refunded", "charged_back", "in_mediation") or actual.monto_reembolsado:
            raise ConflictoCobro("Este cobro tiene un reembolso o una disputa. Consulta con administración.")
        if (tienda and actual.estado in (CompraTienda.Estado.PAGADA, CompraTienda.Estado.ENTREGADA)) or (
            not tienda and actual.estado == Pago.Estado.PAGADO
        ):
            return {"status": "approved", "status_detail": "already_paid"}
        if tienda and actual.estado != CompraTienda.Estado.PENDIENTE_PAGO:
            raise ConflictoCobro("Esta compra ya no admite pagos.")
        referencia = f"tienda-{actual.pk}" if tienda else str(actual.pk)
        monto = actual.total if tienda else actual.monto
        if not datos_pago_validos({**datos, "currency_id": "CLP"}, referencia, monto):
            raise ConflictoCobro("El importe del pago cambió. Actualiza la página antes de continuar.")
        if actual.mercadopago_payment_id:
            raise ConflictoCobro("Ya hay un pago registrado. Espera su confirmación antes de volver a pagar.")
        if actual.huella_cobro and actual.huella_cobro != huella:
            raise ConflictoCobro("Hay un cobro por confirmar. Reintenta la misma solicitud o consulta con administración.")
        if tienda and not actual.descontar_stock():
            raise ConflictoCobro("Uno de los productos se quedó sin stock. Revisa tu compra.")
        actual.huella_cobro = huella
        actual.save(update_fields=["huella_cobro"])
        clave = actual.clave_cobro
    alcance = "compra" if tienda else "pago"
    opciones = RequestOptions(connection_timeout=10.0, max_retries=0,
                              custom_headers={"x-idempotency-key": f"{alcance}-{objeto.pk}-{clave}"})
    datos = {**datos, "metadata": {"clave_cobro": str(clave)}}
    resultado = sdk.payment().create(datos, opciones)
    info = resultado["response"]
    if not isinstance(info, dict):
        raise ValueError("Respuesta de pago inválida.")
    if not info.get("status") and resultado.get("status") in (400, 401, 403, 404, 422):
        registrar_resultado(objeto, None, "rejected", clave=clave)
    # A timeout/invalid response leaves the durable key and reservation intact.
    if info.get("status"):
        if not info.get("id") or info["status"] not in (
            "approved", "pending", "in_process", "authorized", "rejected", "cancelled",
            "in_mediation", "refunded", "charged_back",
        ):
            raise ValueError("Respuesta de pago incompleta.")
        registrar_resultado(objeto, info.get("id"), info["status"], clave=clave, **detalle_resultado(info))
    return info


def detalle_resultado(info):
    try:
        reembolsado = Decimal(str(info.get("transaction_amount_refunded") or 0))
    except (InvalidOperation, ValueError, TypeError):
        raise ConflictoCobro("El importe reembolsado no es válido.") from None
    if not reembolsado.is_finite() or reembolsado < 0:
        raise ConflictoCobro("El importe reembolsado no es válido.")
    actualizado = None
    if info.get("date_last_updated"):
        try:
            actualizado = parse_datetime(info["date_last_updated"])
        except (ValueError, TypeError):
            actualizado = None
        if actualizado is None or timezone.is_naive(actualizado):
            raise ConflictoCobro("La fecha del proveedor no es válida.")
    return {"reembolsado": reembolsado, "actualizado": actualizado}


def registrar_resultado(objeto, payment_id, estado, clave=None, reembolsado=Decimal("0"), actualizado=None):
    modelo = type(objeto)
    tienda = isinstance(objeto, CompraTienda)
    with transaction.atomic():
        actual = modelo.objects.select_for_update().get(pk=objeto.pk)
        if clave is not None and actual.clave_cobro != clave:
            return actual
        if actual.mercadopago_payment_id and str(actual.mercadopago_payment_id) != str(payment_id):
            raise ConflictoCobro("El pago no corresponde al intento registrado.")
        if actualizado and actual.actualizado_pasarela and actualizado < actual.actualizado_pasarela:
            return actual
        if actual.estado_pasarela == "refunded":
            return actual
        if actual.estado_pasarela in ("charged_back", "in_mediation") and estado == "approved":
            if not (actualizado and actual.actualizado_pasarela and actualizado > actual.actualizado_pasarela):
                return actual
        monto = actual.total if tienda else actual.monto
        if reembolsado > monto:
            raise ConflictoCobro("El reembolso supera el importe del cobro.")
        if estado == "refunded":
            reembolsado = monto
        if reembolsado < actual.monto_reembolsado:
            return actual  # Una respuesta antigua no puede borrar un reembolso.
        ya_pagado = actual.estado in (CompraTienda.Estado.PAGADA, CompraTienda.Estado.ENTREGADA) if tienda else actual.estado == Pago.Estado.PAGADO
        if ya_pagado and estado in ("pending", "in_process", "authorized", "rejected", "cancelled"):
            return actual
        if tienda and actual.estado == CompraTienda.Estado.CANCELADA:
            if estado == "approved":
                raise ConflictoCobro("La compra cancelada tiene un cobro aprobado; requiere revisión.")
            return actual
        actual.estado_pasarela = estado
        actual.monto_reembolsado = reembolsado
        if actualizado:
            actual.actualizado_pasarela = actualizado
        if estado in ("rejected", "cancelled"):
            if tienda:
                actual.devolver_stock()
            actual.clave_cobro = uuid.uuid4()
            actual.huella_cobro = ""
            actual.mercadopago_payment_id = ""
        else:
            actual.mercadopago_payment_id = str(payment_id or "")
        if estado == "refunded":
            if tienda:
                if actual.estado != CompraTienda.Estado.ENTREGADA:
                    actual.devolver_stock()
                    actual.estado = CompraTienda.Estado.CANCELADA
            else:
                actual.estado = Pago.Estado.REEMBOLSADO
        elif estado in ("charged_back", "in_mediation") or reembolsado:
            if not tienda:
                actual.estado = Pago.Estado.REVISION
        elif estado == "approved":
            if tienda:
                if not actual.descontar_stock():
                    raise ConflictoCobro("Pago aprobado sin stock suficiente; requiere conciliación con administración.")
                if actual.estado != CompraTienda.Estado.ENTREGADA:
                    actual.estado = CompraTienda.Estado.PAGADA
                actual.fecha_pago = actual.fecha_pago or timezone.now()
            else:
                actual.estado = Pago.Estado.PAGADO
                actual.fecha_pago = actual.fecha_pago or timezone.localdate()
        if not tienda:
            actual.metodo_pago = Pago.MetodoPago.MERCADO_PAGO
        actual.save()
        return actual
