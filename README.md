# Proyecto Omega - Frontend & Contrato API (ERP Web & PWA Móvil)
**Cliente:** Frío y Agroindustria SpA (FYAG)  
**Versión:** 1.1.0 (Finanzas, Cotizador Inteligente, Cartera & Lookups)

## 1. Alcance Global del Proyecto (Scope)
El Proyecto Omega digitaliza la cadena de valor de FYAG integrando la oficina central (bodega, compras, finanzas y operaciones) con el personal desplegado en terreno (técnicos). El frontend es una **Single Page Application (SPA) construida en React (Vite)** que sirve dos experiencias de usuario totalmente distintas dependiendo del rol autenticado:

1. **ERP Web (Escritorio - `ERPLayout`):** Interfaz para administración y supervisión. Incluye catálogos, ingresos de compras con cascada de descuentos, control de inventario inmutable (Cardex), **Cotizador Inteligente con análisis de márgenes y aprobación en 1 clic**, orquestación de obras, **control de gastos directos, cuentas por cobrar/pagar (abonos y pagos auditados)** y dashboards de rentabilidad y alertas financieras.
2. **Portal Móvil (PWA - `MobileLayout`):** Interfaz diseñada bajo principios *Mobile-First* para técnicos en terreno. Posee botones de gran tamaño (Touch Targets), modo *offline* para operar dentro de cámaras frigoríficas, consumo de materiales (Egresos), imputación de horas, **rendición de gastos en terreno (viáticos, fletes, etc.)**, integración con la cámara del dispositivo y captura de firma digital mediante Canvas.

---

## 2. Seguridad y Control de Acceso (RBAC)
El sistema utiliza autenticación **Stateless con JWT (JSON Web Tokens)**. Los tokens expiran rápidamente y deben ser renovados (Rotación de Refresh Tokens) de forma transparente mediante interceptores de Axios.

Existen **6 roles estrictos**. El payload del token JWT devuelve el `id_rol` y `nombre_rol`, determinando el Layout, los menús visibles y el acceso a los endpoints del backend:

| Rol (`nombre_rol`) | Acceso Frontend (Layout) | Permisos Principales |
| :--- | :--- | :--- |
| **Administrador General** | ERP Web | Acceso total. CRUD usuarios. Autoriza reversas en Cardex, valida gastos de obra, gestiona pagos/anulaciones en cuentas de obra y documentos de compra. |
| **Administración** | ERP Web | Compras, facturación, clientes, cotizador/presupuestos, aprobación de presupuestos (1 clic), validación de gastos de obra, gestión de pagos/abonos (cobros y proveedores), alertas financieras y KPIs. (No puede crear usuarios Admin Generales). |
| **Bodega/Logística** | ERP Web | Catálogo de artículos (sin alterar `precio_lista_vigente` manualmente sin documento de compra), ingresos de compras, egresos a obras, Cardex (solo lectura/inserción), lookup de artículos. |
| **Supervisor de Obras** | ERP Web | Creación y aprobación de presupuestos, creación de obras, asignación de técnicos, cambio de estados, validación de horas y gastos de obra, visualización de rentabilidad. |
| **Técnico** | **PWA Móvil** | **Aislamiento estricto: solo ve sus propias obras (`id_tecnico`).** Consume materiales (Egresos en sus obras), registra horas, firma hojas de servicio y rinde gastos en estado `PENDIENTE`. **Bloqueado (`403 Forbidden`)** en clientes, presupuestos, catálogo/lookup de artículos, rentabilidad global, alertas financieras, validación de gastos y registro/anulación de pagos. |
| **Consulta** | ERP Web | Perfil auditor. Solo lectura global, sin capacidad de mutación (`POST`/`PATCH`/`DELETE` bloqueados). |

---

## 3. Arquitectura Offline e Idempotencia (PWA)
Las zonas agroindustriales (plantas frutícolas, viñas) tienen pésima conectividad. El frontend debe implementar un motor offline (Service Workers + IndexedDB/Dexie.js).

