# FoodOps: contexto para Claude Code

## Negocio
Restaurante "Asados a la Leña" con 3 tiendas: Local Centro (id 2), Local Jordán (id 8) y Local Auxiliar (id 9). Varias tiendas operan al mismo tiempo, cada una con sus vendedores, caja, inventario y cocina.

## Roles reales (base de datos y código)
- TOMADOR_ORDEN: vendedor. Registra órdenes y cobros, pero no confirma efectivo ni abre cajón.
- RESP_TIENDA: responsable de tienda.
- GERENTE_PUNTO: gerente de tienda.
- GERENTE_GENERAL y ADMIN: administración.
- GERENTE_CENTRAL: solo abastecimiento, sin POS.
- REPARTIDOR, COCINERO, BODEGUERO: sin acceso a caja ni a impresión de cobros.

## Reglas de negocio (no se negocian)
- El vendedor registra el cobro en efectivo como orden en estado PENDIENTE_RECIBIR.
- El efectivo se confirma por lote, no por orden (migración 019): el vendedor entrega sus órdenes en efectivo al cajero y, al confirmar la entrega, esas órdenes pasan a COBRADA. POST /api/ordenes/{id}/confirmar-cobro responde 409 para toda orden en efectivo. Ver "Entregas de efectivo por lote".
- No existe efectivo sin orden: POST /api/ordenes/transacciones/ responde 400 si metodo_pago es efectivo y no hay orden_id.
- El cierre de caja se bloquea, en este orden, por: entregas de efectivo pendientes (409), órdenes PENDIENTE_RECIBIR (400), vueltos pendientes de preparar (409), vueltos preparados sin entregar al cliente (409) e inventario de cierre sin completar (400). Las órdenes canceladas nunca bloquean (una orden en efectivo cancelada antes de entregarse conserva estado_cobro = pendiente_recibir). La regla vive en _bloqueos_cierre() de router_caja.py; GET /api/caja/bloqueos-cierre la expone con los mismos permisos que el cierre y la pantalla de Cierre de Caja la muestra sin contar por su cuenta (c365523, 2b0108a, b1e9471; en producción desde 2026-12-12). Los vueltos sin entregar se listan por orden, con enlace a Cocina (pendiente o preparando) o a Órdenes del POS filtrada (/pos/ordenes?periodo=todas&tab=listo&q=<número>).
- No se abre caja mientras la tienda tenga abierta una de un día anterior (409, "Cierra la caja de ayer para abrir hoy"): hay una sola caja abierta por tienda. La caja pendiente se sigue operando y se cierra aunque ya sea otro día. Gastos, inventario y fondos se guardan en esa misma caja, que es la que muestra Caja (2026-12-02).
- Gastos (2026-12-13): la pantalla muestra los de la caja en curso (GET /api/gastos/en-curso), no de todos los días. Un gasto se elimina (DELETE /api/gastos/{id}, mismos roles que lo registran: resp_tienda de su tienda, gerente_general y admin) solo mientras su caja esté abierta (409 cerrada), con auditoría ELIMINAR_GASTO. No hay edición: se elimina y se registra de nuevo.
- Un vendedor no abre el cajón ni cancela ninguna orden.
- Ninguna orden pasa a listo ni a entregado sin cobro confirmado (estado_cobro = cobrada), con cualquier método de pago: PUT /api/ordenes/{id}/status responde 409. Preparar la orden y asignar el responsable de cocina siguen permitidos sin cobro. En efectivo, el cobro se confirma con la entrega por lote. Desplegada en producción en 1107649 (fix 210ceb6) y verificada el 2026-12-10 con una orden real en efectivo: asignar responsable deja la orden en preparando, Cocina muestra "Esperando confirmación de efectivo" con LISTO deshabilitado, y LISTO se habilita tras confirmar la entrega.
- Órdenes (POS) muestra las de hoy, con fecha y hora. Dashboard y pantalla principal del POS cuentan y suman solo las de hoy sin canceladas (periodo=hoy). Responsable, gerente de punto, gerente general y admin pueden ver todas las fechas (GET /api/ordenes/?periodo=todas; 403 para el resto). Sin periodo, el listado no filtra por fecha, porque Cocina, Cobros y el cierre de caja necesitan ver órdenes abiertas de días anteriores (2026-12-02).
- La venta nunca depende de que el agente o la impresora funcionen.
- Un trabajo ABRIR_CAJON caduca a los 120 segundos. El automático se crea una sola vez por entrega de efectivo confirmada (motivo entrega_efectivo), ya no por orden.
- Cancelar una orden requiere motivo y la contraseña personal de quien cancela. El intento fallido cuenta en el bloqueo del login.
- Solo se cancela por POST /api/ordenes/{id}/cancelar-cocina (Cocina) o POST /api/ordenes/{id}/cancelar (Órdenes). PUT /api/ordenes/{id}/status con estado cancelado responde 409 a todos los roles, y una orden cancelada no se reactiva.
- Órdenes pendientes: pueden cancelarse desde Órdenes o Cocina por responsable, gerente de punto, gerente general o admin. El vendedor no cancela; se lo pide al responsable.
- Órdenes pagadas: pueden cancelarse desde Órdenes, pero la devolución al cliente NO existe todavía. Hasta que exista, la caja queda con sobrante. Regla operativa: no cancelar órdenes pagadas; devolver por el método manual y dejar la orden como está.
- No se cancela una orden pagada de un día con caja cerrada. (Regla vigente; implementación pendiente.)
- La devolución de dinero será un movimiento propio ligado a la orden, nunca un cambio de estado del cobro original.

