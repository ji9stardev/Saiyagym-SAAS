# SaiyaGym: auditoría y mejoras incrementales

Actualizado: 21 de noviembre de 2026. Alcance: código del workspace, pruebas en PostgreSQL, actualización de la base local y configuración de despliegue. Se aplicaron las migraciones 0031–0035 a la base local después de respaldarla. No se desplegó la aplicación ni se contactó al proveedor de pagos/correo. La suite se ejecuta en una base de pruebas independiente.

## 1. Diagnóstico general y mapa del sistema

El stack real es Django 6.1, ORM de Django, PostgreSQL, templates HTML, Bootstrap 5.3.3 y CSS/JavaScript propios. No hay SQLAlchemy ni Tailwind. Se conservó esta arquitectura para evitar una migración visual o de persistencia sin beneficio operativo inmediato.

La revisión comenzó con cambios locales sin commit en vistas, modelos, navegación, UI, seguridad de cobros/agenda y pruebas. Se preservaron e integraron esos cambios. La idempotencia de cobros, los bloqueos de inventario y la restricción de horarios de la migración 0030 ya formaban parte de ese trabajo local.

La continuación incorporó también los módulos presentes de recepción, reservas, RUT canónico, pases firmados, auditoría administrativa y rediseño. El cierre añade conciliación financiera y sus pantallas, endurece los permisos de comprobantes y evita guardar tokens de recuperación en las rutas de auditoría.

| Área | Qué existe | Resultado de la revisión |
| --- | --- | --- |
| Autenticación | Login por RUT, registro en dos pasos, recuperación/cambio de contraseña, cuentas activas | CSRF, validadores, RUT normalizado con dígito verificador, límites por IP/cuenta y respuestas privadas. |
| Roles | Socio, administrador, coach, recepción, kinesiólogo, nutricionista; Django admin | Administración requiere el rol explícito; `is_staff` no concede ese acceso en la aplicación. El coach opera sobre alumnos asignados. Recepción necesita autorización adicional para registrar cobros. |
| Socios y membresías | CRUD, planes, fechas, pagos, ficha de evaluación y anamnesis | Se centralizó el acceso por fechas, estado y pagos de la misma membresía. Se añadió pausa y validación de fechas. |
| Pagos | Efectivo, comprobantes, Mercado Pago, webhook y retorno | Credenciales por entorno, webhook firmado, intentos idempotentes, conciliación de reembolsos/disputas/resultados inciertos y reportes separados. |
| Rutinas | Ejercicios, rutinas asignadas y propias, series, peso, repeticiones, descanso | Inicios repetidos reutilizan la sesión abierta; guardado serializado, RPE opcional, pausa persistente y borrador local conservado ante fallos de red. |
| Progreso | Historial, volumen, estimación de 1RM y evaluaciones físicas | Se eliminó el N+1 de métricas del historial mediante agregación SQL. |
| Tienda | Carrito, pedidos, pago con tarjeta o al retirar, reserva/devolución de stock | Se verificaron los bloqueos e idempotencia del trabajo existente. No se hicieron cobros reales. |
| Servicios y profesionales | Contrataciones, packs de kinesiología, consultas, nutrición, agenda y reservas | Asignación explícita de profesional; disponibilidad, reserva, cancelación y reprogramación con controles de solapamiento y pertenencia. |
| Documentos | Fichas clínicas privadas, comprobantes de membresía/kinesiología | Los documentos clínicos ya tenían almacenamiento privado. Los comprobantes estaban en MEDIA público; se añadió almacenamiento privado, descarga autorizada y traslado verificado. |
| Administración de contenido | Equipo, galería, consejos, configuración y portada | Se conserva el funcionamiento; la pantalla de configuración deja de recibir credenciales de Mercado Pago. |
| Operación diaria | Paneles por rol, vencimientos, pase QR y asistencia | Ingreso por recepción/administración, QR opaco firmado de cinco minutos, lector con cámara, historial personal y objetivos mensuales. |

### Hallazgos críticos atendidos en el código