**El flujo obligatorio para Hojas de Servicio y Cardex (Egresos):**
1. Al detectar falta de red (`!navigator.onLine`), el frontend intercepta el formulario.
2. Genera un **UUID v4 (`client_uuid`)**.
3. Guarda el payload en IndexedDB (Cola de sincronización).
4. Al recuperar conexión, despacha la cola.
5. **Idempotencia:** Si la red se cae a la mitad de un `POST` exitoso y el frontend reintenta enviar el mismo `client_uuid`, el backend retornará `200 OK` (en lugar de `201 Created`) protegiendo el inventario de rebajas duplicadas y evitando hojas de servicio duplicadas.

---

## 4. Reglas de Negocio Críticas (Frontend & Backend)

1. **Inmutabilidad del Cardex:** Nunca envíes peticiones `PUT`, `PATCH` o `DELETE` a `/api/logistica/cardex/`. Solo acepta `POST` y `GET`. Cualquier corrección se hace emitiendo un nuevo `POST` con `tipo_movimiento: 'Reversa'` (solo `Administrador General`).
2. **Cálculos Financieros Enteros (CLP):** Toda moneda en Pesos Chilenos (`Integer`) viaja y se renderiza como entero sin decimales. Las cantidades fraccionarias de materiales, horas y tasas porcentuales son `Decimal`.
3. **Descuentos Multiplicativos en Cascada (Compras):** En documentos de compra, el frontend simula visualmente la cascada de descuentos por ítem:
   $$\text{Costo Neto Final} = \text{round}\big(\text{Costo Base} \times (1 - d_1) \times (1 - d_2) \times (1 - d_3)\big)$$
   El backend ignora totales enviados por el cliente y recalcula `subtotal`, `total_neto`, `iva` (19%) y `total_final` de forma autoritativa. En `Nota de Crédito`, descuenta stock (validando disponibilidad) sin sobrescribir `ultimo_costo`.
4. **Cotizador Inteligente y Semáforo de Rentabilidad:**
   - Cada presupuesto calcula `costo_teorico_total` a partir de sus partidas (`MATERIAL`, `MANO_OBRA`, `GASTO_DIRECTO`) más el `factor_imprevistos_porcentaje` (por defecto `5.00%`).
   - El endpoint `/sugerir-precio/` calcula el precio neto sugerido para alcanzar el `margen_objetivo_porcentaje` (por defecto `30.00%`) y clasifica la rentabilidad mediante un **semáforo** (`ROJO`, `AMARILLO`, `VERDE`).
   - Un presupuesto en estado `'Aprobado'` es inmutable en precio y no puede retroceder a `'Pendiente'`.
5. **Aprobación en 1 Clic (`POST /api/obras/presupuestos/<id>/aprobar/`):**
   - Cambia el estado del presupuesto a `'Aprobado'`.
   - Crea automáticamente la `Obra` vinculada y su `CuentaObra` con IVA 19% (`monto_total`).
   - Compromete (`stock_comprometido`) el stock de los ítems de tipo `MATERIAL` en bodega.
6. **Rendición y Validación de Gastos Directos de Obra:**
   - Cuando un `Técnico` rinde un gasto en terreno (`POST /api/obras/<obra_id>/gastos/`), este nace en estado `'PENDIENTE'` y **no suma al costo real** de la obra.
   - Solo cuando `Administración`, `Supervisor de Obras` o `Administrador General` lo aprueba (`PATCH /api/obras/gastos/<gasto_id>/validar/` con `estado_aprobacion: 'APROBADO'`), el monto impacta la rentabilidad real.
