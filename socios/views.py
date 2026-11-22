import calendar
import json
from datetime import date, datetime, timedelta
from decimal import Decimal

import mercadopago
from mercadopago.config import RequestOptions
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import (
    LoginView, PasswordChangeView, PasswordResetCompleteView, PasswordResetConfirmView,
    PasswordResetDoneView, PasswordResetView,
)
from django.db import transaction, IntegrityError
from django.db.models import Count, DecimalField, F, ProtectedError, Q, Sum
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.generic import CreateView, DeleteView, DetailView, ListView, TemplateView, UpdateView, View

from .seguridad import (ConflictoCobro, cobrar, firma_webhook_valida,
                        profesional_vinculado, registrar_resultado, socio_puede_acceder)
from .acceso import pacientes_del_profesional
from .auditoria import evento
from .identidad import LoginRutForm
from .permisos import socios_del_operador, EntrenadorRequiredMixin
from .models import Asistencia, EventoAuditoria, Testimonio, PreguntaFrecuente
from .membresias import estado_acceso
from .conciliacion import ErrorConciliacion, confirmar_info
from .permisos import AdminRequiredMixin, es_admin as _es_admin, es_coach as _es_coach

from .forms import (
    CARGOS_CON_CUENTA,
    AnamnesisForm,
    EvaluacionFisicaForm,
    validar_comprobante,
    ComprobanteForm,
    ConfiguracionSitioForm,
    ConsejoForm,
    ContactoProfesionalForm,
    CrearContrasenaForm,
    EjercicioForm,
    EvaluacionNutricionalForm,
    EvaluacionRapidaForm,
    FotoGaleriaForm,
    MembresiaForm,
    PagoServicioKineForm,
    PerfilKinesiologoForm,
    PlanNutricionalForm,
    MiembroEquipoForm,
    NotaProfesionalForm,
    PagoForm,
    PersonalCreateForm,
    PlanForm,
    ProductoForm,
    RegistroDatosForm,
    RutinaEjercicioFormSet,
    RutinaForm,
    SerieRegistradaFormSet,
    SesionKinesiologiaForm,
    ServicioAdicionalForm,
    SocioCreateForm,
    SocioForm,
    SocioRutinaForm,
    UsuarioPasswordResetForm,
)
from .models import (
    Anamnesis,
    HorarioOcupado,
    Cita,
    CompraTienda,
    DocumentoPaciente,
    ConfiguracionSitio,
    Consejo,
    ContratacionServicio,
    Ejercicio,
    EvaluacionFisica,
    FotoGaleria,
    Membresia,
    MiembroEquipo,
    NotaProfesional,
    Pago,
    PagoServicioKine,
    PedidoProducto,
    PerfilKinesiologo,
    Plan,
    Producto,
    Rutina,
    SaldoSesionesKinesiologia,
    SerieRegistrada,
    ServicioAdicional,
    SesionEntrenamiento,
    Usuario,
    SesionKinesiologia,
    PlanNutricional,
    EvaluacionNutricional,
)


MESES_ABBR = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def _ultimos_periodos(hoy, cantidad=6):
    """Returns the last `cantidad` (year, month) periods ending at `hoy`, oldest first."""
    periodos = []
    year, month = hoy.year, hoy.month
    for _ in range(cantidad):
        periodos.append((year, month))
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    return list(reversed(periodos))


def _sumar_meses(fecha, meses):
    mes = fecha.month - 1 + meses
    anio = fecha.year + mes // 12
    mes = mes % 12 + 1
    dia = min(fecha.day, calendar.monthrange(anio, mes)[1])
    return date(anio, mes, dia)


def _destino_segun_rol(user):
    """URL a la que enviar a un usuario autenticado según su rol."""
    if user.rol == Usuario.Rol.RECEPCIONISTA:
        return reverse("recepcion")
    if user.rol == Usuario.Rol.COACH:
        return reverse("panel_entrenador")
    if user.rol == Usuario.Rol.ADMIN:
        return reverse("dashboard")
    if user.rol == Usuario.Rol.KINESIOLOGO:
        return reverse("panel_kinesiologo")
    if user.rol == Usuario.Rol.NUTRICIONISTA:
        return reverse("panel_nutricionista")
    return reverse("mi_cuenta")


class InicioView(TemplateView):
    """Landing pública informativa del gimnasio."""

    template_name = "socios/inicio_premium.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect(_destino_segun_rol(request.user))
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        planes = list(Plan.objects.filter(activo=True).order_by("duracion_meses", "precio"))
        mensual = next((p for p in planes if p.duracion_meses == 1), None)
        for plan in planes:
            plan.precio_mes = plan.precio / max(plan.duracion_meses, 1)
            plan.ahorro = max(mensual.precio * plan.duracion_meses - plan.precio, 0) if mensual else 0
            plan.es_mejor = False
        if len(planes) > 1:
            mejor = min(planes, key=lambda p: p.precio_mes)
            if mejor.precio_mes < max(p.precio_mes for p in planes):
                mejor.es_mejor = True
        context["planes"] = planes
        context["fotos"] = FotoGaleria.objects.filter(activo=True)
        servicios = list(ServicioAdicional.objects.filter(activo=True))
        whatsapp_por_rol = {}
        for profesional in Usuario.objects.filter(
            rol__in=[s.rol_profesional for s in servicios if s.rol_profesional], activo=True,
        ).exclude(whatsapp="").order_by("pk"):
            whatsapp_por_rol.setdefault(profesional.rol, profesional.whatsapp)
        for servicio in servicios:
            servicio.whatsapp_contacto = whatsapp_por_rol.get(servicio.rol_profesional, "")
        context["servicios"] = servicios
        context["equipo"] = MiembroEquipo.objects.filter(activo=True)
        context["testimonios"] = Testimonio.objects.filter(activo=True, consentimiento_publicacion=True)
        context["preguntas"] = PreguntaFrecuente.objects.filter(activa=True)
        return context


class CambiarContrasenaView(LoginRequiredMixin, PasswordChangeView):
    """Cualquier usuario con sesión cambia su contraseña (pide la actual)."""

    login_url = reverse_lazy("login")
    template_name = "registration/cambiar_contrasena.html"

    def get_success_url(self):
        return _destino_segun_rol(self.request.user)

    def form_valid(self, form):
        messages.success(self.request, "Tu contraseña quedó actualizada.")
        return super().form_valid(form)


class RecuperarContrasenaView(PasswordResetView):
    template_name = "registration/recuperar.html"
    form_class = UsuarioPasswordResetForm
    email_template_name = "registration/recuperar_email.txt"
    subject_template_name = "registration/recuperar_asunto.txt"
    success_url = reverse_lazy("recuperar_enviado")


class RecuperarEnviadoView(PasswordResetDoneView):
    template_name = "registration/recuperar_enviado.html"


class RecuperarNuevaView(PasswordResetConfirmView):
    template_name = "registration/recuperar_nueva.html"
    success_url = reverse_lazy("recuperar_listo")


class RecuperarListoView(PasswordResetCompleteView):
    template_name = "registration/recuperar_listo.html"


class GimnasioLoginView(LoginView):
    authentication_form = LoginRutForm
    template_name = "registration/login_premium.html"
    redirect_authenticated_user = True

    def form_valid(self, form):
        response = super().form_valid(form)
        if not self.request.POST.get("remember"):
            self.request.session.set_expiry(0)
        return response

    def get_success_url(self):
        return _destino_segun_rol(self.request.user)


# ---------- Registro público y pago ----------

def _get_plan_from_request(request):
    plan_id = request.GET.get("plan") or request.POST.get("plan")
    return Plan.objects.filter(pk=plan_id, activo=True).first() if plan_id and plan_id.isdecimal() and len(plan_id) < 19 else None


class RegistroPaso1View(View):
    """Paso 1 de 3: datos personales."""

    template_name = "registration/registro_premium.html"

    def get(self, request):
        if request.user.is_authenticated:
            return redirect("mi_cuenta")
        plan = _get_plan_from_request(request) or Plan.objects.filter(pk=request.session.get("registro_plan_id"), activo=True).first()
        form = RegistroDatosForm(initial=request.session.get("registro_datos", {}))
        return render(request, self.template_name, {"form": form, "plan": plan})

    def post(self, request):
        if request.user.is_authenticated:
            return redirect("mi_cuenta")
        plan = _get_plan_from_request(request)
        form = RegistroDatosForm(request.POST)
        if not plan:
            messages.error(request, "Selecciona un plan válido para continuar.")
        elif form.is_valid():
            request.session["registro_datos"] = form.cleaned_data
            request.session["registro_plan_id"] = plan.pk
            return redirect("registro_paso2")
        return render(request, self.template_name, {"form": form, "plan": plan})


class RegistroPaso2View(View):
    """Paso 2 de 3: crear la contraseña de acceso y completar el registro."""

    template_name = "registration/seguridad_premium.html"

    def get(self, request):
        if request.user.is_authenticated:
            return redirect("mi_cuenta")
        datos, plan = self._get_datos_y_plan(request)
        if not datos or not plan:
            messages.error(request, "Primero completa tus datos para continuar.")
            return redirect("registro")
        form = CrearContrasenaForm()
        return render(request, self.template_name, {"form": form, "plan": plan, "datos": datos})

    def post(self, request):
        if request.user.is_authenticated:
            return redirect("mi_cuenta")
        datos, plan = self._get_datos_y_plan(request)
        if not datos or not plan:
            messages.error(request, "Primero completa tus datos para continuar.")
            return redirect("registro")

        if Usuario.objects.filter(rut=datos["rut"]).exists():
            messages.error(request, "Ese RUT ya está registrado. Intenta iniciar sesión.")
            return redirect("registro")

        form = CrearContrasenaForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    usuario = Usuario.objects.create_user(
                        rut=datos["rut"],
                        password=form.cleaned_data["password1"],
                        nombre=datos["nombre"],
                        apellido=datos["apellido"],
                        email=datos.get("email", ""),
                        telefono=datos.get("telefono", ""),
                        rol=Usuario.Rol.SOCIO, terminos_aceptados=timezone.now(),
                    )
                    hoy = timezone.localdate()
                    membresia = Membresia.objects.create(
                        usuario=usuario, plan=plan,
                        fecha_inicio=hoy, fecha_fin=_sumar_meses(hoy, plan.duracion_meses),
                        estado=Membresia.Estado.ACTIVA,
                    )
                    pago = Pago.objects.create(
                        membresia=membresia, periodo=hoy.strftime("%Y-%m"),
                        monto=plan.precio, fecha_vencimiento=hoy,
                    )
            except IntegrityError:
                form.add_error(None, "Este RUT acaba de ser registrado. Inicia sesión o recupera tu contraseña.")
                return render(request, self.template_name, {"form": form, "plan": plan, "datos": datos})
            request.session.pop("registro_datos", None)
            request.session.pop("registro_plan_id", None)
            auth_login(request, usuario)
            request.session['inscripcion_pago_id'] = pago.pk
            messages.success(request, f"¡Bienvenido/a, {usuario.nombre}! Ahora elige cómo quieres pagar tu plan.")
            return redirect("seleccionar_pago", pk=pago.pk)
        return render(request, self.template_name, {"form": form, "plan": plan, "datos": datos})

    def _get_datos_y_plan(self, request):
        datos = request.session.get("registro_datos")
        plan_id = request.session.get("registro_plan_id")
        plan = Plan.objects.filter(pk=plan_id, activo=True).first() if plan_id else None
        return datos, plan


class PagoAccessMixin:
    """Only the socio who owns the payment (or an admin) may view/act on it."""

    def get_pago(self, request, pk):
        pagos = Pago.objects.all()
        if request.method == "POST" and transaction.get_connection().in_atomic_block:
            pagos = pagos.select_for_update(of=("self",))
        pago = get_object_or_404(
            pagos.select_related("membresia__usuario", "membresia__plan"), pk=pk
        )
        es_dueno = pago.membresia.usuario_id == request.user.id
        es_admin = _es_admin(request.user)
        if not (es_dueno or es_admin):
            raise Http404
        return pago


class SeleccionarMetodoPagoView(LoginRequiredMixin, PagoAccessMixin, View):
    login_url = reverse_lazy("login")
    template_name = "socios/seleccionar_pago.html"

    def get(self, request, pk):
        pago = self.get_pago(request, pk)
        if pago.estado in (Pago.Estado.REEMBOLSADO, Pago.Estado.REVISION):
            return render(request, "socios/pago_revision.html", {"pago": pago})
        context = {"pago": pago, "mercadopago_disponible": bool(_mercadopago_token()),
                   "es_inscripcion": request.session.get('inscripcion_pago_id') == pago.pk and pago.estado != Pago.Estado.PAGADO}
        return render(request, self.template_name, context)


class PagoEfectivoView(LoginRequiredMixin, PagoAccessMixin, View):
    login_url = reverse_lazy("login")

    @transaction.atomic
    def post(self, request, pk):
        pago = self.get_pago(request, pk)
        if pago.estado == Pago.Estado.PAGADO or pago.huella_cobro or pago.mercadopago_payment_id:
            return HttpResponse("El pago está confirmado o tiene un cobro en curso.", status=409)
        pago.metodo_pago = Pago.MetodoPago.EFECTIVO
        pago.save()
        messages.success(
            request,
            "Tu pago está pendiente. Acércate a recepción con tu RUT para que el personal autorizado registre el cobro.",
        )
        return redirect("mi_cuenta")


class PagoTransferenciaView(LoginRequiredMixin, PagoAccessMixin, View):
    login_url = reverse_lazy("login")
    template_name = "socios/pago_transferencia.html"

    def get(self, request, pk):
        pago = self.get_pago(request, pk)
        if pago.estado in (Pago.Estado.REEMBOLSADO, Pago.Estado.REVISION):
            return redirect("seleccionar_pago", pk=pago.pk)
        form = ComprobanteForm(instance=pago)
        return render(request, self.template_name, {"pago": pago, "form": form, "configuracion": ConfiguracionSitio.get_solo()})

    @transaction.atomic
    def post(self, request, pk):
        pago = self.get_pago(request, pk)
        if pago.estado == Pago.Estado.PAGADO or pago.huella_cobro or pago.mercadopago_payment_id:
            return HttpResponse("El pago está confirmado o tiene un cobro en curso.", status=409)
        form = ComprobanteForm(request.POST, request.FILES, instance=pago)
        if form.is_valid():
            comprobante = form.save(commit=False)
            comprobante.metodo_pago = Pago.MetodoPago.TRANSFERENCIA
            comprobante.save()
            messages.success(
                request,
                "Recibimos tu comprobante. Tu pago está pendiente de confirmación — dile tu RUT a tu coach "
                "por si necesita ubicarlo.",
            )
            return redirect("mi_cuenta")
        return render(request, self.template_name, {"pago": pago, "form": form, "configuracion": ConfiguracionSitio.get_solo()})


def _mercadopago_token():
    return settings.MERCADOPAGO_ACCESS_TOKEN


def _mercadopago_public_key():
    return settings.MERCADOPAGO_PUBLIC_KEY


def _confirmar_pago_mercadopago(payment_id):
    sdk = mercadopago.SDK(_mercadopago_token())
    try:
        info = sdk.payment().get(payment_id, RequestOptions(connection_timeout=10.0, max_retries=0))["response"]
    except Exception:
        return False
    if not isinstance(info, dict):
        return False
    referencia = str(info.get("external_reference", ""))
    if referencia.startswith("tienda-"):
        identificador = referencia[len("tienda-"):]
        objeto = CompraTienda.objects.filter(pk=identificador).first() if identificador.isdigit() else None
    else:
        objeto = Pago.objects.filter(pk=referencia).first() if referencia.isdigit() else None
    if not objeto:
        return False
    try:
        confirmar_info(objeto, payment_id, info)
    except (ConflictoCobro, ErrorConciliacion):
        return False
    return True


class PagoMercadoPagoView(LoginRequiredMixin, PagoAccessMixin, View):
    """Renders the embedded card form (Mercado Pago CardForm / Checkout API)."""

    login_url = reverse_lazy("login")
    template_name = "socios/pago_mercadopago.html"

    def get(self, request, pk):
        pago = self.get_pago(request, pk)
        if pago.estado in (Pago.Estado.REEMBOLSADO, Pago.Estado.REVISION):
            return redirect("seleccionar_pago", pk=pago.pk)
        public_key = _mercadopago_public_key()
        if not (public_key and _mercadopago_token()):
            messages.warning(request, "El pago con débito o crédito todavía no está disponible. Elige efectivo o transferencia.")
            return redirect("seleccionar_pago", pk=pago.pk)
        return render(request, self.template_name, {
            "mercadopago_public_key": public_key, "mp_monto": pago.monto,
            "mp_detalle": pago.membresia.plan.nombre, "mp_email": pago.membresia.usuario.email,
            "mp_procesar_url": reverse("pago_mercadopago_procesar", args=[pago.pk]), "mp_exito_url": reverse("mi_cuenta"),
        })


