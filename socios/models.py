from datetime import date
from decimal import Decimal
import uuid

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.files.storage import FileSystemStorage
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.core.exceptions import ValidationError
from django.utils import timezone


def almacenamiento_privado():
    return FileSystemStorage(location=settings.PRIVATE_ROOT)


class LimiteSolicitud(models.Model):
    clave = models.CharField(max_length=64, primary_key=True)
    inicio = models.BigIntegerField(default=0, db_index=True)
    intentos = models.PositiveIntegerField(default=0)


class UsuarioManager(BaseUserManager):
    def create_user(self, rut, password=None, **extra_fields):
        if not rut:
            raise ValueError("El usuario debe tener un RUT")
        usuario = self.model(rut=rut, **extra_fields)
        usuario.set_password(password)
        usuario.save(using=self._db)
        return usuario

    def create_superuser(self, rut, password=None, **extra_fields):
        extra_fields.setdefault("rol", Usuario.Rol.ADMIN)
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self.create_user(rut, password, **extra_fields)


class Usuario(AbstractBaseUser, PermissionsMixin):
    class Rol(models.TextChoices):
        SOCIO = "socio", "Socio"
        ADMIN = "admin", "Administrador"
        KINESIOLOGO = "kinesiologo", "Kinesiólogo"
        NUTRICIONISTA = "nutricionista", "Nutricionista"
        COACH = "coach", "Entrenador"
        RECEPCIONISTA = "recepcionista", "Recepcionista"

    rut = models.CharField(max_length=12, unique=True)
    codigo_socio = models.CharField(
        max_length=20, unique=True, blank=True, null=True,
        verbose_name="Código de socio",
        help_text="ID que usaba el gimnasio en el registro manual (opcional, para socios antiguos).",
    )
    nombre = models.CharField(max_length=100)
    apellido = models.CharField(max_length=100)
    email = models.EmailField(blank=True)
    telefono = models.CharField(max_length=20, blank=True)
    whatsapp = models.CharField(
        max_length=20, blank=True,
        help_text="WhatsApp de contacto público (kinesiólogo/nutricionista), con código de país, solo dígitos. Ej: 56912345678",
    )
    rol =models.CharField(max_length=20, choices=Rol.choices, default=Rol.SOCIO)
    activo = models.BooleanField(default=True)
    fecha_registro = models.DateField(auto_now_add=True)
    entrenador = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="alumnos", limit_choices_to={"rol": "coach", "activo": True})
    puede_registrar_cobros = models.BooleanField(default=False, help_text="Autoriza cobros manuales al personal de recepción.")
    pase_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    objetivo_mensual = models.PositiveSmallIntegerField(default=12, validators=[MinValueValidator(1), MaxValueValidator(31)])
    terminos_aceptados = models.DateTimeField(null=True, blank=True, editable=False)

    is_staff = models.BooleanField(default=False)

    objects = UsuarioManager()

    USERNAME_FIELD = "rut"
    REQUIRED_FIELDS = ["nombre", "apellido"]

    def __str__(self):
        return f"{self.rut} - {self.nombre} {self.apellido}"

    @property
    def is_active(self):
        return self.activo

    @is_active.setter
    def is_active(self, value):
        self.activo = value


class Plan(models.Model):
    nombre = models.CharField(max_length=50)
    descripcion = models.TextField(blank=True)
    precio = models.DecimalField(max_digits=10, decimal_places=2)
    duracion_meses = models.PositiveSmallIntegerField(default=1)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class Membresia(models.Model):
    class Estado(models.TextChoices):
        ACTIVA = "activa", "Activa"
        PAUSADA = "pausada", "Pausada"
        VENCIDA = "vencida", "Vencida"
        CANCELADA = "cancelada", "Cancelada"

    usuario = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="membresias")
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="membresias")
    fecha_inicio = models.DateField()
    fecha_fin = models.DateField()
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.ACTIVA)

    class Meta:
        indexes = [models.Index(fields=["usuario", "estado", "fecha_fin"], name="membresia_acceso_idx")]

    @property
    def estado_efectivo(self):
        if self.estado != self.Estado.ACTIVA:
            return self.get_estado_display()
        hoy = timezone.localdate()
        if self.fecha_fin < hoy:
            return "Vencida"
        if self.fecha_inicio > hoy:
            return "Próxima"
        return "Activa"

    def __str__(self):
        return f"{self.usuario} - {self.plan} ({self.estado})"


class EstadoPasarela(models.TextChoices):
    APPROVED = "approved", "Aprobado"
    PENDING = "pending", "Pendiente de confirmación"
    IN_PROCESS = "in_process", "En proceso"
    AUTHORIZED = "authorized", "Autorizado, sin captura"
    REJECTED = "rejected", "Rechazado"
    CANCELLED = "cancelled", "Cancelado"
    IN_MEDIATION = "in_mediation", "En disputa"
    REFUNDED = "refunded", "Reembolsado"
    CHARGED_BACK = "charged_back", "Contracargo"


class Pago(models.Model):
    class Estado(models.TextChoices):
        PAGADO = "pagado", "Pagado"
        PENDIENTE = "pendiente", "Pendiente"
        ATRASADO = "atrasado", "Atrasado"
        RECHAZADO = "rechazado", "Comprobante rechazado"
        REEMBOLSADO = "reembolso", "Reembolsado"
        REVISION = "revision", "Revisión de pago"

    class MetodoPago(models.TextChoices):
        EFECTIVO = "efectivo", "Efectivo"
        TRANSFERENCIA = "transferencia", "Transferencia"
        MERCADO_PAGO = "mercado_pago", "Mercado Pago"

    membresia = models.ForeignKey(Membresia, on_delete=models.CASCADE, related_name="pagos")
    periodo = models.CharField(max_length=7, help_text="Formato AAAA-MM, ej: 2026-08")
    monto = models.DecimalField(max_digits=10, decimal_places=2)
    fecha_vencimiento = models.DateField()
    fecha_pago = models.DateField(null=True, blank=True)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.PENDIENTE)
    metodo_pago = models.CharField(max_length=20, choices=MetodoPago.choices, blank=True)
    comprobante = models.FileField(upload_to="comprobantes/", storage=almacenamiento_privado, blank=True, null=True)
    mercadopago_payment_id = models.CharField(max_length=50, blank=True)
    clave_cobro = models.UUIDField(default=uuid.uuid4, editable=False)
    huella_cobro = models.CharField(max_length=64, blank=True, editable=False)
    estado_pasarela = models.CharField(max_length=20, blank=True, choices=EstadoPasarela.choices, editable=False)
    monto_reembolsado = models.DecimalField(max_digits=10, decimal_places=2, default=0, editable=False)
    actualizado_pasarela = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        unique_together = ("membresia", "periodo")
        ordering = ["-periodo"]
        indexes = [models.Index(fields=["estado", "fecha_vencimiento"], name="pago_vencimiento_idx")]

    def __str__(self):
        return f"{self.membresia.usuario.rut} - {self.periodo} ({self.estado})"

    @property
    def admite_cobro_manual(self):
        return (self.estado in (self.Estado.PENDIENTE, self.Estado.ATRASADO, self.Estado.RECHAZADO)
                and not self.huella_cobro and not self.mercadopago_payment_id)

    def save(self, *args, **kwargs):
        if self.estado in (self.Estado.PENDIENTE, self.Estado.ATRASADO) and self.fecha_vencimiento < timezone.localdate():
            self.estado = self.Estado.ATRASADO
        super().save(*args, **kwargs)