7. **Gestión de Cartera (Cuentas por Cobrar en Obras y Cuentas por Pagar en Compras):**
   - Soporta pagos parciales (`ABONO`) y `PAGO_TOTAL`.
   - Bloquea sobrepagos (`HTTP 400`) si `monto > saldo_pendiente` o si `PAGO_TOTAL` no coincide exactamente con el saldo pendiente.
   - **Prohibición de `DELETE` físico en pagos:** Las anulaciones se realizan vía `POST .../anular/` exigiendo `motivo_anulacion` (mínimo 5 caracteres), marcando el registro como `'ANULADO'`, recalculando el saldo y generando traza en `LogAuditoria`.
8. **Máquina de Estados de Obra (`HTTP 422`):** Al intentar pasar una obra a estado `'Finalizada'`, el backend rechaza el `PATCH` con `422 Unprocessable Entity` si falta cualquiera de los 4 requisitos:
   - Técnico asignado (`id_tecnico`).
   - Al menos una `HojaServicio` con `estado_firma=True`.
   - Al menos un registro en `HorasTrabajadas`.
   - Al menos un movimiento de `Egreso` en `Cardex` asociado a la obra.
   El frontend debe capturar el array `errores` del JSON de respuesta y desplegarlo al usuario.

---

## 5. Diccionario de Endpoints (API RESTful)

> **Base URL:** El servidor de producción/staging (ej. `https://api.fyag.cl`).  
> **Headers Globales:** `Authorization: Bearer <access_token>`, `Content-Type: application/json`.

### Módulo CORE (Seguridad, Usuarios y Lookups Base)
| Método | Endpoint | Payload Esperado (Body) | Respuesta Esperada | Descripción |
| :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/core/auth/login/` | `{ username, password }` | `200`: `{ access, refresh }` (incluye claims `rut`, `id_rol`, `nombre_rol`). | Autenticación inicial JWT. |
| `POST` | `/api/core/auth/refresh/` | `{ refresh }` | `200`: `{ access }` | Renovación del access token. |
| `GET` | `/api/core/usuarios/` | *Ninguno* | `200`: `[{ id_usuario, username, rut, first_name, email, rol, nombre_rol, estado_activo }]` | Listado paginado de usuarios. |
| `POST` | `/api/core/usuarios/` | `{ username, password, rut, first_name, last_name, email, rol }` | `201`: Objeto del usuario creado. | Crea usuario (`rol` numérico). |
| `PATCH` | `/api/core/usuarios/<id>/` | `{ rol, estado_activo, password (opc) }` | `200`: Usuario actualizado. | Desactiva o reasigna rol. |
| `GET` | `/api/core/roles/` | *Ninguno* | `200`: `[{ id_rol, nombre_rol }]` | Lista de los 6 roles paramétricos. |
| `GET` | `/api/core/lookups/tecnicos/` | *Ninguno* | `200`: `[{ id_usuario, username, first_name, last_name... }]` | **Sin Paginación:** Técnicos activos para `<select>` de asignación de obras. |

### Módulo LOGÍSTICA (Catálogo, Cardex y Lookups)
| Método | Endpoint | Payload Esperado (Body) | Respuesta Esperada | Descripción |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/logistica/articulos/` | *Ninguno* | `200`: `[{ id, codigo_interno, nombre, categoria, unidad_medida, stock_disponible, stock_comprometido, stock_minimo, ultimo_costo, precio_lista_vigente }]` | Catálogo paginado de bodega. |
| `POST` | `/api/logistica/articulos/` | `{ codigo_interno, nombre, categoria, unidad_medida, stock_minimo, precio_lista_vigente }` | `201`: Artículo creado. | Crea nuevo artículo en bodega. |
| `PATCH` | `/api/logistica/articulos/<id>/` | `{ nombre, ubicacion, stock_minimo, precio_lista_vigente... }` | `200` o `403` (si Bodega intenta cambiar `precio_lista_vigente`). | Actualiza ficha de artículo. |
| `GET` / `POST` | `/api/logistica/cardex/` | `{ id_articulo, tipo_movimiento, id_obra (opc), cantidad, precio_unitario, client_uuid (opc), motivo_reversa (opc), id_movimiento_original (opc) }` | `201 Created` o `200 OK` (si `client_uuid` ya existía). | **CRÍTICO (Inmutable):** Registra `Ingreso`, `Egreso`, `Merma`, `Devolucion` o `Reversa`. Retorna `400` si no hay stock suficiente. |
| `GET` | `/api/logistica/lookups/articulos/` | *Ninguno* | `200`: `[{ id, codigo_interno, nombre, unidad_medida, stock_disponible, ultimo_costo }]` (o `403` para `Técnico`). | **Sin Paginación:** Ordenado por `nombre` para autocompletar costos teóricos en el Cotizador Inteligente. |
| `GET` | `/api/logistica/lookups/articulos-activos/` | *Ninguno* | `200`: `[{ id, nombre, codigo_interno... }]` | **Sin Paginación:** Selector ligero de artículos para Compras y Egresos móviles. |

