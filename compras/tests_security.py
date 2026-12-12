"""Validación financiera de documentos de compra, pagos y auditoría de proveedores."""
from datetime import date, timedelta

from django.urls import reverse

from compras.models import DocumentoCompra, Proveedor
from core.factories import ADM, ADMIN, BOD, BaseOmega
from logistica.models import Cardex


class ComprasSeguridadTests(BaseOmega):

    def setUp(self):
        super().setUp()
        self.proveedor = Proveedor.objects.create(rut='76222222-2', razon_social='Prov', direccion='D')

    def documento(self, detalle=None, **cambios):
        linea = {'id_articulo': self.articulo.pk, 'cantidad': '2', 'costo_base': 1000}
        linea.update(detalle or {})
        datos = {'id_proveedor': self.proveedor.pk, 'tipo_documento': 'Factura', 'folio': 'F1', 'fecha_ingreso': str(date.today()), 'detalles': [linea]}
        datos.update(cambios)
        return self.como(ADM).post(reverse('compras:documentos_list_create'), datos, format='json')

    def test_a04_lineas_negativas_o_fuera_de_rango(self):
        """A04 | Cantidades, costos y descuentos válidos | Línea positiva con descuento 0..1 | Cantidad <= 0, costo negativo o decimal, descuento fuera de 0..1 responden 400 sin tocar stock ni Cardex"""
        for linea in ({'cantidad': '-5'}, {'cantidad': '0'}, {'costo_base': -1000}, {'costo_base': '10.5'},
                      {'descuento_1': '-0.5'}, {'descuento_2': '1.5'}):
            with self.subTest(linea=linea):
                self.assertEqual(self.documento(linea).status_code, 400)
        self.articulo.refresh_from_db()
        self.assertEqual((self.articulo.stock_disponible, Cardex.objects.count(), DocumentoCompra.objects.count()), (10, 0, 0))

    def test_a04_cabecera_invalida_y_desbordes(self):
        """A04 | Documento con detalle y totales dentro de int32 | Documento válido 201 | Sin detalles, descuentos negativos, total o stock desbordado responden 400, nunca 500"""
        self.assertEqual(self.documento(detalles=[]).status_code, 400)
        self.assertEqual(self.documento(descuentos_generales=-1000).status_code, 400)
        self.assertEqual(self.documento(descuento_pago_anticipado=-1).status_code, 400)
        self.assertEqual(self.documento({'cantidad': '1000', 'costo_base': 2000000000}).status_code, 400)
        self.assertEqual(self.documento({'cantidad': '99999999', 'costo_base': 0}).status_code, 400)
        self.assertEqual(self.documento().status_code, 201)

    def test_a04_totales_los_calcula_el_servidor(self):
        """A04 | Subtotal, IVA y total calculados en backend | 2 x 1000 = 2000 neto, 380 IVA, 2380 total e ingreso en Cardex | Totales enviados por el cliente se ignoran"""
        res = self.documento(total_final=1, iva=0, subtotal=1)
        self.assertEqual((res.data['subtotal'], res.data['iva'], res.data['total_final']), (2000, 380, 2380))
        self.articulo.refresh_from_db()
        self.assertEqual((self.articulo.stock_disponible, self.articulo.ultimo_costo), (12, 1000))
        self.assertEqual(self.log('compras_documento_cardex').valor_nuevo['id_documento'], res.data['id'])

    def test_a04_listado_expone_saldos_y_pagos(self):
        """A04 | El listado entrega total pagado, saldo y vencimiento | Tras un abono refleja pagado y saldo | Un pago anulado no suma"""
        doc = self.documento(fecha_vencimiento=str(date.today() - timedelta(days=1))).data['id']
        url = reverse('compras:documento_pagos_list_create', kwargs={'documento_id': doc})
        pago = self.client.post(url, {'tipo_pago': 'ABONO', 'monto': 380, 'fecha_pago': date.today(), 'medio_pago': 'EFECTIVO'}).data['pago']
        fila = self.client.get(reverse('compras:documentos_list_create')).data[0]
        self.assertEqual((fila['total_pagado'], fila['saldo_pendiente'], fila['esta_vencido']), (380, 2000, True))
        anular = reverse('compras:pago_compra_anular', kwargs={'pago_id': pago['id']})
        self.client.post(anular, {'motivo_anulacion': 'Duplicado'})
        self.assertEqual(self.client.get(reverse('compras:documentos_list_create')).data[0]['total_pagado'], 0)

    def test_a01_pagos_solo_gestion(self):
        """A01 | Pagos a proveedor restringidos | Administración paga | Bodega registra documentos pero recibe 403 al pagar o anular"""
        doc = self.documento().data['id']
        url = reverse('compras:documento_pagos_list_create', kwargs={'documento_id': doc})
        datos = {'tipo_pago': 'PAGO_TOTAL', 'monto': 2380, 'fecha_pago': date.today(), 'medio_pago': 'CHEQUE'}
        self.assertEqual(self.como(BOD).post(url, datos).status_code, 403)
        self.assertEqual(self.como(ADM).post(url, datos).data['estado_pago'], 'PAGADA')
        self.assertEqual(self.client.post(url, {**datos, 'monto': 1}).status_code, 400)

    def test_a09_proveedor_y_contacto_auditados(self):
        """A09 | Alta, edición y baja de proveedor y contacto | Cada operación genera log con anterior y nuevo | El RUT de contacto inválido responde 400 sin log"""
        self.como(ADMIN)
        res = self.client.post(reverse('compras:proveedores_list_create'), {'rut': '76333333-3', 'razon_social': 'Nuevo', 'direccion': 'D'})
        self.assertEqual(self.log('compras_proveedor').valor_nuevo['id_proveedor'], res.data['id'])
        url = reverse('compras:contacto_proveedor_list_create')
        datos = {'id_proveedor': res.data['id'], 'nombre': 'N', 'rut': '12345678-9', 'cargo': 'C', 'email': 'a@b.cl', 'telefono': '1'}
        self.assertEqual(self.client.post(url, {**datos, 'rut': 'mal'}).status_code, 400)
        self.assertIsNone(self.log('compras_contacto_proveedor'))
        pk = self.client.post(url, datos).data['id']
        detalle = reverse('compras:contacto_proveedor_detail', kwargs={'pk': pk})
        self.client.patch(detalle, {'cargo': 'Jefa'})
        log = self.log('compras_contacto_proveedor')
        self.assertEqual((log.valor_anterior['cargo'], log.valor_nuevo['cargo']), ('C', 'Jefa'))
        self.client.delete(detalle)
        self.assertEqual(self.log('compras_contacto_proveedor').tipo_operacion, 'DELETE')