## Entregas de efectivo por lote y vuelto por orden (migraciones 018 y 019)
- Cajero = ROLES_CONFIRMAR_COBRO (resp_tienda, gerente_punto, gerente_general, admin); no hay rol de cajero. Nadie resuelve su propia entrega (403).
- Efectivo en mano del vendedor = recibido (no neto) de sus órdenes en efectivo PENDIENTE_RECIBIR, sin canceladas y que no estén en una entrega activa (GET /api/caja/ordenes-por-entregar). Recibido nulo cuenta como el total, con vuelto 0.
- Entrega = lote de órdenes (POST /api/caja/entregas-efectivo con orden_ids y monto_declarado). monto_declarado debe ser la suma de recibido (422). Solo órdenes propias, en efectivo, sin cobrar y que no estén en otra entrega. Sin caja abierta, 400.
- Confirmar (PUT /api/caja/entregas-efectivo/{id}/confirmar): las órdenes pasan a COBRADA, vuelto_monto guarda una copia fija del vuelto y se encola un cajón por entrega. Con impresora_activa sale un solo papel por orden, ya con el cobro confirmado, para que cocina lo tenga antes de LISTO (pedido de Centro, 2026-12-13; antes las órdenes con vuelto sacaban dos): con vuelto > 0, un ticket_vuelto que lleva el ticket detallado ("orden") y el bloque "vuelto", y su ok marca el vuelto preparado; sin vuelto, un ticket detallado (tipo ticket, mismo payload que la reimpresión). Nunca se encola al registrar la entrega ni al crear la orden. Cada encolado va en su propio SAVEPOINT; la auditoría guarda tickets_orden y tickets_vuelto. Sin impresora no se encola nada y la orden queda con reimprimir. La confirmación nunca espera a la impresora. Rechazar exige observación, monto_contado es informativo y las órdenes vuelven al vendedor. Una entrega resuelta no se edita (409).
- Vuelto (ordenes.vuelto_estado, aparte de monto_recibido y vuelto_entregado): null → preparado (el agente reportó ok del ticket_vuelto) o preparado_manual (tienda sin impresora, botón del cajero) → entregado.
- Reintentar (solo con vuelto null y sin ticket en cola) crea otro ticket. Reimprimir (solo preparado) no cambia el estado y queda auditado como reimpreso. Sin impresora no se usa window.print().
- "Vuelto entregado" (PUT /api/ordenes/{id}/vuelto-entregado) lo marca ROLES_MARCAR_ENTREGADO desde Cocina o desde Órdenes (orden en listo). La auditoría guarda responsable_cocina_id. Una orden con vuelto pendiente no pasa a entregado (409). Las órdenes cobradas antes de la 019 (vuelto_monto nulo) quedan exentas.
- Cuadre de la caja = fondo inicial + recibido de entregas confirmadas − vuelto entregado (más el término heredado de órdenes cobradas fuera de toda entrega), y se mantienen gastos y fondos. Efectivo en mano y cuadre son por caja; la fecha solo cuenta para el reporte de ventas.
- Admin y gerente general no cobran en efectivo (422, tengan o no tienda) y no aparecen en "Efectivo por vendedor".
- Pantallas: el vendedor entrega desde "Efectivo en mano" en el POS (la tarjeta muestra solo lo del usuario conectado, también al responsable, a quien la API le da todo; la lista de entregas se pliega y el aviso de rechazo sale mientras queden órdenes por reentregar). Caja muestra entregas pendientes, vueltos por preparar, vueltos preparados y efectivo por vendedor. Cobros pendientes muestra solo entregas (gerente_punto no entra a /caja).
- Caja de ayer: no se abre la caja de hoy con la de ayer abierta (409). Las entregas sí se pueden registrar contra la caja abierta de cualquier fecha, aunque sus órdenes sean de un día anterior.