### Módulo COMPRAS (Proveedores, Documentos y Cartera por Pagar)
| Método | Endpoint | Payload Esperado (Body) | Respuesta Esperada | Descripción |
| :--- | :--- | :--- | :--- | :--- |
| `GET` / `POST` | `/api/compras/proveedores/` | `{ rut, razon_social, direccion, banco, tipo_cuenta, numero_cuenta, email_pagos }` | `200` / `201`: Proveedor con `contactos: []`. | Directorio de proveedores. |
| `GET` / `POST` | `/api/compras/documentos/` | `{ id_proveedor, tipo_documento, folio, fecha_ingreso, fecha_vencimiento (opc), descuentos_generales (opc), descuento_pago_anticipado (opc), detalles: [{ id_articulo, cantidad, costo_base, descuento_1, descuento_2, descuento_3 }] }` | `201`: Documento con `subtotal`, `total_neto`, `iva`, `total_final`, `estado_pago`, `total_pagado`, `saldo_pendiente`, `esta_vencido`. | Crea `Factura`, `Boleta`, `Guía` o `Nota de Crédito`. Recalcula cascada e impacta stock/Cardex. Soporta filtro `?id_proveedor=`. |
| `GET` / `POST` | `/api/compras/documentos/<doc_id>/pagos/` | `{ tipo_pago ('ABONO' \| 'PAGO_TOTAL'), monto, fecha_pago, medio_pago, referencia_comprobante (opc) }` | `200` (resumen + lista) / `201` (pago + saldos actualizados). | Registra abonos o pago total a proveedor. Bloquea sobrepagos (`400`). |
| `POST` | `/api/compras/pagos/<pago_id>/anular/` | `{ motivo_anulacion }` | `200`: `{ detail, saldo_pendiente, estado_pago }` | Anulación auditada de pago de compra (sin `DELETE` físico). |