# ---------- Rutinas ----------

class Asistencia(models.Model):
    usuario = models.ForeignKey(Usuario, on_delete=models.PROTECT, related_name="asistencias")
    membresia = models.ForeignKey(Membresia, on_delete=models.PROTECT, related_name="asistencias")
    registrada_por = models.ForeignKey(Usuario, on_delete=models.PROTECT, related_name="ingresos_registrados")
    fecha = models.DateField(default=timezone.localdate, db_index=True)
    hora = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-hora"]
        constraints = [models.UniqueConstraint(fields=["usuario", "fecha"], name="asistencia_socio_dia_unica")]


class Ejercicio(models.Model):
    class GrupoMuscular(models.TextChoices):
        PIERNAS = "piernas", "Piernas"
        ESPALDA = "espalda", "Espalda"
        PECHO = "pecho", "Pecho"
        BRAZOS = "brazos", "Brazos"
        HOMBROS = "hombros", "Hombros"
        CORE = "core", "Core"
        CARDIO = "cardio", "Cardio"
        CUERPO_COMPLETO = "cuerpo_completo", "Cuerpo completo"

    nombre = models.CharField(max_length=100)
    descripcion = models.TextField(blank=True)
    grupo_muscular = models.CharField(max_length=20, choices=GrupoMuscular.choices, default=GrupoMuscular.CUERPO_COMPLETO)
    video_url = models.URLField(blank=True, help_text="Link de YouTube que muestra cómo hacer el ejercicio.")
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class Rutina(models.Model):
    usuario = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="rutinas")
    nombre = models.CharField(max_length=100)
    objetivo = models.CharField(max_length=200, blank=True)
    fecha_asignacion = models.DateField(auto_now_add=True)
    activa = models.BooleanField(default=True)
    creada_por_socio = models.BooleanField(
        default=False, verbose_name="Creada por el socio",
        help_text="Si el propio socio la armó (a diferencia de una asignada por el entrenador).",
    )

    class Meta:
        ordering = ["-fecha_asignacion", "-id"]

    def __str__(self):
        return f"{self.nombre} - {self.usuario}"


class RutinaEjercicio(models.Model):
    rutina = models.ForeignKey(Rutina, on_delete=models.CASCADE, related_name="items")
    ejercicio = models.ForeignKey(Ejercicio, on_delete=models.PROTECT, related_name="rutina_items")
    series = models.PositiveSmallIntegerField(default=3)
    repeticiones = models.CharField(max_length=20, default="12", help_text="Ej: 12 o 8-12")
    descanso_segundos = models.PositiveSmallIntegerField(
        default=60, verbose_name="Descanso (segundos)",
        help_text="Tiempo de descanso sugerido entre series, en segundos.",
    )
    peso_objetivo = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Peso objetivo (kg)",
        help_text="Peso sugerido para este ejercicio. Se precarga al iniciar el entrenamiento si el socio no tiene un peso registrado antes.",
    )
    orden = models.PositiveSmallIntegerField(default=0)
    notas = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["orden", "id"]

    def __str__(self):
        return f"{self.ejercicio} ({self.series}x{self.repeticiones})"


class SesionEntrenamiento(models.Model):
    usuario = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="entrenamientos")
    rutina = models.ForeignKey(Rutina, on_delete=models.SET_NULL, null=True, blank=True, related_name="entrenamientos")
    nombre_rutina = models.CharField(max_length=100, help_text="Copia del nombre de la rutina al momento de entrenar.")
    fecha_inicio = models.DateTimeField(auto_now_add=True)
    fecha_fin = models.DateTimeField(null=True, blank=True)
    pausada_desde = models.DateTimeField(null=True, blank=True)
    segundos_pausados = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-fecha_inicio"]

    def __str__(self):
        return f"{self.nombre_rutina} - {self.usuario} ({self.fecha_inicio:%d/%m/%Y})"

    @property
    def en_progreso(self):
        return self.fecha_fin is None

    @property
    def duracion(self):
        from datetime import timedelta
        fin = self.fecha_fin or timezone.now()
        pausados = self.segundos_pausados
        if self.pausada_desde:
            pausados += max(0, int((fin - self.pausada_desde).total_seconds()))
        return max(fin - self.fecha_inicio - timedelta(seconds=pausados), timedelta())

    @property
    def volumen_total(self):
        if hasattr(self, "volumen_calculado"):
            return self.volumen_calculado or Decimal("0")
        completadas = self.series.filter(completada=True)
        return sum((s.peso * s.repeticiones for s in completadas), Decimal("0"))

    @property
    def series_completadas(self):
        if hasattr(self, "completadas_calculadas"):
            return self.completadas_calculadas
        return self.series.filter(completada=True).count()


class SerieRegistrada(models.Model):
    sesion = models.ForeignKey(SesionEntrenamiento, on_delete=models.CASCADE, related_name="series")
    ejercicio = models.ForeignKey(Ejercicio, on_delete=models.PROTECT, related_name="series_registradas")
    orden_ejercicio = models.PositiveSmallIntegerField(default=0)
    numero_serie = models.PositiveSmallIntegerField(default=1)
    peso = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    repeticiones = models.PositiveSmallIntegerField(default=0)
    completada = models.BooleanField(default=False)
    rpe = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(10)],
        verbose_name="Esfuerzo (RPE 1–10)",
    )

    class Meta:
        ordering = ["orden_ejercicio", "numero_serie"]
        constraints = [models.CheckConstraint(condition=models.Q(rpe__isnull=True) | models.Q(rpe__gte=1, rpe__lte=10), name="serie_rpe_1_10")]

    def __str__(self):
        return f"{self.ejercicio} - serie {self.numero_serie}"


# ---------- Tienda ----------