## Reporte de cierre de caja (migración 020)
- Al cerrar, el cajero hace el arqueo por denominación (billetes Q200 a Q1, monedas Q1 a Q0.01; el Q1 billete y moneda por separado). El contado es la suma del arqueo; POST /api/caja/cerrar sigue aceptando solo efectivo_contado. Observación opcional (observacion_cierre).
- cajas_diarias.cierre_detalle guarda la foto fija del desglose del esperado al cerrar; el reporte la lee sin recalcular. Las cajas cerradas antes de la 020 se reconstruyen y se marcan reconstruido.
- GET /api/caja/cierres/{id}/reporte (pantalla /caja/cierres/:id, botón "Ver reporte del cierre"): responsable solo su tienda; gerente general y admin todas. 409 con la caja abierta.
- Las ventas del reporte (por método y por producto del menú) cubren las órdenes no canceladas desde el cierre de la caja anterior de la tienda hasta este cierre, con cualquier método de pago. Por producto: se agrupa por nombre del menú (exacto o seguido de " ("), por categoría y precio pagado; lo que no está en el menú va a "Sin categoría"; cargos de entrega aparte.
- Historial (migración 021): GET /api/caja/cierres (pantalla /caja/cierres, menú "📋 Cierres"), por fecha de caja, últimos 30 días por defecto y máximo 366, con filtro de tienda (gerencia) y de revisión. Responsable: su tienda; gerente general y admin: todas.
- Revisión de gerencia: PUT /api/caja/cierres/{id}/revision, solo gerente general y admin; observación opcional en observacion_gerente, revisada_por y revisada_at; se puede volver a guardar y cada cambio queda en auditoría (CIERRE_REVISADO).
- Excel (openpyxl): GET /api/caja/cierres/excel (historial con los mismos filtros) y GET /api/caja/cierres/{id}/reporte/excel (una hoja por sección), con los permisos de su pantalla. El reporte y su Excel salen de _armar_reporte() en router_caja.py.

## Cocina: personal y responsable por orden (migración 016)
- El personal de cocina es un catálogo por tienda (tabla personal_cocina), sin vínculo con los usuarios del sistema. No se borra: se desactiva.
- Lo administran resp_tienda (solo su tienda), gerente_general y admin, en /config/personal-cocina. gerente_punto no lo administra.
- Cada orden tiene un responsable de cocina. El cocinero elige a cualquier persona activa de su tienda solo si la orden aún no tiene responsable; reasignar es de resp_tienda, gerente_punto, gerente_general y admin (Centro pidió que el cocinero pudiera corregir; Jorge mantuvo la regla el 2026-12-13).
- En Cocina se elige al responsable en una lista propia (no <select>), con letra grande y filas separadas para no tocar a otra persona por error; tiene alto máximo y desplazamiento para tiendas de hasta ~10 personas. Quien reasigna abre la misma lista con el nombre actual (a9b25ff, en producción desde 2026-12-13).
- La primera asignación pasa la orden de pendiente a preparando y guarda en_preparacion_at. Cada cambio queda en auditoría con antes y después.
- No se cambia el responsable con la orden en listo, entregado o cancelado (409).
- Sin responsable no se marca listo ni entregado (409). Excepción: órdenes anteriores a la migración 016 (exige_responsable_cocina = false).
- Si una tienda no tiene personal activo, Cocina no puede marcar LISTO: cargar el personal antes de operar una tienda nueva.

## Menú: productos y categorías (migraciones 015 y 017)
- Las categorías viven en la tabla categorias_menu, no en el navegador. productos_menu.categoria guarda la clave, que no cambia; nombre, emoji y posición sí.
- Nueva orden muestra las categorías activas en el orden de posición (gerencia lo cambia con ▲ ▼ en Configuración → Menú) y oculta las que no tienen productos. Dentro de cada categoría, los productos van del precio menor al mayor (cambio pedido el 2026-11-26; antes era de mayor a menor).
- Orden inicial: Combos, Costillas, Pollos, Guarniciones, Bebidas, Extras. "Pollo por piezas" se creó inactiva para que el POS siguiera igual que antes (nunca aparecía en Nueva orden). Antes de activarla, revisar para qué se usan sus productos (Pechuga y Ala, Cuadril y Pierna).
- Categorías y productos no se borran de la base: se desactivan. Una categoría con productos activos no se desactiva (409). Eliminar un producto (✕ en Configuración) lo deja con activo = false; las órdenes guardan nombre y precio, y no hay botón para reactivarlo.
- Solo gerente_general y admin administran el menú y las categorías; cualquier rol las lee.
- Items de inventario: se administran en Configuración → Inventario (gerente_general y admin). Catálogo de empresa (punto_id NULL), agrupado por tipo: vendible, insumo, desechable. orden_conteo define el orden del Inventario Diario dentro de cada tipo. Nombre único sin importar mayúsculas. No se borran: se desactivan, y no se desactiva un item que esté en la receta de un producto activo (409). Para que una venta descuente un item, se agrega a la receta del producto (🧩); el selector de la receta agrupa los items por tipo.
- En "Personalizar" (combos), los grupos elegibles salen en el orden de su número de grupo en la receta (grupo 1 arriba). Para cambiar ese orden se ajusta el número de grupo en la receta.
- En el resumen de Nueva orden (paso 3), "✏️ Cambiar" abre Personalizar con lo ya elegido y corrige esa misma línea con su cantidad; si queda igual a otra línea, se suman. Cada línea tiene − y +. La lógica está en foodops-web/src/utils/carrito.js (0cd5d8d, en producción desde 2026-12-14).