### Módulo OBRAS (Clientes, Cotizador, Proyectos, Terreno, Cartera y Lookups)
| Método | Endpoint | Payload Esperado (Body) | Respuesta Esperada | Descripción |
| :--- | :--- | :--- | :--- | :--- |
| `GET` / `POST` | `/api/obras/clientes/` | `{ rut, razon_social, giro }` | `200` / `201`: Cliente mandante con `contactos`. | Gestión de clientes mandantes (`403` para `Técnico`). |
| `GET` / `POST` | `/api/obras/contactos-cliente/` | `{ id_cliente, nombre, rut, cargo, email, telefono }` | `200` / `201`: Contacto (soporta `?id_cliente=`). | Contactos asociados a cliente mandante. |
| `GET` / `POST` | `/api/obras/presupuestos/` | `{ id_cliente, precio_venta_neto, margen_objetivo_porcentaje, factor_imprevistos_porcentaje }` | `200` / `201`: Presupuesto con `analisis_teorico`. | Listado y creación de cotizaciones. |
| `GET` / `PATCH` | `/api/obras/presupuestos/<id>/` | `{ estado, precio_venta_neto, margen_objetivo_porcentaje... }` | `200` o `400` (si ya está `Aprobado`). | Actualiza borrador de presupuesto y registra auditoría. |
| `GET` / `POST` | `/api/obras/presupuestos/<presupuesto_id>/detalles/` | `{ tipo_item ('MATERIAL' \| 'MANO_OBRA' \| 'GASTO_DIRECTO'), articulo (opc), descripcion (opc), cantidad, costo_unitario_estimado }` | `200` / `201`: Partida creada y totales recalculados. | Agrega ítems al presupuesto. |
| `DELETE` | `/api/obras/presupuestos/detalles/<id>/` | *Ninguno* | `204 No Content` | Elimina partida de presupuesto no aprobado y recalcula totales. |
| `POST` | `/api/obras/presupuestos/<presupuesto_id>/sugerir-precio/` | `{ margen_objetivo (opc), imprevistos (opc), aplicar (bool) }` | `200`: `{ costo_teorico_total, precio_sugerido_neto, margen_actual_porcentaje, semaforo... }` | Simula o aplica precio de venta neto según margen objetivo e imprevistos. |
| `POST` | `/api/obras/presupuestos/<presupuesto_id>/aprobar/` | `{ tecnico_id (opc), tipo_servicio, fecha_vencimiento_cuenta (opc) }` | `201`: `{ presupuesto, obra, cuenta }` | **Aprobación en 1 clic:** Aprueba presupuesto, crea `Obra`, crea `CuentaObra` (IVA 19%) y reserva stock. |
| `GET` / `POST` | `/api/obras/obras/` | `{ id_presupuesto (opc), id_cliente, id_tecnico (opc), tipo_servicio }` | `200` / `201`: Lista/creación de Obras. | El backend filtra automáticamente solo obras asignadas si el rol es `Técnico`. |
| `GET` / `PATCH` | `/api/obras/obras/<id>/` | `{ estado, id_tecnico (opc) }` | `200` o `422 Unprocessable Entity` (`{ errores: [] }`) | Cambia estado o asigna técnico. Valida los 4 requisitos al pasar a `'Finalizada'`. |
| `GET` | `/api/obras/<obra_id>/rentabilidad/` | *Ninguno* | `200`: `{ ingresos, costos_teoricos, costos_reales, margen_real, estado_cuenta... }` | Análisis financiero detallado de una obra (`403` para `Técnico`). |
| `GET` | `/api/obras/alertas-financieras/` | *Ninguno* | `200`: `{ cuentas_obra_vencidas, facturas_compra_vencidas, obras_bajo_margen, gastos_pendientes_aprobacion }` | Tablero consolidado de alertas financieras globales (`403` para `Técnico`). |
| `GET` / `POST` | `/api/obras/<obra_id>/gastos/` | `{ categoria, descripcion, monto, fecha_gasto, numero_documento (opc), ruta_comprobante (opc) }` | `200` / `201`: Gasto creado en `PENDIENTE`. | Rendición de gastos operativos o en terreno. |
| `PATCH` | `/api/obras/gastos/<gasto_id>/validar/` | `{ estado_aprobacion ('APROBADO' \| 'RECHAZADO') }` | `200`: Gasto validado (`403` para `Técnico`). | Aprueba o rechaza un gasto; solo `APROBADO` suma al costo real. |
| `GET` / `POST` | `/api/obras/<obra_id>/pagos/` | `{ tipo_pago ('ABONO' \| 'PAGO_TOTAL'), monto, fecha_pago, medio_pago, referencia_comprobante (opc) }` | `200` (resumen `CuentaObra` + `pagos`) / `201` (pago + saldo actualizado). | Gestión de cobros y abonos de la cuenta de obra (`403` para `Técnico`). |
| `POST` | `/api/obras/pagos/<pago_id>/anular/` | `{ motivo_anulacion }` | `200`: `{ detail, saldo_pendiente, estado }` | Anulación auditada de abono/pago de obra (sin `DELETE` físico). |
| `GET` / `POST` | `/api/obras/hojas-servicio/` | `{ client_uuid (opc), id_obra, estado_firma, firma_canvas_base64, ruta_fotografia (opc) }` | `201` o `200` (Idempotencia por `client_uuid`). | Firma táctil Base64 del cliente capturada en terreno. |
| `GET` / `POST` | `/api/obras/horas-trabajadas/` | `{ id_obra, id_tecnico, cantidad_horas, costo_hora }` | `201`: Horas registradas. | Imputación de HH a la obra. |
| `GET` | `/api/obras/lookups/mis-obras/` | *Ninguno* | `200`: `[{ id, label, cliente, tipo_servicio }]` | **Sin Paginación:** Obras en estado `'En proceso'` (filtradas por `id_tecnico` si es `Técnico`) para selectores móviles y operativos. |
| `GET` | `/api/obras/lookups/clientes/` | *Ninguno* | `200`: `[{ id, rut, razon_social... }]` (o `403` para `Técnico`). | **Sin Paginación:** Ordenado por `razon_social` para dropdowns de creación de Obras/Presupuestos. |