class Producto(models.Model):
    nombre = models.CharField(max_length=100)
    descripcion = models.TextField(blank=True)
    precio = models.DecimalField(max_digits=10, decimal_places=2)
    stock = models.PositiveIntegerField(default=0)
    activo = models.BooleanField(default=True)
    imagen = models.ImageField(upload_to="productos/", blank=True, null=True, help_text="Foto que ven los socios en la tienda.")

    class Meta:
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class CompraTienda(models.Model):
    """Una compra en la tienda online: uno o más productos, pagada con Mercado Pago o al retirar.
    El stock se descuenta cuando la compra queda confirmada (pagada o reservada para pagar al retirar)."""

    class Estado(models.TextChoices):
        PENDIENTE_PAGO = "pendiente_pago", "Esperando pago"
        PAGA_AL_RETIRAR = "paga_retiro", "Paga al retirar"
        PAGADA = "pagada", "Pagada · por retirar"
        ENTREGADA = "entregada", "Entregada"
        CANCELADA = "cancelada", "Cancelada"

    class Metodo(models.TextChoices):
        MERCADO_PAGO = "mercadopago", "Tarjeta (Mercado Pago)"
        AL_RETIRAR = "retiro", "Pago al retirar"

    usuario = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="compras")
    fecha = models.DateTimeField(auto_now_add=True)
    total = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    metodo = models.CharField(max_length=12, choices=Metodo.choices)
    estado = models.CharField(max_length=15, choices=Estado.choices, default=Estado.PENDIENTE_PAGO)
    stock_descontado = models.BooleanField(default=False)
    mercadopago_payment_id = models.CharField(max_length=50, blank=True)
    clave_cobro = models.UUIDField(default=uuid.uuid4, editable=False)
    huella_cobro = models.CharField(max_length=64, blank=True, editable=False)
    estado_pasarela = models.CharField(max_length=20, blank=True, choices=EstadoPasarela.choices, editable=False)
    monto_reembolsado = models.DecimalField(max_digits=10, decimal_places=2, default=0, editable=False)
    actualizado_pasarela = models.DateTimeField(null=True, blank=True, editable=False)
    fecha_pago = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-fecha"]
        verbose_name = "Compra de la tienda"
        verbose_name_plural = "Compras de la tienda"

    def __str__(self):
        return f"Compra #{self.pk} de {self.usuario}"

    @property
    def por_entregar(self):
        return (self.estado in (self.Estado.PAGADA, self.Estado.PAGA_AL_RETIRAR)
                and self.estado_pasarela not in ("refunded", "charged_back", "in_mediation")
                and not self.monto_reembolsado)

    @transaction.atomic
    def descontar_stock(self):
        compra = type(self).objects.select_for_update().get(pk=self.pk)
        if compra.stock_descontado:
            self.stock_descontado = True
            return True
        items = list(compra.items.all())
        productos = {p.pk: p for p in Producto.objects.select_for_update().filter(
            pk__in=[i.producto_id for i in items]).order_by("pk")}
        if any(productos[i.producto_id].stock < i.cantidad for i in items):
            return False
        for item in items:
            Producto.objects.filter(pk=item.producto_id).update(stock=models.F("stock") - item.cantidad)
        self.stock_descontado = True
        type(self).objects.filter(pk=self.pk).update(stock_descontado=True)
        return True

    @transaction.atomic
    def devolver_stock(self):
        compra = type(self).objects.select_for_update().get(pk=self.pk)
        if not compra.stock_descontado:
            self.stock_descontado = False
            return
        items = list(compra.items.order_by("producto_id"))
        # Match the lock order used by reservations.
        list(Producto.objects.select_for_update().filter(
            pk__in=[i.producto_id for i in items]).order_by("pk"))
        for item in items:
            Producto.objects.filter(pk=item.producto_id).update(stock=models.F("stock") + item.cantidad)
        self.stock_descontado = False
        type(self).objects.filter(pk=self.pk).update(stock_descontado=False)


class PedidoProducto(models.Model):
    """Una línea de una compra (producto × cantidad, con el precio del momento)."""

    class Estado(models.TextChoices):
        SOLICITADO = "solicitado", "Solicitado"
        ENTREGADO = "entregado", "Entregado"
        CANCELADO = "cancelado", "Cancelado"

    usuario = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="pedidos")
    compra = models.ForeignKey(CompraTienda, on_delete=models.CASCADE, null=True, blank=True, related_name="items")
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="pedidos")
    cantidad = models.PositiveSmallIntegerField(default=1)
    precio_unitario = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    fecha_solicitud = models.DateTimeField(auto_now_add=True)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.SOLICITADO)

    class Meta:
        ordering = ["-fecha_solicitud"]

    def __str__(self):
        return f"{self.usuario} - {self.producto} x{self.cantidad}"

    @property
    def subtotal(self):
        return (self.precio_unitario or self.producto.precio) * self.cantidad


# ---------- Servicios adicionales ----------

class ServicioAdicional(models.Model):
    ROL_PROFESIONAL_CHOICES = [
        (Usuario.Rol.KINESIOLOGO, "Kinesiólogo"),
        (Usuario.Rol.NUTRICIONISTA, "Nutricionista"),
    ]

    nombre = models.CharField(max_length=100, help_text="Ej: Kinesiólogo, Nutricionista")
    descripcion = models.TextField(blank=True)
    precio = models.DecimalField(max_digits=10, decimal_places=2)
    activo = models.BooleanField(default=True)
    rol_profesional = models.CharField(
        max_length=20, choices=ROL_PROFESIONAL_CHOICES, blank=True,
        help_text="Si este servicio lo atiende un profesional del equipo, elige cuál para que le aparezca en su panel.",
    )

    class Meta:
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class ContratacionServicio(models.Model):
    class Estado(models.TextChoices):
        SOLICITADO = "solicitado", "Solicitado"
        CONFIRMADO = "confirmado", "Confirmado"
        CANCELADO = "cancelado", "Cancelado"

    usuario = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="servicios_contratados")
    servicio = models.ForeignKey(ServicioAdicional, on_delete=models.PROTECT, related_name="contrataciones")
    profesional = models.ForeignKey(
        Usuario, on_delete=models.PROTECT, null=True, blank=True, related_name="servicios_asignados",
        limit_choices_to={"rol__in": [Usuario.Rol.KINESIOLOGO, Usuario.Rol.NUTRICIONISTA]},
    )
    fecha_solicitud = models.DateTimeField(auto_now_add=True)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.SOLICITADO)

    class Meta:
        ordering = ["-fecha_solicitud"]

    def __str__(self):
        return f"{self.usuario} - {self.servicio}"


# ---------- Kinesiología independiente (el kinesiólogo fija sus propias tarifas y cobra directo) ----------

class SesionKinesiologia(models.Model):
    """Una atención de kinesiología: lo que contó el paciente, lo observado, el dolor
    antes y después, las técnicas aplicadas y las mediciones, para seguir su evolución."""

    TECNICAS = [
        "Ejercicio terapéutico", "Terapia manual", "Electroterapia (TENS)", "Ultrasonido",
        "Crioterapia", "Termoterapia", "Vendaje neuromuscular", "Punción seca", "Masoterapia",
    ]

    cliente = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="sesiones_kine_recibidas")
    kinesiologo = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="sesiones_kine_realizadas")
    fecha = models.DateTimeField(default=timezone.now)
    asistio = models.BooleanField(default=True, verbose_name="Asistió")
    dolor_antes = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(10)], verbose_name="Dolor al llegar (0-10)",
    )
    dolor_despues = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(10)], verbose_name="Dolor al terminar (0-10)",
    )
    subjetivo = models.TextField(blank=True, verbose_name="Lo que cuenta el paciente")
    objetivo = models.TextField(blank=True, verbose_name="Lo que observas")
    plan = models.TextField(blank=True, verbose_name="Plan para la próxima sesión")
    tecnicas = models.JSONField(default=list, blank=True)
    mediciones = models.JSONField(
        default=list, blank=True, help_text='Lista de {"nombre": "Flexión rodilla (°)", "valor": 125}.',
    )
    ejercicios_casa = models.TextField(blank=True, verbose_name="Ejercicios para la casa", help_text="Uno por línea.")
    proxima_cita = models.DateField(null=True, blank=True)
    proxima_cita_hora = models.TimeField(null=True, blank=True)
    descontada = models.BooleanField(default=False, help_text="Si se descontó del pack de sesiones del paciente.")

    class Meta:
        ordering = ["-fecha", "-id"]
        verbose_name = "Sesión de kinesiología"
        verbose_name_plural = "Sesiones de kinesiología"

    def __str__(self):
        return f"Sesión de {self.cliente} con {self.kinesiologo} ({self.fecha:%d/%m/%Y})"

    @property
    def ejercicios_lista(self):
        return [linea.strip() for linea in self.ejercicios_casa.splitlines() if linea.strip()]


