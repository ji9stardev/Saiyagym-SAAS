from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import (
    ConfiguracionSitio,
    Consejo,
    ContratacionServicio,
    Ejercicio,
    EvaluacionFisica,
    FotoGaleria,
    Membresia,
    MiembroEquipo,
    Pago,
    PagoServicioKine,
    PerfilKinesiologo,
    SaldoSesionesKinesiologia,
    SesionKinesiologia,
    CompraTienda,
    PedidoProducto,
    Plan,
    Producto,
    Rutina,
    RutinaEjercicio,
    ServicioAdicional,
    SesionEntrenamiento,
    Usuario,
)


class UsuarioAdmin(UserAdmin):
    model = Usuario
    ordering = ["rut"]
    list_display = ["rut", "codigo_socio", "nombre", "apellido", "rol", "activo"]
    list_filter = ["rol", "activo", "is_staff", "is_superuser"]
    fieldsets = (
        (None, {"fields": ("rut", "codigo_socio", "password")}),
        ("Datos personales", {"fields": ("nombre", "apellido", "email", "telefono")}),
        ("Permisos", {"fields": ("rol", "activo", "is_staff", "is_superuser", "groups", "user_permissions")}),
    )
    add_fieldsets = (
        (None, {
            "classes": ("wide",),
            "fields": ("rut", "codigo_socio", "nombre", "apellido", "password1", "password2", "rol"),
        }),
    )
    search_fields = ["rut", "codigo_socio", "nombre", "apellido"]


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):
    list_display = ["nombre", "precio", "duracion_meses", "activo"]
    list_filter = ["activo"]


@admin.register(Membresia)
class MembresiaAdmin(admin.ModelAdmin):
    list_display = ["usuario", "plan", "fecha_inicio", "fecha_fin", "estado"]
    list_filter = ["estado", "plan"]


@admin.register(Pago)
class PagoAdmin(admin.ModelAdmin):
    list_display = ["membresia", "periodo", "monto", "fecha_vencimiento", "fecha_pago", "estado", "metodo_pago"]
    list_filter = ["estado", "metodo_pago", "periodo"]


admin.site.register(Usuario, UsuarioAdmin)


class RutinaEjercicioInline(admin.TabularInline):
    model = RutinaEjercicio
    extra = 1


@admin.register(Ejercicio)
class EjercicioAdmin(admin.ModelAdmin):
    list_display = ["nombre", "grupo_muscular", "activo"]
    list_filter = ["grupo_muscular", "activo"]
    search_fields = ["nombre"]


@admin.register(Rutina)
class RutinaAdmin(admin.ModelAdmin):
    list_display = ["nombre", "usuario", "fecha_asignacion", "activa"]
    list_filter = ["activa"]
    search_fields = ["nombre", "usuario__rut", "usuario__nombre", "usuario__apellido"]
    inlines = [RutinaEjercicioInline]


@admin.register(SesionEntrenamiento)
class SesionEntrenamientoAdmin(admin.ModelAdmin):
    list_display = ["nombre_rutina", "usuario", "fecha_inicio", "fecha_fin"]
    list_filter = ["fecha_inicio"]
    search_fields = ["usuario__rut", "usuario__nombre", "usuario__apellido", "nombre_rutina"]


@admin.register(Producto)
class ProductoAdmin(admin.ModelAdmin):
    list_display = ["nombre", "precio", "stock", "activo"]
    list_filter = ["activo"]


@admin.register(PedidoProducto)
class PedidoProductoAdmin(admin.ModelAdmin):
    list_display = ["usuario", "producto", "cantidad", "fecha_solicitud", "estado"]
    list_filter = ["estado"]


class PedidoProductoInline(admin.TabularInline):
    model = PedidoProducto
    fields = ["producto", "cantidad", "precio_unitario"]
    extra = 0