### Módulo REPORTES (Analítica y Exportaciones)
*Nota: Estas rutas devuelven JSON analítico o archivos binarios (`Blob`). Configura Axios con `responseType: 'blob'` para las descargas de archivos.*

| Método | Endpoint | Parámetros Query / Payload | Respuesta Esperada | Descripción |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/reportes/dashboard-kpis/` | *Ninguno* | `200`: `{ obras_por_estado, alertas_stock_critico, compras_del_mes, presupuestos_aprobados_mes }` | Resumen global en tiempo real. |
| `GET` | `/api/reportes/rentabilidad-obras/` | *Ninguno* | `200`: `[{ id, tipo_servicio, monto_presupuesto, costo_materiales, costo_horas, margen_neto }]` | Estado financiero consolidado de obras. |
| `GET` | `/api/reportes/alertas-stock/` | *Ninguno* | `200`: `[{ id, codigo_interno, nombre, stock_disponible, deficit }]` | Lista de artículos debajo del stock mínimo ordenados por gravedad. |
| `GET` | `/api/reportes/exportar/cardex-excel/` | `?fecha_inicio=X&fecha_fin=Y&id_articulo=Z` | `200`: Binario `.xlsx` (`application/vnd.openxmlformats...`) | Descarga Excel del historial de bodega (genera log de auditoría). |
| `GET` | `/api/reportes/exportar/hoja-servicio-pdf/<id_hoja>/` | *Ninguno* | `200`: Binario `.pdf` (`application/pdf`) | Renderiza comprobante en PDF con incrustación de la firma táctil Base64. |

---

## 6. Scripts de Mantenimiento y Seed de Base de Datos (Backend)
Para reiniciar el entorno de desarrollo/staging respetando triggers de inmutabilidad (`logistica_cardex`) y roles paramétricos (`roles`):
1. `python limpiar_bd.py` — Ejecuta `TRUNCATE ... RESTART IDENTITY CASCADE` sobre las tablas operativas de `obras`, `compras`, `logistica` y `log_auditoria`, preservando `roles`, `usuarios` y `django_migrations`.
2. `python poblar.py` — Genera usuarios por rol, catálogo de artículos, proveedores, facturas de compra integradas con Cardex y pagos, clientes mandantes, presupuestos con partidas valorizadas, obras en proceso/finalizadas, cuentas por cobrar, abonos, gastos de obra, horas trabajadas y hojas de servicio firmadas.

---
**Desarrollado para:** Operaciones de Alta Exigencia en la Agroindustria Chilena.
## Pruebas

Instrucciones, matriz OWASP y fichas de cada test: [TESTING_README.md](../TESTING_README.md).