class EvaluacionNutricional(models.Model):
    """Evaluación de la nutricionista (inicial o de control): anamnesis, encuesta
    alimentaria, antropometría y requerimiento de energía. Las de control alimentan
    el seguimiento entre controles."""

    class Tipo(models.TextChoices):
        INICIAL = "inicial", "Evaluación inicial"
        CONTROL = "control", "Control"

    class Objetivo(models.TextChoices):
        BAJAR_GRASA = "bajar_grasa", "Bajar grasa"
        GANAR_MUSCULO = "ganar_musculo", "Ganar masa muscular"
        RENDIMIENTO = "rendimiento", "Rendimiento deportivo"
        PATOLOGIA = "patologia", "Control de patología"
        SALUDABLE = "saludable", "Alimentación saludable"

    class Sexo(models.TextChoices):
        FEMENINO = "F", "Mujer"
        MASCULINO = "M", "Hombre"

    TIEMPOS_COMIDA = ["Desayuno", "Colación", "Almuerzo", "Once", "Cena"]
    GRUPOS_FRECUENCIA = [
        ("verduras", "Verduras"), ("frutas", "Frutas"), ("lacteos", "Lácteos"),
        ("proteinas", "Carnes, huevo y legumbres"), ("cereales", "Pan y cereales"),
        ("azucaradas", "Bebidas azucaradas"), ("dulces", "Dulces y snacks"),
    ]
    FRECUENCIAS = ["Nunca", "1–2 por semana", "3–5 por semana", "Diario"]
    PLIEGUES = [
        ("triceps", "Tríceps"), ("subescapular", "Subescapular"), ("supraespinal", "Supraespinal"),
        ("abdominal", "Abdominal"), ("muslo", "Muslo frontal"), ("pantorrilla", "Pantorrilla"),
    ]
    FACTORES_ACTIVIDAD = [
        (Decimal("1.200"), "Sedentaria"), (Decimal("1.375"), "Ligera (1–3 días)"),
        (Decimal("1.550"), "Moderada (3–5 días)"), (Decimal("1.725"), "Intensa (6–7 días)"),
    ]
    AJUSTES = [(-15, "Bajar grasa (−15%)"), (0, "Mantener"), (10, "Ganar masa (+10%)")]

    socio = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="evaluaciones_nutricionales")
    profesional = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="evaluaciones_nutricionales_hechas")
    fecha = models.DateTimeField(default=timezone.now)
    tipo = models.CharField(max_length=10, choices=Tipo.choices, default=Tipo.INICIAL)

    # Anamnesis
    motivo = models.TextField(blank=True, verbose_name="Motivo de consulta")
    objetivo = models.CharField(max_length=20, choices=Objetivo.choices, blank=True)
    enfermedades = models.CharField(max_length=200, blank=True)
    medicamentos = models.CharField(max_length=200, blank=True)
    alergias = models.CharField(max_length=200, blank=True, verbose_name="Alergias o intolerancias")
    actividad_fisica = models.CharField(max_length=200, blank=True, verbose_name="Actividad física")
    sueno = models.CharField(max_length=100, blank=True, verbose_name="Sueño")
    agua = models.CharField(max_length=100, blank=True, verbose_name="Agua al día")
    alcohol_tabaco = models.CharField(max_length=100, blank=True, verbose_name="Alcohol y tabaco")

    # Encuesta alimentaria
    recordatorio_24h = models.JSONField(default=list, blank=True, help_text='[{"tiempo": "Desayuno", "hora": "07:30", "detalle": "..."}]')
    frecuencia_consumo = models.JSONField(default=dict, blank=True, help_text='{"verduras": 3, ...} índice de FRECUENCIAS')

    # Antropometría y bioimpedancia
    peso_kg = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True, verbose_name="Peso (kg)")
    talla_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True, verbose_name="Talla (cm)")
    cintura_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True, verbose_name="Cintura (cm)")
    cadera_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True, verbose_name="Cadera (cm)")
    pliegues = models.JSONField(default=dict, blank=True, help_text='{"triceps": 14.0, ...} en mm (protocolo ISAK).')
    grasa_pct = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True, verbose_name="% grasa corporal")
    masa_muscular_kg = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True, verbose_name="Masa muscular (kg)")
    agua_pct = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True, verbose_name="Agua corporal (%)")
    grasa_visceral = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Grasa visceral (nivel)")
    edad_metabolica = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Edad metabólica")

    # Requerimiento
    sexo = models.CharField(max_length=1, choices=Sexo.choices, blank=True)
    edad = models.PositiveSmallIntegerField(null=True, blank=True)
    factor_actividad = models.DecimalField(max_digits=4, decimal_places=3, default=Decimal("1.550"))
    ajuste_calorico = models.SmallIntegerField(default=0, help_text="Porcentaje sobre el gasto total: −15, 0 o +10.")
    kcal_meta = models.PositiveIntegerField(null=True, blank=True)
    proteinas_g = models.PositiveIntegerField(null=True, blank=True)
    carbohidratos_g = models.PositiveIntegerField(null=True, blank=True)
    grasas_g = models.PositiveIntegerField(null=True, blank=True)

    diagnostico = models.TextField(blank=True, verbose_name="Diagnóstico nutricional")
    adherencia = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(100)], verbose_name="Cumplimiento de la pauta (%)",
    )

    class Meta:
        ordering = ["-fecha", "-id"]
        verbose_name = "Evaluación nutricional"
        verbose_name_plural = "Evaluaciones nutricionales"

    def __str__(self):
        return f"{self.get_tipo_display()} de {self.socio} ({self.fecha:%d/%m/%Y})"

    @property
    def imc(self):
        if self.peso_kg and self.talla_cm:
            return round(float(self.peso_kg) / (float(self.talla_cm) / 100) ** 2, 1)
        return None

    @property
    def imc_clasificacion(self):
        imc = self.imc
        if imc is None:
            return ""
        if imc < 18.5:
            return "Bajo peso"
        if imc < 25:
            return "Normal"
        if imc < 30:
            return "Sobrepeso"
        return "Obesidad"

    @property
    def icc(self):
        if self.cintura_cm and self.cadera_cm:
            return round(float(self.cintura_cm) / float(self.cadera_cm), 2)
        return None

    @property
    def suma_pliegues(self):
        valores = [float(v) for v in self.pliegues.values() if v not in (None, "")]
        return round(sum(valores), 1) if valores else None

    def calcular_requerimiento(self):
        """Mifflin-St Jeor × factor de actividad ± ajuste; proteína 1,8 g/kg, grasa 25% y el resto carbohidratos."""
        if not (self.peso_kg and self.talla_cm and self.edad and self.sexo):
            return
        peso, talla = float(self.peso_kg), float(self.talla_cm)
        tmb = 10 * peso + 6.25 * talla - 5 * self.edad + (5 if self.sexo == self.Sexo.MASCULINO else -161)
        kcal = tmb * float(self.factor_actividad) * (1 + self.ajuste_calorico / 100)
        self.kcal_meta = round(kcal)
        self.proteinas_g = round(1.8 * peso)
        self.grasas_g = round(kcal * 0.25 / 9)
        self.carbohidratos_g = max(0, round((kcal - self.proteinas_g * 4 - kcal * 0.25) / 4))