## Impresión
- Diseño: docs/DISENO_IMPRESION.md (fuente de verdad). Leerlo antes de tocar impresión o cobro.
- Agente de tienda: tools/agente_impresion/ (Python, corre en Windows). Documentación en tools/agente_impresion/README.md.
- Impresora: AON PR-350WF, papel de 80 mm, ESC/POS por TCP, puerto 9100 por defecto.
- Pulso del cajón: bytes 0x1B 0x70 0x00 0x19 0xFA.
- Mientras una tienda tenga impresora_activa = false, el ticket de venta se imprime con window.print() desde el navegador. Desde la migración 019 el ticket de venta sale al crear la orden en cualquier método de pago, así que ya no es una excepción (sección 7 del diseño). El ticket de vuelto nunca usa window.print().
- Code page: CP858 (ESC t 19, codificación cp858), precedido de FS . (0x1C 0x2E) para cancelar el modo chino. Validado en papel en Centro el 2026-11-22, con prueba_impresora.py y con un ticket de venta real: ñ, acentos, ¡ y € salen bien. Reemplaza a CP850 (ESC t 2), que se probó el 2026-11-21 y no tiene €.
- Requisito de la impresora: el modo chino debe estar desactivado en el panel (DIP "Chinese mode" = NO). Si se resetea la impresora, revisar este ajuste. El agente igual envía FS . en cada ticket.
- Ticket de vuelto (tipo ticket_vuelto, migración 019): lo imprime el agente con escpos.ticket_vuelto (CP858, corte, sin pulso de cajón). Un agente anterior reporta error en ese tipo: actualizar el agente de cada tienda y probarlo en papel con prueba_corte --vuelto antes de desplegar. El agente de Centro se actualizó después del despliegue del 2026-12-10; Jordán y Auxiliar no lo tienen.
- Leyenda VUELTO en el ticket detallado (4af7ea3): escpos.ticket imprime "VUELTO: Q__" grande al final solo si el payload trae un bloque "vuelto" junto a "orden"; sin él, el ticket sale igual byte a byte.
- Ticket único con detalle de Cocina (0aabe89, reactivado en 10920e2 y en producción desde 2026-12-14 04:10 UTC; Jorge aprobó el formato el 2026-12-13): el ticket_vuelto lleva "orden" y "vuelto", y escpos.ticket_vuelto lo imprime con escpos.ticket (un papel). Cada item de producto del payload trae producto_base y componentes (fijos de la receta y elecciones, como KitchenTicket.vue), y el ticket los imprime debajo del producto; también en la reimpresión. ticket.js (navegador) no cambió. Agente de Centro actualizado el 2026-12-13 con todos los .py del repositorio (huellas de agente.py, escpos.py y prueba_corte.py verificadas; respaldo en C:\FoodOpsAgente\tools\agente_impresion - copia) y prueba --unico enviada a la impresora (937 bytes, iguales a los del repositorio; sin foto del papel todavía). Jordán y Auxiliar no tienen agente. Un agente anterior imprime solo el ticket de vuelto chico, sin detalle.
- Ticket con productos repetidos juntos y domicilio resaltado (394b4b0, 2026-12-14): payload_ticket() junta el mismo producto del menú al mismo precio en una línea con cantidad, subtotal y componentes sumados (consolidar_items, en el servidor: funciona con el agente actual), y "Tipo: DOMICILIO" sale en negrita y doble alto (escpos.py y ticket.js; requiere copiar escpos.py a cada agente). Cocina muestra la etiqueta "🏠 DOMICILIO" y un recuadro celeste con teléfono y dirección (90c031c).
- Corte al final del ticket: ESC d 4 + GS V 0 (0x1B 0x64 0x04 0x1D 0x56 0x00). Validado en la AON PR-350WF de Centro. El trabajo abrir_cajon no avanza ni corta.
- Cortador trabado: la impresora puede marcar "cutter stuck". Procedimiento: FEED o reinicio de la impresora; si no destraba, girar el engranaje de la tapa indicada.
- Prueba de code page en la PC de la tienda: python -m agente_impresion.prueba_impresora --ip <IP_IMPRESORA> desde tools/.
- Prueba física del ticket del agente, sin backend ni token: python3 -m agente_impresion.prueba_corte --ip <IP_IMPRESORA> desde tools/ (también funciona desde WSL).
- Ticket completo del agente confirmado en la PC del POS de Centro (2026-11-21, Python 3.13 del usuario Usuario, prueba_corte desde C:\FoodOpsAgente\tools): "Leña", "Atendió" y "¡Gracias por su compra!" salen bien; el ticket normal avanza y corta, y el de control (--sin-corte) no corta. Las variantes de corte también se probaron; el agente sigue usando la A (ESC d 4 + GS V 0).
- Impresión por navegador en Centro: Windows usa el driver "Generic / Text Only", que no corta y avanza una hoja completa. No se arregla desde ticket.js (se intentó y se revirtió); requiere instalar el driver POS-80 por TCP/IP o activar el agente.

