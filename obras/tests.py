import uuid
from decimal import Decimal

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from compras.models import DocumentoCompra, Proveedor
from core.models import LogAuditoria, Rol, Usuario
from logistica.models import Articulo, Cardex
from obras.models import (
    ClienteMandante,
    CuentaObra,
    DetallePresupuesto,
    GastoObra,
    HojaServicio,
    HorasTrabajadas,
    Obra,
    PagoObra,
    Presupuesto,
)


class ObrasBaseTestCase(APITestCase):
    def setUp(self):
        super().setUp()

        # Roles
        self.rol_admin_gral = Rol.objects.create(nombre_rol=Rol.ADMIN_GENERAL)
        self.rol_admin = Rol.objects.create(nombre_rol=Rol.ADMINISTRACION)
        self.rol_bodega = Rol.objects.create(nombre_rol=Rol.BODEGA)
        self.rol_tecnico = Rol.objects.create(nombre_rol=Rol.TECNICO)
        self.rol_supervisor = Rol.objects.create(nombre_rol=Rol.SUPERVISOR)
        self.rol_consulta = Rol.objects.create(nombre_rol=Rol.CONSULTA)

        # Usuarios
        self.admin_gral = Usuario.objects.create_user(username='admin_gral', rut='101-0', password='pass', rol=self.rol_admin_gral)
        self.admin = Usuario.objects.create_user(username='admin', rut='111-1', password='pass', rol=self.rol_admin)
        self.supervisor = Usuario.objects.create_user(username='supervisor', rut='444-4', password='pass', rol=self.rol_supervisor)
        self.bodega = Usuario.objects.create_user(username='bodega', rut='555-5', password='pass', rol=self.rol_bodega)
        self.consulta = Usuario.objects.create_user(username='consulta', rut='666-6', password='pass', rol=self.rol_consulta)
        self.tecnico1 = Usuario.objects.create_user(username='tecnico1', rut='222-2', password='pass', rol=self.rol_tecnico)
        self.tecnico2 = Usuario.objects.create_user(username='tecnico2', rut='333-3', password='pass', rol=self.rol_tecnico)

        # Entidades Base
        self.cliente = ClienteMandante.objects.create(rut='777-7', razon_social='Cliente Test', giro='Giro Test')
        self.presupuesto = Presupuesto.objects.create(
            id_cliente=self.cliente,
            estado=Presupuesto.ESTADO_PENDIENTE,
            precio_venta_neto=100000,
            iva_estimado=19000,
            monto_total=119000,
        )

        # Obras
        self.obra_tec1 = Obra.objects.create(
            id_presupuesto=self.presupuesto,
            id_cliente=self.cliente,
            id_tecnico=self.tecnico1,
            tipo_servicio='Mantenimiento',
            estado=Obra.ESTADO_PROCESO,
        )
        self.obra_tec2 = Obra.objects.create(
            id_presupuesto=self.presupuesto,
            id_cliente=self.cliente,
            id_tecnico=self.tecnico2,
            tipo_servicio='Instalación',
            estado=Obra.ESTADO_PROCESO,
        )
        self.obra_sin_tecnico = Obra.objects.create(
            id_presupuesto=self.presupuesto,
            id_cliente=self.cliente,
            tipo_servicio='Reparación',
            estado=Obra.ESTADO_PROCESO,
        )

        # URLs base
        self.clientes_url = reverse('obras:clientes_list_create')
        self.contactos_url = reverse('obras:contacto_cliente_list_create')
        self.presupuestos_url = reverse('obras:presupuestos_list_create')
        self.obras_url = reverse('obras:obras_list_create')
        self.hojas_servicio_url = reverse('obras:hojas_servicio_list_create')