class PlanNutricional(models.Model):
    """Pauta de alimentación por porciones de intercambio que la nutricionista arma y
    entrega al socio. El último plan enviado es el vigente."""

    TIEMPOS = ["Desayuno", "Colación", "Almuerzo", "Once", "Cena"]
    # Valores referenciales por porción: kcal y proteínas (g). La nutricionista ajusta las porciones, no estos valores.
    GRUPOS = [
        ("cereales", "Cereales, papa y legumbres", 140, 3),
        ("verduras", "Verduras", 30, 2),
        ("frutas", "Frutas", 65, 1),
        ("lacteos", "Lácteos descremados", 70, 7),
        ("carnes", "Carnes magras y huevo", 65, 11),
        ("aceites", "Aceites", 45, 0),
        ("grasas", "Palta y frutos secos", 175, 5),
    ]

    socio = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="planes_nutricionales")
    profesional = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="planes_nutricionales_creados")
    fecha = models.DateTimeField(auto_now_add=True)
    kcal_meta = models.PositiveIntegerField(verbose_name="Meta de calorías del día")
    proteinas_meta = models.PositiveIntegerField(null=True, blank=True, verbose_name="Meta de proteínas (g)")
    porciones = models.JSONField(default=dict, blank=True, help_text='{"cereales": [2, 0, 2, 1, 0], ...} por tiempo de comida.')
    menu = models.JSONField(default=dict, blank=True, help_text='{"Desayuno": "Pan integral con huevo", ...}')
    recomendaciones = models.TextField(blank=True, help_text="Una por línea.")

    class Meta:
        ordering = ["-fecha", "-id"]
        verbose_name = "Plan nutricional"
        verbose_name_plural = "Planes nutricionales"

    def __str__(self):
        return f"Plan de {self.socio} ({self.kcal_meta} kcal, {self.fecha:%d/%m/%Y})"

    @property
    def recomendaciones_lista(self):
        return [linea.strip() for linea in self.recomendaciones.splitlines() if linea.strip()]

    def filas(self):
        """Tabla de porciones por grupo y tiempo de comida, con totales de energía y proteína."""
        filas = []
        for clave, nombre, kcal, prot in self.GRUPOS:
            valores = list(self.porciones.get(clave, []))[: len(self.TIEMPOS)]
            valores += [0] * (len(self.TIEMPOS) - len(valores))
            filas.append({"clave": clave, "nombre": nombre, "kcal": kcal, "prot": prot, "valores": valores, "total": sum(valores)})
        return filas

    def totales(self):
        filas = self.filas()
        return {
            "kcal": sum(f["total"] * f["kcal"] for f in filas),
            "proteinas": sum(f["total"] * f["prot"] for f in filas),
        }

    def por_comida(self):
        """Para el socio: qué lleva cada comida, en porciones y con el ejemplo de menú."""
        filas = self.filas()
        comidas = []
        for i, tiempo in enumerate(self.TIEMPOS):
            porciones = [f"{f['valores'][i]} {f['nombre'].lower()}" for f in filas if f["valores"][i]]
            ejemplo = self.menu.get(tiempo, "")
            if porciones or ejemplo:
                comidas.append({"tiempo": tiempo, "porciones": porciones, "ejemplo": ejemplo})
        return comidas


class PerfilKinesiologo(models.Model):
    """Tarifas y datos de cobro propios de un kinesiólogo. El dinero de estos servicios
    no pasa por la caja del gimnasio: el profesional administra sus propios precios y
    aprueba sus propios pagos."""

    profesional = models.OneToOneField(
        Usuario, on_delete=models.CASCADE, related_name="perfil_kinesiologo",
        limit_choices_to={"rol": Usuario.Rol.KINESIOLOGO},
    )
    tarifa_sesion_individual = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)],
    )
    tarifa_pack_5 = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Tarifa pack de 5 sesiones",
        validators=[MinValueValidator(0)],
    )
    tarifa_pack_10 = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Tarifa pack de 10 sesiones",
        validators=[MinValueValidator(0)],
    )
    banco = models.CharField(max_length=100, blank=True)
    tipo_cuenta = models.CharField(max_length=50, blank=True)
    numero_cuenta = models.CharField(max_length=50, blank=True)
    titular_nombre = models.CharField(max_length=100, blank=True)
    rut_titular = models.CharField(max_length=12, blank=True)
    alias_o_link_pago = models.CharField(
        max_length=255, blank=True,
        help_text="Alias de transferencia o link de cobro externo (Mercado Pago personal, Webpay, etc.), opcional.",
    )

    class Meta:
        verbose_name = "Perfil de kinesiólogo"
        verbose_name_plural = "Perfiles de kinesiólogos"

    def __str__(self):
        return f"Tarifas de {self.profesional}"

    @classmethod
    def get_o_crear(cls, profesional):
        obj, _ = cls.objects.get_or_create(profesional=profesional)
        return obj


class PagoServicioKine(models.Model):
    """Un cobro directo de un kinesiólogo a un cliente, fuera de la caja del gimnasio."""

    class TipoServicio(models.TextChoices):
        INDIVIDUAL = "individual", "Sesión individual"
        PACK_5 = "pack_5", "Pack 5 sesiones"
        PACK_10 = "pack_10", "Pack 10 sesiones"

    class MetodoPago(models.TextChoices):
        TRANSFERENCIA = "transferencia", "Transferencia"
        EFECTIVO_DIRECTO = "efectivo_directo", "Efectivo directo"
        TARJETA_DIRECTA = "tarjeta_directa", "Tarjeta directa"

    class Estado(models.TextChoices):
        PENDIENTE = "pendiente_aprobacion", "Pendiente de aprobación"
        APROBADO = "aprobado", "Aprobado"
        RECHAZADO = "rechazado", "Rechazado"

    cliente = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="pagos_kinesiologia")
    kinesiologo = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="pagos_recibidos_kinesiologia")
    servicio_tipo = models.CharField(max_length=12, choices=TipoServicio.choices)
    sesiones_otorgadas = models.PositiveSmallIntegerField(default=1)
    monto = models.DecimalField(max_digits=10, decimal_places=2)
    metodo_pago = models.CharField(max_length=20, choices=MetodoPago.choices, default=MetodoPago.TRANSFERENCIA)
    comprobante_pago = models.FileField(upload_to="comprobantes_kine/", storage=almacenamiento_privado, blank=True, null=True)
    estado = models.CharField(max_length=22, choices=Estado.choices, default=Estado.PENDIENTE)
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha_creacion"]
        verbose_name = "Pago de servicio de kinesiología"
        verbose_name_plural = "Pagos de servicios de kinesiología"

    def __str__(self):
        return f"{self.cliente} → {self.kinesiologo} ({self.get_servicio_tipo_display()})"