1. **Comprobantes accesibles por URL pública.** `Pago.comprobante` y `PagoServicioKine.comprobante_pago` ahora se almacenan en `PRIVATE_ROOT`. La descarga valida propietario, administrador o kinesiólogo correspondiente. Envía `no-store`, `nosniff` y descarga como adjunto. Las URLs públicas antiguas se bloquean en desarrollo; en producción debe instalarse la regla del proxy y trasladarse el archivo existente.
2. **Credenciales en modelo/formulario.** `ConfiguracionSitio` ya no tiene los campos de Mercado Pago. Sus claves se cargan únicamente del entorno. La migración 0031 se detiene, sin eliminar datos, si una credencial existente aún no coincide con la exportada al entorno. El SDK de navegador recibe exclusivamente la Public Key, que es pública por diseño; nunca recibe Access Token ni Webhook Secret.
3. **Acceso entre profesionales.** Se unificaron listas, agenda, fichas, evolución y documentos alrededor de vínculos concretos. Contratar un servicio no vincula automáticamente a todos los profesionales de ese rol. Notas, evaluaciones nutricionales y pautas se filtran por su autor para profesionales. La anamnesis y las mediciones físicas generales siguen compartidas entre el equipo autorizado para ese paciente.
4. **Webhook sin autenticación.** Se verifica HMAC SHA-256 de `data.id` de la URL, `x-request-id` y `ts`, con comparación constante. Cuerpo/URL deben coincidir. Se conserva la consulta al proveedor y la validación de monto, moneda, referencia e intento. Las reentregas legítimas son idempotentes; no se rechazan solo por antigüedad de la firma. Referencia: [notificaciones de Mercado Pago](https://www.mercadopago.cl/developers/es/docs/checkout-api-orders/optional-notifications).
5. **Intentos sin límites.** Se añadieron ventanas fijas compartidas por PostgreSQL para login, registro, recuperación y procesamiento de pagos. Se almacenan identificadores HMAC, no RUT, correo ni IP en claro. No se confía en `X-Forwarded-For` enviado por el cliente. La ventana fija permite ráfagas alrededor de su límite temporal y debe complementarse con controles del proxy a escala mayor.
6. **Pagos confirmados o en curso modificables por otra vía.** Efectivo, transferencia, aprobación manual, rechazo de comprobante y edición de pago bloquean cambios incompatibles con un cobro en línea. Las operaciones relevantes usan transacciones/bloqueos de fila.
7. **Reembolsos y disputas que dejaban beneficios habilitados.** Se registran estado del proveedor, importe reembolsado y fecha de actualización. Un reembolso o revisión bloquea el acceso de esa membresía. Las compras en disputa no se entregan; un reembolso completo repone stock únicamente cuando no se entregó. Una notificación antigua no revierte un reembolso.
8. **Auditoría con datos innecesarios.** El registro administrativo conserva actor, rol, nombre de acción, patrón de ruta y estado HTTP. No almacena cuerpos, parámetros de URL ni valores de tokens de recuperación. No equivale a un historial completo de valores anteriores y posteriores de cada modelo.

### Hallazgos de configuración y límites del diagnóstico

- El escaneo heurístico del árbol actual no detectó candidatos a secretos. La revisión del historial encontró una clave fija antigua de desarrollo en un blob de `gimnasio/settings.py`. No se reescribió Git. Si se hubiese usado esa clave fuera de desarrollo, debe rotarse y cerrarse las sesiones afectadas.
- El entorno local contiene una clave que no cumple los controles de producción y no configura SMTP. El arranque con `DEBUG=False` ahora exige una clave aleatoria adecuada y `EMAIL_HOST`. No se alteró el `.env` ni se rotaron credenciales reales.
- La configuración de producción simulada, con clave efímera y SMTP definido solo para el chequeo, deja dos advertencias de HSTS: subdominios y preload. Activarlas depende de que todos los dominios correspondientes estén preparados; no se habilitaron automáticamente.
- No existe entidad gimnasio/sucursal ni aislamiento de tenants. Es una aplicación para un gimnasio; no debe ofrecerse todavía como SaaS multiempresa sobre la misma base.
- Persisten áreas para una fase posterior: caducidad automática de reservas de tienda sin cobro; auditoría/migración de RUT históricos equivalentes y carrera de altas simultáneas; constraints monetarios completos; paginación de historiales clínicos extensos y auditoría de valores antes/después de cada cambio. Los formularios actuales normalizan RUT y detectan formatos equivalentes, pero no se reescribieron cuentas históricas. No se certifica que todos los riesgos de producción estén resueltos.
- La revocación de un servicio no borra vínculos clínicos históricos. La retirada de acceso a una historia ya atendida necesita una política explícita y un modelo de asignaciones revocables.
- No se consultaron servicios de correo/pagos con credenciales reales. `pip check` valida compatibilidad de dependencias, no ausencia de CVEs. El escáner de secretos es heurístico y no sustituye una herramienta especializada.

## 2. Plan priorizado y estado

| Prioridad | Grupo | Entrega | Estado |
| --- | --- | --- | --- |
| P0 | Seguridad / fugas / secretos | Comprobantes privados, autorización por relación, configuración por entorno, firma de webhook, límites compartidos | Implementado y probado; aplicar transición antes de publicar |
| P0 | Operación financiera | Conciliación de reembolsos/contracargos y cobros inciertos | Implementado y probado con proveedor simulado; falta validación con la cuenta sandbox real |
| P1 | Arquitectura y código limpio | Permisos, acceso clínico, membresías, descargas y operación en módulos separados; agregados de entrenamiento e índices | Implementado |
| P1 | Integridad de datos | RUT canónico y controles de concurrencia en pagos, agenda, asistencia y stock | Implementado; constraints adicionales y preflight histórico de RUT quedan como evolución |
| P1 | UX/UI naranjo oscuro | Tema oscuro, acentos naranjos, paneles por rol, foco visible, campos grandes y estados explícitos | Integrado con el rediseño existente; ajustes finales de pagos y controles móviles |
| P1 | Nuevas funciones de gimnasio | Check-in, QR firmado/cámara, una asistencia diaria, renovación, pausa, reservas, historial, objetivos y RPE | Implementado |
| P2 | Escalabilidad | Separar tienda, agenda y entrenamiento del archivo grande de vistas; paginar consultas extensas; caché compartida y jobs | Diseñado como siguiente extracción incremental |
| P2 | SaaS/sucursales | Entidad gimnasio, membresías de staff por tenant, filtros obligatorios y restricciones compuestas | Requiere diseño/migración de datos antes de abrir una segunda organización |
| P2 | Retención | Recordatorios con consentimiento, reintentos y estado de entrega; métricas de retención con definiciones de negocio | Pendiente; no se enviaron mensajes ni se programaron tareas |

Para escalar, mantener primero el monolito modular. Introducir jobs cuando existan trabajos durables concretos: conciliación, vencimientos y recordatorios. Un patrón de outbox permitiría confirmar la transacción de negocio antes de enviar mensajes. Separar microservicios ahora complicaría las garantías de pagos y stock sin necesidad demostrada.

## 3. Implementación por módulo

| Archivo | Responsabilidad y decisión |
| --- | --- |
| `socios/permisos.py` | RBAC común por rol explícito; coach limitado a alumnos asignados y recepción con cobros autorizables. |
| `socios/acceso.py` | Una consulta de pacientes vinculados mediante subconsultas SQL; evita permisos divergentes y listas completas de IDs. |
| `socios/membresias.py` | Resultado tipado de acceso y registro transaccional de asistencia. |
| `socios/seguridad.py` | Idempotencia, firma de webhook, transiciones financieras, protección ante respuestas antiguas y reserva/devolución de stock. |
| `socios/conciliacion.py` | Consulta autoritativa por ID o búsqueda por referencia e intento; valida monto/moneda/identidad antes de actualizar. Listado administrativo paginado y acción POST. |
| `socios/middleware.py` | Límites compartidos, caché privada y registro administrativo con patrones de ruta, sin tokens ni cuerpos de solicitud. |
| `socios/auditoria.py` | Eventos JSON sin cuerpos de solicitud, credenciales, datos personales o errores crudos del proveedor. |
| `socios/archivos.py` | Descargas autorizadas, protección contra rutas fuera de los directorios y compatibilidad temporal con comprobantes antiguos. |
| `socios/operacion.py` | Check-in y lista personal de asistencias, independientes de las vistas históricas. |
| `socios/identidad.py` | RUT canónico con validación, búsqueda compatible con formatos anteriores y pase opaco firmado con vencimiento. |
| `socios/reservas.py` | Disponibilidad, reservas y cambios de agenda con validación de usuario y horarios solapados. |
| `socios/plataforma.py` | Recepción, ficha operativa, entrenador, gestión del personal, auditoría, objetivos y reportes/CSV. |
| `socios/models.py` | Asistencia única por socio/día, pausa, estado efectivo por fechas, RPE validado, índices de acceso/vencimiento y profesional asignado a contratación. |
| `socios/forms.py` | Fechas consistentes, validación de importe/período/fecha de pago, protección de cobros en curso, peso no negativo y RPE. Se retiró una definición duplicada de formulario. |
| `socios/views.py` | Integración de los servicios, restricciones clínicas, sesiones de entrenamiento transaccionales y métricas agregadas. Sigue siendo un archivo grande; su extracción completa es incremental. |
| `socios/static/socios/theme.css` | Paleta compartida cargada después de las bases; texto blanco sobre acción oscura y enlaces claros. Conserva Bootstrap y los componentes existentes. |
| `socios/static/socios/premium.css`, `public.css`, `plataforma.js`, `lector-qr.js` | Rediseño integrado, navegación móvil, pase temporal y lectura con cámara. Los estilos premium ajustan la paleta final sobre `theme.css`. |
| `socios/static/socios/entrenamiento-persistencia.js`, `cronometro.js` | Autoguardado serializado, borrador en la pestaña, aviso accesible separado de los controles y pausa persistente. El envío normal conserva el borrador si la navegación falla. |
| `socios/templates/socios/control_acceso.html` | Pantalla de recepción con ingreso rápido, renovaciones y asistencias del día. |
| `socios/templates/socios/mis_asistencias.html` | Historial paginado filtrado siempre por el usuario autenticado. |
| `socios/templates/socios/entrenamiento_activo.html` | RPE opcional por serie y errores de validación visibles, conservando cronómetro y descanso. |
| `socios/management/commands/privatizar_comprobantes.py` | Preflight por defecto; `--aplicar` verifica SHA-256 antes de retirar el original público. Incluye archivos antiguos sin referencia. Detecta conflictos, archivos faltantes y rutas fuera del destino. |
| `socios/management/commands/limpiar_limites.py` | Limpieza de contadores de más de un día, para ejecutar diariamente desde el sistema de tareas del despliegue. |
| `socios/management/commands/conciliar_pagos.py` | Inspección local por defecto; `--aplicar` consulta al proveedor y actualiza estados. Nunca crea cobros ni devoluciones. |
| `gimnasio/settings.py`, `.env.example` | Credenciales de entorno, validación de producción, sesiones/mensajes y logs. |
| `gimnasio/settings_test.py` | Hash rápido exclusivamente para pruebas, manteniendo PostgreSQL. Nunca usar para desplegar. |
| `socios/migrations/0031_privacidad_y_asignacion.py` | Preflight de exportación de credenciales, retiro de campos y asignación de profesional. No inventa asignaciones para contratos existentes. |
| `socios/migrations/0032_asistencia_rpe_indices.py` | Cambios aditivos de operación y entrenamiento; no elimina registros de negocio. |
| `socios/migrations/0033_*`, `0034_pases_individuales_y_pausas.py` | Recepción, asignación de entrenador, disponibilidad, contenido, auditoría, pases individuales y pausa de entrenamiento. |
| `socios/migrations/0035_conciliacion_pasarela.py` | Campos aditivos de estado financiero, monto reembolsado y fecha del proveedor, más estados locales de revisión/reembolso. |
| `scripts/auditar_secretos.py` | Inspección reproducible del árbol y, opcionalmente, historial; solo imprime ubicación/tipo de candidato. |
| `deploy/nginx-privacidad.conf` | Reglas que impiden servir comprobantes antiguos y el directorio privado por rutas públicas. |

### Reglas operativas implementadas

- El acceso requiere cuenta de socio activa, membresía activa dentro de sus fechas, al menos un pago confirmado de esa misma membresía, ninguna cuota vencida impaga y ningún pago reembolsado/en revisión en ella. Una cuota que vence hoy no es morosa hasta mañana, pero sigue haciendo falta un pago confirmado.
- Si existen varias membresías, se busca una que cumpla todas las condiciones. Las membresías futuras, pausadas, vencidas o canceladas no habilitan ingreso. La pausa no extiende automáticamente las fechas: administración debe acordar y registrar la nueva fecha final.
- El administrador o recepción registra el ingreso. El socio y el coach no pueden autoaprobarlo. Se cuenta una visita diaria, no cada entrada/salida; no es un registro de aforo.
- Recepción acepta código, RUT o pase firmado `SG1:` mediante lector/cámara. El QR contiene un identificador opaco individual, no el RUT, y vence en 300 segundos. El servidor decide si puede ingresar. La cámara requiere un contexto seguro y permiso del navegador; el ingreso manual sigue disponible. Recepción debe comprobar la identidad presencial.
- Contrataciones permite elegir un profesional activo del rol correcto. Los contratos antiguos sin asignación se revisan desde esa pantalla. Los vínculos clínicos previos se mantienen.
- El historial de asistencias no requiere membresía vigente y no acepta seleccionar otro usuario. El historial deportivo conserva la política previa de acceso por membresía.
- RPE es opcional, entero de 1 a 10, validado tanto en formulario como mediante restricción de base. La estimación de marcas personales y el temporizador ya existían y se conservaron.

### Conciliación y resolución de incidencias financieras

- Administración puede abrir **Pagos → Verificar un cobro** en `/pagos/conciliacion/`, elegir membresías o tienda y consultar un intento. Recepción y socios no tienen acceso a esta acción.
- Un timeout conserva la clave idempotente y la reserva. Si aún no hay ID del proveedor, la consulta busca por referencia externa y exige un único resultado del mismo intento antes de confirmarlo. Cero resultados o resultados ambiguos no se interpretan como rechazo: se mantiene bloqueado para evitar un cobro duplicado.
- Reembolso completo de membresía: estado `Reembolsado`. Reembolso parcial, mediación o contracargo: estado `Revisión de pago`. Ambos impiden usar esa membresía hasta que administración resuelva el servicio correspondiente. No se ofrece cobrar de nuevo el mismo registro.
- Reembolso completo de tienda: cancela y devuelve stock si no hubo entrega; una entrega previa conserva su estado y el stock hasta verificar la devolución física. Reembolsos parciales y disputas bloquean la entrega. El estado del proveedor se muestra aparte del estado del pedido.
- La fecha del proveedor impide aplicar respuestas anteriores. Un reembolso completo no se revierte; una disputa solo vuelve a aprobada con una confirmación posterior fechada. El cambio de un reembolso parcial a uno completo está cubierto por pruebas.
- Los reportes muestran cobrado confirmado, pendiente, reembolsado e importe original en revisión por separado. Una cuota reembolsada no se contabiliza como deuda ni como ingreso confirmado. El CSV protege los períodos que una hoja de cálculo podría interpretar como fórmulas.
- La consulta usa un timeout de conexión de diez segundos, sin reintentos automáticos del SDK. La conciliación no emite nuevos cargos ni ordena reembolsos: esas operaciones se gestionan en el proveedor.

Uso por consola, después de configurar el proveedor y migrar:

```powershell
# Inspección local: no contacta Mercado Pago.
.\venv\Scripts\python.exe manage.py conciliar_pagos --tipo membresia --todos
# Consulta al proveedor y aplica el resultado de un cobro concreto.
.\venv\Scripts\python.exe manage.py conciliar_pagos --tipo membresia --id 123 --aplicar
```

`--tipo tienda` permite revisar compras. `--todos --aplicar` recorre los intentos seleccionados y termina con error si quedan resultados inciertos. No se programó su ejecución ni se utilizaron credenciales reales. La búsqueda sigue la [API oficial de búsqueda de pagos](https://www.mercadopago.cl/developers/es/reference/online-payments/checkout-api-payments/search-payments/get) y el [SDK Python](https://github.com/mercadopago/sdk-python/blob/master/mercadopago/resources/payment.py).

### Transición segura del entorno existente

**Aplicado en el equipo local:** preflight de credenciales sin valores pendientes de exportar; respaldo PostgreSQL en formato custom con catálogo verificable por `pg_restore`; ZIP de 218 archivos de `media` y `privado` verificado mediante CRC; migraciones 0031–0035 completadas. El respaldo quedó en `privado/_respaldos/cierre-20261121-225659/`, excluido de Git. Las 31 tablas existentes conservaron sus cantidades de registros y no quedan migraciones pendientes. No había comprobantes públicos que trasladar. No se modificó `.env`. Verificar catálogo/CRC no reemplaza el ensayo de restauración en otro servidor.

Las instrucciones siguientes documentan cómo repetir la transición en staging/producción:

1. Preparar un respaldo restaurable de PostgreSQL, `media` y `privado`. Probar primero en staging y poner las escrituras en mantenimiento durante el traslado.
2. Desde la versión anterior/configuración privilegiada, exportar las credenciales existentes a `MERCADOPAGO_ACCESS_TOKEN` y `MERCADOPAGO_PUBLIC_KEY` en el gestor de secretos o `.env`. Añadir `MERCADOPAGO_WEBHOOK_SECRET`, obtenido en la configuración de Webhooks del proveedor. No copiar valores a commits, tickets o logs. Si hay credenciales existentes, la migración compara los valores antes de retirar sus columnas; efectuar cualquier rotación después de esa transición.
3. Configurar una `SECRET_KEY` aleatoria de al menos 50 caracteres y SMTP para producción. Mantener `DEBUG=False`, hosts/orígenes explícitos y HTTPS. El `.env` de desarrollo no está preparado para producción. El entorno de esta sesión heredó `DEBUG=release`; usar un booleano válido en el proceso de ejecución.
4. Instalar las reglas de `deploy/nginx-privacidad.conf` o su equivalente en el hosting/CDN. Nunca publicar `PRIVATE_ROOT`. Purgar cualquier copia previamente cacheada de comprobantes públicos.
5. Inspeccionar y trasladar los archivos, con respaldo previo:

   ```powershell
   .\venv\Scripts\python.exe manage.py privatizar_comprobantes
   .\venv\Scripts\python.exe manage.py privatizar_comprobantes --aplicar
   ```

   El comando no modifica las referencias de archivos en la base. Si detecta un conflicto se detiene. La descarga autenticada conserva compatibilidad de lectura durante la transición. Las pruebas de este comando usaron directorios temporales; no se trasladaron los archivos reales.

6. Aplicar las migraciones pendientes hasta la 0035, incluida la 0030 preexistente si corresponde. Esta última comprueba citas duplicadas y se detiene para resolverlas sin borrar citas:

   ```powershell
   .\venv\Scripts\python.exe manage.py migrate --plan
   .\venv\Scripts\python.exe manage.py migrate
   .\venv\Scripts\python.exe manage.py collectstatic --noinput
   .\venv\Scripts\python.exe manage.py check --deploy
   ```

7. Revisar contrataciones sin profesional y alumnos sin entrenador, completar asignaciones y autorizar expresamente al personal de recepción que pueda registrar cobros. Configurar el webhook firmado y comprobar en sandbox aprobación, timeout, reembolso y disputa, incluyendo su conciliación y efecto en acceso/stock.
8. Ejecutar diariamente `manage.py limpiar_limites` y `manage.py clearsessions`. Configurar el proxy para proporcionar una dirección remota confiable; nunca habilitar confianza indiscriminada en encabezados enviados por clientes. No se programaron tareas externas en esta intervención.

Para volver atrás, usar código/base/archivos de un respaldo coherente. Revertir únicamente el código no es suficiente después de retirar columnas. La reversión de esquema no recupera los valores de credenciales eliminados: estos deben conservarse en el entorno/gestor de secretos. Nunca volver a publicar comprobantes por comodidad del rollback.

## 4. Verificación

### Automatizada

Resultado del cierre: **190 pruebas aprobadas en PostgreSQL**, **109 templates compilados**, chequeo de Django sin incidencias, ninguna migración de modelo faltante, sintaxis del JavaScript modificado válida y `git diff --check` sin errores de whitespace. `pip check` pasó. El escaneo del árbol actual detectó **0 candidatos** a secretos; el hallazgo histórico de desarrollo se mantiene documentado arriba.

Después de actualizar la base local se renderizaron siete rutas con respuesta HTTP 200: portada, login, administración, conciliación de membresías, conciliación de tienda, reportes y recepción. Esta comprobación utiliza las vistas de Django con la base local; no sustituye una prueba de navegador, del proxy o de servicios externos.

```powershell
.\venv\Scripts\python.exe manage.py test --settings=gimnasio.settings_test --noinput
.\venv\Scripts\python.exe manage.py check --settings=gimnasio.settings_test
.\venv\Scripts\python.exe manage.py makemigrations --check --dry-run --settings=gimnasio.settings_test
.\venv\Scripts\python.exe -m pip check
.\venv\Scripts\python.exe scripts/auditar_secretos.py
.\venv\Scripts\python.exe scripts/auditar_secretos.py --historial
git diff --check
```

La suite usa una base de pruebas de PostgreSQL. Las llamadas de pagos se simulan. No ejecutar dos suites simultáneas contra el mismo nombre de base de pruebas. El escaneo del historial devuelve salida no cero si encuentra el respaldo antiguo de desarrollo, aunque el árbol actual no lo contenga.

Cobertura de regresión:

- [x] Otro socio no puede descargar comprobantes, iniciar rutinas ajenas ni consultar asistencias de otra cuenta.
- [x] Profesionales sin vínculo no ven fichas ni pueden autoasignarse mediante consulta/sesión/agenda.
- [x] Una contratación sin profesional no expone al paciente a todo el rol.
- [x] Notas y pautas de otro profesional no aparecen en la ficha propia.
- [x] CSRF protege login e ingreso; solicitudes anónimas de registro no se cachean.
- [x] Firma ausente, alterada o incoherente no consulta al proveedor; repetición válida no duplica efectos.
- [x] Idempotencia, timeout, rechazo, reserva/devolución de stock y conflictos de agenda.
- [x] Concurrencia real en PostgreSQL para stock, cobros, agenda, asistencias y límites.
- [x] Membresía futura, vencida, pausada, cuenta inactiva, deuda vencida y pago de otra membresía.
- [x] Doble inicio de rutina, validación RPE/peso, finalización e historial de entrenamiento.
- [x] Las métricas del historial se obtienen en una consulta para varias sesiones.
- [x] Traslado de archivos verificable, repetible y sin sobrescribir conflictos; rutas de Windows normalizadas.
- [x] Preflight de credenciales impide retirar valores sin exportación; ensayo de migración con datos existentes.
- [x] Recepción y coach restringidos por rol/asignación; `is_staff` no habilita descargas ajenas.
- [x] Reservas sin solapamiento del socio entre distintos profesionales, pases firmados individuales y pausas persistentes.
- [x] Webhook de reembolso, reembolso parcial/completo, contracargo, recuperación de timeout sin cobrar y consultas ambiguas conservadoras.
- [x] Respuestas antiguas no revierten reembolsos; stock no se repone para compras ya entregadas; disputas impiden entrega incluso por POST directo.
- [x] Reportes y próximos pagos distinguen reembolsos de deudas/ingresos; auditoría no conserva tokens en la ruta.

### Evidencia visual disponible

El workspace contiene una [galería de 25 capturas del rediseño](redisenio/index.html) y su [registro de comprobaciones](redisenio/verificacion.json), con tamaños de escritorio, tablet y móvil. Se conservaron esos artefactos y se inspeccionaron las capturas de administración y entrenamiento móvil durante este cierre. Son anteriores a la conciliación y a los últimos ajustes de controles: no constituyen evidencia visual actualizada de estas pantallas nuevas. El aviso de autoguardado se movió bajo la barra para no comprimir los botones en móvil, y las acciones de cabecera dejaron de estirarse verticalmente.

### Comprobaciones pendientes en staging/producción

- [ ] Visitar las URLs públicas antiguas sin sesión desde fuera del servidor y confirmar 404, incluso en CDN.
- [ ] Probar correo de recuperación y entrega SMTP real sin volcar tokens a logs.
- [ ] Ejecutar una compra/pago de prueba con la cuenta sandbox del proveedor, webhook y reintentos reales.
- [ ] Validar con el proveedor real las reglas ya implementadas de reembolso, contracargo y conciliación; acordar la caducidad de reservas sin cobro.
- [ ] Actualizar la revisión visual de conciliación y los últimos ajustes a 360/390/768/1440 px; probar teclado, lector de pantalla y movimiento reducido. No se ejecutó una nueva sesión de navegador durante este cierre.
- [ ] Recorrer registro → plan → pago → rutina → series/RPE → historial e ingreso → asistencia personal.
- [ ] Verificar restauración de respaldos, permisos de archivos, procesos de aplicación y configuración del proxy.
- [ ] Ejecutar escaneo dedicado de dependencias/CVEs y secretos dentro de CI.

La guía de despliegue se apoya en el [checklist oficial de Django](https://docs.djangoproject.com/en/6.0/howto/deployment/checklist/). Sus comprobaciones ayudan a detectar configuración insegura; no equivalen a una certificación de seguridad ni sustituyen la validación del hosting real.