class PagoMercadoPagoProcesarView(LoginRequiredMixin, PagoAccessMixin, View):
    """Receives the tokenized card data from the CardForm and creates the actual payment."""

    login_url = reverse_lazy("login")

    def post(self, request, pk):
        pago = self.get_pago(request, pk)
        token = _mercadopago_token()
        if not token:
            return JsonResponse({"error": "Mercado Pago no está configurado."}, status=400)

        try:
            body = json.loads(request.body)
        except ValueError:
            return JsonResponse({"error": "Solicitud inválida."}, status=400)

        if not isinstance(body, dict):
            return JsonResponse({"error": "Solicitud inválida."}, status=400)
        card_token = body.get("token")
        if not card_token:
            return JsonResponse({"error": "Faltan datos de la tarjeta."}, status=400)

        try:
            cuotas = int(body.get("installments") or 1)
        except (ValueError, TypeError):
            return JsonResponse({"error": "Cuotas inválidas."}, status=400)
        if cuotas < 1 or cuotas > 48:
            return JsonResponse({"error": "Cuotas inválidas."}, status=400)

        payment_data = {
            "transaction_amount": float(pago.monto),
            "token": card_token,
            "description": f"Plan {pago.membresia.plan.nombre} - {pago.periodo}",
            "installments": cuotas,
            "payment_method_id": body.get("payment_method_id"),
            "issuer_id": body.get("issuer_id"),
            "payer": body.get("payer") or {},
            "external_reference": str(pago.pk),
        }
        if request.is_secure():
            payment_data["notification_url"] = request.build_absolute_uri(reverse("mercadopago_webhook"))
        sdk = mercadopago.SDK(token)
        try:
            info = cobrar(pago, payment_data, sdk)
        except ConflictoCobro as error:
            return JsonResponse({"error": str(error)}, status=409)
        except Exception:
            evento("cobro_membresia", resultado="respuesta_incierta")
            return JsonResponse({"error": "No pudimos conectar con Mercado Pago. Intenta nuevamente."}, status=502)

        estado_mp = info.get("status")
        if not estado_mp:
            return JsonResponse({"error": "No se pudo aceptar el pago. Revisa los datos o consulta con administración."}, status=400)

        return JsonResponse({"status": estado_mp, "status_detail": info.get("status_detail", "")})


class MercadoPagoRetornoView(LoginRequiredMixin, PagoAccessMixin, View):
    login_url = reverse_lazy("login")

    def get(self, request, pk):
        pago = self.get_pago(request, pk)
        payment_id = pago.mercadopago_payment_id
        if payment_id and _mercadopago_token():
            _confirmar_pago_mercadopago(payment_id)
            pago.refresh_from_db()

        if pago.estado == Pago.Estado.PAGADO:
            messages.success(request, "¡Tu pago fue registrado correctamente!")
        else:
            messages.info(request, "Tu pago está siendo procesado. Te avisaremos cuando se confirme.")
        return redirect("mi_cuenta")


@method_decorator(csrf_exempt, name="dispatch")
class MercadoPagoWebhookView(View):
    def post(self, request):
        if not settings.MERCADOPAGO_WEBHOOK_SECRET:
            return HttpResponse(status=503)
        payment_id = request.GET.get("data.id")
        if not firma_webhook_valida(request, payment_id):
            evento("webhook", resultado="firma_invalida")
            return HttpResponse(status=403)
        try:
            body = json.loads(request.body or b"{}")
        except (ValueError, UnicodeDecodeError):
            return HttpResponse(status=400)
        if not isinstance(body, dict):
            return HttpResponse(status=400)
        data = body.get("data") or {}
        if not isinstance(data, dict):
            return HttpResponse(status=400)
        if data.get("id") is not None and str(data["id"]).lower() != str(payment_id).lower():
            return HttpResponse(status=400)
        topic = request.GET.get("type") or request.GET.get("topic") or body.get("type")
        if topic == "payment" and payment_id and _mercadopago_token():
            if not _confirmar_pago_mercadopago(payment_id):
                return HttpResponse(status=503)
        return HttpResponse(status=200)

    def get(self, request):
        return HttpResponse(status=405)


_socio_puede_acceder = socio_puede_acceder


class MembresiaActivaRequiredMixin(LoginRequiredMixin):
    """Blocks socios who haven't completed their first payment yet. Admins are exempt."""

    login_url = reverse_lazy("login")

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            es_admin = _es_admin(request.user)
            if not es_admin:
                request.estado_acceso_socio = estado_acceso(request.user)
                if not request.estado_acceso_socio.permitido:
                    messages.warning(request, request.estado_acceso_socio.mensaje)
                    return redirect("mi_cuenta")
        return super().dispatch(request, *args, **kwargs)


class ProtectedDeleteMixin:
    """Shows a friendly message instead of a 500 when the object is referenced elsewhere."""

    protected_message = "No se puede eliminar porque tiene registros asociados. Desactívalo en su lugar."

    def form_valid(self, form):
        try:
            response = super().form_valid(form)
        except ProtectedError:
            messages.error(self.request, self.protected_message)
            return redirect(self.get_success_url())
        messages.success(self.request, "Eliminado correctamente.")
        return response


class BaseDeleteView(ProtectedDeleteMixin, AdminRequiredMixin, DeleteView):
    """DeleteView with a shared confirmation template; subclasses set `model` and `list_url_name`."""

    template_name = "socios/confirm_delete.html"
    list_url_name = None

    def get_success_url(self):
        return reverse(self.list_url_name)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["cancel_url"] = self.get_success_url()
        return context


def _consejo_del_dia(tipo):
    consejos = list(Consejo.objects.filter(tipo=tipo, activo=True))
    if not consejos:
        return None
    indice = timezone.localdate().toordinal() % len(consejos)
    return consejos[indice]


class DashboardView(AdminRequiredMixin, TemplateView):
    permite_coach = True
    template_name = "socios/dashboard.html"

    DIAS_CONTROL = 30

    def _evaluaciones(self, hoy):
        """Socios activos sin evaluación y con el control vencido (última medición hace más de 30 días)."""
        ultima = {}
        for socio_id, fecha in EvaluacionFisica.objects.values_list("usuario_id", "fecha").order_by("fecha"):
            ultima[socio_id] = fecha
        sin_eval, vencidos = [], []
        for socio in Usuario.objects.filter(rol=Usuario.Rol.SOCIO, activo=True).order_by("nombre", "apellido"):
            fecha = ultima.get(socio.pk)
            if fecha is None:
                sin_eval.append(socio)
            elif (hoy - fecha).days > self.DIAS_CONTROL:
                vencidos.append({"socio": socio, "dias": (hoy - fecha).days})
        vencidos.sort(key=lambda v: -v["dias"])
        return {
            "sin_evaluacion": sin_eval, "controles_vencidos": vencidos, "dias_control": self.DIAS_CONTROL,
            "evaluaciones_mes": EvaluacionFisica.objects.filter(fecha__year=hoy.year, fecha__month=hoy.month).count(),
        }

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        hoy = timezone.localdate()
        periodo_actual = hoy.strftime("%Y-%m")
        en_7_dias = hoy + timedelta(days=7)
        context.update(self._evaluaciones(hoy))
        if not _es_admin(self.request.user):
            # Coach: el mismo inicio, sin ingresos ni pagos.
            context.update({
                "ver_finanzas": False,
                "socios_nuevos_mes": Usuario.objects.filter(
                    rol=Usuario.Rol.SOCIO, fecha_registro__year=hoy.year, fecha_registro__month=hoy.month
                ).count(),
                "socios_activos": Usuario.objects.filter(rol=Usuario.Rol.SOCIO, activo=True).count(),
                "total_socios": Usuario.objects.filter(rol=Usuario.Rol.SOCIO).count(),
                "membresias_por_vencer": Membresia.objects.filter(
                    estado=Membresia.Estado.ACTIVA, fecha_fin__gte=hoy, fecha_fin__lte=en_7_dias
                ).select_related("usuario", "plan").order_by("fecha_fin"),
            })
            return context
        context["ver_finanzas"] = True
        context["asistencia_hoy"] = Asistencia.objects.filter(fecha=hoy).count()
        context["actividad_reciente"] = EventoAuditoria.objects.select_related("actor")[:6]

        ingresos_mes = (
            Pago.objects.filter(estado=Pago.Estado.PAGADO, periodo=periodo_actual).aggregate(total=Sum("monto"))[
                "total"
            ]
            or 0
        )

        periodos = _ultimos_periodos(hoy)
        ingresos_por_periodo = {
            row["periodo"]: row["total"]
            for row in Pago.objects.filter(
                estado=Pago.Estado.PAGADO, periodo__in=[f"{y:04d}-{m:02d}" for y, m in periodos]
            )
            .values("periodo")
            .annotate(total=Sum("monto"))
        }
        chart_data = [float(ingresos_por_periodo.get(f"{y:04d}-{m:02d}", 0)) for y, m in periodos]
        maximo = max(chart_data) or 1
        barras_ingresos = [
            {"mes": MESES_ABBR[m - 1], "total": total, "alto": max(round(total / maximo * 100), 2), "actual": i == len(periodos) - 1}
            for i, ((y, m), total) in enumerate(zip(periodos, chart_data))
        ]
        mes_anterior = chart_data[-2] if len(chart_data) > 1 else 0
        variacion_ingresos = round((chart_data[-1] - mes_anterior) / mes_anterior * 100) if mes_anterior else None

        context.update(
            {
                "barras_ingresos": barras_ingresos,
                "variacion_ingresos": variacion_ingresos,
                "socios_nuevos_mes": Usuario.objects.filter(
                    rol=Usuario.Rol.SOCIO, fecha_registro__year=hoy.year, fecha_registro__month=hoy.month
                ).count(),
                "socios_activos": Usuario.objects.filter(rol=Usuario.Rol.SOCIO, activo=True).count(),
                "total_socios": Usuario.objects.filter(rol=Usuario.Rol.SOCIO).count(),
                "ingresos_mes": ingresos_mes,
                "pagos_atrasados": Pago.objects.filter(estado=Pago.Estado.ATRASADO).count(),
                "pagos_pendientes": Pago.objects.filter(estado=Pago.Estado.PENDIENTE).count(),
                "membresias_por_vencer": Membresia.objects.filter(
                    estado=Membresia.Estado.ACTIVA, fecha_fin__gte=hoy, fecha_fin__lte=en_7_dias
                ).select_related("usuario", "plan").order_by("fecha_fin"),
                "planes_activos": Plan.objects.filter(activo=True).count(),
                "ultimos_pagos": Pago.objects.select_related("membresia__usuario").order_by("-id")[:8],
                "comprobantes_por_revisar": Pago.objects.filter(estado=Pago.Estado.PENDIENTE)
                .exclude(comprobante="")
                .select_related("membresia__usuario")
                .order_by("-id"),
                "pedidos_pendientes": CompraTienda.objects.filter(
                    estado__in=[CompraTienda.Estado.PAGADA, CompraTienda.Estado.PAGA_AL_RETIRAR]
                ).count(),
                "contrataciones_pendientes": ContratacionServicio.objects.filter(
                    estado=ContratacionServicio.Estado.SOLICITADO
                ).count(),
            }
        )
        return context


# ---------- Socios ----------

class SocioListView(AdminRequiredMixin, ListView):
    permite_coach = True
    model = Usuario
    template_name = "socios/socio_list.html"
    context_object_name = "socios"
    paginate_by = 20

    def get_queryset(self):
        qs = socios_del_operador(self.request.user).order_by("nombre", "apellido")
        q = self.request.GET.get("q")
        if q:
            qs = qs.filter(
                Q(rut__icontains=q) | Q(codigo_socio__icontains=q) | Q(nombre__icontains=q) | Q(apellido__icontains=q)
            )
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["q"] = self.request.GET.get("q", "")
        return context


class SocioDetailView(AdminRequiredMixin, DetailView):
    permite_coach = True
    model = Usuario

    def get_queryset(self):
        qs = super().get_queryset()
        return qs.filter(pk__in=socios_del_operador(self.request.user))
    template_name = "socios/socio_detail.html"
    context_object_name = "socio"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["membresias"] = self.object.membresias.select_related("plan").order_by("-fecha_inicio")
        context["pagos"] = Pago.objects.filter(membresia__usuario=self.object).select_related("membresia")
        context["rutinas"] = self.object.rutinas.prefetch_related("items__ejercicio")
        context["ultima_evaluacion"] = EvaluacionFisica.objects.filter(usuario=self.object).first() if _es_coach(self.request.user) else None
        context["anamnesis"] = Anamnesis.objects.filter(socio=self.object).first() if _es_coach(self.request.user) else None
        context["asistencias"] = self.object.asistencias.all()[:20]
        return context


