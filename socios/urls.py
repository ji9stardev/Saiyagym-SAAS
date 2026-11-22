from django.contrib.auth import views as auth_views
from django.urls import path

from . import views
from .archivos import ComprobanteVerView
from .conciliacion import ConciliacionListView, ConciliarCobroView
from .operacion import ControlAccesoView, MisAsistenciasView
from .plataforma import (MiPaseView, RecepcionView, SocioOperativoView, CobroRecepcionView,
    AgendaOperativaView, PanelEntrenadorView, PersonalUpdateView, ReportesView, AuditoriaView, ObjetivoView)
from .reservas import ReservasView, DisponibilidadView, GestionCitaView
from django.views.generic import TemplateView

urlpatterns = [
    path("pagos/conciliacion/", ConciliacionListView.as_view(), name="conciliacion"),
    path("pagos/conciliacion/<str:tipo>/<int:pk>/", ConciliarCobroView.as_view(), name="conciliar_cobro"),
    path("recepcion/", RecepcionView.as_view(), name="recepcion"),
    path("recepcion/socios/<int:pk>/", SocioOperativoView.as_view(), name="socio_operativo"),
    path("recepcion/cobros/<int:pk>/", CobroRecepcionView.as_view(), name="cobro_recepcion"),
    path("agenda-operativa/", AgendaOperativaView.as_view(), name="agenda_operativa"),
    path("panel-entrenador/", PanelEntrenadorView.as_view(), name="panel_entrenador"),
    path("mi-pase/", MiPaseView.as_view(), name="mi_pase"),
    path("mi-objetivo/", ObjetivoView.as_view(), name="mi_objetivo"),
    path("mis-reservas/", ReservasView.as_view(), name="mis_reservas"),
    path("mi-disponibilidad/", DisponibilidadView.as_view(), name="disponibilidad"),
    path("citas/<int:pk>/gestionar/", GestionCitaView.as_view(), name="gestionar_cita"),
    path("personal/<int:pk>/editar/", PersonalUpdateView.as_view(), name="personal_update"),
    path("reportes/", ReportesView.as_view(), name="reportes"),
    path("auditoria/", AuditoriaView.as_view(), name="auditoria"),
    path("condiciones/", TemplateView.as_view(template_name="registration/condiciones.html"), name="condiciones"),
    path("acceso/", ControlAccesoView.as_view(), name="control_acceso"),
    path("mis-asistencias/", MisAsistenciasView.as_view(), name="mis_asistencias"),
    path("comprobantes/<str:tipo>/<int:pk>/", ComprobanteVerView.as_view(), name="comprobante_ver"),
    path("", views.InicioView.as_view(), name="inicio"),
    path("panel/", views.DashboardView.as_view(), name="dashboard"),
    path("login/", views.GimnasioLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(next_page="login"), name="logout"),
    path("cambiar-contrasena/", views.CambiarContrasenaView.as_view(), name="cambiar_contrasena"),
    path("recuperar-contrasena/", views.RecuperarContrasenaView.as_view(), name="recuperar_contrasena"),
    path("recuperar-contrasena/enviado/", views.RecuperarEnviadoView.as_view(), name="recuperar_enviado"),
    path("recuperar-contrasena/<uidb64>/<token>/", views.RecuperarNuevaView.as_view(), name="recuperar_nueva"),
    path("recuperar-contrasena/listo/", views.RecuperarListoView.as_view(), name="recuperar_listo"),
    path("usuarios/<int:pk>/restablecer-contrasena/", views.AdminRestablecerContrasenaView.as_view(), name="restablecer_contrasena"),
    path("mi-cuenta/", views.MiCuentaView.as_view(), name="mi_cuenta"),
    path("mi-plan-nutricional/", views.MiPlanNutricionalView.as_view(), name="mi_plan_nutricional"),
    path("registro/", views.RegistroPaso1View.as_view(), name="registro"),
    path("registro/contrasena/", views.RegistroPaso2View.as_view(), name="registro_paso2"),
    path("pagos/<int:pk>/metodo/", views.SeleccionarMetodoPagoView.as_view(), name="seleccionar_pago"),
    path("pagos/<int:pk>/metodo/efectivo/", views.PagoEfectivoView.as_view(), name="pago_efectivo"),
    path("pagos/<int:pk>/metodo/transferencia/", views.PagoTransferenciaView.as_view(), name="pago_transferencia"),
    path("pagos/<int:pk>/metodo/mercadopago/", views.PagoMercadoPagoView.as_view(), name="pago_mercadopago"),
    path("pagos/<int:pk>/metodo/mercadopago/procesar/", views.PagoMercadoPagoProcesarView.as_view(), name="pago_mercadopago_procesar"),
    path("pagos/<int:pk>/metodo/mercadopago/retorno/", views.MercadoPagoRetornoView.as_view(), name="mercadopago_retorno"),
    path("mercadopago/webhook/", views.MercadoPagoWebhookView.as_view(), name="mercadopago_webhook"),
    path("socios/", views.SocioListView.as_view(), name="socio_list"),
    path("socios/<int:pk>/evaluacion/", views.SocioEvaluacionView.as_view(), name="socio_evaluacion"),
    path("socios/<int:pk>/anamnesis/", views.AnamnesisUpdateView.as_view(), name="anamnesis_editar"),
    path("socios/<int:pk>/evaluacion/nueva/", views.EvaluacionFisicaFormView.as_view(), name="evaluacion_fisica_nueva"),
    path("evaluaciones/<int:evaluacion_pk>/editar/", views.EvaluacionFisicaFormView.as_view(), name="evaluacion_fisica_editar"),
    path("socios/nuevo/", views.SocioCreateView.as_view(), name="socio_create"),
    path("socios/<int:pk>/", views.SocioDetailView.as_view(), name="socio_detail"),
    path("socios/<int:pk>/editar/", views.SocioUpdateView.as_view(), name="socio_update"),
    path("planes/", views.PlanListView.as_view(), name="plan_list"),
    path("planes/nuevo/", views.PlanCreateView.as_view(), name="plan_create"),
    path("planes/<int:pk>/editar/", views.PlanUpdateView.as_view(), name="plan_update"),
    path("planes/<int:pk>/eliminar/", views.PlanDeleteView.as_view(), name="plan_delete"),
    path("membresias/nueva/", views.MembresiaCreateView.as_view(), name="membresia_create"),
    path("membresias/<int:pk>/editar/", views.MembresiaUpdateView.as_view(), name="membresia_update"),
    path("pagos/", views.PagoListView.as_view(), name="pago_list"),
    path("pagos/pendientes/", views.PagosPendientesListView.as_view(), name="pagos_pendientes"),
    path("pagos/nuevo/", views.PagoCreateView.as_view(), name="pago_create"),
    path("pagos/<int:pk>/editar/", views.PagoUpdateView.as_view(), name="pago_update"),
    path("pagos/<int:pk>/pagar/", views.PagoMarcarPagadoView.as_view(), name="pago_marcar_pagado"),
    path("pagos/<int:pk>/rechazar/", views.PagoRechazarComprobanteView.as_view(), name="pago_rechazar"),

    # Rutinas (admin)
    path("ejercicios/", views.EjercicioListView.as_view(), name="ejercicio_list"),
    path("ejercicios/nuevo/", views.EjercicioCreateView.as_view(), name="ejercicio_create"),
    path("ejercicios/<int:pk>/editar/", views.EjercicioUpdateView.as_view(), name="ejercicio_update"),
    path("ejercicios/<int:pk>/eliminar/", views.EjercicioDeleteView.as_view(), name="ejercicio_delete"),
    path("rutinas/nueva/", views.RutinaCreateView.as_view(), name="rutina_create"),
    path("rutinas/<int:pk>/editar/", views.RutinaUpdateView.as_view(), name="rutina_update"),
    path("rutinas/<int:pk>/eliminar/", views.RutinaDeleteView.as_view(), name="rutina_delete"),
    # Rutinas (socio)
    path("mis-rutinas/", views.MisRutinasView.as_view(), name="mis_rutinas"),
    path("mis-rutinas/nueva/", views.MiRutinaCreateView.as_view(), name="mi_rutina_create"),
    path("mis-rutinas/<int:pk>/editar/", views.MiRutinaUpdateView.as_view(), name="mi_rutina_update"),
    path("mis-rutinas/<int:pk>/eliminar/", views.MiRutinaDeleteView.as_view(), name="mi_rutina_delete"),
    # Entrenamiento (socio)
    path("rutinas/<int:pk>/comenzar/", views.IniciarEntrenamientoView.as_view(), name="iniciar_entrenamiento"),
    path("entrenamiento/<int:pk>/", views.EntrenamientoActivoView.as_view(), name="entrenamiento_activo"),
    path("entrenamiento/<int:pk>/descartar/", views.DescartarEntrenamientoView.as_view(), name="descartar_entrenamiento"),
    path("entrenamiento/historial/", views.HistorialEntrenamientosView.as_view(), name="historial_entrenamientos"),
    path("entrenamiento/historial/<int:pk>/", views.DetalleEntrenamientoView.as_view(), name="detalle_entrenamiento"),

    # Tienda (admin)
    path("productos/", views.ProductoListView.as_view(), name="producto_list"),
    path("productos/nuevo/", views.ProductoCreateView.as_view(), name="producto_create"),
    path("productos/<int:pk>/editar/", views.ProductoUpdateView.as_view(), name="producto_update"),
    path("productos/<int:pk>/eliminar/", views.ProductoDeleteView.as_view(), name="producto_delete"),
    path("pedidos/", views.PedidoProductoListView.as_view(), name="pedido_list"),
    path("pedidos/<int:pk>/entregar/", views.PedidoProductoMarcarEntregadoView.as_view(), name="pedido_marcar_entregado"),
    # Tienda (socio)
    path("tienda/", views.TiendaView.as_view(), name="tienda"),
    path("tienda/carrito/", views.CarritoView.as_view(), name="carrito"),
    path("tienda/carrito/<int:pk>/", views.CarritoActualizarView.as_view(), name="carrito_actualizar"),
    path("tienda/compras/<int:pk>/pagar/", views.CompraPagarView.as_view(), name="compra_pagar"),
    path("tienda/compras/<int:pk>/pagar/procesar/", views.CompraPagarProcesarView.as_view(), name="compra_pagar_procesar"),
    path("tienda/compras/<int:pk>/cancelar/", views.CompraCancelarView.as_view(), name="compra_cancelar"),

    # Servicios adicionales (admin)
    path("servicios/", views.ServicioAdicionalListView.as_view(), name="servicio_list"),
    path("servicios/nuevo/", views.ServicioAdicionalCreateView.as_view(), name="servicio_create"),
    path("servicios/<int:pk>/editar/", views.ServicioAdicionalUpdateView.as_view(), name="servicio_update"),
    path("servicios/<int:pk>/eliminar/", views.ServicioAdicionalDeleteView.as_view(), name="servicio_delete"),
    path("contrataciones/", views.ContratacionServicioListView.as_view(), name="contratacion_list"),
    path("contrataciones/<int:pk>/confirmar/", views.ContratacionServicioMarcarConfirmadoView.as_view(), name="contratacion_marcar_confirmado"),
    # Servicios adicionales (socio)
    path("mis-servicios/", views.ServiciosView.as_view(), name="servicios"),
    path("mis-servicios/<int:pk>/contratar/", views.ContratarServicioView.as_view(), name="contratar_servicio"),

    # Kinesiología independiente (tarifas y pagos propios del kinesiólogo)
    path("mis-servicios/kinesiologia/<int:kinesiologo_id>/<str:tipo>/", views.SolicitarPagoKineView.as_view(), name="solicitar_pago_kine"),
    path("panel-kinesiologo/configuracion/", views.ConfiguracionKinesiologoView.as_view(), name="configuracion_kinesiologo"),
    path("panel-kinesiologo/pagos/", views.PagosPendientesKineListView.as_view(), name="pagos_pendientes_kine"),
    path("panel-kinesiologo/pagos/<int:pk>/aprobar/", views.PagoKineAprobarView.as_view(), name="pago_kine_aprobar"),
    path("panel-kinesiologo/pagos/<int:pk>/rechazar/", views.PagoKineRechazarView.as_view(), name="pago_kine_rechazar"),

    # Panel de profesionales
    path("panel-kinesiologo/", views.PanelKinesiologoView.as_view(), name="panel_kinesiologo"),
    path("panel-kinesiologo/agenda/", views.AgendaKinesiologoView.as_view(), name="agenda_kinesiologo"),
    path("panel-kinesiologo/pacientes/", views.PacientesKinesiologoView.as_view(), name="pacientes_kinesiologo"),
    path("panel-kinesiologo/cliente/<int:pk>/", views.DetalleClienteKinesiologoView.as_view(), name="detalle_cliente_kinesiologo"),
    path("panel-kinesiologo/cliente/<int:pk>/sesion/", views.RegistrarSesionKineView.as_view(), name="registrar_sesion_kine"),
    path("panel-kinesiologo/cliente/<int:pk>/evolucion/", views.EvolucionKineView.as_view(), name="evolucion_kine"),
    path("documentos/<int:pk>/", views.DocumentoVerView.as_view(), name="documento_ver"),
    path("documentos/<int:pk>/eliminar/", views.DocumentoEliminarView.as_view(), name="documento_eliminar"),
    path("panel-profesional/contacto/", views.ContactoProfesionalView.as_view(), name="contacto_profesional"),
    path("panel-nutricionista/", views.PanelNutricionistaView.as_view(), name="panel_nutricionista"),
    path("panel-nutricionista/agenda/", views.AgendaNutricionistaView.as_view(), name="agenda_nutricionista"),
    path("panel-nutricionista/pacientes/", views.PacientesNutricionistaView.as_view(), name="pacientes_nutricionista"),
    path("panel-nutricionista/cliente/<int:pk>/", views.DetalleClienteNutricionistaView.as_view(), name="detalle_cliente_nutricionista"),

    # Personal (admin)
    path("personal/", views.PersonalListView.as_view(), name="personal_list"),
    path("personal/nuevo/", views.PersonalCreateView.as_view(), name="personal_create"),

    # Consejos (admin)
    path("consejos/", views.ConsejoListView.as_view(), name="consejo_list"),
    path("consejos/nuevo/", views.ConsejoCreateView.as_view(), name="consejo_create"),
    path("consejos/<int:pk>/editar/", views.ConsejoUpdateView.as_view(), name="consejo_update"),
    path("consejos/<int:pk>/eliminar/", views.ConsejoDeleteView.as_view(), name="consejo_delete"),

    # Contenido del sitio (admin)
    path("galeria/", views.FotoGaleriaListView.as_view(), name="galeria_list"),
    path("galeria/nueva/", views.FotoGaleriaCreateView.as_view(), name="galeria_create"),
    path("galeria/<int:pk>/editar/", views.FotoGaleriaUpdateView.as_view(), name="galeria_update"),
    path("galeria/<int:pk>/eliminar/", views.FotoGaleriaDeleteView.as_view(), name="galeria_delete"),
    path("equipo/", views.MiembroEquipoListView.as_view(), name="equipo_list"),
    path("equipo/nuevo/", views.MiembroEquipoCreateView.as_view(), name="equipo_create"),
    path("equipo/<int:pk>/editar/", views.MiembroEquipoUpdateView.as_view(), name="equipo_update"),
    path("equipo/<int:pk>/eliminar/", views.MiembroEquipoDeleteView.as_view(), name="equipo_delete"),
    path("configuracion-sitio/", views.ConfiguracionSitioUpdateView.as_view(), name="configuracion_sitio"),
]