@admin.register(CompraTienda)
class CompraTiendaAdmin(admin.ModelAdmin):
    list_display = ["pk", "usuario", "fecha", "total", "metodo", "estado"]
    list_filter = ["estado", "metodo"]
    inlines = [PedidoProductoInline]


@admin.register(ServicioAdicional)
class ServicioAdicionalAdmin(admin.ModelAdmin):
    list_display = ["nombre", "precio", "activo"]
    list_filter = ["activo"]


@admin.register(ContratacionServicio)
class ContratacionServicioAdmin(admin.ModelAdmin):
    list_display = ["usuario", "servicio", "fecha_solicitud", "estado"]
    list_filter = ["estado"]


@admin.register(Consejo)
class ConsejoAdmin(admin.ModelAdmin):
    list_display = ["texto", "tipo", "categoria", "activo"]
    list_filter = ["tipo", "categoria", "activo"]


@admin.register(EvaluacionFisica)
class EvaluacionFisicaAdmin(admin.ModelAdmin):
    list_display = ["usuario", "fecha", "peso_kg", "grasa_porcentaje", "masa_muscular_kg", "profesional"]
    list_filter = ["fecha"]


@admin.register(PerfilKinesiologo)
class PerfilKinesiologoAdmin(admin.ModelAdmin):
    list_display = ["profesional", "tarifa_sesion_individual", "tarifa_pack_5", "tarifa_pack_10"]


@admin.register(PagoServicioKine)
class PagoServicioKineAdmin(admin.ModelAdmin):
    list_display = ["cliente", "kinesiologo", "servicio_tipo", "monto", "estado", "fecha_creacion"]
    list_filter = ["estado", "servicio_tipo", "kinesiologo"]


@admin.register(SaldoSesionesKinesiologia)
class SaldoSesionesKinesiologiaAdmin(admin.ModelAdmin):
    list_display = ["cliente", "kinesiologo", "sesiones_disponibles"]
    list_filter = ["kinesiologo"]


@admin.register(FotoGaleria)
class FotoGaleriaAdmin(admin.ModelAdmin):
    list_display = ["titulo", "orden", "activo"]
    list_filter = ["activo"]


@admin.register(MiembroEquipo)
class MiembroEquipoAdmin(admin.ModelAdmin):
    list_display = ["nombre", "cargo", "orden", "activo"]
    list_filter = ["activo"]


@admin.register(ConfiguracionSitio)
class ConfiguracionSitioAdmin(admin.ModelAdmin):
    list_display = ["__str__", "direccion", "telefono_contacto"]

    def has_add_permission(self, request):
        return not ConfiguracionSitio.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SesionKinesiologia)
class SesionKinesiologiaAdmin(admin.ModelAdmin):
    list_display = ["fecha", "cliente", "kinesiologo", "asistio", "dolor_antes", "dolor_despues", "descontada"]
    list_filter = ["asistio", "kinesiologo"]
    search_fields = ["cliente__nombre", "cliente__apellido", "cliente__rut"]


# Las fichas y los cobros independientes se gestionan desde el rol clínico.
for modelo_privado in (SesionKinesiologia, EvaluacionFisica, PerfilKinesiologo, PagoServicioKine, SaldoSesionesKinesiologia):
    admin.site.unregister(modelo_privado)

from .models import Testimonio, PreguntaFrecuente, EventoAuditoria
admin.site.register(Testimonio)
admin.site.register(PreguntaFrecuente)

@admin.register(EventoAuditoria)
class EventoAuditoriaAdmin(admin.ModelAdmin):
    list_display = ['fecha', 'actor', 'rol', 'accion', 'estado_http']
    readonly_fields = ['fecha', 'actor', 'rol', 'accion', 'ruta', 'estado_http']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

UsuarioAdmin.fieldsets += (("Operación", {"fields": ("entrenador", "puede_registrar_cobros", "objetivo_mensual")}),)


def acceso_administrativo(request):
    return request.user.is_active and request.user.is_staff and request.user.rol == Usuario.Rol.ADMIN


admin.site.has_permission = acceso_administrativo
