"""Margen automático, firma de URLs y permisos granulares."""
from decimal import Decimal

import cloudinary
from django.test import override_settings
from django.urls import reverse

from compras.models import DocumentoCompra, Proveedor
from core.factories import ADM, ADMIN, BOD, CON, SUP, TEC, BaseOmega
from core.models import LogAuditoria, PermisoRol, Rol
from obras.firmas import generar_url_firmada
from obras.models import HojaServicio


class MargenAutomaticoTests(BaseOmega):
    def comprar(self, rol, tipo='Factura', folio='F-1', **linea):
        proveedor, _ = Proveedor.objects.get_or_create(
            rut='76222222-2', defaults={'razon_social': 'Frío Sur', 'direccion': 'Chillán'})
        self.client.force_authenticate(self.u[rol])
        return self.client.post(reverse('compras:documentos_list_create'), {
            'id_proveedor': proveedor.pk, 'tipo_documento': tipo, 'folio': folio, 'fecha_ingreso': '2026-01-10',
            'detalles': [{'id_articulo': self.articulo.pk, 'cantidad': '1', 'costo_base': 1005, **linea}],
        }, format='json')

    def precio(self):
        self.articulo.refresh_from_db()
        return self.articulo.precio_lista_vigente

    def test_margen_del_articulo_por_defecto_30(self):
        self.assertEqual(self.comprar(ADM, actualizar_precio_lista=True).status_code, 201)
        self.assertEqual(self.precio(), 1307)  # 1005 * 1.30 = 1306.5

    def test_margen_indicado_en_la_linea(self):
        res = self.comprar(ADMIN, actualizar_precio_lista=True, margen_porcentaje='50')
        self.assertEqual(res.status_code, 201)
        self.assertEqual(self.precio(), 1508)
        self.assertEqual(res.data['detalles'][0]['margen_porcentaje'], '50.00')

    def test_sin_marcar_no_cambia_el_precio(self):
        self.assertEqual(self.comprar(ADM, margen_porcentaje='90').status_code, 201)
        self.assertEqual(self.precio(), 5000)

    def test_bodega_bloqueada(self):
        self.assertEqual(self.comprar(BOD, actualizar_precio_lista=True).status_code, 403)
        self.assertEqual(self.comprar(BOD, margen_porcentaje='10').status_code, 403)
        self.assertEqual(self.precio(), 5000)
        self.assertFalse(DocumentoCompra.objects.exists())

    def test_entradas_invalidas(self):
        self.assertEqual(self.comprar(ADM, actualizar_precio_lista=True, margen_porcentaje='-1').status_code, 400)
        self.assertEqual(
            self.comprar(ADM, actualizar_precio_lista=True, precio_lista_nuevo=9).status_code, 400)
        self.assertEqual(
            self.comprar(ADM, tipo='Nota de Crédito', actualizar_precio_lista=True).status_code, 400)

    def test_bodega_no_edita_margen_del_articulo(self):
        url = reverse('logistica:articulo_detail', args=[self.articulo.pk])
        self.client.force_authenticate(self.u[BOD])
        self.assertEqual(self.client.patch(url, {'margen_porcentaje': '5'}).status_code, 403)
        self.client.force_authenticate(self.u[ADM])
        self.assertEqual(self.client.patch(url, {'margen_porcentaje': '5'}).status_code, 200)
        self.client.force_authenticate(self.u[TEC])
        self.assertNotIn('margen_porcentaje', self.client.get(url).data)