class SaldoSesionesKinesiologia(models.Model):
    """Cuántas sesiones de kinesiología le quedan disponibles a un cliente con un
    kinesiólogo en particular, acumuladas al aprobarse sus pagos."""

    cliente = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="saldos_kinesiologia")
    kinesiologo = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="saldos_pacientes")
    sesiones_disponibles = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ("cliente", "kinesiologo")
        verbose_name = "Saldo de sesiones de kinesiología"
        verbose_name_plural = "Saldos de sesiones de kinesiología"

    def __str__(self):
        return f"{self.cliente} — {self.sesiones_disponibles} sesión(es) con {self.kinesiologo}"


# ---------- Consejos ----------

class Consejo(models.Model):
    class Tipo(models.TextChoices):
        MOTIVACION = "motivacion", "Motivación"
        SABIAS_QUE = "sabias_que", "¿Sabías qué?"

    class Categoria(models.TextChoices):
        DIETA = "dieta", "Dieta"
        EJERCICIO = "ejercicio", "Ejercicio"
        GENERAL = "general", "General"

    tipo = models.CharField(max_length=12, choices=Tipo.choices)
    categoria = models.CharField(max_length=10, choices=Categoria.choices, default=Categoria.GENERAL)
    texto = models.CharField(max_length=300)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["tipo", "categoria"]

    def __str__(self):
        return self.texto[:60]


# ---------- Contenido del sitio (landing pública) ----------

class FotoGaleria(models.Model):
    titulo = models.CharField(max_length=100, blank=True)
    imagen = models.ImageField(upload_to="galeria/")
    orden = models.PositiveSmallIntegerField(default=0)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["orden", "id"]
        verbose_name = "Foto de galería"
        verbose_name_plural = "Galería"

    def __str__(self):
        return self.titulo or f"Foto {self.pk}"


class MiembroEquipo(models.Model):
    class Cargo(models.TextChoices):
        PERSONAL_TRAINER = "personal_trainer", "Personal Trainer"
        KINESIOLOGO = "kinesiologo", "Kinesiólogo"
        NUTRICIONISTA = "nutricionista", "Nutricionista"

    nombre = models.CharField(max_length=100)
    cargo = models.CharField(
        max_length=100, blank=True, choices=Cargo.choices,
        help_text="Rol dentro del gimnasio.",
    )
    foto = models.ImageField(upload_to="equipo/", blank=True, null=True)
    bio = models.CharField(
        max_length=280, blank=True,
        help_text="Frase corta sobre esta persona (especialidad, certificaciones, etc.).",
    )
    instagram_url = models.URLField(blank=True, default="")
    usuario = models.OneToOneField(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True, related_name="miembro_equipo",
        help_text="Cuenta para iniciar sesión, creada automáticamente si el cargo es Kinesiólogo o Nutricionista.",
    )
    orden = models.PositiveSmallIntegerField(default=0)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["orden", "id"]
        verbose_name = "Miembro del equipo"
        verbose_name_plural = "Equipo"

    def __str__(self):
        return f"{self.nombre} — {self.get_cargo_display()}" if self.cargo else self.nombre


class ConfiguracionSitio(models.Model):
    hero_imagen = models.ImageField(upload_to="sitio/", blank=True, help_text="Fotografía propia para reemplazar la portada editorial.")
    horas_cancelacion = models.PositiveSmallIntegerField(default=12, validators=[MaxValueValidator(168)], help_text="Anticipación mínima para cancelar o reagendar una cita.")
    terminos = models.TextField(blank=True, help_text="Condiciones de membresía y uso que aceptará el socio.")
    privacidad = models.TextField(blank=True, help_text="Política de privacidad del gimnasio.")
    nombre_gimnasio = models.CharField(
        max_length=100, blank=True, default="",
        help_text="Nombre del gimnasio que se muestra en la página principal y el pie de página.",
    )
    logo = models.ImageField(
        upload_to="sitio/", blank=True, null=True,
        help_text="Logo del gimnasio. Se muestra en la barra de navegación, el pie de página y la pantalla de inicio de sesión.",
    )
    hero_titulo = models.CharField(
        max_length=200, blank=True, default="",
        help_text="Título grande de la portada (hero). Si lo dejas vacío se usa un texto por defecto.",
    )
    hero_subtitulo = models.CharField(
        max_length=300, blank=True, default="",
        help_text="Frase bajo el título de la portada.",
    )
    quienes_somos = models.TextField(
        blank=True, default="",
        help_text="Texto que se muestra en la sección 'Quiénes somos' de la página principal.",
    )
    horario_semana = models.CharField(
        max_length=100, blank=True, default="",
        help_text="Horario de lunes a viernes. Ej: Lun a Vie 06:00 - 23:00",
    )
    horario_finde = models.CharField(
        max_length=100, blank=True, default="",
        help_text="Horario de fin de semana. Ej: Sáb y Dom 08:00 - 20:00",
    )
    instagram_url = models.URLField(blank=True, default="", help_text="Link a tu perfil de Instagram.")
    whatsapp = models.CharField(
        max_length=20, blank=True, default="",
        help_text="Número de WhatsApp con código de país, solo dígitos. Ej: 56912345678",
    )
    direccion = models.CharField(
        max_length=255, blank=True, default="",
        help_text="Dirección del gimnasio. Se usa para mostrar el mapa en la página principal.",
    )
    telefono_contacto = models.CharField(max_length=20, blank=True)
    email_contacto = models.EmailField(blank=True)

    banco = models.CharField(max_length=100, blank=True)
    tipo_cuenta = models.CharField(max_length=50, blank=True)
    numero_cuenta = models.CharField(max_length=50, blank=True)
    titular_cuenta = models.CharField(max_length=100, blank=True)
    rut_titular = models.CharField(max_length=12, blank=True)
    email_transferencia = models.EmailField(blank=True)

    class Meta:
        verbose_name = "Configuración del sitio"
        verbose_name_plural = "Configuración del sitio"

    def __str__(self):
        return "Configuración del sitio"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        pass

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class EvaluacionFisica(models.Model):
    """Control físico periódico registrado por el coach o un profesional. Los datos de
    composición corporal suelen venir de la balanza de bioimpedancia."""

    usuario = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="evaluaciones_fisicas")
    profesional = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True, related_name="evaluaciones_realizadas",
    )
    fecha = models.DateField(default=date.today)
    altura_cm = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True, verbose_name="Altura (cm)")
    peso_kg = models.DecimalField(max_digits=5, decimal_places=1, verbose_name="Peso (kg)")
    grasa_porcentaje = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True, verbose_name="% grasa")
    musculo_porcentaje = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True, verbose_name="% músculo")
    masa_muscular_kg = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    kcal = models.PositiveIntegerField(null=True, blank=True, verbose_name="Kcal (metabolismo basal)")
    edad_biologica = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Edad biológica")
    grasa_visceral = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Grasa visceral")
    notas = models.CharField(max_length=300, blank=True)

    # Filas de la tabla de progreso: (campo, nombre, unidad, qué dirección es mejora).
    # "baja"/"sube" pintan verde o rojo; None muestra el cambio sin juzgarlo (el peso depende del objetivo).
    METRICAS = [
        ("altura_cm", "Altura", "cm", None),
        ("peso_kg", "Peso", "kg", None),
        ("imc", "IMC", "", None),
        ("grasa_porcentaje", "% Graso", "%", "baja"),
        ("musculo_porcentaje", "% Muscular", "%", "sube"),
        ("kcal", "Kcal", "", "sube"),
        ("edad_biologica", "Edad bio", "años", "baja"),
        ("grasa_visceral", "Visceral", "", "baja"),
    ]

    class Meta:
        ordering = ["-fecha", "-id"]
        verbose_name = "Evaluación física"
        verbose_name_plural = "Evaluaciones físicas"

    def __str__(self):
        return f"{self.usuario} - {self.fecha} ({self.peso_kg} kg)"

    @property
    def imc(self):
        if not self.altura_cm or not self.peso_kg:
            return None
        metros = self.altura_cm / 100
        return round(self.peso_kg / (metros * metros), 1)