## Infraestructura (sin secretos)
- Backend: FastAPI, SQLAlchemy, Alembic, PostgreSQL 15 en Docker. Servicios de compose: db y api.
- Frontend: Vue 3, Vite, Pinia. El build sale de foodops-web/dist y se sube al servidor, donde nginx lo sirve.
- Las direcciones del servidor, las IPs y los dominios de producción están en la documentación de despliegue, no aquí. No los copies a ningún archivo del repositorio.
- No hagas SSH, curl ni consultas SQL contra producción, salvo que Jorge lo pida de forma explícita para esa tarea.
- Migración más reciente: 021_revision_cierre, en local y en producción (desplegada el 2026-12-12).

## Reglas de trabajo
- No hagas git push ni despliegues sin aprobación explícita de Jorge en el mensaje actual. Sin esa aprobación, Jorge lo hace a mano.
- No leas archivos .env*, respaldos .bak, tokens ni credenciales. No imprimas URLs de conexión ni secretos en la salida.
- No modifiques foodops-web/dev-dist/sw.js.
- No generes tokens del agente ni hagas login contra producción.
- Haz commits locales por tema, con mensaje convencional (feat:, fix:, docs:, test:, refactor:). Muestra el diff antes de cada commit.
- Antes de cambiar código de impresión o de cobro, lee docs/DISENO_IMPRESION.md.
- Si una prueba falla, repórtalo. No la desactives ni la marques como omitida para que pase.
- Los cambios de impresión deben mantener la suite de pytest en verde.
- Los documentos en docs/AUDITORIA_*.md son históricos. No son fuente de verdad.
- Las pruebas del agente de Windows no se pueden ejecutar desde este entorno. Indícalo en vez de simular el resultado.

## Estado al cierre de la última sesión