class ObrasFuncionalTests(ObrasBaseTestCase):

    def test_a01_rbac_clientes_presupuestos_denegados_tecnico(self):
        """A01:2025 - Técnico no puede acceder a clientes, contactos ni presupuestos."""
        self.client.force_authenticate(user=self.tecnico1)
        self.assertEqual(self.client.get(self.clientes_url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get(self.contactos_url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get(self.presupuestos_url).status_code, status.HTTP_403_FORBIDDEN)

    def test_a01_rbac_obras_filtro_por_tecnico(self):
        """A01:2025 - Técnico solo ve sus propias obras y no puede editarlas ni crearlas."""
        self.client.force_authenticate(user=self.tecnico1)

        res = self.client.get(self.obras_url)
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.data['results'] if 'results' in res.data else res.data
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]['id_tecnico'], self.tecnico1.pk)

        url_obra_ajena = reverse('obras:obras_detail', kwargs={'pk': self.obra_tec2.id})
        self.assertEqual(self.client.get(url_obra_ajena).status_code, status.HTTP_404_NOT_FOUND)

        payload = {'id_cliente': self.cliente.id, 'tipo_servicio': 'Test'}
        self.assertEqual(self.client.post(self.obras_url, payload).status_code, status.HTTP_403_FORBIDDEN)

        url_obra_propia = reverse('obras:obras_detail', kwargs={'pk': self.obra_tec1.id})
        self.assertEqual(self.client.patch(url_obra_propia, {'estado': Obra.ESTADO_FINALIZADA}).status_code, status.HTTP_403_FORBIDDEN)

    def test_a06_maquina_estados_cierre_obra_fallos(self):
        """A06:2025 - Reglas de negocio para pasar a 'Finalizada' (422 Unprocessable Entity)."""
        self.client.force_authenticate(user=self.admin)

        url_sin_tec = reverse('obras:obras_detail', kwargs={'pk': self.obra_sin_tecnico.id})
        res1 = self.client.patch(url_sin_tec, {'estado': Obra.ESTADO_FINALIZADA})
        self.assertEqual(res1.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY)
        self.assertIn("La obra no tiene un técnico asignado.", res1.data['errores'])

        url_obra = reverse('obras:obras_detail', kwargs={'pk': self.obra_tec1.id})

        res2 = self.client.patch(url_obra, {'estado': Obra.ESTADO_FINALIZADA})
        self.assertEqual(res2.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY)
        self.assertTrue(any("hoja de servicio" in e for e in res2.data['errores']))

        HojaServicio.objects.create(id_obra=self.obra_tec1, estado_firma=True)

        res3 = self.client.patch(url_obra, {'estado': Obra.ESTADO_FINALIZADA})
        self.assertEqual(res3.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY)
        self.assertTrue(any("horas trabajadas" in e for e in res3.data['errores']))

        HorasTrabajadas.objects.create(id_obra=self.obra_tec1, id_tecnico=self.tecnico1, cantidad_horas=Decimal('2.5'), costo_hora=10000)

        res4 = self.client.patch(url_obra, {'estado': Obra.ESTADO_FINALIZADA})
        self.assertEqual(res4.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY)
        self.assertTrue(any("Cardex" in e for e in res4.data['errores']))

    def test_a06_maquina_estados_cierre_obra_exito(self):
        """A06:2025 - Cierre de obra exitoso tras cumplir los 4 requisitos."""
        self.client.force_authenticate(user=self.admin)
        url_obra = reverse('obras:obras_detail', kwargs={'pk': self.obra_tec1.id})

        HojaServicio.objects.create(id_obra=self.obra_tec1, estado_firma=True)
        HorasTrabajadas.objects.create(id_obra=self.obra_tec1, id_tecnico=self.tecnico1, cantidad_horas=Decimal('2.5'), costo_hora=10000)

        articulo = Articulo.objects.create(codigo_interno='TEST', nombre='Test', categoria='Test', unidad_medida='U')
        Cardex.objects.create(id_articulo=articulo, id_usuario=self.tecnico1, id_obra=self.obra_tec1, tipo_movimiento=Cardex.TIPO_EGRESO, cantidad=1, precio_unitario=100)

        res = self.client.patch(url_obra, {'estado': Obra.ESTADO_FINALIZADA})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['estado'], Obra.ESTADO_FINALIZADA)

    def test_a06_presupuesto_no_puede_retroceder(self):
        """A06:2025 - Presupuesto Aprobado vía /aprobar/ no puede volver a Pendiente."""
        self.client.force_authenticate(user=self.admin)
        url_presupuesto = reverse('obras:presupuesto_detail', kwargs={'pk': self.presupuesto.id})
        url_aprobar = reverse('obras:presupuesto_aprobar', kwargs={'presupuesto_id': self.presupuesto.id})

        # PATCH directo a Aprobado debe rechazarse (exige endpoint /aprobar/)
        res_patch_directo = self.client.patch(url_presupuesto, {'estado': Presupuesto.ESTADO_APROBADO})
        self.assertEqual(res_patch_directo.status_code, status.HTTP_400_BAD_REQUEST)

        # Agregar ítem cotizado y aprobar mediante endpoint oficial
        DetallePresupuesto.objects.create(
            presupuesto=self.presupuesto,
            tipo_item=DetallePresupuesto.TIPO_MANO_OBRA,
            descripcion='Servicio técnico base',
            cantidad=Decimal('2.00'),
            costo_unitario_estimado=25000,
        )
        res_aprob = self.client.post(url_aprobar, {'tipo_servicio': 'Mantenimiento Preventivo'}, format='json')
        self.assertEqual(res_aprob.status_code, status.HTTP_201_CREATED)

        # Intentar retroceder a Pendiente (400)
        res_fallo = self.client.patch(url_presupuesto, {'estado': Presupuesto.ESTADO_PENDIENTE})
        self.assertEqual(res_fallo.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("no puede retroceder", str(res_fallo.data))

    def test_a08_idempotencia_hoja_servicio(self):
        """A08:2025 - Idempotencia en HojaServicio con client_uuid (201 -> 200)."""
        self.client.force_authenticate(user=self.tecnico1)
        uid = str(uuid.uuid4())

        payload = {'client_uuid': uid, 'id_obra': self.obra_tec1.id, 'estado_firma': True,
                   'firma_canvas_base64': 'data:image/png;base64,iVBORw0KGgo='}

        res1 = self.client.post(self.hojas_servicio_url, payload)
        self.assertEqual(res1.status_code, status.HTTP_201_CREATED)

        res2 = self.client.post(self.hojas_servicio_url, payload)
        self.assertEqual(res2.status_code, status.HTTP_200_OK)

        self.assertEqual(HojaServicio.objects.filter(client_uuid=uid).count(), 1)

    def test_a10_firma_canvas_base64_extensa(self):
        """A10:2025 - Almacenamiento de string Base64 >10.000 chars en TextField."""
        self.client.force_authenticate(user=self.tecnico1)
        firma_gigante = "data:image/png;base64,iVBORw0KGgo" + ("A" * 14997)

        payload = {'id_obra': self.obra_tec1.id, 'firma_canvas_base64': firma_gigante, 'estado_firma': True}

        res = self.client.post(self.hojas_servicio_url, payload)
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)

        hoja = HojaServicio.objects.get(id=res.data['id'])
        self.assertEqual(len(hoja.firma_canvas_base64), len(firma_gigante))
        self.assertEqual(hoja.firma_canvas_base64, firma_gigante)

    def test_a05_validacion_rut_y_sqli_cliente(self):
        """A05:2025 - Validación RUT y SQLi en filtro ?id_cliente=."""
        self.client.force_authenticate(user=self.admin)

        payload = {'id_cliente': self.cliente.id, 'nombre': 'N', 'rut': 'INVAL1D', 'cargo': 'C', 'email': 'a@a.cl', 'telefono': '1'}
        res = self.client.post(self.contactos_url, payload)
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        sqli_payload = "1; DROP TABLE obras_cliente_mandante--"
        url = f"{self.contactos_url}?id_cliente={sqli_payload}"
        res_sqli = self.client.get(url)
        self.assertEqual(res_sqli.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a09_logging_auditoria_presupuestos(self):
        """A09:2025 - Registro OP_UPDATE en LogAuditoria al cambiar estado de Presupuesto."""
        self.client.force_authenticate(user=self.admin)
        url_presupuesto = reverse('obras:presupuesto_detail', kwargs={'pk': self.presupuesto.id})

        count_antes = LogAuditoria.objects.filter(tabla_afectada='obras_presupuesto').count()

        res = self.client.patch(url_presupuesto, {'estado': Presupuesto.ESTADO_RECHAZADO})
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        count_despues = LogAuditoria.objects.filter(tabla_afectada='obras_presupuesto').count()
        self.assertEqual(count_despues, count_antes + 1)

        log = LogAuditoria.objects.filter(tabla_afectada='obras_presupuesto').last()
        self.assertEqual(log.tipo_operacion, LogAuditoria.OP_UPDATE)
        self.assertEqual(log.valor_anterior['estado'], Presupuesto.ESTADO_PENDIENTE)
        self.assertEqual(log.valor_nuevo['estado'], Presupuesto.ESTADO_RECHAZADO)


class ObrasFinanzasCotizadorTests(ObrasBaseTestCase):
    """Suite de pruebas financieras, cotizador inteligente, cobranzas y RBAC."""

    def test_cotizador_semaforo_y_sugeridor_precios(self):
        """1. Verifica semáforo ROJO (margen 9,09%) y cálculo sugerido de $1.428.571 CLP neto."""
        self.client.force_authenticate(user=self.supervisor)

        presupuesto = Presupuesto.objects.create(id_cliente=self.cliente, precio_venta_neto=0)
        url_detalles = reverse('obras:presupuesto_detalles_list_create', kwargs={'presupuesto_id': presupuesto.id})
        url_detail = reverse('obras:presupuesto_detail', kwargs={'pk': presupuesto.id})
        url_sugerir = reverse('obras:presupuesto_sugerir_precio', kwargs={'presupuesto_id': presupuesto.id})

        # Agregar partidas por un costo teórico total de $1.000.000 CLP
        res_d1 = self.client.post(url_detalles, {
            'tipo_item': DetallePresupuesto.TIPO_MANO_OBRA,
            'descripcion': 'Horas técnicos especialistas',
            'cantidad': '10.00',
            'costo_unitario_estimado': 60000,
        }, format='json')
        self.assertEqual(res_d1.status_code, status.HTTP_201_CREATED)

        res_d2 = self.client.post(url_detalles, {
            'tipo_item': DetallePresupuesto.TIPO_GASTO_DIRECTO,
            'descripcion': 'Arriendo grúa horquilla',
            'cantidad': '4.00',
            'costo_unitario_estimado': 100000,
        }, format='json')
        self.assertEqual(res_d2.status_code, status.HTTP_201_CREATED)

        # Fijar precio de venta neto en $1.100.000 -> utilidad $100.000 -> margen 9,09% -> alerta ROJO
        res_precio = self.client.patch(url_detail, {'precio_venta_neto': 1100000}, format='json')
        self.assertEqual(res_precio.status_code, status.HTTP_200_OK)
        analisis = res_precio.data['analisis_teorico']
        self.assertEqual(analisis['costo_teorico_total'], 1000000)
        self.assertEqual(analisis['margen_real_porcentaje'], 9.09)
        self.assertEqual(analisis['nivel_alerta'], 'ROJO')

        # Solicitar sugerencia con margen objetivo 30% e imprevistos 0%
        res_sug = self.client.post(url_sugerir, {'margen_objetivo': '30.00', 'imprevistos': '0.00', 'aplicar': False}, format='json')
        self.assertEqual(res_sug.status_code, status.HTTP_200_OK)
        self.assertEqual(res_sug.data['sugerencia']['precio_neto_sugerido'], 1428571)
        self.assertEqual(res_sug.data['sugerencia']['iva_sugerido'], 271428)
        self.assertEqual(res_sug.data['sugerencia']['precio_bruto_sugerido'], 1699999)

    def test_aprobacion_presupuesto_1_clic_y_reserva_stock(self):
        """2. Aprueba presupuesto 1-clic creando Obra, CuentaObra con IVA 19% y reservando stock."""
        articulo = Articulo.objects.create(
            codigo_interno='MAT-001',
            nombre='Cañería Cobre 1/2',
            categoria='Materiales',
            unidad_medida='Metro',
            stock_disponible=Decimal('30.00'),
            stock_comprometido=Decimal('2.00'),
            ultimo_costo=20000,
        )

        presupuesto = Presupuesto.objects.create(id_cliente=self.cliente, precio_venta_neto=500000)
        DetallePresupuesto.objects.create(
            presupuesto=presupuesto,
            tipo_item=DetallePresupuesto.TIPO_MATERIAL,
            articulo=articulo,
            descripcion=articulo.nombre,
            cantidad=Decimal('5.00'),
            costo_unitario_estimado=20000,
        )

        url_aprobar = reverse('obras:presupuesto_aprobar', kwargs={'presupuesto_id': presupuesto.id})

        # Supervisor no puede aprobar presupuestos (403)
        self.client.force_authenticate(user=self.supervisor)
        res_forbidden = self.client.post(url_aprobar, {'tecnico_id': self.tecnico1.pk, 'tipo_servicio': 'Instalación Red'}, format='json')
        self.assertEqual(res_forbidden.status_code, status.HTTP_403_FORBIDDEN)

        # Administración ejecuta aprobación 1-clic
        self.client.force_authenticate(user=self.admin)
        res = self.client.post(url_aprobar, {
            'tecnico_id': self.tecnico1.pk,
            'tipo_servicio': 'Instalación Red',
            'fecha_vencimiento_cuenta': '2026-12-30',
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)

        presupuesto.refresh_from_db()
        articulo.refresh_from_db()

        self.assertEqual(presupuesto.estado, Presupuesto.ESTADO_APROBADO)
        self.assertEqual(articulo.stock_comprometido, Decimal('7.00'))

        obra = Obra.objects.get(pk=res.data['obra_id'])
        self.assertEqual(obra.id_presupuesto_id, presupuesto.id)
        self.assertEqual(obra.id_tecnico_id, self.tecnico1.pk)

        cuenta = CuentaObra.objects.get(obra=obra)
        self.assertEqual(cuenta.monto_total, 595000)  # 500.000 + 19% IVA
        self.assertEqual(cuenta.estado, CuentaObra.ESTADO_PENDIENTE)
        self.assertTrue(LogAuditoria.objects.filter(tabla_afectada='obras_presupuesto_obra').exists())

    def test_rendicion_gasto_tecnico_y_aprobacion_admin(self):
        """3. Técnico rinde gasto en PENDIENTE (no suma al costo real) hasta aprobación de Administración."""
        url_gastos = reverse('obras:obra_gastos_list_create', kwargs={'obra_id': self.obra_tec1.id})
        url_rentabilidad = reverse('obras:obra_rentabilidad', kwargs={'obra_id': self.obra_tec1.id})

        # Técnico rinde gasto de $35.000
        self.client.force_authenticate(user=self.tecnico1)
        res_crear = self.client.post(url_gastos, {
            'categoria': GastoObra.CAT_VIATICO,
            'descripcion': 'Alimentación equipo terreno',
            'monto': 35000,
            'fecha_gasto': '2026-12-07',
            'numero_documento': 'BOL-901',
        }, format='json')
        self.assertEqual(res_crear.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res_crear.data['estado_aprobacion'], GastoObra.ESTADO_PENDIENTE)
        gasto_id = res_crear.data['id']

        # Antes de aprobar: Administración consulta rentabilidad y costo real debe ser $0
        self.client.force_authenticate(user=self.admin)
        res_rent_previa = self.client.get(url_rentabilidad)
        self.assertEqual(res_rent_previa.status_code, status.HTTP_200_OK)
        self.assertEqual(res_rent_previa.data['resumen_rentabilidad']['costo_gastos_directos_real'], 0)
        self.assertEqual(res_rent_previa.data['alertas']['gastos_pendientes_aprobacion'], 1)
        self.assertEqual(res_rent_previa.data['alertas']['monto_gastos_pendientes_aprobacion'], 35000)

        # Administración aprueba el gasto vía /validar/
        url_validar = reverse('obras:gasto_obra_validar', kwargs={'gasto_id': gasto_id})
        res_val = self.client.patch(url_validar, {'estado_aprobacion': GastoObra.ESTADO_APROBADO}, format='json')
        self.assertEqual(res_val.status_code, status.HTTP_200_OK)
        self.assertEqual(res_val.data['estado_aprobacion'], GastoObra.ESTADO_APROBADO)

        # Tras aprobar: el gasto de $35.000 impacta el costo real y la utilidad neta
        res_rent_post = self.client.get(url_rentabilidad)
        self.assertEqual(res_rent_post.status_code, status.HTTP_200_OK)
        self.assertEqual(res_rent_post.data['resumen_rentabilidad']['costo_gastos_directos_real'], 35000)
        self.assertEqual(res_rent_post.data['resumen_rentabilidad']['costo_total_real'], 35000)
        self.assertEqual(res_rent_post.data['resumen_rentabilidad']['utilidad_neta_real'], 65000)
        self.assertEqual(res_rent_post.data['alertas']['gastos_pendientes_aprobacion'], 0)

    def test_abonos_pago_total_y_anulacion_auditada_obra(self):
        """4. Abono parcial, anulación auditada sin DELETE físico y pago total en CuentaObra."""
        cuenta = CuentaObra.objects.create(obra=self.obra_tec1, monto_total=500000, estado=CuentaObra.ESTADO_PENDIENTE)
        url_pagos = reverse('obras:obra_pagos_list_create', kwargs={'obra_id': self.obra_tec1.id})

        self.client.force_authenticate(user=self.admin)

        # Registrar abono parcial de $200.000
        res_abono = self.client.post(url_pagos, {
            'tipo_pago': PagoObra.TIPO_ABONO,
            'monto': 200000,
            'fecha_pago': '2026-12-07',
            'medio_pago': PagoObra.MEDIO_TRANSFERENCIA,
            'referencia_comprobante': 'TRF-1001',
        }, format='json')
        self.assertEqual(res_abono.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res_abono.data['saldo_pendiente'], 300000)
        self.assertEqual(res_abono.data['estado'], CuentaObra.ESTADO_ABONADA)
        pago_id = res_abono.data['pago']['id']

        # Anular el abono vía POST /anular/
        url_anular = reverse('obras:pago_obra_anular', kwargs={'pago_id': pago_id})
        res_anular = self.client.post(url_anular, {'motivo_anulacion': 'Transferencia devuelta por error en cuenta'}, format='json')
        self.assertEqual(res_anular.status_code, status.HTTP_200_OK)
        self.assertEqual(res_anular.data['saldo_pendiente'], 500000)
        self.assertEqual(res_anular.data['estado'], CuentaObra.ESTADO_PENDIENTE)

        # Verificar persistencia lógica (sin borrado físico) y registro en LogAuditoria
        pago_db = PagoObra.objects.get(pk=pago_id)
        self.assertEqual(pago_db.estado, PagoObra.ESTADO_ANULADO)
        self.assertEqual(pago_db.motivo_anulacion, 'Transferencia devuelta por error en cuenta')

        log_anulacion = LogAuditoria.objects.filter(tabla_afectada='obras_pago', tipo_operacion=LogAuditoria.OP_UPDATE).last()
        self.assertIsNotNone(log_anulacion)
        self.assertEqual(log_anulacion.valor_anterior['estado'], PagoObra.ESTADO_ACTIVO)
        self.assertEqual(log_anulacion.valor_nuevo['estado'], PagoObra.ESTADO_ANULADO)

        # Registrar pago total por los $500.000
        res_total = self.client.post(url_pagos, {
            'tipo_pago': PagoObra.TIPO_PAGO_TOTAL,
            'monto': 500000,
            'fecha_pago': '2026-12-07',
            'medio_pago': PagoObra.MEDIO_TRANSFERENCIA,
            'referencia_comprobante': 'TRF-1002',
        }, format='json')
        self.assertEqual(res_total.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res_total.data['saldo_pendiente'], 0)
        self.assertEqual(res_total.data['estado'], CuentaObra.ESTADO_PAGADA)

    def test_abonos_y_saldo_pendiente_compra(self):
        """5. Abono, bloqueo de sobrepago (400) y pago total en DocumentoCompra."""
        proveedor = Proveedor.objects.create(rut='76111222-3', razon_social='Insumos Industriales SpA', direccion='Av. Collín 450')
        documento = DocumentoCompra.objects.create(
            id_proveedor=proveedor,
            tipo_documento=DocumentoCompra.TIPO_FACTURA,
            folio='FAC-5501',
            fecha_ingreso='2026-12-01',
            fecha_vencimiento='2026-12-10',
            subtotal=100000,
            total_neto=100000,
            iva=19000,
            total_final=119000,
            estado_pago=DocumentoCompra.ESTADO_PENDIENTE,
        )

        url_pagos_compra = reverse('compras:documento_pagos_list_create', kwargs={'documento_id': documento.id})

        # Bodega puede consultar pagos (200), pero no registrar (403)
        self.client.force_authenticate(user=self.bodega)
        self.assertEqual(self.client.get(url_pagos_compra).status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.post(url_pagos_compra, {
            'tipo_pago': 'ABONO',
            'monto': 50000,
            'fecha_pago': '2026-12-07',
            'medio_pago': 'TRANSFERENCIA',
        }, format='json').status_code, status.HTTP_403_FORBIDDEN)

        # Administración registra abono parcial de $50.000 -> ABONADA
        self.client.force_authenticate(user=self.admin)
        res_abono = self.client.post(url_pagos_compra, {
            'tipo_pago': 'ABONO',
            'monto': 50000,
            'fecha_pago': '2026-12-07',
            'medio_pago': 'TRANSFERENCIA',
            'referencia_comprobante': 'COMP-01',
        }, format='json')
        self.assertEqual(res_abono.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res_abono.data['estado_pago'], DocumentoCompra.ESTADO_ABONADA)
        self.assertEqual(res_abono.data['saldo_pendiente'], 69000)

        # Sobrepago de $70.000 (> $69.000) debe bloquearse con HTTP 400
        res_sobrepago = self.client.post(url_pagos_compra, {
            'tipo_pago': 'ABONO',
            'monto': 70000,
            'fecha_pago': '2026-12-07',
            'medio_pago': 'TRANSFERENCIA',
        }, format='json')
        self.assertEqual(res_sobrepago.status_code, status.HTTP_400_BAD_REQUEST)

        # Pago total por el saldo exacto de $69.000 -> PAGADA
        res_total = self.client.post(url_pagos_compra, {
            'tipo_pago': 'PAGO_TOTAL',
            'monto': 69000,
            'fecha_pago': '2026-12-07',
            'medio_pago': 'TRANSFERENCIA',
            'referencia_comprobante': 'COMP-02',
        }, format='json')
        self.assertEqual(res_total.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res_total.data['estado_pago'], DocumentoCompra.ESTADO_PAGADA)
        self.assertEqual(res_total.data['saldo_pendiente'], 0)

    def test_aislamiento_rbac_tecnico_en_rentabilidad_y_pagos(self):
        """6. Técnico recibe HTTP 403 Forbidden en rentabilidad, alertas globales, pagos y validación de gastos."""
        CuentaObra.objects.create(obra=self.obra_tec1, monto_total=119000, estado=CuentaObra.ESTADO_PENDIENTE)
        gasto = GastoObra.objects.create(
            obra=self.obra_tec1,
            categoria=GastoObra.CAT_FLETE,
            descripcion='Flete materiales',
            monto=15000,
            fecha_gasto='2026-12-07',
            registrado_por=self.tecnico1,
        )

        self.client.force_authenticate(user=self.tecnico1)

        url_rentabilidad = reverse('obras:obra_rentabilidad', kwargs={'obra_id': self.obra_tec1.id})
        url_alertas = reverse('obras:alertas_financieras_globales')
        url_pagos = reverse('obras:obra_pagos_list_create', kwargs={'obra_id': self.obra_tec1.id})
        url_validar_gasto = reverse('obras:gasto_obra_validar', kwargs={'gasto_id': gasto.id})

        self.assertEqual(self.client.get(url_rentabilidad).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get(url_alertas).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get(url_pagos).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.post(url_pagos, {
            'tipo_pago': PagoObra.TIPO_ABONO,
            'monto': 10000,
            'fecha_pago': '2026-12-07',
            'medio_pago': PagoObra.MEDIO_EFECTIVO,
        }, format='json').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.patch(url_validar_gasto, {'estado_aprobacion': GastoObra.ESTADO_APROBADO}, format='json').status_code, status.HTTP_403_FORBIDDEN)