class Anamnesis(models.Model):
    """Ficha de ingreso que llena el coach: salud, hábitos y nutrición del socio.
    Es una sola por socio y se actualiza cuando algo cambia."""

    class Nivel(models.TextChoices):
        BAJO = "bajo", "Bajo"
        MODERADO = "moderado", "Moderado"
        ALTO = "alto", "Alto"

    class Respuesta(models.TextChoices):
        SI = "si", "Sí"
        NO = "no", "No"
        A_VECES = "a_veces", "Más o menos"

    socio = models.OneToOneField(Usuario, on_delete=models.CASCADE, related_name="anamnesis")
    actualizada_por = models.ForeignKey(Usuario, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    actualizada = models.DateTimeField(auto_now=True)

    sexo = models.CharField(max_length=1, choices=[("F", "Femenino"), ("M", "Masculino")], blank=True)
    fecha_nacimiento = models.DateField(null=True, blank=True)
    contacto_emergencia = models.CharField(max_length=120, blank=True, verbose_name="En caso de emergencia llamar a")
    profesion = models.CharField(max_length=120, blank=True, verbose_name="Profesión o trabajo")

    tiene_alergias = models.BooleanField(null=True, verbose_name="¿Alergias?")
    alergias = models.CharField(max_length=200, blank=True, verbose_name="¿Cuáles?")
    patologias = models.CharField(max_length=200, blank=True, verbose_name="Patologías o enfermedades hereditarias")
    lesiones = models.CharField(max_length=200, blank=True, verbose_name="Lesiones")

    primera_vez_gimnasio = models.BooleanField(null=True, verbose_name="¿Primera vez en un gimnasio?")
    actividad_fisica = models.CharField(max_length=10, choices=Nivel.choices, blank=True, verbose_name="Actividad física")
    transporte = models.CharField(max_length=80, blank=True, verbose_name="Cómo se traslada")
    horas_trabajo = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True, verbose_name="Horas de trabajo al día")
    horas_sueno = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True, verbose_name="Horas de sueño")

    comidas_dia = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Comidas al día")
    frutas_verduras = models.CharField(max_length=10, choices=Nivel.choices, blank=True, verbose_name="Frutas y verduras a la semana")
    alcohol = models.BooleanField(null=True, verbose_name="¿Bebe alcohol?")
    alcohol_cantidad = models.CharField(max_length=80, blank=True, verbose_name="Cantidad por semana")
    fuma = models.BooleanField(null=True, verbose_name="¿Fuma?")
    fuma_cantidad = models.CharField(max_length=80, blank=True, verbose_name="Cantidad por semana")
    alimentacion_sana = models.CharField(max_length=10, choices=Respuesta.choices, blank=True, verbose_name="¿Se alimenta de forma sana?")

    class Meta:
        verbose_name = "Anamnesis"
        verbose_name_plural = "Anamnesis"

    def __str__(self):
        return f"Anamnesis de {self.socio}"

    @property
    def edad(self):
        if not self.fecha_nacimiento:
            return None
        hoy = date.today()
        n = self.fecha_nacimiento
        return hoy.year - n.year - ((hoy.month, hoy.day) < (n.month, n.day))

    @property
    def alertas(self):
        """Lo que un kine o una nutri deben saber antes de atender."""
        items = []
        if self.lesiones:
            items.append(("Lesión", self.lesiones))
        if self.patologias and self.patologias.strip().lower() not in ("no", "ninguna", "ninguno", "-"):
            items.append(("Patologías", self.patologias))
        if self.tiene_alergias and self.alergias:
            items.append(("Alergias", self.alergias))
        return items


# ---------- Panel de profesionales (kinesiólogo, nutricionista) ----------

class NotaProfesional(models.Model):
    """Una consulta de un profesional (kinesiólogo o nutricionista) con un socio:
    el motivo, qué se hizo, las recomendaciones que se le dejan y la próxima cita."""

    class Tipo(models.TextChoices):
        EVALUACION_INICIAL = "evaluacion_inicial", "Evaluación inicial"
        CONTROL = "control", "Control"
        TRATAMIENTO = "tratamiento", "Sesión de tratamiento"
        ALTA = "alta", "Alta"

    TECNICAS = [
        "Ejercicio terapéutico", "Terapia manual", "Electroterapia (TENS)", "Ultrasonido", "Crioterapia",
        "Termoterapia", "Vendaje neuromuscular", "Masoterapia", "Evaluación antropométrica", "Educación alimentaria",
    ]

    profesional = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="notas_escritas")
    socio = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="notas_recibidas")
    tipo = models.CharField(max_length=20, choices=Tipo.choices, default=Tipo.CONTROL)
    texto = models.TextField(verbose_name="Motivo / lo que cuenta el paciente", help_text="Por qué viene y cómo ha estado.")
    tecnicas = models.JSONField(default=list, blank=True)
    que_se_hizo = models.TextField(blank=True, verbose_name="Detalle de la atención")
    recomendaciones = models.TextField(blank=True, help_text="Una por línea.")
    recomendaciones_visibles = models.BooleanField(
        default=True, verbose_name="El paciente ve las recomendaciones en su cuenta",
    )
    proxima_cita = models.DateField(null=True, blank=True, help_text="Fecha de la próxima cita (opcional).")
    proxima_cita_hora = models.TimeField(null=True, blank=True)
    fecha = models.DateTimeField(auto_now_add=True)

    @property
    def recomendaciones_lista(self):
        return [linea.strip() for linea in self.recomendaciones.splitlines() if linea.strip()]

    class Meta:
        ordering = ["-fecha"]

    def __str__(self):
        return f"Consulta de {self.profesional} a {self.socio} ({self.fecha:%d/%m/%Y})"


# Los documentos clínicos no van a MEDIA (que es público): se guardan aparte y solo
# se entregan por una vista que revisa permisos.
class DocumentoPaciente(models.Model):
    """Un archivo de la ficha clínica (examen, imagen, informe…) subido por un profesional."""

    class Tipo(models.TextChoices):
        EXAMEN = "examen", "Examen de laboratorio"
        IMAGEN = "imagen", "Imagenología (Rx, eco, RM)"
        INFORME = "informe", "Informe médico"
        DERIVACION = "derivacion", "Orden o derivación"
        FOTO = "foto", "Foto clínica"
        OTRO = "otro", "Otro"

    socio = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="documentos_clinicos")
    subido_por = models.ForeignKey(Usuario, on_delete=models.SET_NULL, null=True, related_name="documentos_subidos")
    archivo = models.FileField(upload_to="documentos/%Y/%m/", storage=almacenamiento_privado)
    nombre = models.CharField(max_length=120)
    tipo = models.CharField(max_length=12, choices=Tipo.choices, default=Tipo.EXAMEN)
    nota = models.CharField(max_length=200, blank=True)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha"]
        verbose_name = "Documento clínico"
        verbose_name_plural = "Documentos clínicos"

    def __str__(self):
        return f"{self.nombre} ({self.socio})"

    @property
    def extension(self):
        return self.archivo.name.rsplit(".", 1)[-1].lower() if "." in self.archivo.name else ""

    @property
    def es_imagen(self):
        return self.extension in ("jpg", "jpeg", "png", "webp")