**Producción**
- **Estado actual (2026-12-14, frontend):** bundle index-1266cd73.js (CSS index-c130a922.css), de 37c6795: en Configuración → Inventario el error de Guardar, Desactivar, ▲ ▼ y Reactivar sale debajo de la fila del item (antes salía arriba de la página y no se veía con la lista desplazada; el caso fue renombrar un item a "Arroz", que ya existe). Solo rsync, API sin tocar (fa3bda6). Respaldo /root/frontend-dist-pre-error-inventario/ (index-61476515.js). Cloudflare purgado por Jorge.
- Historial, frontend (2026-12-14): bundle index-61476515.js (CSS index-1eaf723c.css), de c3619a1: Efectivo en mano muestra solo las entregas y la fila del usuario conectado (al responsable la API le da las de todos y la tarjeta las mostraba como suyas), y el aviso rojo de rechazo sale solo mientras alguna de sus órdenes siga por entregar. Solo rsync, API sin tocar (fa3bda6). Respaldo /root/frontend-dist-pre-efectivo-propio/ (index-4964aa71.js). Cloudflare purgado por Jorge.
- Historial, frontend (2026-12-14): bundle index-4964aa71.js (CSS index-1eaf723c.css), de 258e28f: en Efectivo en mano, la lista de entregas de la caja se pliega ("Mis entregas de esta caja (N) Ver ▼"), cerrada por defecto y recordada por equipo en localStorage; las órdenes por entregar y el aviso de rechazo siempre visibles. Solo rsync, API sin tocar (fa3bda6). Respaldo /root/frontend-dist-pre-plegar-entregas/ (index-40b9f248.js). Cloudflare purgado por Jorge.
- Historial, frontend (2026-12-14): bundle index-40b9f248.js (CSS index-441546e5.css), de 0cd5d8d: en el resumen de Nueva orden, "Cambiar" corrige lo elegido de un combo en la misma línea (sin agregar otro producto), con − y + por línea; solo rsync, API sin tocar. Respaldo /root/frontend-dist-pre-cambiar-combo/ (index-7deb20df.js). Cloudflare purgado por Jorge.
- Historial, backend (2026-12-14 04:10 UTC): backend fa3bda6 (ticket único reactivado en 10920e2: un papel por orden al confirmar una entrega, con los componentes de Cocina), base en 021_revision_cierre sin migraciones nuevas; API reconstruida con la caja de Centro abierta, sin trabajos de impresión ni entregas pendientes y con el agente de Centro (actualizado el 2026-12-13) conectado antes y después. Frontend sin cambios en ese despliegue: bundle index-7deb20df.js (CSS index-842acae3.css). Respaldos: /root/backup_pre_ticket_unico_20261214_0409.dump (31 tablas con datos, sha256 acd13431...), con copia en ~/respaldos-foodops/; commit anterior en /root/head_pre_ticket_unico.txt (82674ec). 558 órdenes y 18 gastos antes y después; .env sha 18b5cffc sin cambio. Pendiente: Jorge valida el ticket único con la primera entrega real en Centro. El push lo hace Jorge a mano (desde la PC de desarrollo el remoto HTTPS no tiene credenciales y la llave SSH no está en GitHub).
- Historial, backend 82674ec (Gastos por caja en curso y eliminar gasto, d7dcfd1; ticket único revertido en el servidor en a51a01d), desplegado el 2026-12-14 a las 03:22 UTC con la caja de Centro abierta. Frontend index-7deb20df.js. Respaldos /root/backup_pre_gastos_20261214_0322.dump (sha256 d36f2527...), con copia en ~/respaldos-foodops/; /root/head_pre_gastos.txt (e3cb6a1); /root/frontend-dist-pre-gastos/ (index-5296e699.js). Cloudflare purgado por Jorge.
- Historial, frontend del 2026-12-13: bundle index-5296e699.js (51bb46b, POS con órdenes de hoy y usuario visible) y antes index-5ebd31d2.js (a9b25ff, lista de responsable en Cocina), solo rsync; respaldos /root/frontend-dist-pre-usuario-visible/ y /root/frontend-dist-pre-lista-responsable/ (index-a0bf4592.js).
- Historial, frontend del 2026-12-12 ~06:40 UTC: bundle index-a0bf4592.js (e3cb6a1, solo rsync; el servidor quedó en e3cb6a1 sin reconstruir la API, que no cambió desde c145644). Dashboard y Órdenes (/ordenes) muestran solo las de hoy (periodo=hoy); Órdenes deja elegir "Todas las fechas" a ROLES_VER_ORDENES_TODAS_FECHAS; "Nueva Orden" del Dashboard va a /pos/nueva-orden. Respaldo /root/frontend-dist-pre-dashboard-hoy/ (index-f473e3ad.js).
- Historial, backend y frontend c145644 (historial de cierres, revisión de gerencia y Excel; migración 021 y dependencia openpyxl 3.1.2), desplegado el 2026-12-12 a las 06:08 UTC sin cajas abiertas; 210 órdenes antes y después. Bundle index-f473e3ad.js. Respaldo /root/backup_pre_historial_cierres_20261212_0607.dump (31 tablas con datos, sha256 27659dcf...), con copia en ~/respaldos-foodops/; commit anterior en /root/head_pre_historial_cierres.txt (3f81a08); frontend anterior en /root/frontend-dist-pre-historial-cierres/ (index-6acf9a30.js).
- Historial, backend y frontend 3f81a08 (reporte de cierre, migración 020), desplegado el 2026-12-12 a las 05:40 UTC sin cajas abiertas; 210 órdenes antes y después. Bundle index-6acf9a30.js. Respaldo /root/backup_pre_reporte_cierre_20261212_0539.dump (30 tablas con datos, sha256 2512dd74...), con copia en ~/respaldos-foodops/; commit anterior en /root/head_pre_reporte_cierre.txt (b1e9471); frontend anterior en /root/frontend-dist-pre-reporte-cierre/ (index-31976ded.js).
- Historial, backend b1e9471 (bloqueos de cierre), desplegado el 2026-12-12 a las 02:05 UTC sin migraciones, con Centro sin caja abierta; base en 019_entrega_por_lote_y_vuelto, 210 órdenes. Respaldo /root/backup_pre_bloqueos_cierre_20261212_0205.dump (30 tablas con datos, sha256 ff6d757f...), con copia en ~/respaldos-foodops/; commit anterior en /root/head_pre_bloqueos_cierre.txt (4af7ea3).
- Historial, ticket detallado por orden al confirmar una entrega (4af7ea3): desplegado el 2026-12-12 a las 00:24 UTC. Pendiente: avisar a Centro del papel extra por lote y probarlo con una entrega real.
- Respaldo previo al ticket detallado: /root/backup_pre_ticket_lote_20261212_0024.dump (30 tablas con datos, sha256 800387ed...), con copia en ~/respaldos-foodops/; commit anterior en /root/head_pre_ticket_lote.txt (1107649).
- Historial, frontend del 2026-12-12 ~01:20 UTC: bundle index-92bde2b0.js (ce00eef, solo rsync): el cierre ya no cuenta órdenes canceladas. Centro no podía cerrar por la orden 232, cancelada con pendiente_recibir; el backend ya la excluía. Respaldo /root/frontend-dist-pre-cierre-canceladas/ (index-b3c33b0e.js).
- Historial, fix de cobro: backend 1107649 (210ceb6 más docs), desplegado el 2026-12-10 a las 22:41 UTC.
- Historial, frontend index-31976ded.js (CSS index-8f698ef7.css), servido desde el 2026-12-12 ~02:07 UTC (b1e9471, bloqueos de cierre). Respaldo /root/frontend-dist-pre-bloqueos-cierre/ (index-92bde2b0.js). Validación del precio de costillas en Cocina, pendiente.
- Respaldo previo al fix de cobro: /root/backup_pre_cobro_20261210_2153.dump (30 tablas con datos, sha256 2576b407...bd82), con copia en ~/respaldos-foodops/. Frontend anterior en /root/frontend-dist-pre-cobro/ (index-9a8b2e25.js).
- Historial, despliegue de 018 y 019 (2026-12-10, 15:25 UTC): backend 1e41a1a y bundle index-9a8b2e25.js. Se hizo antes de la ventana sin ventas planeada y sin el agente de Centro verificado en ese momento; el agente de Centro quedó actualizado después. Respaldo /root/backup_pre_018_019_20261210_1521.dump (28 tablas con datos, hash b8bb442c...63b64), con copia en la PC de desarrollo (~/respaldos-foodops/). Frontend anterior en /root/frontend-dist-pre-018-019/.
- El dump de verificación /tmp/verif.dump no existe ni en la PC de desarrollo ni en el servidor (revisado el 2026-12-10).
- Montos en quetzales: el frontend formatea todos los importes con formatQ() de foodops-web/src/utils/moneda.js (Q1,234.50, -Q5.00). No usar "$", toFixed a mano ni Intl con GTQ. El ticket (utils/ticket.js) mantiene su propio formato con Q.
- Tras desplegar frontend, purgar Cloudflare; los navegadores con la PWA abierta pueden necesitar cerrar y volver a abrir.
- Cobro en efectivo verificado: el vendedor registra, el responsable confirma, el cuadre cuenta solo COBRADA.
- Rotación de secretos completada para la contraseña de la base y la de admin. SECRET_KEY y JWT_SECRET siguen pendientes de rotar.
- Usuarios activos: admin (ADMIN, sin tienda, solo administración), vendedor1 (TOMADOR_ORDEN, Local Centro), alejandro (GERENTE_CENTRAL, sin tienda, sin POS), central_test (desactivado).
- Local Centro: vendedor y responsable creados; flujo de venta en efectivo probado de punta a punta.
- Centro (tienda id 2): impresora_activa = true, cajon_activo = false. El cajón no se ha comprado: no activarlo. Jordán y Auxiliar siguen desactivadas (ver docs/RUNBOOK_ACTIVAR_CENTRO.md).

