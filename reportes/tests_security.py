"""Exportaciones, fórmulas en Excel, IDOR del PDF y cálculos gerenciales."""
from io import BytesIO

import openpyxl
from django.urls import reverse

from core.factories import ADM, ADMIN, BOD, CON, SUP, TEC, BaseOmega, FIRMA
from logistica.models import Cardex
from obras.models import HojaServicio


class ReportesSeguridadTests(BaseOmega):

    def mov(self, tipo, cantidad, **extra):
        return Cardex.objects.create(id_articulo=self.articulo, id_usuario=self.u[ADMIN], tipo_movimiento=tipo,
                                     cantidad=cantidad, precio_unitario=5000, **extra)

    def test_a01_pdf_idor_y_roles(self):
        """A01 | PDF de hoja según rol y dueño | Gestión y el técnico dueño reciben un PDF | Técnico ajeno, Bodega y Consulta reciben 403; hoja inexistente 404"""
        hoja = HojaServicio.objects.create(id_obra=self.obra, estado_firma=True, firma_canvas_base64=FIRMA)
        url = reverse('reportes:exportar_hoja_pdf', kwargs={'id_hoja': hoja.pk})
        for quien in (ADMIN, ADM, SUP, TEC):
            res = self.como(quien).get(url)
            self.assertEqual((res.status_code, res.content[:5]), (200, b'%PDF-'))
        for quien in (self.tec2, BOD, CON):
            self.assertEqual(self.como(quien).get(url).status_code, 403)
        self.assertEqual(self.como(ADMIN).get(reverse('reportes:exportar_hoja_pdf', kwargs={'id_hoja': 999999})).status_code, 404)

    def test_a03_excel_sin_inyeccion_de_formulas(self):
        """A03 | Texto de usuario no se convierte en fórmula | El Excel contiene el nombre | Una celda que empieza con = + - @ queda como texto literal"""
        self.articulo.nombre = '=HYPERLINK("http://evil.example","x")'
        self.articulo.save()
        self.mov('Ingreso', 1)
        res = self.como(ADM).get(reverse('reportes:exportar_cardex_excel'))
        celda = openpyxl.load_workbook(BytesIO(res.content)).active['D2']
        self.assertEqual(celda.data_type, 's')
        self.assertTrue(celda.value.startswith("'="))

    def test_a03_filtros_de_exportacion(self):
        """A03 | Filtros de fecha y artículo validados | Fechas ISO válidas responden 200 | Formato inválido, fecha imposible o id no numérico responden 400"""
        self.como(ADM)
        url = reverse('reportes:exportar_cardex_excel')
        self.assertEqual(self.client.get(url, {'fecha_inicio': '2026-01-01', 'fecha_fin': '2026-12-31', 'id_articulo': self.articulo.pk}).status_code, 200)
        for filtro in ({'fecha_inicio': 'ayer'}, {'fecha_fin': '2026-02-30'}, {'id_articulo': '1;DROP'}):
            self.assertEqual(self.client.get(url, filtro).status_code, 400)
        self.assertEqual(self.log('logistica_cardex').valor_nuevo['accion'], 'Exportación Excel Cardex')

    def test_a04_rentabilidad_con_devoluciones_y_reversas(self):
        """A04 | Costo de materiales neto de devoluciones y reversas | Egreso 4, devolución 1 y reversa 1 dan costo de 2 unidades | Reversar la devolución vuelve a sumar su costo"""
        egreso = self.mov('Egreso', 4, id_obra=self.obra)
        devolucion = self.mov('Devolucion', 1, id_obra=self.obra)
        self.mov('Reversa', 1, id_movimiento_original=egreso, motivo_reversa='sobrante')

        def costo():
            filas = self.como(ADM).get(reverse('reportes:rentabilidad_obras')).data
            return next(f['costo_materiales'] for f in filas if f['id'] == self.obra.pk)

        self.assertEqual(costo(), 10000)
        self.mov('Reversa', 1, id_movimiento_original=devolucion, motivo_reversa='no volvió')
        self.assertEqual(costo(), 15000)
        panel = self.client.get(reverse('obras:obra_rentabilidad', kwargs={'obra_id': self.obra.pk})).data
        self.assertEqual(panel['resumen_rentabilidad']['costo_materiales_real'], 15000)

    def test_a04_alerta_de_stock_con_deficit_fraccionario(self):
        """A04 | Déficit decimal sin truncar | Stock 1.50 con mínimo 2.00 informa 0.50 | Artículos sobre el mínimo no aparecen"""
        url = reverse('reportes:alertas_stock')
        self.assertEqual(self.como(BOD).get(url).data, [])
        self.articulo.stock_disponible = '1.50'
        self.articulo.save()
        self.assertEqual(self.client.get(url).data[0]['deficit'], '0.50')