class HorarioOcupado(ValidationError):
    pass


class Cita(models.Model):
    """Un bloque en la agenda del kinesiólogo o la nutricionista: una cita con un
    paciente o, si no tiene socio, una hora bloqueada (almuerzo, trámite, etc.)."""

    class Estado(models.TextChoices):
        AGENDADA = "agendada", "Agendada"
        PENDIENTE = "pendiente", "Por confirmar"
        ATENDIDA = "atendida", "Atendida"
        NO_ASISTIO = "no_asistio", "No asistió"
        CANCELADA = "cancelada", "Cancelada"

    profesional = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="citas_agenda")
    socio = models.ForeignKey(
        Usuario, on_delete=models.CASCADE, null=True, blank=True, related_name="citas",
        help_text="Vacío si es una hora bloqueada.",
    )
    fecha = models.DateField()
    hora = models.TimeField(null=True, blank=True, help_text="Vacía si se agendó solo el día.")
    duracion_minutos = models.PositiveSmallIntegerField(default=60, validators=[MinValueValidator(15), MaxValueValidator(180)])
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.AGENDADA)
    motivo = models.CharField(max_length=120, blank=True)
    creada = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["fecha", "hora", "id"]
        constraints = [models.UniqueConstraint(
            fields=["profesional", "fecha", "hora"],
            condition=~models.Q(estado="cancelada") & models.Q(hora__isnull=False),
            name="cita_horario_no_cancelado_unico",
        )]

    def __str__(self):
        quien = self.socio or "Bloqueo"
        return f"{quien} con {self.profesional} el {self.fecha:%d/%m/%Y} {self.hora or ''}"

    @classmethod
    def bloquear_agenda(cls, profesional_id, socio_id=None):
        # Orden compartido por reservas, reprogramaciones y cancelaciones.
        ids = [pk for pk in (profesional_id, socio_id) if pk is not None]
        list(Usuario.objects.filter(pk__in=ids).order_by('pk').select_for_update())

    @transaction.atomic
    def save(self, *args, **kwargs):
        # Serializa las agendas del profesional y del socio, incluso entre profesionales.
        self.hora = self._meta.get_field("hora").to_python(self.hora)
        self.fecha = self._meta.get_field("fecha").to_python(self.fecha)
        self.bloquear_agenda(self.profesional_id, self.socio_id)
        if self.hora is not None and self.estado != self.Estado.CANCELADA:
            agendas = models.Q(profesional_id=self.profesional_id)
            if self.socio_id:
                agendas |= models.Q(socio_id=self.socio_id, hora__isnull=False)
            ocupadas = type(self).objects.filter(agendas, fecha=self.fecha).exclude(
                estado=self.Estado.CANCELADA).exclude(pk=self.pk)
            inicio = self.hora.hour * 60 + self.hora.minute
            fin = inicio + self.duracion_minutos
            if fin > 24 * 60 or any(c.hora is None or (
                inicio < c.hora.hour * 60 + c.hora.minute + c.duracion_minutos
                and fin > c.hora.hour * 60 + c.hora.minute
            ) for c in ocupadas):
                raise HorarioOcupado("El profesional o el socio ya tiene ese horario ocupado. Elige otra hora.")
        return super().save(*args, **kwargs)

    @property
    def es_bloqueo(self):
        return self.socio_id is None

    @property
    def puede_cambiar_socio(self):
        from datetime import datetime, time, timedelta
        inicio = timezone.make_aware(datetime.combine(self.fecha, self.hora or time.min))
        return self.estado in (self.Estado.AGENDADA, self.Estado.PENDIENTE) and inicio >= timezone.now() + timedelta(hours=ConfiguracionSitio.get_solo().horas_cancelacion)

    @classmethod
    @transaction.atomic
    def agendar(cls, profesional, socio, fecha, hora, motivo=""):
        """Crea la cita si ese paciente no tiene ya una agendada ese día con este profesional;
        si la tenía, le actualiza la hora."""
        if not fecha:
            return None
        cls.bloquear_agenda(profesional.pk, socio.pk if socio else None)
        cita = cls.objects.filter(profesional=profesional, socio=socio, fecha=fecha, estado=cls.Estado.AGENDADA).first()
        if cita:
            if hora and cita.hora != hora:
                cita.hora = hora
                cita.save(update_fields=["hora"])
            return cita
        return cls.objects.create(profesional=profesional, socio=socio, fecha=fecha, hora=hora, motivo=motivo)

    @classmethod
    def marcar_atendida(cls, profesional, socio, fecha):
        cls.objects.filter(
            profesional=profesional, socio=socio, fecha=fecha, estado=cls.Estado.AGENDADA,
        ).update(estado=cls.Estado.ATENDIDA)


class DisponibilidadProfesional(models.Model):
    profesional = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="disponibilidad")
    dia_semana = models.PositiveSmallIntegerField(choices=list(enumerate(["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"])))
    inicio = models.TimeField()
    fin = models.TimeField()
    duracion_minutos = models.PositiveSmallIntegerField(default=60, choices=[(30, "30 minutos"), (60, "60 minutos"), (90, "90 minutos")])
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ["dia_semana", "inicio"]
        constraints = [models.CheckConstraint(condition=models.Q(fin__gt=models.F("inicio")), name="disponibilidad_intervalo_valido")]

    def clean(self):
        if self.inicio and self.fin and self.fin <= self.inicio:
            raise ValidationError("La hora de término debe ser posterior al inicio.")
        if self.profesional_id and self.profesional.rol not in (Usuario.Rol.KINESIOLOGO, Usuario.Rol.NUTRICIONISTA):
            raise ValidationError("Selecciona un profesional de kinesiología o nutrición.")


class EventoAuditoria(models.Model):
    actor = models.ForeignKey(Usuario, null=True, on_delete=models.SET_NULL, related_name="acciones_auditadas")
    rol = models.CharField(max_length=20)
    accion = models.CharField(max_length=80)
    ruta = models.CharField(max_length=255)
    estado_http = models.PositiveSmallIntegerField()
    fecha = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-fecha"]


class Testimonio(models.Model):
    nombre_publico = models.CharField(max_length=100)
    texto = models.CharField(max_length=500)
    consentimiento_publicacion = models.BooleanField(default=False)
    activo = models.BooleanField(default=False)

    def __str__(self):
        return self.nombre_publico


class PreguntaFrecuente(models.Model):
    pregunta = models.CharField(max_length=200)
    respuesta = models.TextField()
    orden = models.PositiveSmallIntegerField(default=0)
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ["orden", "pk"]

    def __str__(self):
        return self.pregunta