- En producción desde 2026-11-07: facturación fase 1 (nombre obligatorio y datos fiscales), cargo de entrega con tope por tienda (Q200.00 en las 3 tiendas) y cancelación con motivo y contraseña en Órdenes y Cocina.
- En producción desde 2026-11-16: rol tomador_orden con permisos por acción, importes de órdenes ajenas ocultos al vendedor, numero_orden sin colisiones y día local único para listado y caja.
- En producción desde 2026-11-24: contenido del producto como campo único (migración 015); la columna descripcion sigue existiendo pero la API no la usa.
- En producción desde 2026-11-26: personal de cocina y responsable por orden (migración 016). Las 34 órdenes previas quedaron con exige_responsable_cocina = false.
- En producción desde 2026-11-26 (d7fc598): eliminar producto del menú con borrado lógico, y categorías en la base con posición configurable (migración 017). Validado por Jorge.
- En producción desde 2026-11-26 (65a627c): pestaña Inventario en Configuración para mantener los items de inventario.
- En producción desde 2026-11-26 (1ca331d, solo frontend): selector de componentes agrupado por tipo, grupos de Personalizar en el orden de la receta y productos de menor a mayor precio.
- En producción desde 2026-12-08 (986a3ea): una sola caja abierta por tienda (409 con la de un día anterior abierta), gastos, inventario y fondos en la caja que muestra Caja, y Órdenes con las de hoy o todas las fechas para gerencia.
- En producción desde 2026-12-09 (f79d9aa y 3738c0d, solo frontend): Cocina muestra el precio de lista (productos_menu.precio) del producto principal en los items de categoría combos (validado por Jorge) y costillas (CATEGORIAS_CON_PRECIO en KitchenTicket.vue); es el precio unitario, no el total de la línea. Se busca por nombre exacto porque orden_items no guarda producto_menu_id; no sale en el ticket de papel.
- Datos de prueba borrados en producción el 2026-12-08, a pedido de Jorge: las 38 órdenes (todas de Centro) con sus items, transacciones, componentes y trabajos de impresión. No quedan órdenes. El audit_log se conservó. También se borró la única caja (id 12, Centro, fecha 2026-11-26, de prueba) con su inventario de apertura: no quedan cajas, gastos, fondos ni inventarios diarios, y cada tienda abre su primera caja desde cero.
- Agente de impresión en Centro: imprime tickets de venta reales con CP858 y corte (2026-11-22). escpos.py se instala a mano en cada tienda; Jordán y Auxiliar no lo tienen.