class FirmaUrlTests(BaseOmega):
    URL = 'https://res.cloudinary.com/demo/image/upload/v12/omega/evidencias/abc.jpg'

    def setUp(self):
        super().setUp()
        cloudinary.config(cloud_name='demo', api_key='1', api_secret='secreto-de-prueba')
        self.addCleanup(cloudinary.reset_config)

    def test_sin_cloudinary_no_cambia(self):
        self.assertEqual(generar_url_firmada(self.URL), self.URL)

    @override_settings(CLOUDINARY_ACTIVO=True)
    def test_firma_solo_nuestra_cuenta(self):
        firmada = generar_url_firmada(self.URL)
        self.assertRegex(firmada, r'^https://res\.cloudinary\.com/demo/image/upload/s--[\w-]{8}--/v12/')
        self.assertEqual(generar_url_firmada(firmada), firmada)
        for ajena in (None, '', 'https://ejemplo.cl/a.jpg', self.URL.replace('/demo/', '/otra/'),
                      self.URL.replace('res.cloudinary.com', 'res.cloudinary.com.malo.cl')):
            self.assertEqual(generar_url_firmada(ajena), ajena)

    @override_settings(CLOUDINARY_ACTIVO=True)
    def test_hoja_y_gasto_se_serializan_firmados(self):
        HojaServicio.objects.create(id_obra=self.obra, ruta_fotografia=self.URL)
        self.client.force_authenticate(self.u[ADMIN])
        hoja = self.client.get(reverse('obras:hojas_servicio_list_create')).data[0]
        self.assertIn('/s--', hoja['ruta_fotografia'])
        url = reverse('obras:obra_gastos_list_create', args=[self.obra.pk])
        res = self.client.post(url, {'categoria': 'FLETE', 'descripcion': 'Flete', 'monto': 1000,
                                     'fecha_gasto': '2026-01-10', 'ruta_comprobante': self.URL})
        self.assertEqual(res.status_code, 201)
        self.assertIn('/s--', self.client.get(url).data[0]['ruta_comprobante'])


class PermisosGranularesTests(BaseOmega):
    URL = '/api/core/permisos-rol/'

    def cambiar(self, rol, accion, permitido, actor=ADMIN):
        self.client.force_authenticate(self.u[actor])
        return self.client.patch(
            self.URL, {'rol': rol, 'codigo_accion': accion, 'permitido': permitido}, format='json')

    def consultar(self, actor, url):
        self.client.force_authenticate(self.u[actor])
        return self.client.get(url).status_code

    def test_solo_admin_general(self):
        for actor in (ADM, BOD, SUP, TEC, CON):
            self.assertEqual(self.consultar(actor, self.URL), 403)
            self.assertEqual(self.cambiar(Rol.BODEGA, 'cardex.ver', False, actor).status_code, 403)
        self.assertEqual(self.consultar(ADMIN, self.URL), 200)

    def test_deshabilitar_y_habilitar_surte_efecto_y_audita(self):
        cardex = reverse('logistica:cardex_list_create')
        self.assertEqual(self.consultar(BOD, cardex), 200)
        self.assertEqual(self.cambiar(Rol.BODEGA, 'cardex.ver', False).status_code, 200)
        self.assertEqual(self.consultar(BOD, cardex), 403)
        self.cambiar(Rol.BODEGA, 'cardex.ver', True)
        self.assertEqual(self.consultar(BOD, cardex), 200)
        self.assertEqual(PermisoRol.objects.count(), 1)
        self.assertEqual(LogAuditoria.objects.filter(tabla_afectada='permisos_rol').count(), 2)

    def test_combinaciones_fijas(self):
        for rol, accion in ((Rol.ADMIN_GENERAL, 'cardex.ver'), (Rol.TECNICO, 'rentabilidad.ver'),
                            (Rol.CONSULTA, 'compras.registrar'), (Rol.BODEGA, 'usuarios.gestionar')):
            self.assertEqual(self.cambiar(rol, accion, True).status_code, 400, (rol, accion))
        self.assertEqual(self.cambiar(Rol.BODEGA, 'no.existe', True).status_code, 400)

    def test_mis_permisos_refleja_la_matriz(self):
        self.cambiar(Rol.ADMINISTRACION, 'auditoria.ver', False)
        self.client.force_authenticate(self.u[ADM])
        self.assertNotIn('auditoria.ver', self.client.get('/api/core/mis-permisos/').data['acciones'])
        self.assertEqual(self.consultar(ADM, reverse('core:auditoria_list')), 403)