class SocioCreateView(AdminRequiredMixin, CreateView):
    model = Usuario
    form_class = SocioCreateForm
    template_name = "socios/socio_form.html"

    def form_valid(self, form):
        form.instance.rol = Usuario.Rol.SOCIO
        messages.success(self.request, "Socio creado correctamente.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse_lazy("socio_detail", args=[self.object.pk])


class SocioUpdateView(AdminRequiredMixin, UpdateView):
    model = Usuario

    def get_queryset(self):
        qs = super().get_queryset()
        return qs.filter(pk__in=socios_del_operador(self.request.user))
    form_class = SocioForm
    template_name = "socios/socio_form.html"

    def form_valid(self, form):
        messages.success(self.request, "Socio actualizado correctamente.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse_lazy("socio_detail", args=[self.object.pk])


# ---------- Planes ----------

class PlanListView(AdminRequiredMixin, ListView):
    model = Plan
    template_name = "socios/plan_list.html"
    context_object_name = "planes"


class PlanCreateView(AdminRequiredMixin, CreateView):
    model = Plan
    form_class = PlanForm
    template_name = "socios/plan_form.html"
    success_url = reverse_lazy("plan_list")

    def form_valid(self, form):
        messages.success(self.request, "Plan creado correctamente.")
        return super().form_valid(form)


class PlanUpdateView(AdminRequiredMixin, UpdateView):
    model = Plan
    form_class = PlanForm
    template_name = "socios/plan_form.html"
    success_url = reverse_lazy("plan_list")

    def form_valid(self, form):
        messages.success(self.request, "Plan actualizado correctamente.")
        return super().form_valid(form)


class PlanDeleteView(AdminRequiredMixin, DeleteView):
    model = Plan
    template_name = "socios/plan_confirm_delete.html"
    success_url = reverse_lazy("plan_list")

    def form_valid(self, form):
        try:
            response = super().form_valid(form)
        except ProtectedError:
            messages.error(
                self.request,
                "No se puede eliminar este plan porque tiene membresías asociadas. Desactívalo en su lugar.",
            )
            return redirect("plan_update", pk=self.object.pk)
        messages.success(self.request, "Plan eliminado.")
        return response


# ---------- Membresias ----------

class MembresiaCreateView(AdminRequiredMixin, CreateView):
    model = Membresia
    form_class = MembresiaForm
    template_name = "socios/membresia_form.html"

    def get_initial(self):
        initial = super().get_initial()
        socio_id = self.request.GET.get("socio")
        if socio_id:
            initial["usuario"] = socio_id
            initial["fecha_inicio"] = timezone.localdate()
        return initial

    def form_valid(self, form):
        messages.success(self.request, "Membresía asignada correctamente.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse_lazy("socio_detail", args=[self.object.usuario_id])


class MembresiaUpdateView(AdminRequiredMixin, UpdateView):
    model = Membresia
    form_class = MembresiaForm
    template_name = "socios/membresia_form.html"

    def form_valid(self, form):
        messages.success(self.request, "Membresía actualizada correctamente.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse_lazy("socio_detail", args=[self.object.usuario_id])


# ---------- Pagos ----------

class PagoListView(AdminRequiredMixin, ListView):
    model = Pago
    template_name = "socios/pago_list.html"
    context_object_name = "pagos"
    paginate_by = 25

    def get_queryset(self):
        qs = Pago.objects.select_related("membresia__usuario", "membresia__plan").order_by("-fecha_vencimiento")
        estado = self.request.GET.get("estado")
        if estado:
            qs = qs.filter(estado=estado)
        q = self.request.GET.get("q")
        if q:
            qs = qs.filter(
                Q(membresia__usuario__rut__icontains=q)
                | Q(membresia__usuario__codigo_socio__icontains=q)
                | Q(membresia__usuario__nombre__icontains=q)
                | Q(membresia__usuario__apellido__icontains=q)
            )
        if self.request.GET.get("con_comprobante"):
            qs = qs.exclude(comprobante="")
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["estado"] = self.request.GET.get("estado", "")
        context["q"] = self.request.GET.get("q", "")
        context["con_comprobante"] = self.request.GET.get("con_comprobante", "")
        context["estados"] = Pago.Estado.choices
        return context


class PagoCreateView(AdminRequiredMixin, CreateView):
    model = Pago
    form_class = PagoForm
    template_name = "socios/pago_form.html"
    success_url = reverse_lazy("pago_list")

    def get_initial(self):
        initial = super().get_initial()
        membresia_id = self.request.GET.get("membresia")
        if membresia_id:
            initial["membresia"] = membresia_id
        return initial

    def form_valid(self, form):
        messages.success(self.request, "Pago registrado correctamente.")
        return super().form_valid(form)


@method_decorator(transaction.atomic, name="dispatch")
class PagoUpdateView(AdminRequiredMixin, UpdateView):
    model = Pago
    form_class = PagoForm
    template_name = "socios/pago_form.html"
    success_url = reverse_lazy("pago_list")

    def get_queryset(self):
        pagos = super().get_queryset()
        return pagos.select_for_update() if self.request.method == "POST" else pagos

    def form_valid(self, form):
        messages.success(self.request, "Pago actualizado correctamente.")
        return super().form_valid(form)


class PagoMarcarPagadoView(AdminRequiredMixin, View):
    @transaction.atomic
    def post(self, request, pk):
        pago = get_object_or_404(Pago.objects.select_for_update(), pk=pk)
        if pago.huella_cobro or pago.mercadopago_payment_id:
            return HttpResponse("Hay un cobro en línea registrado. Revisa su confirmación.", status=409)
        if pago.estado == Pago.Estado.PAGADO:
            return redirect("pago_list")
        pago.fecha_pago = timezone.localdate()
        pago.estado = Pago.Estado.PAGADO
        pago.save()
        messages.success(request, f"Pago de {pago.membresia.usuario} marcado como pagado.")
        next_url = request.POST.get("next")
        if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
            return redirect(next_url)
        return redirect("pago_list")


class PagosPendientesListView(AdminRequiredMixin, ListView):
    """Inbox of transfer payments with an uploaded comprobante still awaiting review."""

    model = Pago
    template_name = "socios/pagos_pendientes.html"
    context_object_name = "pagos"

    def get_queryset(self):
        return (
            Pago.objects.exclude(comprobante="")
            .filter(estado__in=[Pago.Estado.PENDIENTE, Pago.Estado.ATRASADO, Pago.Estado.RECHAZADO],
                    huella_cobro="", mercadopago_payment_id="")
            .select_related("membresia__usuario", "membresia__plan")
            .order_by("fecha_vencimiento")
        )


class PagoRechazarComprobanteView(AdminRequiredMixin, View):
    @transaction.atomic
    def post(self, request, pk):
        pago = get_object_or_404(Pago.objects.select_for_update(), pk=pk)
        if pago.estado == Pago.Estado.PAGADO or pago.huella_cobro or pago.mercadopago_payment_id:
            return HttpResponse("El pago está confirmado o tiene un cobro en curso.", status=409)
        pago.comprobante = None
        pago.estado = Pago.Estado.RECHAZADO
        pago.metodo_pago = ""
        pago.save()
        messages.info(request, f"Comprobante de {pago.membresia.usuario} rechazado. El socio deberá subir uno nuevo.")
        next_url = request.POST.get("next")
        if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
            return redirect(next_url)
        return redirect("pagos_pendientes")


# ---------- Mi cuenta (socio) ----------

def _recomendaciones_para_socio(socio):
    """La última consulta con recomendaciones visibles de cada profesional que atiende al socio."""
    vistas, resultado = set(), []
    for nota in NotaProfesional.objects.filter(socio=socio, recomendaciones_visibles=True).exclude(recomendaciones="").select_related("profesional"):
        if nota.profesional_id in vistas:
            continue
        vistas.add(nota.profesional_id)
        resultado.append(nota)
    return resultado


class MiPlanNutricionalView(LoginRequiredMixin, TemplateView):
    """El socio ve su plan nutricional vigente: porciones por comida, ejemplo de menú y recomendaciones."""

    template_name = "socios/mi_plan_nutricional.html"
    login_url = reverse_lazy("login")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        plan = PlanNutricional.objects.filter(socio=self.request.user).select_related("profesional").first()
        context["plan"] = plan
        if plan:
            context["comidas"] = plan.por_comida()
            context["totales"] = plan.totales()
        return context


class MiCuentaView(LoginRequiredMixin, TemplateView):
    template_name = "socios/mi_cuenta.html"
    login_url = reverse_lazy("login")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        usuario = self.request.user
        hoy = timezone.localdate()

        request_estado = estado_acceso(usuario)
        self.request.estado_acceso_socio = request_estado
        membresia = request_estado.membresia
        progreso = None
        dias_restantes = None
        if membresia:
            dias_restantes = (membresia.fecha_fin - hoy).days
            total_dias = (membresia.fecha_fin - membresia.fecha_inicio).days
            if total_dias > 0:
                transcurridos = (hoy - membresia.fecha_inicio).days
                progreso = max(0, min(100, round(transcurridos / total_dias * 100)))

        pagos = Pago.objects.filter(membresia__usuario=usuario).select_related("membresia").order_by("-fecha_vencimiento")
        proximo_pago = pagos.filter(estado__in=[Pago.Estado.PENDIENTE, Pago.Estado.ATRASADO, Pago.Estado.RECHAZADO]).order_by("fecha_vencimiento").first()

        rutina_activa = usuario.rutinas.filter(activa=True).order_by("-fecha_asignacion").first()

        dias_en_mes = calendar.monthrange(hoy.year, hoy.month)[1]
        sesiones_mes = SesionEntrenamiento.objects.filter(
            usuario=usuario, fecha_fin__isnull=False,
            fecha_inicio__year=hoy.year, fecha_inicio__month=hoy.month,
        )
        dias_entrenados = {timezone.localtime(s.fecha_inicio).day for s in sesiones_mes}
        calendario_mes = [
            {"dia": d, "entrenado": d in dias_entrenados, "es_hoy": d == hoy.day, "es_futuro": d > hoy.day}
            for d in range(1, dias_en_mes + 1)
        ]
        ultimo_entrenamiento = SesionEntrenamiento.objects.filter(
            usuario=usuario, fecha_fin__isnull=False
        ).order_by("-fecha_inicio").first()

        context.update(
            {
                "membresia": membresia,
                "dias_restantes": dias_restantes,
                "progreso": progreso,
                "pagos": pagos,
                "proximo_pago": proximo_pago,
                "rutinas_count": usuario.rutinas.filter(activa=True).count(),
                "proximas_citas": usuario.citas.filter(fecha__gte=hoy).exclude(estado=Cita.Estado.CANCELADA).select_related("profesional")[:3],
                "objetivo_mensual": usuario.objetivo_mensual,
                "asistencias_mes": usuario.asistencias.filter(fecha__year=hoy.year, fecha__month=hoy.month).count(),
                "rutina_activa": rutina_activa,
                "consejo_motivacion": _consejo_del_dia(Consejo.Tipo.MOTIVACION),
                "consejo_sabias_que": _consejo_del_dia(Consejo.Tipo.SABIAS_QUE),
                "puede_acceder": _socio_puede_acceder(usuario),
                "dias_entrenados_mes": len(dias_entrenados),
                "calendario_mes": calendario_mes,
                "ultimo_entrenamiento": ultimo_entrenamiento,
                "recomendaciones_profesionales": _recomendaciones_para_socio(usuario),
                "plan_nutricional": PlanNutricional.objects.filter(socio=usuario).select_related("profesional").first(),
            }
        )
        return context


# ---------- Rutinas ----------

class EjercicioListView(AdminRequiredMixin, ListView):
    permite_coach = True
    model = Ejercicio
    template_name = "socios/ejercicio_list.html"
    context_object_name = "ejercicios"


class EjercicioCreateView(AdminRequiredMixin, CreateView):
    permite_coach = True
    model = Ejercicio
    form_class = EjercicioForm
    template_name = "socios/ejercicio_form.html"
    success_url = reverse_lazy("ejercicio_list")

    def form_valid(self, form):
        messages.success(self.request, "Ejercicio creado correctamente.")
        return super().form_valid(form)


class EjercicioUpdateView(AdminRequiredMixin, UpdateView):
    permite_coach = True
    model = Ejercicio
    form_class = EjercicioForm
    template_name = "socios/ejercicio_form.html"
    success_url = reverse_lazy("ejercicio_list")

    def form_valid(self, form):
        messages.success(self.request, "Ejercicio actualizado correctamente.")
        return super().form_valid(form)


class EjercicioDeleteView(BaseDeleteView):
    permite_coach = True
    model = Ejercicio
    list_url_name = "ejercicio_list"


class RutinaCreateView(AdminRequiredMixin, View):
    permite_coach = True
    template_name = "socios/rutina_form.html"

    def get(self, request):
        initial = {}
        socio_id = request.GET.get("socio")
        if socio_id:
            initial["usuario"] = socio_id
        form = RutinaForm(initial=initial, operador=request.user)
        formset = RutinaEjercicioFormSet()
        return render(request, self.template_name, {"form": form, "formset": formset, "grupo_choices": Ejercicio.GrupoMuscular.choices})

    def post(self, request):
        form = RutinaForm(request.POST, operador=request.user)
        formset = RutinaEjercicioFormSet(request.POST)
        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                rutina = form.save()
                formset.instance = rutina
                formset.save()
            messages.success(request, "Rutina asignada correctamente.")
            return redirect("socio_detail", pk=rutina.usuario_id)
        return render(request, self.template_name, {"form": form, "formset": formset, "grupo_choices": Ejercicio.GrupoMuscular.choices})


class RutinaUpdateView(AdminRequiredMixin, View):
    permite_coach = True
    template_name = "socios/rutina_form.html"

    def get(self, request, pk):
        rutina = get_object_or_404(Rutina, pk=pk, usuario__in=socios_del_operador(request.user))
        form = RutinaForm(instance=rutina, operador=request.user)
        formset = RutinaEjercicioFormSet(instance=rutina)
        return render(request, self.template_name, {"form": form, "formset": formset, "object": rutina, "grupo_choices": Ejercicio.GrupoMuscular.choices})

    def post(self, request, pk):
        rutina = get_object_or_404(Rutina, pk=pk, usuario__in=socios_del_operador(request.user))
        form = RutinaForm(request.POST, instance=rutina, operador=request.user)
        formset = RutinaEjercicioFormSet(request.POST, instance=rutina)
        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                form.save()
                formset.save()
            messages.success(request, "Rutina actualizada correctamente.")
            return redirect("socio_detail", pk=rutina.usuario_id)
        return render(request, self.template_name, {"form": form, "formset": formset, "object": rutina, "grupo_choices": Ejercicio.GrupoMuscular.choices})


class RutinaDeleteView(BaseDeleteView):
    def get_queryset(self):
        return super().get_queryset().filter(usuario__in=socios_del_operador(self.request.user))

    permite_coach = True
    model = Rutina
    list_url_name = "socio_list"

    def get_success_url(self):
        return reverse("socio_detail", args=[self.object.usuario_id])


class MisRutinasView(MembresiaActivaRequiredMixin, TemplateView):
    template_name = "socios/mis_rutinas.html"
    login_url = reverse_lazy("login")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        rutinas = list(
            Rutina.objects.filter(usuario=self.request.user, activa=True).prefetch_related("items__ejercicio")
        )

        for rutina in rutinas:
            items = list(rutina.items.all())
            items_por_grupo = {}
            for item in items:
                items_por_grupo.setdefault(item.ejercicio.grupo_muscular, []).append(item)
            rutina.zonas = [
                {"valor": value, "label": label, "items": sorted(items_por_grupo[value], key=lambda i: i.orden)}
                for value, label in Ejercicio.GrupoMuscular.choices
                if value in items_por_grupo
            ]
            rutina.grupos_trabajados = set(items_por_grupo.keys())
            rutina.total_ejercicios = len(items)

        context.update(
            {
                "rutinas": rutinas,
                "grupo_choices": Ejercicio.GrupoMuscular.choices,
                "entrenamiento_en_progreso": SesionEntrenamiento.objects.filter(
                    usuario=self.request.user, fecha_fin__isnull=True
                ).first(),
                "ultimos_entrenamientos": SesionEntrenamiento.objects.filter(
                    usuario=self.request.user, fecha_fin__isnull=False
                ).order_by("-fecha_inicio")[:3],
            }
        )
        return context


class MiRutinaCreateView(MembresiaActivaRequiredMixin, View):
    template_name = "socios/mi_rutina_form.html"
    login_url = reverse_lazy("login")

    def get(self, request):
        form = SocioRutinaForm()
        formset = RutinaEjercicioFormSet()
        return render(request, self.template_name, {"form": form, "formset": formset, "grupo_choices": Ejercicio.GrupoMuscular.choices})

    def post(self, request):
        form = SocioRutinaForm(request.POST)
        formset = RutinaEjercicioFormSet(request.POST)
        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                rutina = form.save(commit=False)
                rutina.usuario = request.user
                rutina.creada_por_socio = True
                rutina.save()
                formset.instance = rutina
                formset.save()
            messages.success(request, "Rutina creada correctamente.")
            return redirect(f"{reverse('mis_rutinas')}?rutina={rutina.pk}")
        return render(request, self.template_name, {"form": form, "formset": formset, "grupo_choices": Ejercicio.GrupoMuscular.choices})


class MiRutinaUpdateView(MembresiaActivaRequiredMixin, View):
    template_name = "socios/mi_rutina_form.html"
    login_url = reverse_lazy("login")

    def get_rutina(self, request, pk):
        return get_object_or_404(Rutina, pk=pk, usuario=request.user, creada_por_socio=True)

    def get(self, request, pk):
        rutina = self.get_rutina(request, pk)
        form = SocioRutinaForm(instance=rutina)
        formset = RutinaEjercicioFormSet(instance=rutina)
        return render(request, self.template_name, {"form": form, "formset": formset, "object": rutina, "grupo_choices": Ejercicio.GrupoMuscular.choices})

    def post(self, request, pk):
        rutina = self.get_rutina(request, pk)
        form = SocioRutinaForm(request.POST, instance=rutina)
        formset = RutinaEjercicioFormSet(request.POST, instance=rutina)
        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                form.save()
                formset.save()
            messages.success(request, "Rutina actualizada correctamente.")
            return redirect(f"{reverse('mis_rutinas')}?rutina={rutina.pk}")
        return render(request, self.template_name, {"form": form, "formset": formset, "object": rutina, "grupo_choices": Ejercicio.GrupoMuscular.choices})


class MiRutinaDeleteView(MembresiaActivaRequiredMixin, View):
    login_url = reverse_lazy("login")

    def post(self, request, pk):
        rutina = get_object_or_404(Rutina, pk=pk, usuario=request.user, creada_por_socio=True)
        rutina.delete()
        messages.success(request, "Rutina eliminada.")
        return redirect("mis_rutinas")


# ---------- Entrenamiento (registro de series estilo Hevy) ----------

def _agrupar_formset_por_ejercicio(formset, sesion=None):
    """Groups consecutive formset forms that share the same ejercicio (relies on the
    queryset being ordered by orden_ejercicio, so each exercise's sets stay together).
    When `sesion` is given, also attaches each group's best weight from the user's
    previous completed sessions ("kilos previos") and its configured rest time
    (from the routine's RutinaEjercicio, in the routine's own order) for a quick
    reference while training."""
    descansos_por_ejercicio = {}
    reps_objetivo_por_ejercicio = {}
    if sesion is not None and sesion.rutina_id:
        for ri in sesion.rutina.items.all():
            descansos_por_ejercicio[ri.ejercicio_id] = ri.descanso_segundos
            reps_objetivo_por_ejercicio[ri.ejercicio_id] = ri.repeticiones

    grupos = []
    ejercicio_actual_id = None
    for form in formset.forms:
        ejercicio = form.instance.ejercicio
        if ejercicio_actual_id != ejercicio.id:
            grupos.append({
                "ejercicio": ejercicio, "forms": [], "peso_anterior": None,
                "descanso_segundos": descansos_por_ejercicio.get(ejercicio.id, 60),
                "reps_objetivo": reps_objetivo_por_ejercicio.get(ejercicio.id, ""),
            })
            ejercicio_actual_id = ejercicio.id
        grupos[-1]["forms"].append(form)

    if sesion is not None:
        ejercicio_ids = [g["ejercicio"].id for g in grupos]
        anteriores = (
            SerieRegistrada.objects.filter(
                sesion__usuario=sesion.usuario, ejercicio_id__in=ejercicio_ids,
                completada=True, peso__gt=0,
            )
            .exclude(sesion=sesion)
            .order_by("ejercicio_id", "-sesion__fecha_inicio", "-peso")
        )
        mejor_por_ejercicio = {}
        for serie in anteriores:
            if serie.ejercicio_id not in mejor_por_ejercicio:
                mejor_por_ejercicio[serie.ejercicio_id] = serie
        for grupo in grupos:
            serie = mejor_por_ejercicio.get(grupo["ejercicio"].id)
            if serie:
                grupo["peso_anterior"] = serie
    return grupos


class IniciarEntrenamientoView(MembresiaActivaRequiredMixin, View):
    def get(self, request, pk):
        return self.post(request, pk)

    @transaction.atomic
    def post(self, request, pk):
        Usuario.objects.select_for_update().get(pk=request.user.pk)
        rutina = get_object_or_404(Rutina, pk=pk, usuario=request.user, activa=True)
        abierta = SesionEntrenamiento.objects.filter(usuario=request.user, fecha_fin__isnull=True).first()
        if abierta:
            return redirect("entrenamiento_activo", pk=abierta.pk)
        sesion = SesionEntrenamiento.objects.create(
            usuario=request.user, rutina=rutina, nombre_rutina=rutina.nombre
        )

        items = list(rutina.items.select_related("ejercicio").order_by("orden", "id"))
        ejercicio_ids = [item.ejercicio_id for item in items]

        # Precarga cada serie con el peso y las repeticiones de la última vez que el socio
        # la entrenó (misma serie, mismo ejercicio), para que el entrenamiento arranque
        # listo con esos datos en vez de en cero.
        anteriores = (
            SerieRegistrada.objects.filter(
                sesion__usuario=request.user, ejercicio_id__in=ejercicio_ids, completada=True,
            )
            .order_by("ejercicio_id", "numero_serie", "-sesion__fecha_inicio")
        )
        ultimo_por_ejercicio_serie = {}
        for serie in anteriores:
            clave = (serie.ejercicio_id, serie.numero_serie)
            if clave not in ultimo_por_ejercicio_serie:
                ultimo_por_ejercicio_serie[clave] = serie

        series_a_crear = []
        for orden, item in enumerate(items, start=1):
            for numero in range(1, item.series + 1):
                anterior = ultimo_por_ejercicio_serie.get((item.ejercicio_id, numero))
                if anterior:
                    peso_inicial = anterior.peso
                elif item.peso_objetivo is not None:
                    peso_inicial = item.peso_objetivo
                else:
                    peso_inicial = 0
                series_a_crear.append(
                    SerieRegistrada(
                        sesion=sesion, ejercicio=item.ejercicio, orden_ejercicio=orden, numero_serie=numero,
                        peso=peso_inicial,
                        repeticiones=anterior.repeticiones if anterior else (int(item.repeticiones.split("-")[0]) if item.repeticiones.split("-")[0].isdigit() else 0),
                    )
                )
        SerieRegistrada.objects.bulk_create(series_a_crear)
        return redirect("entrenamiento_activo", pk=sesion.pk)


class EntrenamientoActivoView(MembresiaActivaRequiredMixin, View):
    template_name = "socios/entrenamiento_activo.html"

    def get_sesion(self, request, pk):
        sesiones = SesionEntrenamiento.objects.all()
        if request.method == "POST":
            sesiones = sesiones.select_for_update()
        return get_object_or_404(sesiones, pk=pk, usuario=request.user, fecha_fin__isnull=True)

    def get(self, request, pk):
        sesion = self.get_sesion(request, pk)
        qs = sesion.series.select_related("ejercicio").order_by("orden_ejercicio", "numero_serie")
        formset = SerieRegistradaFormSet(queryset=qs)
        return render(
            request, self.template_name,
            {"sesion": sesion, "formset": formset, "grupos": _agrupar_formset_por_ejercicio(formset, sesion)},
        )

    @transaction.atomic
    def post(self, request, pk):
        sesion = self.get_sesion(request, pk)
        control = request.POST.get("control")
        if control in ("pausar", "reanudar"):
            ahora = timezone.now()
            if control == "pausar" and not sesion.pausada_desde:
                sesion.pausada_desde = ahora
            elif control == "reanudar" and sesion.pausada_desde:
                sesion.segundos_pausados += max(0, int((ahora - sesion.pausada_desde).total_seconds()))
                sesion.pausada_desde = None
            sesion.save(update_fields=["pausada_desde", "segundos_pausados"])
            return JsonResponse({"pausada": bool(sesion.pausada_desde), "segundos": int(sesion.duracion.total_seconds())})
        qs = sesion.series.select_related("ejercicio").order_by("orden_ejercicio", "numero_serie")
        formset = SerieRegistradaFormSet(request.POST, queryset=qs)
        if formset.is_valid():
            formset.save()
            if "finalizar" in request.POST:
                sesion.fecha_fin = timezone.now()
                sesion.save()
                messages.success(request, "¡Entrenamiento finalizado! Buen trabajo 💪")
                return redirect("detalle_entrenamiento", pk=sesion.pk)
            if request.POST.get("autosave"):
                return JsonResponse({"guardado": True})
            messages.success(request, "Progreso guardado.")
            return redirect("mis_rutinas")
        if request.POST.get("autosave"):
            return JsonResponse({"guardado": False, "errores": formset.errors}, status=400)
        return render(
            request, self.template_name,
            {"sesion": sesion, "formset": formset, "grupos": _agrupar_formset_por_ejercicio(formset, sesion)},
        )


class DescartarEntrenamientoView(MembresiaActivaRequiredMixin, View):
    def post(self, request, pk):
        sesion = get_object_or_404(SesionEntrenamiento, pk=pk, usuario=request.user, fecha_fin__isnull=True)
        sesion.delete()
        messages.info(request, "Entrenamiento descartado.")
        return redirect("mis_rutinas")


LIFTS_DESTACADOS = ("banca", "sentadilla", "muerto")


def _calcular_records(usuario):
    """Computes each exercise's best estimated 1RM (Epley formula) from completed sets."""
    series = SerieRegistrada.objects.filter(
        sesion__usuario=usuario, completada=True, peso__gt=0, repeticiones__gt=0
    ).select_related("ejercicio")
    mejores = {}
    for s in series:
        una_rm = round(float(s.peso) * (1 + s.repeticiones / 30))
        actual = mejores.get(s.ejercicio_id)
        if not actual or una_rm > actual["una_rm"]:
            mejores[s.ejercicio_id] = {
                "ejercicio": s.ejercicio, "peso": s.peso, "repeticiones": s.repeticiones,
                "una_rm": una_rm,
                "destacado": any(palabra in s.ejercicio.nombre.lower() for palabra in LIFTS_DESTACADOS),
            }
    return sorted(mejores.values(), key=lambda r: (not r["destacado"], -r["una_rm"]))


class HistorialEntrenamientosView(MembresiaActivaRequiredMixin, ListView):
    model = SesionEntrenamiento
    template_name = "socios/historial_entrenamientos.html"
    context_object_name = "sesiones"
    paginate_by = 20

    def get_queryset(self):
        return SesionEntrenamiento.objects.filter(
            usuario=self.request.user, fecha_fin__isnull=False
        ).annotate(
            completadas_calculadas=Count("series", filter=Q(series__completada=True)),
            volumen_calculado=Sum(F("series__peso") * F("series__repeticiones"),
                                 filter=Q(series__completada=True), output_field=DecimalField()),
        ).order_by("-fecha_inicio")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        evaluaciones, filas = _tabla_progreso(EvaluacionFisica.objects.filter(usuario=self.request.user))
        context["records"] = _calcular_records(self.request.user)
        sesiones = list(self.get_queryset()[:12])[::-1]
        mayor = max((s.volumen_calculado or 0 for s in sesiones), default=1) or 1
        context["volumen_historial"] = [{"fecha": s.fecha_inicio, "volumen": s.volumen_calculado or 0,
            "alto": max(2, round(float((s.volumen_calculado or 0) / mayor) * 100))} for s in sesiones]
        lunes = timezone.localdate() - timedelta(days=timezone.localdate().weekday())
        context["frecuencia_semanal"] = [{"fecha": lunes - timedelta(weeks=i), "sesiones":
            SesionEntrenamiento.objects.filter(usuario=self.request.user, fecha_fin__isnull=False,
                fecha_inicio__date__gte=lunes-timedelta(weeks=i), fecha_inicio__date__lt=lunes-timedelta(weeks=i-1)).count()} for i in reversed(range(4))]
        context["asistencias_mes"] = Asistencia.objects.filter(usuario=self.request.user,
            fecha__year=timezone.localdate().year, fecha__month=timezone.localdate().month).count()
        context.update({"evaluaciones": evaluaciones, "filas": filas, "resumen": _resumen_progreso(evaluaciones)})
        return context


class DetalleEntrenamientoView(MembresiaActivaRequiredMixin, DetailView):
    model = SesionEntrenamiento
    template_name = "socios/detalle_entrenamiento.html"
    context_object_name = "sesion"

    def get_queryset(self):
        return SesionEntrenamiento.objects.filter(usuario=self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        series = self.object.series.select_related("ejercicio").order_by("orden_ejercicio", "numero_serie")
        grupos = []
        ejercicio_actual_id = None
        for serie in series:
            if ejercicio_actual_id != serie.ejercicio_id:
                grupos.append({"ejercicio": serie.ejercicio, "series": []})
                ejercicio_actual_id = serie.ejercicio_id
            grupos[-1]["series"].append(serie)
        context["grupos"] = grupos
        return context


# ---------- Tienda ----------

class ProductoListView(AdminRequiredMixin, ListView):
    model = Producto
    template_name = "socios/producto_list.html"
    context_object_name = "productos"


class ProductoCreateView(AdminRequiredMixin, CreateView):
    model = Producto
    form_class = ProductoForm
    template_name = "socios/producto_form.html"
    success_url = reverse_lazy("producto_list")

    def form_valid(self, form):
        messages.success(self.request, "Producto creado correctamente.")
        return super().form_valid(form)


class ProductoUpdateView(AdminRequiredMixin, UpdateView):
    model = Producto
    form_class = ProductoForm
    template_name = "socios/producto_form.html"
    success_url = reverse_lazy("producto_list")

    def form_valid(self, form):
        messages.success(self.request, "Producto actualizado correctamente.")
        return super().form_valid(form)


class ProductoDeleteView(BaseDeleteView):
    model = Producto
    list_url_name = "producto_list"


class PedidoProductoListView(AdminRequiredMixin, ListView):
    """Compras de la tienda online; por defecto, las que faltan por entregar."""

    model = CompraTienda
    template_name = "socios/pedido_list.html"
    context_object_name = "compras"
    paginate_by = 25
    FILTROS = [("por_entregar", "Por entregar"), ("pendiente_pago", "Esperando pago"),
               ("entregada", "Entregadas"), ("cancelada", "Canceladas"), ("todas", "Todas")]

    def _filtro(self):
        filtro = self.request.GET.get("estado", "por_entregar")
        return filtro if filtro in dict(self.FILTROS) else "por_entregar"

    def get_queryset(self):
        qs = CompraTienda.objects.select_related("usuario").prefetch_related("items__producto")
        filtro = self._filtro()
        if filtro == "por_entregar":
            qs = qs.filter(estado__in=[CompraTienda.Estado.PAGADA, CompraTienda.Estado.PAGA_AL_RETIRAR],
                           monto_reembolsado=0).exclude(estado_pasarela__in=["refunded", "charged_back", "in_mediation"])
        elif filtro != "todas":
            qs = qs.filter(estado=filtro)
        return qs.order_by("-fecha")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({"filtro": self._filtro(), "filtros": self.FILTROS})
        return context


class PedidoProductoMarcarEntregadoView(AdminRequiredMixin, View):
    """Entrega una compra. Si se pagaba al retirar, al entregarla queda pagada."""

    @transaction.atomic
    def post(self, request, pk):
        compra = get_object_or_404(CompraTienda.objects.select_for_update(), pk=pk)
        if compra.por_entregar:
            if compra.estado == CompraTienda.Estado.PAGA_AL_RETIRAR:
                compra.fecha_pago = timezone.now()
            compra.estado = CompraTienda.Estado.ENTREGADA
            compra.save(update_fields=["estado", "fecha_pago"])
            compra.items.update(estado=PedidoProducto.Estado.ENTREGADO)
            messages.success(request, f"Compra #{compra.pk} entregada.")
        return redirect("pedido_list")


class CompraCancelarView(LoginRequiredMixin, View):
    """El socio o administrador cancela una compra sin pagar ni cobro en curso.
    El stock reservado vuelve a la tienda."""

    login_url = reverse_lazy("login")

    @transaction.atomic
    def post(self, request, pk):
        es_admin = _es_admin(request.user)
        filtros = {"pk": pk} if es_admin else {"pk": pk, "usuario": request.user}
        compra = get_object_or_404(CompraTienda.objects.select_for_update(), **filtros)
        if compra.estado == CompraTienda.Estado.PENDIENTE_PAGO and (compra.huella_cobro or compra.mercadopago_payment_id):
            messages.error(request, "Hay un cobro en curso. Espera su confirmación antes de cancelar.")
            return redirect("pedido_list" if es_admin else reverse("tienda") + "?tab=compras")
        if compra.estado == CompraTienda.Estado.PAGADA:
            messages.error(request, "Una compra pagada requiere gestionar la devolución antes de cancelarla.")
            return redirect("pedido_list")
        cancelables = [CompraTienda.Estado.PENDIENTE_PAGO, CompraTienda.Estado.PAGA_AL_RETIRAR]
        if compra.estado in cancelables:
            with transaction.atomic():
                compra.devolver_stock()
                compra.estado = CompraTienda.Estado.CANCELADA
                compra.save(update_fields=["estado"])
                compra.items.update(estado=PedidoProducto.Estado.CANCELADO)
            messages.success(request, f"Compra #{compra.pk} cancelada.")
        else:
            messages.error(request, "Esta compra ya no se puede cancelar.")
        return redirect("pedido_list" if es_admin else reverse("tienda") + "?tab=compras")


# ---------- Tienda online del socio ----------

CARRITO_SESION = "carrito"


def _carrito(request):
    """Lee el carrito de la sesión: lista de {producto, cantidad, subtotal}, total y unidades.
    Quita productos inactivos y ajusta las cantidades al stock disponible."""
    crudo = request.session.get(CARRITO_SESION, {})
    productos = Producto.objects.filter(pk__in=[int(k) for k in crudo if str(k).isdigit()], activo=True)
    lineas, limpio = [], {}
    for producto in productos:
        cantidad = min(int(crudo.get(str(producto.pk), 0)), producto.stock)
        if cantidad > 0:
            lineas.append({"producto": producto, "cantidad": cantidad, "subtotal": producto.precio * cantidad})
            limpio[str(producto.pk)] = cantidad
    if limpio != crudo:
        request.session[CARRITO_SESION] = limpio
    total = sum((linea["subtotal"] for linea in lineas), Decimal("0"))
    return lineas, total, sum(linea["cantidad"] for linea in lineas)


def _registrar_pago_compra(compra, payment_id, estado_mp):
    return registrar_resultado(compra, payment_id, estado_mp)


def _clp(monto):
    return f"{monto:,.0f}".replace(",", ".")


class TiendaView(LoginRequiredMixin, TemplateView):
    template_name = "socios/tienda.html"
    login_url = reverse_lazy("login")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        lineas, total, unidades = _carrito(self.request)
        context.update({
            "productos": Producto.objects.filter(activo=True),
            "en_carrito": {linea["producto"].pk: linea["cantidad"] for linea in lineas},
            "carrito_total": total, "carrito_unidades": unidades,
            "mis_compras": CompraTienda.objects.filter(usuario=self.request.user).prefetch_related("items__producto")[:10],
            "tab": "compras" if self.request.GET.get("tab") == "compras" else "productos",
        })
        return context


class CarritoActualizarView(LoginRequiredMixin, View):
    """Suma, resta o quita un producto del carrito. Responde JSON al fetch de la tienda."""

    login_url = reverse_lazy("login")

    def post(self, request, pk):
        producto = get_object_or_404(Producto, pk=pk, activo=True)
        carrito = request.session.get(CARRITO_SESION, {})
        actual = int(carrito.get(str(pk), 0))
        accion = request.POST.get("accion", "sumar")
        nueva = {"sumar": actual + 1, "restar": actual - 1, "quitar": 0}.get(accion, actual)
        nueva = max(0, min(nueva, producto.stock))
        if nueva:
            carrito[str(pk)] = nueva
        else:
            carrito.pop(str(pk), None)
        request.session[CARRITO_SESION] = carrito
        aviso = "No queda más stock de este producto." if accion == "sumar" and nueva == actual else ""
        if request.headers.get("Accept") == "application/json":
            _, total, unidades = _carrito(request)
            return JsonResponse({"cantidad": nueva, "unidades": unidades, "total": _clp(total), "aviso": aviso})
        if aviso:
            messages.warning(request, aviso)
        return redirect("carrito" if request.POST.get("volver") == "carrito" else "tienda")


class CarritoView(LoginRequiredMixin, View):
    """Resumen del carrito y elección del medio de pago."""

    login_url = reverse_lazy("login")
    template_name = "socios/carrito.html"

    def get(self, request):
        lineas, total, unidades = _carrito(request)
        return render(request, self.template_name, {
            "lineas": lineas, "total": total, "unidades": unidades,
            "mercadopago_disponible": bool(_mercadopago_public_key() and _mercadopago_token()),
        })

    def post(self, request):
        lineas, total, _ = _carrito(request)
        metodo = request.POST.get("metodo")
        if not lineas:
            messages.warning(request, "Tu carrito está vacío.")
            return redirect("tienda")
        if metodo not in CompraTienda.Metodo.values:
            messages.error(request, "Elige cómo quieres pagar.")
            return redirect("carrito")
        if metodo == CompraTienda.Metodo.MERCADO_PAGO and not (_mercadopago_public_key() and _mercadopago_token()):
            messages.error(request, "El pago con tarjeta no está disponible por ahora. Elige pagar al retirar.")
            return redirect("carrito")
        with transaction.atomic():
            compra = CompraTienda.objects.create(usuario=request.user, total=total, metodo=metodo)
            PedidoProducto.objects.bulk_create([
                PedidoProducto(usuario=request.user, compra=compra, producto=linea["producto"],
                               cantidad=linea["cantidad"], precio_unitario=linea["producto"].precio)
                for linea in lineas
            ])
            if metodo == CompraTienda.Metodo.AL_RETIRAR:
                if not compra.descontar_stock():
                    transaction.set_rollback(True)
                    messages.error(request, "Uno de los productos se quedó sin stock. Revisa tu carrito.")
                    return redirect("carrito")
                compra.estado = CompraTienda.Estado.PAGA_AL_RETIRAR
                compra.save(update_fields=["estado"])
        request.session[CARRITO_SESION] = {}
        if metodo == CompraTienda.Metodo.AL_RETIRAR:
            messages.success(request, f"¡Listo! Tu compra #{compra.pk} quedó reservada. Pagas y retiras en recepción.")
            return redirect(reverse("tienda") + "?tab=compras")
        return redirect("compra_pagar", pk=compra.pk)


class CompraPagarView(LoginRequiredMixin, View):
    """Formulario de tarjeta (Mercado Pago) para una compra de la tienda."""

    login_url = reverse_lazy("login")

    def get(self, request, pk):
        compra = get_object_or_404(CompraTienda, pk=pk, usuario=request.user, estado=CompraTienda.Estado.PENDIENTE_PAGO)
        public_key = _mercadopago_public_key()
        if not (public_key and _mercadopago_token()):
            messages.warning(request, "El pago con tarjeta no está disponible por ahora.")
            return redirect(reverse("tienda") + "?tab=compras")
        detalle = ", ".join(f"{i.producto.nombre} ×{i.cantidad}" for i in compra.items.select_related("producto"))
        return render(request, "socios/pago_mercadopago.html", {
            "mercadopago_public_key": public_key, "mp_monto": compra.total,
            "mp_detalle": f"Compra #{compra.pk}: {detalle}", "mp_email": request.user.email,
            "mp_procesar_url": reverse("compra_pagar_procesar", args=[compra.pk]),
            "mp_exito_url": reverse("tienda") + "?tab=compras",
        })


class CompraPagarProcesarView(LoginRequiredMixin, View):
    """Recibe la tarjeta tokenizada y cobra la compra. Antes de cobrar revisa que aún haya stock."""

    login_url = reverse_lazy("login")

    def post(self, request, pk):
        compra = get_object_or_404(CompraTienda, pk=pk, usuario=request.user)
        token = _mercadopago_token()
        if not token:
            return JsonResponse({"error": "Mercado Pago no está configurado."}, status=400)
        try:
            body = json.loads(request.body)
        except ValueError:
            return JsonResponse({"error": "Solicitud inválida."}, status=400)
        if not isinstance(body, dict):
            return JsonResponse({"error": "Solicitud inválida."}, status=400)
        if not body.get("token"):
            return JsonResponse({"error": "Faltan datos de la tarjeta."}, status=400)

        try:
            cuotas = int(body.get("installments") or 1)
        except (ValueError, TypeError):
            return JsonResponse({"error": "Cuotas inválidas."}, status=400)
        if cuotas < 1 or cuotas > 48:
            return JsonResponse({"error": "Cuotas inválidas."}, status=400)

        payment_data = {
            "transaction_amount": float(compra.total),
            "token": body["token"],
            "description": f"Compra #{compra.pk} tienda",
            "installments": cuotas,
            "payment_method_id": body.get("payment_method_id"),
            "issuer_id": body.get("issuer_id"),
            "payer": body.get("payer") or {},
            "external_reference": f"tienda-{compra.pk}",
        }
        if request.is_secure():
            payment_data["notification_url"] = request.build_absolute_uri(reverse("mercadopago_webhook"))
        try:
            info = cobrar(compra, payment_data, mercadopago.SDK(token))
        except ConflictoCobro as error:
            return JsonResponse({"error": str(error)}, status=409)
        except Exception:
            evento("cobro_tienda", resultado="respuesta_incierta")
            return JsonResponse({"error": "No pudimos conectar con Mercado Pago. Intenta nuevamente."}, status=502)
        estado_mp = info.get("status")
        if not estado_mp:
            return JsonResponse({"error": "No se pudo aceptar el pago. Revisa los datos o consulta con administración."}, status=400)
        return JsonResponse({"status": estado_mp, "status_detail": info.get("status_detail", "")})


# ---------- Servicios adicionales ----------

class ServicioAdicionalListView(AdminRequiredMixin, ListView):
    model = ServicioAdicional
    template_name = "socios/servicio_list.html"
    context_object_name = "servicios"


class ServicioAdicionalCreateView(AdminRequiredMixin, CreateView):
    model = ServicioAdicional
    form_class = ServicioAdicionalForm
    template_name = "socios/servicio_form.html"
    success_url = reverse_lazy("servicio_list")

    def form_valid(self, form):
        messages.success(self.request, "Servicio creado correctamente.")
        return super().form_valid(form)


class ServicioAdicionalUpdateView(AdminRequiredMixin, UpdateView):
    model = ServicioAdicional
    form_class = ServicioAdicionalForm
    template_name = "socios/servicio_form.html"
    success_url = reverse_lazy("servicio_list")

    def form_valid(self, form):
        messages.success(self.request, "Servicio actualizado correctamente.")
        return super().form_valid(form)


class ServicioAdicionalDeleteView(BaseDeleteView):
    model = ServicioAdicional
    list_url_name = "servicio_list"


class ContratacionServicioListView(AdminRequiredMixin, ListView):
    model = ContratacionServicio
    template_name = "socios/contratacion_list.html"
    context_object_name = "contrataciones"
    paginate_by = 25

    def get_queryset(self):
        return ContratacionServicio.objects.select_related("usuario", "servicio", "profesional").order_by("-fecha_solicitud")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["profesionales"] = Usuario.objects.filter(
            rol__in=[Usuario.Rol.KINESIOLOGO, Usuario.Rol.NUTRICIONISTA], activo=True,
        ).order_by("nombre", "apellido")
        return context


class ContratacionServicioMarcarConfirmadoView(AdminRequiredMixin, View):
    @transaction.atomic
    def post(self, request, pk):
        contratacion = get_object_or_404(ContratacionServicio.objects.select_for_update(), pk=pk)
        if contratacion.estado == ContratacionServicio.Estado.CANCELADO:
            return HttpResponse(status=409)
        if contratacion.servicio.rol_profesional:
            profesional_id = request.POST.get("profesional", "")
            if not profesional_id.isdecimal():
                messages.error(request, "Elige el profesional que atenderá al socio.")
                return redirect("contratacion_list")
            contratacion.profesional = get_object_or_404(
                Usuario, pk=profesional_id, rol=contratacion.servicio.rol_profesional, activo=True,
            )
        contratacion.estado = ContratacionServicio.Estado.CONFIRMADO
        contratacion.save()
        messages.success(request, "Servicio confirmado.")
        return redirect("contratacion_list")


class ServiciosView(MembresiaActivaRequiredMixin, TemplateView):
    template_name = "socios/servicios.html"
    login_url = reverse_lazy("login")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["servicios"] = ServicioAdicional.objects.filter(activo=True).exclude(rol_profesional=Usuario.Rol.KINESIOLOGO)
        context["mis_servicios"] = ContratacionServicio.objects.filter(usuario=self.request.user).select_related("servicio")[:10]
        context["kinesiologos"] = [
            {"kine": k, "perfil": _perfil_kine_o_none(k)}
            for k in Usuario.objects.filter(rol=Usuario.Rol.KINESIOLOGO, activo=True).select_related("perfil_kinesiologo")
        ]
        context["mis_saldos_kine"] = SaldoSesionesKinesiologia.objects.filter(
            cliente=self.request.user, sesiones_disponibles__gt=0
        ).select_related("kinesiologo")
        context["mis_pagos_kine"] = PagoServicioKine.objects.filter(cliente=self.request.user).select_related("kinesiologo")[:10]
        return context


class ContratarServicioView(MembresiaActivaRequiredMixin, View):
    login_url = reverse_lazy("login")

    def post(self, request, pk):
        servicio = get_object_or_404(ServicioAdicional, pk=pk, activo=True)
        ContratacionServicio.objects.create(usuario=request.user, servicio=servicio)
        messages.success(request, f"Solicitaste el servicio de {servicio.nombre}. El administrador se pondrá en contacto contigo.")
        return redirect("servicios")


# ---------- Kinesiología independiente (tarifas propias del kinesiólogo) ----------

SESIONES_POR_TIPO_KINE = {
    PagoServicioKine.TipoServicio.INDIVIDUAL: 1,
    PagoServicioKine.TipoServicio.PACK_5: 5,
    PagoServicioKine.TipoServicio.PACK_10: 10,
}


def _perfil_kine_o_none(kine):
    """Perfil ya cargado (select_related) o None si el kinesiólogo nunca configuró tarifas."""
    try:
        return kine.perfil_kinesiologo
    except PerfilKinesiologo.DoesNotExist:
        return None


def _monto_servicio_kine(perfil, tipo):
    """Precio que el kinesiólogo fijó para ese tipo de servicio, o None si no lo ofrece."""
    if perfil is None:
        return None
    monto = {
        PagoServicioKine.TipoServicio.INDIVIDUAL: perfil.tarifa_sesion_individual,
        PagoServicioKine.TipoServicio.PACK_5: perfil.tarifa_pack_5,
        PagoServicioKine.TipoServicio.PACK_10: perfil.tarifa_pack_10,
    }[tipo]
    return monto if monto and monto > 0 else None


class KinesiologoRequiredMixin(LoginRequiredMixin):
    """Estas pantallas son del kinesiólogo, no del administrador: el gimnasio no
    interviene en sus tarifas ni en sus pagos."""

    login_url = reverse_lazy("login")

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and request.user.rol != Usuario.Rol.KINESIOLOGO:
            messages.warning(request, "Solo un kinesiólogo puede acceder a esta sección.")
            return redirect("mi_cuenta")
        return super().dispatch(request, *args, **kwargs)


class ConfiguracionKinesiologoView(KinesiologoRequiredMixin, View):
    template_name = "socios/configuracion_kinesiologo.html"

    def get(self, request):
        perfil = PerfilKinesiologo.get_o_crear(request.user)
        form = PerfilKinesiologoForm(instance=perfil)
        return render(request, self.template_name, {"form": form})

    def post(self, request):
        perfil = PerfilKinesiologo.get_o_crear(request.user)
        form = PerfilKinesiologoForm(request.POST, instance=perfil)
        if form.is_valid():
            form.save()
            messages.success(request, "Tus tarifas y datos de pago quedaron actualizados.")
            return redirect("configuracion_kinesiologo")
        return render(request, self.template_name, {"form": form})


class PagosPendientesKineListView(KinesiologoRequiredMixin, ListView):
    model = PagoServicioKine
    template_name = "socios/pagos_pendientes_kine.html"
    context_object_name = "pagos"

    def get_queryset(self):
        return (
            PagoServicioKine.objects.filter(kinesiologo=self.request.user, estado=PagoServicioKine.Estado.PENDIENTE)
            .select_related("cliente")
            .order_by("fecha_creacion")
        )


class PagoKineAprobarView(KinesiologoRequiredMixin, View):
    def post(self, request, pk):
        with transaction.atomic():
            pago = get_object_or_404(
                PagoServicioKine.objects.select_for_update().select_related("cliente"),
                pk=pk, kinesiologo=request.user,
            )
            if pago.estado != PagoServicioKine.Estado.PENDIENTE:
                messages.warning(request, "Este pago ya fue revisado.")
                return redirect("pagos_pendientes_kine")
            pago.estado = PagoServicioKine.Estado.APROBADO
            pago.save(update_fields=["estado"])
            saldo, _ = SaldoSesionesKinesiologia.objects.get_or_create(cliente=pago.cliente, kinesiologo=request.user)
            SaldoSesionesKinesiologia.objects.filter(pk=saldo.pk).update(
                sesiones_disponibles=F("sesiones_disponibles") + pago.sesiones_otorgadas
            )
        messages.success(
            request,
            f"Pago de {pago.cliente} aprobado. Se sumaron {pago.sesiones_otorgadas} sesión(es) a su saldo.",
        )
        return redirect("pagos_pendientes_kine")


class PagoKineRechazarView(KinesiologoRequiredMixin, View):
    def post(self, request, pk):
        pago = get_object_or_404(PagoServicioKine.objects.select_related("cliente"), pk=pk, kinesiologo=request.user)
        # Solo se rechaza lo pendiente: un pago aprobado ya acreditó sesiones que el
        # cliente puede haber usado, así que no se revierte desde aquí.
        actualizados = PagoServicioKine.objects.filter(
            pk=pago.pk, estado=PagoServicioKine.Estado.PENDIENTE
        ).update(estado=PagoServicioKine.Estado.RECHAZADO)
        if not actualizados:
            messages.warning(request, "Este pago ya fue revisado.")
            return redirect("pagos_pendientes_kine")
        messages.info(request, f"Pago de {pago.cliente} rechazado. Puede volver a intentarlo con un nuevo comprobante.")
        return redirect("pagos_pendientes_kine")


class SolicitarPagoKineView(MembresiaActivaRequiredMixin, View):
    template_name = "socios/pago_kine_form.html"

    def _contexto(self, request, kine, perfil, tipo, monto, form):
        return {
            "kine": kine, "perfil": perfil, "tipo": tipo, "form": form,
            "tipo_label": dict(PagoServicioKine.TipoServicio.choices)[tipo],
            "sesiones": SESIONES_POR_TIPO_KINE[tipo],
            "monto": monto,
        }

    def _servicio(self, kinesiologo_id, tipo):
        """Kinesiólogo activo, su perfil y el precio del servicio; 404 si no lo ofrece."""
        if tipo not in SESIONES_POR_TIPO_KINE:
            raise Http404
        kine = get_object_or_404(
            Usuario.objects.select_related("perfil_kinesiologo"),
            pk=kinesiologo_id, rol=Usuario.Rol.KINESIOLOGO, activo=True,
        )
        perfil = _perfil_kine_o_none(kine)
        monto = _monto_servicio_kine(perfil, tipo)
        if monto is None:
            raise Http404
        return kine, perfil, monto

    def get(self, request, kinesiologo_id, tipo):
        kine, perfil, monto = self._servicio(kinesiologo_id, tipo)
        form = PagoServicioKineForm(initial={"metodo_pago": PagoServicioKine.MetodoPago.TRANSFERENCIA})
        return render(request, self.template_name, self._contexto(request, kine, perfil, tipo, monto, form))

    def post(self, request, kinesiologo_id, tipo):
        kine, perfil, monto = self._servicio(kinesiologo_id, tipo)
        form = PagoServicioKineForm(request.POST, request.FILES)
        if form.is_valid():
            pago = form.save(commit=False)
            pago.cliente = request.user
            pago.kinesiologo = kine
            pago.servicio_tipo = tipo
            pago.sesiones_otorgadas = SESIONES_POR_TIPO_KINE[tipo]
            pago.monto = monto
            pago.save()
            messages.success(request, "Pago enviado. Queda pendiente de validación por tu kinesiólogo.")
            return redirect("servicios")
        return render(request, self.template_name, self._contexto(request, kine, perfil, tipo, monto, form))


# ---------- Panel de profesionales (kinesiólogo, nutricionista) ----------

class ProfesionalRequiredMixin(LoginRequiredMixin):
    """Only the matching professional role (or an admin, for previewing) may enter."""

    login_url = reverse_lazy("login")
    rol_requerido = None

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            es_admin = _es_admin(request.user)
            if not es_admin and request.user.rol != self.rol_requerido:
                messages.warning(request, "No tienes acceso a esta sección.")
                return redirect("mi_cuenta")
        return super().dispatch(request, *args, **kwargs)


HORARIOS_AGENDA = ["08:00", "09:00", "10:00", "11:00", "12:00", "13:00", "15:00", "16:00", "17:00", "18:00", "19:00", "20:00"]


def _ocupados_agenda(profesional, desde, hasta):
    """{"2026-10-21": ["09:00", ...]} con las horas ya tomadas por citas o bloqueos."""
    ocupados = {}
    for fecha, hora in Cita.objects.filter(
        profesional=profesional, fecha__gte=desde, fecha__lte=hasta, hora__isnull=False,
    ).exclude(estado=Cita.Estado.CANCELADA).values_list("fecha", "hora"):
        ocupados.setdefault(fecha.isoformat(), []).append(hora.strftime("%H:%M"))
    return ocupados


_pacientes_del_profesional = pacientes_del_profesional


class PanelProfesionalView(ProfesionalRequiredMixin, TemplateView):
    template_name = "socios/panel_profesional.html"
    titulo = None

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        hoy = timezone.localdate()
        contrataciones = (
            ContratacionServicio.objects.filter(servicio__rol_profesional=self.rol_requerido)
            .exclude(estado=ContratacionServicio.Estado.CANCELADO)
            .select_related("usuario", "servicio")
            .order_by("-fecha_solicitud")
        )
        if self.request.user.rol == self.rol_requerido:
            contrataciones = contrataciones.filter(
                profesional=self.request.user, estado=ContratacionServicio.Estado.CONFIRMADO,
            )
        clientes_ids = {c.usuario_id for c in contrataciones}
        saldos_kine = []
        if self.rol_requerido == Usuario.Rol.KINESIOLOGO:
            # La kinesiología se cobra por PagoServicioKine, no por ContratacionServicio.
            saldos_kine = SaldoSesionesKinesiologia.objects.select_related("cliente", "kinesiologo").order_by("cliente__nombre")
            if self.request.user.rol == Usuario.Rol.KINESIOLOGO:
                saldos_kine = saldos_kine.filter(kinesiologo=self.request.user)
            saldos_kine = list(saldos_kine)
            clientes_ids |= {s.cliente_id for s in saldos_kine}
        consultas_qs = NotaProfesional.objects.filter(socio__in=clientes_ids)
        if self.request.user.rol == self.rol_requerido:
            clientes_ids = set(_pacientes_del_profesional(self.request.user).values_list("pk", flat=True))
            consultas_qs = NotaProfesional.objects.filter(profesional=self.request.user, socio__in=clientes_ids)
        proximas_citas = Cita.objects.filter(
            profesional__rol=self.rol_requerido, socio__isnull=False, fecha__gte=hoy, estado=Cita.Estado.AGENDADA,
        ).select_related("socio")
        if self.request.user.rol == self.rol_requerido:
            proximas_citas = proximas_citas.filter(profesional=self.request.user)
        proximas_citas = list(proximas_citas[:5])
        pagos_por_aprobar = []
        if self.request.user.rol == Usuario.Rol.KINESIOLOGO:
            # Solo el propio kinesiólogo puede aprobar sus cobros; el admin en vista previa no ve botones.
            pagos_por_aprobar = list(
                PagoServicioKine.objects.filter(kinesiologo=self.request.user, estado=PagoServicioKine.Estado.PENDIENTE)
                .select_related("cliente")
                .order_by("fecha_creacion")
            )
        context.update({
            "titulo": self.titulo,
            "pagos_por_aprobar": pagos_por_aprobar,
            "solicitudes_nuevas": [c for c in contrataciones if c.estado == ContratacionServicio.Estado.SOLICITADO],
            "contrataciones": contrataciones,
            "saldos_kine": saldos_kine,
            "rol_requerido": self.rol_requerido,
            "detalle_url_name": f"detalle_cliente_{self.rol_requerido}",
            "total_clientes": len(clientes_ids),
            "consultas_este_mes": consultas_qs.filter(
                fecha__year=hoy.year, fecha__month=hoy.month
            ).count(),
            "proximas_citas": proximas_citas,
        })
        return context


class ContactoProfesionalView(LoginRequiredMixin, View):
    """El kinesiólogo o la nutricionista edita su WhatsApp, que se usa en el botón
    "Consultar" de su servicio en la página principal."""

    login_url = reverse_lazy("login")
    template_name = "socios/contacto_profesional.html"
    roles_permitidos = (Usuario.Rol.KINESIOLOGO, Usuario.Rol.NUTRICIONISTA)

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and request.user.rol not in self.roles_permitidos:
            messages.warning(request, "No tienes acceso a esta sección.")
            return redirect(_destino_segun_rol(request.user))
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        return render(request, self.template_name, {"form": ContactoProfesionalForm(instance=request.user)})

    def post(self, request):
        form = ContactoProfesionalForm(request.POST, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Tu WhatsApp de contacto quedó actualizado.")
            return redirect("contacto_profesional")
        return render(request, self.template_name, {"form": form})


class PacientesProfesionalView(ProfesionalRequiredMixin, TemplateView):
    """Lista de pacientes del profesional con buscador, filtros y alertas; desde aquí
    se entra a la ficha de cada uno."""

    template_name = "socios/pacientes_profesional.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        hoy = timezone.localdate()
        usuario = self.request.user
        es_kine = self.rol_requerido == Usuario.Rol.KINESIOLOGO
        propio = usuario.rol == self.rol_requerido  # el admin en vista previa ve a todos

        contrataciones = ContratacionServicio.objects.filter(servicio__rol_profesional=self.rol_requerido).exclude(
            estado=ContratacionServicio.Estado.CANCELADO).select_related("servicio")
        if propio:
            contrataciones = contrataciones.filter(profesional=usuario, estado=ContratacionServicio.Estado.CONFIRMADO)
        servicio_por_socio = {c.usuario_id: c for c in contrataciones.order_by("fecha_solicitud")}
        saldos = {}
        if es_kine:
            qs = SaldoSesionesKinesiologia.objects.all()
            if propio:
                qs = qs.filter(kinesiologo=usuario)
            saldos = {s.cliente_id: s for s in qs}
        ids = (_pacientes_del_profesional(usuario, self.rol_requerido).values("pk") if propio
               else Usuario.objects.filter(rol=Usuario.Rol.SOCIO).values("pk"))

        notas = NotaProfesional.objects.filter(socio__in=ids, profesional__rol=self.rol_requerido)
        if propio:
            notas = notas.filter(profesional=usuario)
        ultima_nota = {}
        for n in notas.order_by("fecha"):
            ultima_nota[n.socio_id] = n
        ultima_sesion, ultima_eval, ultimo_plan = {}, {}, {}
        if es_kine:
            sesiones = SesionKinesiologia.objects.filter(cliente__in=ids, asistio=True)
            if propio:
                sesiones = sesiones.filter(kinesiologo=usuario)
            for s in sesiones.order_by("fecha"):
                ultima_sesion[s.cliente_id] = s
        else:
            evals = EvaluacionNutricional.objects.filter(socio__in=ids)
            planes = PlanNutricional.objects.filter(socio__in=ids)
            if propio:
                evals = evals.filter(profesional=usuario)
                planes = planes.filter(profesional=usuario)
            for ev in evals.order_by("fecha"):
                ultima_eval[ev.socio_id] = ev
            for plan in planes.order_by("fecha"):
                ultimo_plan[plan.socio_id] = plan

        filas = []
        for socio in Usuario.objects.filter(pk__in=ids).order_by("nombre", "apellido"):
            nota, contratacion = ultima_nota.get(socio.pk), servicio_por_socio.get(socio.pk)
            fechas = [d for d in (nota and nota.fecha, ultima_sesion.get(socio.pk) and ultima_sesion[socio.pk].fecha,
                                  ultima_eval.get(socio.pk) and ultima_eval[socio.pk].fecha) if d]
            ultima_atencion = max(fechas) if fechas else None
            proxima = nota.proxima_cita if nota and nota.proxima_cita and nota.proxima_cita >= hoy else None
            alertas = []
            if es_kine:
                saldo = saldos.get(socio.pk)
                if saldo and saldo.sesiones_disponibles <= 1:
                    alertas.append(("renovar", "Renovar pack"))
            else:
                ev, plan = ultima_eval.get(socio.pk), ultimo_plan.get(socio.pk)
                if not ev:
                    alertas.append(("sin_eval", "Sin evaluación"))
                elif not plan or plan.fecha < ev.fecha:
                    alertas.append(("pauta", "Pauta por enviar"))
                if nota and nota.proxima_cita and nota.proxima_cita < hoy and (not ultima_atencion or ultima_atencion.date() < nota.proxima_cita):
                    alertas.append(("vencido", "Control vencido"))
            if not proxima and ultima_atencion:
                alertas.append(("sin_cita", "Sin próxima cita"))
            filas.append({
                "socio": socio, "contratacion": contratacion, "ultima_atencion": ultima_atencion,
                "proxima": proxima, "proxima_hora": nota.proxima_cita_hora if proxima else None,
                "saldo": saldos.get(socio.pk), "eval": ultima_eval.get(socio.pk), "plan": ultimo_plan.get(socio.pk),
                "alertas": alertas, "claves": " ".join(c for c, _ in alertas),
            })

        filtros = [("", "Todos", len(filas))]
        nombres = {"renovar": "Por renovar pack", "sin_cita": "Sin próxima cita", "sin_eval": "Sin evaluación",
                   "pauta": "Pauta por enviar", "vencido": "Control vencido"}
        orden = ["renovar", "sin_cita"] if es_kine else ["sin_eval", "pauta", "vencido", "sin_cita"]
        for clave in orden:
            filtros.append((clave, nombres[clave], sum(1 for f in filas if clave in f["claves"].split())))
        context.update({
            "filas": filas, "filtros": filtros, "es_kine": es_kine,
            "detalle_url_name": "detalle_cliente_" + self.rol_requerido,
            "titulo": "Mis pacientes",
        })
        return context


class PacientesKinesiologoView(PacientesProfesionalView):
    rol_requerido = Usuario.Rol.KINESIOLOGO


class PacientesNutricionistaView(PacientesProfesionalView):
    rol_requerido = Usuario.Rol.NUTRICIONISTA


class PanelKinesiologoView(PanelProfesionalView):
    rol_requerido = Usuario.Rol.KINESIOLOGO
    titulo = "Panel del kinesiólogo"


class PanelNutricionistaView(PanelProfesionalView):
    """Inicio de la nutricionista: consultas de hoy, recordatorios (controles vencidos,
    pautas por enviar, solicitudes) y la lista de pacientes con su estado."""

    rol_requerido = Usuario.Rol.NUTRICIONISTA
    titulo = "Panel de la nutricionista"
    template_name = "socios/panel_nutricionista.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        hoy = timezone.localdate()
        usuario = self.request.user
        es_nutri = usuario.rol == Usuario.Rol.NUTRICIONISTA
        notas = NotaProfesional.objects.filter(profesional__rol=Usuario.Rol.NUTRICIONISTA)
        if es_nutri:
            notas = notas.filter(profesional=usuario)

        pacientes_ids = {c.usuario_id for c in context["contrataciones"] if c.estado != ContratacionServicio.Estado.SOLICITADO}
        if es_nutri:
            pacientes_ids = _pacientes_del_profesional(usuario).values("pk")
        pacientes = Usuario.objects.filter(pk__in=pacientes_ids).order_by("nombre", "apellido")
        ultima_eval, ultimo_plan, ultima_nota = {}, {}, {}
        evaluaciones = EvaluacionNutricional.objects.filter(socio__in=pacientes_ids)
        planes = PlanNutricional.objects.filter(socio__in=pacientes_ids)
        if es_nutri:
            evaluaciones = evaluaciones.filter(profesional=usuario)
            planes = planes.filter(profesional=usuario)
        for ev in evaluaciones.order_by("fecha"):
            ultima_eval[ev.socio_id] = ev
        for plan in planes.order_by("fecha"):
            ultimo_plan[plan.socio_id] = plan
        for nota in notas.filter(socio__in=pacientes_ids).order_by("fecha"):
            ultima_nota[nota.socio_id] = nota

        filas, vencidos, pautas = [], [], []
        for p in pacientes:
            ev, plan, nota = ultima_eval.get(p.pk), ultimo_plan.get(p.pk), ultima_nota.get(p.pk)
            proxima = nota.proxima_cita if nota and nota.proxima_cita else None
            ultimo_contacto = max([d for d in (ev and ev.fecha.date(), nota and nota.fecha.date()) if d] or [None]) if (ev or nota) else None
            if proxima and proxima < hoy and (not ultimo_contacto or ultimo_contacto < proxima):
                vencidos.append({"socio": p, "dias": (hoy - proxima).days})
            if ev and (not plan or plan.fecha < ev.fecha):
                pautas.append({"socio": p, "dias": (hoy - ev.fecha.date()).days})
            filas.append({"socio": p, "eval": ev, "plan": plan, "proxima": proxima if proxima and proxima >= hoy else None,
                          "proxima_hora": nota.proxima_cita_hora if nota and proxima and proxima >= hoy else None})

        consultas_hoy = Cita.objects.filter(
            profesional__rol=Usuario.Rol.NUTRICIONISTA, socio__isnull=False, fecha=hoy,
        ).exclude(estado=Cita.Estado.CANCELADA).select_related("socio")
        if es_nutri:
            consultas_hoy = consultas_hoy.filter(profesional=usuario)
        inicio_mes = hoy.replace(day=1)
        evals_mes = EvaluacionNutricional.objects.filter(fecha__date__gte=inicio_mes)
        if es_nutri:
            evals_mes = evals_mes.filter(profesional=usuario)
        vencidos.sort(key=lambda v: -v["dias"])
        context.update({
            "pacientes_filas": filas,
            "consultas_hoy": consultas_hoy,
            "controles_vencidos": vencidos,
            "pautas_por_enviar": pautas,
            "evaluaciones_mes": evals_mes.count(),
            "total_recordatorios": len(vencidos) + len(pautas) + len(context["solicitudes_nuevas"]),
        })
        return context


def _seguimiento_nutricional(evaluaciones):
    """Series por medida para graficar la evolución entre controles (de la más antigua a la última)."""
    medidas = [
        ("peso", "Peso", " kg", lambda e: e.peso_kg, True),
        ("grasa", "% grasa", "%", lambda e: e.grasa_pct, True),
        ("musculo", "Masa muscular", " kg", lambda e: e.masa_muscular_kg, False),
        ("cintura", "Cintura", " cm", lambda e: e.cintura_cm, True),
        ("pliegues", "Suma de pliegues", " mm", lambda e: e.suma_pliegues, True),
    ]
    orden = list(reversed(evaluaciones))
    series, resumen = [], []
    for clave, nombre, unidad, valor, menos_es_mejor in medidas:
        puntos = [(e, float(valor(e))) for e in orden if valor(e) not in (None, "")]
        if not puntos:
            continue
        valores = [v for _, v in puntos]
        bajo, alto = min(valores), max(valores)
        series.append({
            "clave": clave, "nombre": nombre, "unidad": unidad,
            "puntos": [{"fecha": e.fecha, "valor": v, "ultimo": i == len(puntos) - 1,
                        "alto": 60 if alto == bajo else 35 + round((v - bajo) / (alto - bajo) * 65)}
                       for i, (e, v) in enumerate(puntos)],
        })
        if len(puntos) > 1:
            diff = round(valores[-1] - valores[0], 1)
            mejor = diff < 0 if menos_es_mejor else diff > 0
            resumen.append({"nombre": nombre, "actual": valores[-1], "unidad": unidad, "diff": diff,
                            "tono": "neutro" if diff == 0 else ("bien" if mejor else "mal")})
        else:
            resumen.append({"nombre": nombre, "actual": valores[-1], "unidad": unidad, "diff": None, "tono": "neutro"})
    return series, resumen[:4]


class AgendaSeguraMixin:
    def dispatch(self, request, *args, **kwargs):
        if request.method != "POST":
            return super().dispatch(request, *args, **kwargs)
        try:
            with transaction.atomic():
                return super().dispatch(request, *args, **kwargs)
        except HorarioOcupado as error:
            messages.error(request, error.messages[0])
            return redirect(request.get_full_path())


class ClienteProfesionalDetailView(AgendaSeguraMixin, ProfesionalRequiredMixin, View):
    """Ficha del paciente con pestañas: resumen, registrar consulta, historial y,
    para la nutricionista, plan nutricional."""

    template_name = "socios/detalle_cliente_profesional.html"
    rol_requerido = None
    panel_url_name = None
    RECS_KINE = ["Hielo 10 minutos si aparece dolor", "Ejercicios para la casa día por medio",
                 "Pausas activas cada 1 hora", "Evitar cargas pesadas hasta el próximo control"]
    RECS_NUTRI = ["8 vasos de agua al día", "Proteína en cada comida principal",
                  "Evitar bebidas azucaradas", "Planificar las colaciones el día anterior"]
    def _pestanas(self):
        pestanas = [("resumen", "Resumen"), ("consulta", "Registrar consulta"), ("historial", "Historial"),
                    ("documentos", "Documentos")]
        if self.rol_requerido == Usuario.Rol.NUTRICIONISTA:
            pestanas = [("resumen", "Resumen"), ("evaluacion", "Evaluación"), ("plan", "Plan nutricional"),
                        ("seguimiento", "Seguimiento"), ("consulta", "Registrar consulta"), ("historial", "Historial"),
                        ("documentos", "Documentos")]
        return pestanas

    def _contexto(self, request, socio, tab, form=None, eval_form=None, plan_form=None, eval_nutri_form=None,
                  errores_documentos=None):
        hoy = timezone.localdate()
        contrataciones = ContratacionServicio.objects.filter(
            usuario=socio, servicio__rol_profesional=self.rol_requerido
        ).select_related("servicio").order_by("-fecha_solicitud")
        if not _es_admin(request.user):
            contrataciones = contrataciones.filter(profesional=request.user)
        contratacion = contrataciones.first()
        notas_qs = NotaProfesional.objects.filter(socio=socio).select_related("profesional")
        planes_qs = PlanNutricional.objects.filter(socio=socio)
        evals_qs = EvaluacionNutricional.objects.filter(socio=socio).select_related("profesional")
        if not _es_admin(request.user):
            notas_qs = notas_qs.filter(profesional=request.user)
            planes_qs = planes_qs.filter(profesional=request.user)
            evals_qs = evals_qs.filter(profesional=request.user)
        notas = list(notas_qs)
        evaluaciones = EvaluacionFisica.objects.filter(usuario=socio).select_related("profesional")
        saldo_kine = None
        if self.rol_requerido == Usuario.Rol.KINESIOLOGO and request.user.rol == Usuario.Rol.KINESIOLOGO:
            saldo_kine = SaldoSesionesKinesiologia.objects.filter(cliente=socio, kinesiologo=request.user).first()
        proxima = next((n for n in notas if n.proxima_cita and n.proxima_cita >= hoy), None)
        es_nutri = self.rol_requerido == Usuario.Rol.NUTRICIONISTA
        plan_vigente = planes_qs.first() if es_nutri else None
        evaluaciones_nutri = list(evals_qs) if es_nutri else []
        ultima_eval = evaluaciones_nutri[0] if evaluaciones_nutri else None
        if es_nutri and plan_form is None:
            plan_form = PlanNutricionalForm(base=plan_vigente)
            if not plan_vigente and ultima_eval and ultima_eval.kcal_meta:
                plan_form.initial.update({"kcal_meta": ultima_eval.kcal_meta, "proteinas_meta": ultima_eval.proteinas_g})
        series, resumen_seg = _seguimiento_nutricional(evaluaciones_nutri) if es_nutri else ([], [])
        anamnesis = Anamnesis.objects.filter(socio=socio).first()

        # Horarios ya tomados (citas y bloqueos) en los próximos 60 días, para marcarlos al agendar.
        ocupados = _ocupados_agenda(request.user, hoy, hoy + timedelta(days=60))
        dias_sugeridos = []
        dia = hoy
        while len(dias_sugeridos) < 6:
            dia += timedelta(days=1)
            if dia.weekday() != 6:
                dias_sugeridos.append(dia)

        return {
            "socio": socio, "contratacion": contratacion, "notas": notas, "ultima": notas[0] if notas else None,
            "proxima": proxima, "evaluaciones": evaluaciones, "saldo_kine": saldo_kine,
            "form": form or NotaProfesionalForm(rol=self.rol_requerido, initial={"tipo": NotaProfesional.Tipo.CONTROL if notas else NotaProfesional.Tipo.EVALUACION_INICIAL}),
            "eval_form": eval_form or EvaluacionRapidaForm(prefix="eval"),
            "plan_form": plan_form,
            "es_nutri": es_nutri, "evaluaciones_nutri": evaluaciones_nutri, "ultima_eval": ultima_eval,
            "eval_nutri_form": eval_nutri_form or (EvaluacionNutricionalForm(
                previa=ultima_eval, anamnesis=anamnesis,
                medicion=EvaluacionFisica.objects.filter(usuario=socio, fecha__gte=hoy - timedelta(days=14)).first(),
            ) if es_nutri else None),
            "anamnesis": anamnesis,
            "series_seguimiento": series, "resumen_seguimiento": resumen_seg,
            "plan_vigente": plan_vigente, "plan_tiempos": PlanNutricional.TIEMPOS,
            "panel_url_name": self.panel_url_name, "detalle_url_name": "detalle_cliente_" + self.rol_requerido,
            "tab": tab, "pestanas": self._pestanas(),
            "horarios": HORARIOS_AGENDA, "dias_sugeridos": dias_sugeridos, "ocupados_json": json.dumps(ocupados),
            "es_kine": self.rol_requerido == Usuario.Rol.KINESIOLOGO,
            # _get_socio ya comprobó el vínculo; evita repetirlo por cada archivo.
            "documentos": DocumentoPaciente.objects.filter(socio=socio).select_related("subido_por"),
            "tipos_documento": DocumentoPaciente.Tipo.choices, "errores_documentos": errores_documentos or [],
            "recs_sugeridas": self.RECS_KINE if self.rol_requerido == Usuario.Rol.KINESIOLOGO else self.RECS_NUTRI,
        }

    def _tab(self, request):
        tab = request.GET.get("tab", "resumen")
        return tab if tab in dict(self._pestanas()) else "resumen"

    def _get_socio(self, request, pk):
        socios = Usuario.objects.filter(rol=Usuario.Rol.SOCIO)
        if not _es_admin(request.user):
            socios = _pacientes_del_profesional(request.user, self.rol_requerido)
        return get_object_or_404(socios, pk=pk)

    def get(self, request, pk):
        socio = self._get_socio(request, pk)
        return render(request, self.template_name, self._contexto(request, socio, self._tab(request)))

    def _volver(self, socio, tab):
        return redirect(reverse("detalle_cliente_" + self.rol_requerido, args=[socio.pk]) + f"?tab={tab}")

    MAX_DOCUMENTOS = 10

    def _subir_documentos(self, request, socio):
        if not (_es_admin(request.user) or profesional_vinculado(request.user, socio.pk)):
            raise Http404
        archivos = request.FILES.getlist("archivos")
        tipo = request.POST.get("tipo_documento")
        errores = []
        if not archivos:
            errores.append("Elige al menos un archivo.")
        if len(archivos) > self.MAX_DOCUMENTOS:
            errores.append(f"Puedes subir hasta {self.MAX_DOCUMENTOS} archivos a la vez.")
        if tipo not in DocumentoPaciente.Tipo.values:
            errores.append("Elige el tipo de documento.")
        for archivo in archivos:
            try:
                validar_comprobante(archivo, max_mb=10)
            except ValidationError as e:
                errores.append(f"{archivo.name}: {e.messages[0]}")
        if errores:
            return render(request, self.template_name, self._contexto(request, socio, "documentos", errores_documentos=errores))
        nota = request.POST.get("nota", "").strip()[:200]
        for archivo in archivos:
            nombre = archivo.name.rsplit(".", 1)[0][:120] or "Documento"
            DocumentoPaciente.objects.create(socio=socio, subido_por=request.user, archivo=archivo, nombre=nombre, tipo=tipo, nota=nota)
        messages.success(request, f"{len(archivos)} documento{'s' if len(archivos) > 1 else ''} guardado{'s' if len(archivos) > 1 else ''} en la ficha.")
        return self._volver(socio, "documentos")

    def post(self, request, pk):
        socio = self._get_socio(request, pk)

        if request.POST.get("tipo_form") == "documentos":
            return self._subir_documentos(request, socio)

        if request.POST.get("tipo_form") == "evaluacion":
            if self.rol_requerido != Usuario.Rol.NUTRICIONISTA:
                raise Http404
            eval_nutri_form = EvaluacionNutricionalForm(request.POST)
            if eval_nutri_form.is_valid():
                ev = eval_nutri_form.save(commit=False)
                ev.socio = socio
                ev.profesional = request.user
                ev.save()
                messages.success(request, "Evaluación guardada." + (f" Requerimiento: {ev.kcal_meta} kcal al día." if ev.kcal_meta else ""))
                return self._volver(socio, "plan" if ev.tipo == EvaluacionNutricional.Tipo.INICIAL else "seguimiento")
            return render(request, self.template_name, self._contexto(request, socio, "evaluacion", eval_nutri_form=eval_nutri_form))

        if request.POST.get("tipo_form") == "plan":
            if self.rol_requerido != Usuario.Rol.NUTRICIONISTA:
                raise Http404
            plan_form = PlanNutricionalForm(request.POST)
            if plan_form.is_valid():
                plan = plan_form.save(commit=False)
                plan.socio = socio
                plan.profesional = request.user
                plan.save()
                messages.success(request, f"Plan nutricional guardado. {socio.nombre} ya lo ve en su cuenta.")
                return self._volver(socio, "plan")
            return render(request, self.template_name, self._contexto(request, socio, "plan", plan_form=plan_form))

        form = NotaProfesionalForm(request.POST, rol=self.rol_requerido)
        eval_form = EvaluacionRapidaForm(request.POST, prefix="eval")
        if form.is_valid() and eval_form.is_valid():
            with transaction.atomic():
                nota = form.save(commit=False)
                nota.socio = socio
                nota.profesional = request.user
                nota.save()
                if eval_form.tiene_datos():
                    EvaluacionFisica.objects.create(
                        usuario=socio, profesional=request.user, **eval_form.cleaned_data,
                    )
                Cita.marcar_atendida(request.user, socio, timezone.localdate())
                Cita.agendar(request.user, socio, nota.proxima_cita, nota.proxima_cita_hora)
            messages.success(request, "Consulta guardada.")
            return self._volver(socio, "historial")
        return render(request, self.template_name, self._contexto(request, socio, "consulta", form=form, eval_form=eval_form))


class DetalleClienteKinesiologoView(ClienteProfesionalDetailView):
    rol_requerido = Usuario.Rol.KINESIOLOGO
    panel_url_name = "panel_kinesiologo"


class RegistrarSesionKineView(AgendaSeguraMixin, KinesiologoRequiredMixin, View):
    """El kinesiólogo registra una sesión con dolor, notas, técnicas y mediciones.
    Si el paciente asistió, se descuenta 1 sesión de su pack con este kinesiólogo."""

    template_name = "socios/kine_registrar_sesion.html"

    def _contexto(self, request, socio, form):
        ultima = SesionKinesiologia.objects.filter(cliente=socio, kinesiologo=request.user, asistio=True).first()
        saldo = SaldoSesionesKinesiologia.objects.filter(cliente=socio, kinesiologo=request.user).first()
        numero = SesionKinesiologia.objects.filter(cliente=socio, kinesiologo=request.user, asistio=True).count() + 1
        return {"socio": socio, "form": form, "ultima": ultima, "saldo": saldo, "numero": numero}

    def get(self, request, pk):
        socio = get_object_or_404(_pacientes_del_profesional(request.user, Usuario.Rol.KINESIOLOGO), pk=pk)
        ultima = SesionKinesiologia.objects.filter(cliente=socio, kinesiologo=request.user, asistio=True).first()
        form = SesionKinesiologiaForm(mediciones_previas=ultima.mediciones if ultima else [], initial={"asistio": True})
        return render(request, self.template_name, self._contexto(request, socio, form))

    def post(self, request, pk):
        socio = get_object_or_404(_pacientes_del_profesional(request.user, Usuario.Rol.KINESIOLOGO), pk=pk)
        form = SesionKinesiologiaForm(request.POST)
        if not form.is_valid():
            return render(request, self.template_name, self._contexto(request, socio, form))
        with transaction.atomic():
            sesion = form.save(commit=False)
            sesion.cliente = socio
            sesion.kinesiologo = request.user
            if sesion.asistio:
                sesion.descontada = bool(
                    SaldoSesionesKinesiologia.objects.filter(
                        cliente=socio, kinesiologo=request.user, sesiones_disponibles__gt=0
                    ).update(sesiones_disponibles=F("sesiones_disponibles") - 1)
                )
            sesion.save()
            fecha_sesion = timezone.localtime(sesion.fecha).date()
            if sesion.asistio:
                Cita.marcar_atendida(request.user, socio, fecha_sesion)
            else:
                Cita.objects.filter(
                    profesional=request.user, socio=socio, fecha=fecha_sesion, estado=Cita.Estado.AGENDADA,
                ).update(estado=Cita.Estado.NO_ASISTIO)
            Cita.agendar(request.user, socio, sesion.proxima_cita, sesion.proxima_cita_hora)
        if not sesion.asistio:
            messages.info(request, "Ausencia registrada. No se descontó del pack.")
        elif sesion.descontada:
            messages.success(request, "Sesión guardada. Se descontó 1 sesión del pack.")
        else:
            messages.warning(request, "Sesión guardada, pero el paciente no tenía sesiones disponibles en su pack contigo.")
        return redirect("evolucion_kine", pk=socio.pk)


class EvolucionKineView(KinesiologoRequiredMixin, TemplateView):
    """Evolución de un paciente sesión por sesión: dolor, mediciones y notas,
    comparando cada sesión con la anterior."""

    template_name = "socios/kine_evolucion.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        socio = get_object_or_404(_pacientes_del_profesional(self.request.user, Usuario.Rol.KINESIOLOGO), pk=self.kwargs["pk"])
        todas = list(
            SesionKinesiologia.objects.filter(cliente=socio, kinesiologo=self.request.user).order_by("fecha", "id")
        )
        atendidas = [s for s in todas if s.asistio]

        # Numera las sesiones atendidas y compara cada una con la anterior.
        anterior = None
        for n, sesion in enumerate(atendidas, start=1):
            sesion.numero = n
            sesion.cambios = []
            if sesion.dolor_despues is not None:
                previo = anterior.dolor_despues if anterior else None
                sesion.cambios.append(_cambio("Dolor al terminar", sesion.dolor_despues, previo, "/10", menos_es_mejor=True))
            previos = {m["nombre"]: m["valor"] for m in (anterior.mediciones if anterior else [])}
            for m in sesion.mediciones:
                sesion.cambios.append(_cambio(m["nombre"], m["valor"], previos.get(m["nombre"]), "", menos_es_mejor=False))
            anterior = sesion

        # Series para graficar: dolor y cada medición que aparezca en 2 o más sesiones.
        maximo_dolor = 10
        grafico_dolor = [
            {"n": s.numero, "antes": s.dolor_antes, "despues": s.dolor_despues,
             "alto_antes": (s.dolor_antes or 0) * 100 // maximo_dolor, "alto_despues": (s.dolor_despues or 0) * 100 // maximo_dolor}
            for s in atendidas if s.dolor_antes is not None or s.dolor_despues is not None
        ]
        series = {}
        for s in atendidas:
            for m in s.mediciones:
                series.setdefault(m["nombre"], []).append({"n": s.numero, "valor": m["valor"]})
        graficos_mediciones = []
        for nombre, puntos in series.items():
            if len(puntos) < 2:
                continue
            valores = [p["valor"] for p in puntos]
            bajo, alto = min(valores), max(valores)
            for p in puntos:
                p["alto"] = 60 if alto == bajo else 30 + round((p["valor"] - bajo) / (alto - bajo) * 70)
            graficos_mediciones.append({"nombre": nombre, "puntos": puntos, "inicio": valores[0], "actual": valores[-1]})

        primera_con_dolor = next((s for s in atendidas if s.dolor_despues is not None), None)
        ultima_con_dolor = next((s for s in reversed(atendidas) if s.dolor_despues is not None), None)
        saldo = SaldoSesionesKinesiologia.objects.filter(cliente=socio, kinesiologo=self.request.user).first()
        context.update({
            "socio": socio,
            "sesiones": list(reversed(atendidas)),
            "ausencias": len(todas) - len(atendidas),
            "grafico_dolor": grafico_dolor,
            "graficos_mediciones": graficos_mediciones,
            "dolor_inicio": primera_con_dolor.dolor_despues if primera_con_dolor else None,
            "dolor_actual": ultima_con_dolor.dolor_despues if ultima_con_dolor else None,
            "saldo": saldo,
        })
        return context


def _cambio(nombre, valor, previo, unidad, menos_es_mejor):
    """Cómo cambió un valor respecto de la sesión anterior, para mostrarlo en verde o rojo."""
    if previo is None:
        return {"nombre": nombre, "valor": valor, "unidad": unidad, "texto": "Primera medición", "tono": "neutro"}
    diff = round(valor - previo, 1)
    if diff == 0:
        return {"nombre": nombre, "valor": valor, "unidad": unidad, "texto": "Igual que la anterior", "tono": "neutro"}
    mejor = diff < 0 if menos_es_mejor else diff > 0
    signo = "+" if diff > 0 else "−"
    texto = f"{signo}{abs(diff):g} vs. sesión anterior"
    return {"nombre": nombre, "valor": valor, "unidad": unidad, "texto": texto, "tono": "bien" if mejor else "mal"}


class DetalleClienteNutricionistaView(ClienteProfesionalDetailView):
    rol_requerido = Usuario.Rol.NUTRICIONISTA
    panel_url_name = "panel_nutricionista"


# ---------- Personal (kinesiólogo / nutricionista) - admin ----------

class AdminRestablecerContrasenaView(AdminRequiredMixin, View):
    """El administrador genera una contraseña nueva para un socio o profesional que no
    puede recuperarla por correo. Se muestra una sola vez."""

    def post(self, request, pk):
        usuario = get_object_or_404(Usuario, pk=pk)
        if _es_coach(request.user) and usuario.rol != Usuario.Rol.SOCIO:
            raise Http404
        if usuario.rol == Usuario.Rol.ADMIN or usuario.is_staff:
            messages.warning(request, "Las cuentas de administrador cambian su contraseña desde su propia sesión.")
        else:
            clave = get_random_string(10, "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789")
            usuario.set_password(clave)
            usuario.save(update_fields=["password"])
            messages.info(
                request,
                f"Nueva contraseña de {usuario.nombre} {usuario.apellido}: {clave} — entrégasela ahora; "
                "puede cambiarla después desde su cuenta.",
            )
        destino = request.POST.get("next", "")
        if not url_has_allowed_host_and_scheme(destino, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
            destino = reverse("socio_detail", args=[usuario.pk]) if usuario.rol == Usuario.Rol.SOCIO else reverse("personal_list")
        return redirect(destino)


class PersonalListView(AdminRequiredMixin, ListView):
    model = Usuario
    template_name = "socios/personal_list.html"
    context_object_name = "personal"

    def get_queryset(self):
        return Usuario.objects.filter(
            rol__in=[Usuario.Rol.COACH, Usuario.Rol.KINESIOLOGO, Usuario.Rol.NUTRICIONISTA, Usuario.Rol.RECEPCIONISTA]
        ).order_by("rol", "nombre")


class PersonalCreateView(AdminRequiredMixin, CreateView):
    model = Usuario
    form_class = PersonalCreateForm
    template_name = "socios/personal_form.html"
    success_url = reverse_lazy("personal_list")

    def form_valid(self, form):
        messages.success(self.request, "Cuenta de profesional creada correctamente.")
        return super().form_valid(form)


# ---------- Consejos ----------

class ConsejoListView(AdminRequiredMixin, ListView):
    permite_coach = True
    model = Consejo
    template_name = "socios/consejo_list.html"
    context_object_name = "consejos"


class ConsejoCreateView(AdminRequiredMixin, CreateView):
    permite_coach = True
    model = Consejo
    form_class = ConsejoForm
    template_name = "socios/consejo_form.html"
    success_url = reverse_lazy("consejo_list")

    def form_valid(self, form):
        messages.success(self.request, "Consejo creado correctamente.")
        return super().form_valid(form)


class ConsejoUpdateView(AdminRequiredMixin, UpdateView):
    permite_coach = True
    model = Consejo
    form_class = ConsejoForm
    template_name = "socios/consejo_form.html"
    success_url = reverse_lazy("consejo_list")

    def form_valid(self, form):
        messages.success(self.request, "Consejo actualizado correctamente.")
        return super().form_valid(form)


class ConsejoDeleteView(BaseDeleteView):
    permite_coach = True
    model = Consejo
    list_url_name = "consejo_list"


# ---------- Contenido del sitio (admin) ----------

class FotoGaleriaListView(AdminRequiredMixin, ListView):
    permite_coach = True
    model = FotoGaleria
    template_name = "socios/galeria_list.html"
    context_object_name = "fotos"


class FotoGaleriaCreateView(AdminRequiredMixin, CreateView):
    permite_coach = True
    model = FotoGaleria
    form_class = FotoGaleriaForm
    template_name = "socios/galeria_form.html"
    success_url = reverse_lazy("galeria_list")

    def form_valid(self, form):
        messages.success(self.request, "Foto agregada a la galería.")
        return super().form_valid(form)


class FotoGaleriaUpdateView(AdminRequiredMixin, UpdateView):
    permite_coach = True
    model = FotoGaleria
    form_class = FotoGaleriaForm
    template_name = "socios/galeria_form.html"
    success_url = reverse_lazy("galeria_list")

    def form_valid(self, form):
        messages.success(self.request, "Foto actualizada.")
        return super().form_valid(form)


class FotoGaleriaDeleteView(BaseDeleteView):
    permite_coach = True
    model = FotoGaleria
    list_url_name = "galeria_list"


def _sincronizar_cuenta_miembro(miembro, rut):
    """Si el cargo es Kinesiólogo/Nutricionista, crea su cuenta con ese rol (o le ajusta
    el rol si ya la tenía). Devuelve la contraseña generada solo cuando crea la cuenta."""
    rol = CARGOS_CON_CUENTA.get(miembro.cargo)
    if not rol:
        return None
    if miembro.usuario_id:
        if miembro.usuario.rol != rol:
            miembro.usuario.rol = rol
            miembro.usuario.save(update_fields=["rol"])
        return None
    nombre, _, apellido = miembro.nombre.strip().partition(" ")
    clave = get_random_string(10, "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789")
    miembro.usuario = Usuario.objects.create_user(rut, clave, nombre=nombre, apellido=apellido.strip(), rol=rol)
    miembro.save(update_fields=["usuario"])
    return clave


def _avisar_cuenta_creada(request, usuario, clave):
    messages.info(
        request,
        f"Cuenta de {usuario.get_rol_display()} creada. Usuario: {usuario.rut} · Contraseña: {clave} "
        "— cópiala y entrégasela ahora, no se volverá a mostrar.",
    )


class MiembroEquipoListView(AdminRequiredMixin, ListView):
    model = MiembroEquipo
    template_name = "socios/equipo_list.html"
    context_object_name = "miembros"


class MiembroEquipoCreateView(AdminRequiredMixin, CreateView):
    model = MiembroEquipo
    form_class = MiembroEquipoForm
    template_name = "socios/equipo_form.html"
    success_url = reverse_lazy("equipo_list")

    def form_valid(self, form):
        with transaction.atomic():
            response = super().form_valid(form)
            clave = _sincronizar_cuenta_miembro(self.object, form.cleaned_data.get("rut"))
        messages.success(self.request, "Miembro del equipo agregado.")
        if clave:
            _avisar_cuenta_creada(self.request, self.object.usuario, clave)
        return response


class MiembroEquipoUpdateView(AdminRequiredMixin, UpdateView):
    model = MiembroEquipo
    form_class = MiembroEquipoForm
    template_name = "socios/equipo_form.html"
    success_url = reverse_lazy("equipo_list")

    def form_valid(self, form):
        with transaction.atomic():
            response = super().form_valid(form)
            clave = _sincronizar_cuenta_miembro(self.object, form.cleaned_data.get("rut"))
        messages.success(self.request, "Miembro del equipo actualizado.")
        if clave:
            _avisar_cuenta_creada(self.request, self.object.usuario, clave)
        return response


class MiembroEquipoDeleteView(BaseDeleteView):
    model = MiembroEquipo
    list_url_name = "equipo_list"


class ConfiguracionSitioUpdateView(AdminRequiredMixin, UpdateView):
    model = ConfiguracionSitio
    form_class = ConfiguracionSitioForm
    template_name = "socios/configuracion_form.html"
    success_url = reverse_lazy("configuracion_sitio")

    def get_object(self, queryset=None):
        return ConfiguracionSitio.get_solo()

    def form_valid(self, form):
        messages.success(self.request, "Configuración del sitio actualizada.")
        return super().form_valid(form)


class AgendaProfesionalView(AgendaSeguraMixin, ProfesionalRequiredMixin, View):
    """Agenda semanal (lunes a domingo) del kinesiólogo o la nutricionista: citas con
    pacientes, horas bloqueadas y horas libres. Desde aquí se agenda, se bloquea una
    hora y se marca si el paciente vino, no vino o canceló."""

    template_name = "socios/agenda_profesional.html"
    ESTADOS_EDITABLES = (Cita.Estado.ATENDIDA, Cita.Estado.NO_ASISTIO, Cita.Estado.CANCELADA, Cita.Estado.AGENDADA)

    def _profesional(self, request):
        if request.user.rol == self.rol_requerido:
            return request.user
        # Admin en vista previa: ve la agenda del profesional elegido (o del primero), sin poder editarla.
        profesionales = Usuario.objects.filter(rol=self.rol_requerido, activo=True).order_by("nombre")
        elegido = profesionales.filter(pk=request.GET.get("pro") or 0).first()
        return elegido or profesionales.first()

    def _lunes(self, request):
        hoy = timezone.localdate()
        try:
            base = date.fromisoformat(request.GET.get("semana", ""))
        except ValueError:
            base = hoy
        return base - timedelta(days=base.weekday())

    def _url(self, lunes, dia=None):
        url = reverse(f"agenda_{self.rol_requerido}") + f"?semana={lunes.isoformat()}"
        return url + (f"&dia={dia.isoformat()}" if dia else "")

    def get(self, request):
        hoy = timezone.localdate()
        ahora = timezone.localtime().time()
        lunes = self._lunes(request)
        dias = [lunes + timedelta(days=i) for i in range(7)]
        try:
            dia_activo = date.fromisoformat(request.GET.get("dia", ""))
        except ValueError:
            dia_activo = None
        if dia_activo not in dias:
            dia_activo = hoy if hoy in dias else dias[0]

        profesional = self._profesional(request)
        citas = list(
            Cita.objects.filter(profesional=profesional, fecha__gte=dias[0], fecha__lte=dias[-1])
            .exclude(estado=Cita.Estado.CANCELADA).select_related("socio")
        ) if profesional else []
        from .reservas import horarios_disponibles
        disponibles = {d: {slot['hora'] for slot in horarios_disponibles(profesional, d)} for d in dias} if profesional else {}
        horarios = sorted(set(HORARIOS_AGENDA) | {c.hora.strftime('%H:%M') for c in citas if c.hora}
                          | set().union(*disponibles.values()))

        por_celda, extras = {}, {}
        for c in citas:
            clave = c.hora.strftime("%H:%M") if c.hora else None
            if clave in horarios:
                por_celda.setdefault((c.fecha, clave), []).append(c)
            else:
                extras.setdefault(c.fecha, []).append(c)

        columnas = []
        for d in dias:
            celdas = []
            for h in horarios:
                hora_celda = datetime.strptime(h, "%H:%M").time()
                items = por_celda.get((d, h), [])
                pasada = d < hoy or (d == hoy and hora_celda <= ahora)
                celdas.append({"hora": h, "citas": items, "pasada": pasada, "disponible": h in disponibles.get(d, set())})
            del_dia = [c for c in citas if c.fecha == d and not c.es_bloqueo]
            columnas.append({
                "fecha": d, "celdas": celdas, "extras": extras.get(d, []), "es_hoy": d == hoy,
                "activo": d == dia_activo, "total": len(del_dia),
                "pendientes": sum(1 for c in del_dia if c.estado in (Cita.Estado.AGENDADA, Cita.Estado.PENDIENTE)),
            })

        semana_citas = [c for c in citas if not c.es_bloqueo]
        es_dueno = profesional is not None and profesional == request.user
        return render(request, self.template_name, {
            "profesional": profesional, "es_dueno": es_dueno,
            "solicitudes": Cita.objects.filter(profesional=profesional, estado=Cita.Estado.PENDIENTE).select_related("socio"),
            "profesionales": [] if es_dueno else Usuario.objects.filter(rol=self.rol_requerido, activo=True).order_by("nombre"),
            "columnas": columnas, "horarios": horarios, "hoy": hoy, "lunes": lunes,
            "historial_agenda": Cita.objects.filter(profesional=profesional).select_related("socio").order_by("-fecha", "-hora")[:30],
            "semana_anterior": self._url(lunes - timedelta(days=7)),
            "semana_siguiente": self._url(lunes + timedelta(days=7)),
            "semana_actual": self._url(hoy - timedelta(days=hoy.weekday()), hoy),
            "es_semana_actual": lunes <= hoy <= lunes + timedelta(days=6),
            "pacientes": _pacientes_del_profesional(profesional, self.rol_requerido) if es_dueno else [],
            "detalle_url_name": f"detalle_cliente_{self.rol_requerido}",
            "resumen": {
                "citas": len(semana_citas),
                "atendidas": sum(1 for c in semana_citas if c.estado == Cita.Estado.ATENDIDA),
                "no_asistio": sum(1 for c in semana_citas if c.estado == Cita.Estado.NO_ASISTIO),
                "libres": sum(1 for col in columnas for c in col["celdas"] if c["disponible"]),
            },
        })

    def post(self, request):
        if request.user.rol != self.rol_requerido:
            messages.warning(request, "Solo el profesional puede modificar su agenda.")
            return redirect(f"agenda_{self.rol_requerido}")
        accion = request.POST.get("accion")
        hoy = timezone.localdate()
        try:
            fecha = date.fromisoformat(request.POST.get("fecha", ""))
        except ValueError:
            fecha = None

        if accion in ("agendar", "bloquear"):
            try:
                hora = datetime.strptime(request.POST.get("hora", ""), "%H:%M").time()
            except ValueError:
                hora = None
            if not fecha or not hora or fecha < hoy:
                messages.error(request, "Elige un día y una hora desde hoy en adelante.")
            elif Cita.objects.filter(profesional=request.user, fecha=fecha, hora=hora).exclude(estado=Cita.Estado.CANCELADA).exists():
                messages.error(request, "Esa hora ya está ocupada.")
            elif accion == "bloquear":
                Cita.objects.create(profesional=request.user, fecha=fecha, hora=hora,
                                    motivo=request.POST.get("motivo", "").strip()[:120] or "Bloqueado")
                messages.success(request, f"Bloqueaste el {fecha:%d/%m} a las {hora:%H:%M}.")
            else:
                socio = _pacientes_del_profesional(request.user, self.rol_requerido).filter(pk=request.POST.get("socio") or 0).first()
                if not socio:
                    messages.error(request, "Elige un paciente de tu lista.")
                else:
                    Cita.objects.create(profesional=request.user, socio=socio, fecha=fecha, hora=hora,
                                        motivo=request.POST.get("motivo", "").strip()[:120])
                    messages.success(request, f"Cita agendada con {socio.nombre} el {fecha:%d/%m} a las {hora:%H:%M}.")
        else:
            cita = get_object_or_404(Cita, pk=request.POST.get("cita") or 0, profesional=request.user)
            fecha = cita.fecha
            if accion == "eliminar" and cita.es_bloqueo:
                cita.delete()
                messages.success(request, "Hora desbloqueada.")
            elif accion == "estado" and not cita.es_bloqueo and request.POST.get("estado") in self.ESTADOS_EDITABLES:
                cita.estado = request.POST["estado"]
                cita.save(update_fields=["estado"])
                messages.success(request, f"Cita de {cita.socio.nombre}: {cita.get_estado_display().lower()}.")
            else:
                messages.error(request, "No se pudo hacer ese cambio.")

        dia = fecha or hoy
        return redirect(self._url(dia - timedelta(days=dia.weekday()), dia))


class AgendaKinesiologoView(AgendaProfesionalView):
    rol_requerido = Usuario.Rol.KINESIOLOGO


class AgendaNutricionistaView(AgendaProfesionalView):
    rol_requerido = Usuario.Rol.NUTRICIONISTA



def _puede_ver_documento(usuario, documento):
    if not usuario.is_authenticated:
        return False
    return (usuario.pk == documento.socio_id
            or (usuario.rol in (Usuario.Rol.KINESIOLOGO, Usuario.Rol.NUTRICIONISTA)
                and (documento.subido_por_id == usuario.pk
                     or profesional_vinculado(usuario, documento.socio_id))))


class DocumentoVerView(LoginRequiredMixin, View):
    """Entrega el archivo solo a quien puede verlo; nunca hay un enlace público."""

    login_url = reverse_lazy("login")
    TIPOS = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp", "pdf": "application/pdf"}

    def get(self, request, pk):
        documento = get_object_or_404(DocumentoPaciente, pk=pk)
        if not _puede_ver_documento(request.user, documento):
            raise Http404
        try:
            archivo = documento.archivo.open("rb")
        except FileNotFoundError:
            raise Http404
        respuesta = FileResponse(
            archivo, as_attachment="descargar" in request.GET,
            filename=f"{documento.nombre}.{documento.extension}",
            content_type=self.TIPOS.get(documento.extension, "application/octet-stream"),
        )
        respuesta["Cache-Control"] = "private, no-store"
        respuesta["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; object-src 'self'"
        return respuesta


class DocumentoEliminarView(LoginRequiredMixin, View):
    """Solo quien lo subió (o el admin) puede borrar un documento."""

    login_url = reverse_lazy("login")

    def post(self, request, pk):
        documento = get_object_or_404(DocumentoPaciente, pk=pk)
        es_admin = _es_admin(request.user)
        if documento.subido_por_id != request.user.pk:
            raise Http404
        socio_id = documento.socio_id
        documento.archivo.delete(save=False)
        documento.delete()
        messages.success(request, "Documento eliminado.")
        destino = "detalle_cliente_nutricionista" if request.user.rol == Usuario.Rol.NUTRICIONISTA else "detalle_cliente_kinesiologo"
        return redirect(reverse(destino, args=[socio_id]) + "?tab=documentos")


# ---------- Evaluación del coach: anamnesis y mediciones ----------

def _tabla_progreso(evaluaciones):
    """Arma la tabla de la hoja de evaluación: una columna por fecha (de la más antigua a la
    más reciente) y, en cada celda, el cambio contra la medición anterior que tenga ese dato."""
    evaluaciones = sorted(evaluaciones, key=lambda e: (e.fecha, e.pk))
    filas = []
    for campo, nombre, unidad, mejora in EvaluacionFisica.METRICAS:
        celdas, anterior = [], None
        for e in evaluaciones:
            valor = getattr(e, campo)
            celda = {"valor": valor, "delta": None, "tono": "neutro"}
            if valor is not None and anterior is not None:
                delta = round(Decimal(str(valor)) - Decimal(str(anterior)), 1)
                celda["delta"] = delta
                if delta and mejora:
                    bien = delta < 0 if mejora == "baja" else delta > 0
                    celda["tono"] = "bien" if bien else "mal"
            if valor is not None:
                anterior = valor
            celdas.append(celda)
        if any(c["valor"] is not None for c in celdas):
            filas.append({"nombre": nombre, "unidad": unidad, "celdas": celdas})
    return evaluaciones, filas


def _resumen_progreso(evaluaciones):
    """Frases cortas de la primera a la última medición: lo que se le cuenta al socio."""
    if len(evaluaciones) < 2:
        return []
    primera, ultima = evaluaciones[0], evaluaciones[-1]
    items = []

    def cambio(nombre, a, b, unidad, mejora):
        if a is None or b is None:
            return
        d = round(Decimal(str(b)) - Decimal(str(a)), 1)
        if not d:
            return
        tono = "neutro" if not mejora else ("bien" if (d < 0) == (mejora == "baja") else "mal")
        items.append({"nombre": nombre, "delta": d, "unidad": unidad, "tono": tono})

    cambio("Peso", primera.peso_kg, ultima.peso_kg, "kg", None)
    if primera.grasa_porcentaje is not None and ultima.grasa_porcentaje is not None:
        cambio("Grasa", primera.peso_kg * primera.grasa_porcentaje / 100, ultima.peso_kg * ultima.grasa_porcentaje / 100, "kg", "baja")
    cambio("% Graso", primera.grasa_porcentaje, ultima.grasa_porcentaje, "%", "baja")
    cambio("% Muscular", primera.musculo_porcentaje, ultima.musculo_porcentaje, "%", "sube")
    cambio("Visceral", primera.grasa_visceral, ultima.grasa_visceral, "", "baja")
    return items


def _graficos_progreso(evaluaciones):
    """Barras simples (sin librerías) para peso, % graso y % muscular."""
    graficos = []
    for campo, nombre, unidad in (("peso_kg", "Peso", "kg"), ("grasa_porcentaje", "% Graso", "%"), ("musculo_porcentaje", "% Muscular", "%")):
        puntos = [(e.fecha, float(getattr(e, campo))) for e in evaluaciones if getattr(e, campo) is not None]
        if len(puntos) < 2:
            continue
        minimo, maximo = min(v for _, v in puntos), max(v for _, v in puntos)
        rango = (maximo - minimo) or 1
        graficos.append({
            "nombre": nombre, "unidad": unidad,
            "puntos": [{"fecha": f, "valor": v, "alto": round(25 + (v - minimo) / rango * 75)} for f, v in puntos],
        })
    return graficos


class SocioEvaluacionView(EntrenadorRequiredMixin, TemplateView):
    """La hoja de evaluación del socio: anamnesis arriba y la tabla de mediciones con su progreso."""

    permite_coach = True
    template_name = "socios/socio_evaluacion.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        socio = get_object_or_404(socios_del_operador(self.request.user), pk=self.kwargs["pk"])
        evaluaciones, filas = _tabla_progreso(EvaluacionFisica.objects.filter(usuario=socio).select_related("profesional"))
        context.update({
            "socio": socio, "anamnesis": Anamnesis.objects.filter(socio=socio).first(),
            "evaluaciones": evaluaciones, "filas": filas,
            "resumen": _resumen_progreso(evaluaciones), "graficos": _graficos_progreso(evaluaciones),
        })
        return context


class AnamnesisUpdateView(EntrenadorRequiredMixin, View):
    permite_coach = True
    template_name = "socios/anamnesis_form.html"

    def _socio(self, pk):
        return get_object_or_404(socios_del_operador(self.request.user), pk=pk)

    def get(self, request, pk):
        socio = self._socio(pk)
        form = AnamnesisForm(instance=Anamnesis.objects.filter(socio=socio).first())
        return render(request, self.template_name, {"socio": socio, "form": form})

    def post(self, request, pk):
        socio = self._socio(pk)
        form = AnamnesisForm(request.POST, instance=Anamnesis.objects.filter(socio=socio).first())
        if form.is_valid():
            anamnesis = form.save(commit=False)
            anamnesis.socio = socio
            anamnesis.actualizada_por = request.user
            anamnesis.save()
            messages.success(request, "Anamnesis guardada.")
            return redirect("socio_evaluacion", pk=socio.pk)
        return render(request, self.template_name, {"socio": socio, "form": form})


class EvaluacionFisicaFormView(EntrenadorRequiredMixin, View):
    """Registra o corrige una medición. Al crear, la altura viene de la última medición."""

    permite_coach = True
    template_name = "socios/evaluacion_fisica_form.html"

    def _objetos(self, pk=None, evaluacion_pk=None):
        if evaluacion_pk:
            evaluacion = get_object_or_404(EvaluacionFisica, pk=evaluacion_pk, usuario__in=socios_del_operador(self.request.user))
            return evaluacion.usuario, evaluacion
        return get_object_or_404(socios_del_operador(self.request.user), pk=pk), None

    def _contexto(self, socio, evaluacion, form):
        anterior = EvaluacionFisica.objects.filter(usuario=socio).exclude(pk=getattr(evaluacion, "pk", None)).first()
        return {"socio": socio, "evaluacion": evaluacion, "form": form, "anterior": anterior}

    def get(self, request, pk=None, evaluacion_pk=None):
        socio, evaluacion = self._objetos(pk, evaluacion_pk)
        inicial = {}
        if not evaluacion:
            ultima = EvaluacionFisica.objects.filter(usuario=socio, altura_cm__isnull=False).first()
            inicial = {"fecha": timezone.localdate(), "altura_cm": ultima.altura_cm if ultima else None}
        form = EvaluacionFisicaForm(instance=evaluacion, initial=inicial)
        return render(request, self.template_name, self._contexto(socio, evaluacion, form))

    def post(self, request, pk=None, evaluacion_pk=None):
        socio, evaluacion = self._objetos(pk, evaluacion_pk)
        if request.POST.get("eliminar") and evaluacion:
            evaluacion.delete()
            messages.success(request, "Medición eliminada.")
            return redirect("socio_evaluacion", pk=socio.pk)
        form = EvaluacionFisicaForm(request.POST, instance=evaluacion)
        if form.is_valid():
            nueva = form.save(commit=False)
            nueva.usuario = socio
            if not evaluacion:
                nueva.profesional = request.user
            nueva.save()
            messages.success(request, "Medición guardada." if evaluacion else f"Medición guardada. {socio.nombre} ya ve su progreso en su cuenta.")
            return redirect("socio_evaluacion", pk=socio.pk)
        return render(request, self.template_name, self._contexto(socio, evaluacion, form))