**Seguridad pendiente**
- El historial de Git fue reescrito (los secretos ya no están en main). Quedan pendientes: solicitud a GitHub Support para purgar los commits anteriores a 755d717; revisar alertas de Secret Scanning; revisar forks.
- Hay respaldos con valores viejos en el servidor (/root/). Borrarlos cuando la producción esté estable varios días. Incluye /root/frontend-dist-previo-20261106 (frontend anterior al cambio a Q) y /root/frontend-dist-previo-20261107 (frontend anterior al despliegue de 4bff6c2).
- Respaldo de la base previo a las migraciones 013 y 014: /root/backups/ en el servidor y ~/respaldos-foodops/ en la máquina local. Contiene datos de producción: borrarlo junto con los demás respaldos.
- Respaldos posteriores en /root/, también con datos de producción: backup_pre_lote_20261116_0702.sql.gz, env_pre_lote.bak y frontend-dist-pre-lote/ (2026-11-16); backup_pre_contenido_20261124_0548.sql.gz y env_pre_contenido.bak (2026-11-24); backup_pre_personal_cocina_20261126_0033.sql.gz y frontend-dist-pre-personal-cocina/ (2026-11-26, con copia en ~/respaldos-foodops/); backup_pre_categorias_20261126_0156.sql.gz y frontend-dist-pre-categorias/ (2026-11-26, con copia en ~/respaldos-foodops/); backup_pre_items_20261126_0219.sql.gz y frontend-dist-pre-items/ (2026-11-26, con copia en ~/respaldos-foodops/); frontend-dist-pre-selector/ (2026-11-26, frontend index-7d046450.js); backup_pre_borrado_ordenes_20261209_0538.sql.gz y backup_pre_borrado_caja_20261209_0547.sql.gz (con copia en ~/respaldos-foodops/) y frontend-dist-pre-caja/ (2026-12-08, frontend index-8a4f9906.js) y frontend-dist-pre-precio-cocina/ (2026-12-09, frontend index-b761968f.js) y frontend-dist-pre-precio-costillas/ (2026-12-09, frontend index-5c358c4b.js). Borrarlos con los demás.
- Deuda de Cloudflare: la regla "Agente impresion" deja pasar /api/impresion/agente/* sin verificar el token en Cloudflare (Skip de Browser Integrity Check). El backend sí valida el token en cada petición. Pendiente: endurecer la regla cuando el plan lo permita, o exigir un header.

**Reglas aprendidas hoy (obligatorias)**
- Nunca editar .env.production con sed ni reemplazos de texto. Para secretos, usar un script en Python que valide el formato de DATABASE_URL y DATABASE_SYNC_URL (postgresql://usuario:clave@db:5432/foodops_db) antes de escribir, y que pruebe la conexión por TCP desde la red de Docker antes de recrear api.
- Una conexión psql por socket local dentro del contenedor no valida la contraseña (pg_hba usa trust para local). Validar siempre por TCP desde la red de Docker.
- Un bloqueo por intentos fallidos aparece en la tabla usuarios (intentos_fallidos, bloqueado_hasta). Revisarlo antes de suponer que la contraseña está mal.
- Un usuario de rol multitienda sin punto_id no puede operar POS. Los vendedores deben tener punto_id; admin no se usa para vender.
- El formato de .env.production y las URLs se verifican antes de reiniciar cualquier servicio.

**Pendiente de decisión**
- Si admin debe poder vender (requiere selector de tienda en el POS) o solo administrar (recomendado).
- Confirmar el rol de alejandro.
- Responsables y vendedores de Jordán y Auxiliar.
- Rotación de JWT_SECRET y SECRET_KEY (ver documentación de despliegue).

**Pendientes**
- frontend-dist del servidor: /opt/FoodOps/frontend-dist está versionado en git, y git status en el servidor muestra archivos borrados (index-0fe54d89.js, index-f67d0f70.css, registerSW.js, workbox-9c191d2f.js, *:Zone.Identifier) y sin rastrear (bundles nuevos subidos por rsync). Explicarlo en el registro del despliegue antes de hacer otro reset en el servidor: un reset --keep falla si un commit toca esos archivos.
- Devolución de órdenes pagadas (diseño pendiente).
- Caso real del 2026-12-13 en Centro (caja 17): vendedor1 registró la orden 619 con Q100 recibidos (el cliente dio Q60) y la duplicó como 621 con Q60; la 621 se cobró (entrega 385) y la 619 se rechazó (entrega 390). Después el responsable canceló las dos ("Mal cambio"), incluida la 621 ya cobrada: la caja 17 cierra con sobrante de Q55 (Q60 si no se entregó el vuelto de Q5). Muestra dos huecos: no hay forma de corregir el recibido de una orden antes de entregarla, y el sistema deja cancelar una orden cobrada.
- Huecos en los estados de la orden: PUT /status no valida transiciones ni deja auditoría; POST /cancelar acepta órdenes en listo o entregado.
