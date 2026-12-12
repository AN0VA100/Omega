"""Ciclo de vida completo del negocio a través de la API, con JWT real."""
import shutil
import tempfile
from datetime import date, timedelta

from django.test import override_settings
from django.urls import reverse

from core.factories import ADM, ADMIN, BOD, CLAVE, FIRMA, SUP, TEC, BaseOmega, archivo, imagen, nuevo_uuid
from core.models import LogAuditoria

MEDIA_TEMPORAL = tempfile.mkdtemp(prefix='omega-e2e-media-')


@override_settings(MEDIA_ROOT=MEDIA_TEMPORAL)
class CicloDeVidaE2ETests(BaseOmega):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_TEMPORAL, ignore_errors=True)

    def login(self, rol):
        self.client.force_authenticate(user=None)
        self.client.credentials()
        res = self.client.post(reverse('core:token_obtain_pair'), {'username': rol, 'password': CLAVE})
        self.assertEqual(res.status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")

    def ok(self, respuesta, estado=201):
        self.assertEqual(respuesta.status_code, estado, getattr(respuesta, 'data', None))
        return getattr(respuesta, 'data', None)

    def test_e2e_de_solicitud_publica_a_reportes(self):
        """E2E (A01-A10) | Flujo completo: solicitud, cotización, aprobación, compra, pago, Cardex, horas, evidencia, hoja, gasto, cierre, cobranza, reportes y auditoría | Cada paso responde 200/201 con cifras coherentes | Cierre anticipado 422, reintentos 200 sin duplicar y reportes negados al Técnico (403)"""
        LogAuditoria.objects.all().delete()
        c = self.client
        c.defaults['HTTP_HOST'] = '127.0.0.1:8000'  # host válido para URLField, como en desarrollo
        # 1. Portal público y seguimiento
        folio = self.ok(c.post(reverse('obras:solicitudes_publicas_create'), {
            'nombre': 'Ana', 'email': 'ana@cliente.cl', 'telefono': '+56911112222', 'comuna': 'Chillán',
            'tipo_servicio': 'Reparación de equipo', 'descripcion': 'Compresor detenido en cámara 2.', 'acepta_contacto': True,
        }, format='json'))['id']
        self.login(ADM)
        self.ok(c.patch(reverse('obras:solicitudes_detail_update', kwargs={'pk': folio}), {'estado': 'Contactada'}), 200)

        # 2. Cliente y presupuesto con ítems
        cliente = self.ok(c.post(reverse('obras:clientes_list_create'), {'rut': '76999999-9', 'razon_social': 'Cliente E2E', 'giro': 'Frío'}))['id']
        presupuesto = self.ok(c.post(reverse('obras:presupuestos_list_create'), {'id_cliente': cliente, 'precio_venta_neto': 100000}))['id']
        items = reverse('obras:presupuesto_detalles_list_create', kwargs={'presupuesto_id': presupuesto})
        self.ok(c.post(items, {'tipo_item': 'MATERIAL', 'articulo': self.articulo.pk, 'cantidad': '3'}))
        self.ok(c.post(items, {'tipo_item': 'MANO_OBRA', 'descripcion': 'Técnico', 'cantidad': '4', 'costo_unitario_estimado': 10000}))
        analisis = self.ok(c.get(reverse('obras:presupuesto_detail', kwargs={'pk': presupuesto})), 200)
        self.assertEqual((analisis['costo_teorico_total'], analisis['monto_total']), (52000, 119000))

        # 3. Aprobación -> Obra + CuentaObra + reserva
        aprobado = self.ok(c.post(reverse('obras:presupuesto_aprobar', kwargs={'presupuesto_id': presupuesto}), {
            'tecnico_id': self.u[TEC].pk, 'tipo_servicio': 'Reparación', 'fecha_vencimiento_cuenta': str(date.today() + timedelta(days=5)),
        }))
        obra = aprobado['obra_id']
        self.assertEqual(aprobado['monto_a_cobrar_bruto'], 119000)
        obra_url = reverse('obras:obras_detail', kwargs={'pk': obra})

        # 4. Compra, pago e ingreso manual
        proveedor = self.ok(c.post(reverse('compras:proveedores_list_create'), {'rut': '76888888-8', 'razon_social': 'Prov E2E', 'direccion': 'D'}))['id']
        documento = self.ok(c.post(reverse('compras:documentos_list_create'), {
            'id_proveedor': proveedor, 'tipo_documento': 'Factura', 'folio': '900', 'fecha_ingreso': str(date.today()),
            'detalles': [{'id_articulo': self.articulo.pk, 'cantidad': '5', 'costo_base': 4200}],
        }, format='json'))
        self.ok(c.post(reverse('compras:documento_pagos_list_create', kwargs={'documento_id': documento['id']}), {
            'tipo_pago': 'PAGO_TOTAL', 'monto': documento['total_final'], 'fecha_pago': str(date.today()), 'medio_pago': 'TRANSFERENCIA',
        }))
        cardex = reverse('logistica:cardex_list_create')
        self.login(BOD)
        ingreso = {'client_uuid': nuevo_uuid(), 'id_articulo': self.articulo.pk, 'tipo_movimiento': 'Ingreso', 'cantidad': '2', 'precio_unitario': 4200}
        self.ok(c.post(cardex, ingreso, format='json'))
        self.ok(c.post(cardex, ingreso, format='json'), 200)

        # 5. Terreno (Técnico)
        self.login(TEC)
        egreso = {'client_uuid': nuevo_uuid(), 'id_articulo': self.articulo.pk, 'id_obra': obra, 'tipo_movimiento': 'Egreso', 'cantidad': '3', 'precio_unitario': 0}
        self.ok(c.post(cardex, egreso, format='json'))
        self.ok(c.post(cardex, egreso, format='json'), 200)
        horas = {'client_uuid': nuevo_uuid(), 'id_obra': obra, 'id_tecnico': self.u[TEC].pk, 'cantidad_horas': '4'}
        self.ok(c.post(reverse('obras:horas_trabajadas_list_create'), horas, format='json'))
        self.ok(c.post(reverse('obras:horas_trabajadas_list_create'), horas, format='json'), 200)
        foto = self.ok(c.post(reverse('obras:hojas_servicio_evidencia_upload'), {'foto': archivo('f.jpg', imagen('JPEG'))}, format='multipart'))['url']
        hoja = {'client_uuid': nuevo_uuid(), 'id_obra': obra, 'ruta_fotografia': foto, 'firma_canvas_base64': FIRMA, 'estado_firma': True}
        hojas = reverse('obras:hojas_servicio_list_create')
        hoja_id = self.ok(c.post(hojas, hoja, format='json'))['id']
        self.ok(c.post(hojas, hoja, format='json'), 200)
        comprobante = self.ok(c.post(reverse('obras:gasto_comprobante_upload'), {'archivo': archivo('b.pdf', b'%PDF-1.4 x')}, format='multipart'))['url']
        gasto = self.ok(c.post(reverse('obras:obra_gastos_list_create', kwargs={'obra_id': obra}), {
            'categoria': 'FLETE', 'descripcion': 'Peaje', 'monto': 3000, 'fecha_gasto': str(date.today()), 'ruta_comprobante': comprobante,
        }))['id']
        self.assertEqual(c.get(reverse('reportes:dashboard_kpis')).status_code, 403)

        # 6. Aprobación de gasto, cierre y cobranza
        self.login(ADM)
        self.ok(c.patch(reverse('obras:gasto_obra_validar', kwargs={'gasto_id': gasto}), {'estado_aprobacion': 'APROBADO'}), 200)
        self.login(SUP)
        self.ok(c.patch(obra_url, {'estado': 'Finalizada'}), 200)
        self.articulo.refresh_from_db()
        self.assertEqual((self.articulo.stock_disponible, self.articulo.stock_comprometido), (14, 0))
        self.login(ADM)
        pagos = reverse('obras:obra_pagos_list_create', kwargs={'obra_id': obra})
        base = {'fecha_pago': str(date.today()), 'medio_pago': 'TRANSFERENCIA'}
        self.ok(c.post(pagos, {**base, 'tipo_pago': 'ABONO', 'monto': 19000}))
        self.assertEqual(self.ok(c.post(pagos, {**base, 'tipo_pago': 'PAGO_TOTAL', 'monto': 100000}))['estado'], 'PAGADA')

        # 7. Reportes y auditoría
        self.login(ADMIN)
        rent = self.ok(c.get(reverse('obras:obra_rentabilidad', kwargs={'obra_id': obra})), 200)['resumen_rentabilidad']
        self.assertEqual(
            (rent['costo_materiales_real'], rent['costo_mano_obra_real'], rent['costo_gastos_directos_real'], rent['utilidad_neta_real']),
            (15000, 60000, 3000, 22000),
        )
        kpis = self.ok(c.get(reverse('reportes:dashboard_kpis')), 200)
        self.assertEqual(kpis['presupuestos_aprobados_mes'], 119000)
        self.ok(c.get(reverse('reportes:rentabilidad_obras')), 200)
        self.ok(c.get(reverse('reportes:alertas_stock')), 200)
        self.assertEqual(c.get(reverse('reportes:exportar_cardex_excel')).status_code, 200)
        self.assertEqual(c.get(reverse('reportes:exportar_hoja_pdf', kwargs={'id_hoja': hoja_id})).status_code, 200)
        tablas = set(LogAuditoria.objects.values_list('tabla_afectada', flat=True))
        self.assertTrue({
            'obras_solicitud_servicio', 'obras_cliente_mandante', 'obras_presupuesto', 'obras_detalle_presupuesto',
            'obras_presupuesto_obra', 'compras_proveedor', 'compras_documento_cardex', 'compras_pago', 'logistica_cardex',
            'obras_horas_trabajadas', 'obras_hoja_servicio', 'obras_gasto', 'obras_obra', 'obras_pago',
        } <= tablas, tablas)

    def test_e2e_cierre_bloqueado_sin_terreno(self):
        """E2E A04 | Una obra recién aprobada no puede cerrarse | No aplica | PATCH Finalizada responde 422 con las 3 condiciones de terreno pendientes"""
        self.login(ADMIN)
        obra = self.client.post(reverse('obras:presupuesto_aprobar', kwargs={'presupuesto_id': self.presupuesto.pk}),
                                {'tecnico_id': self.u[TEC].pk, 'tipo_servicio': 'M'}).data['obra_id']
        res = self.client.patch(reverse('obras:obras_detail', kwargs={'pk': obra}), {'estado': 'Finalizada'})
        self.assertEqual((res.status_code, len(res.data['errores'])), (422, 3))
