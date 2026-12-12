"""Devoluciones, cambios, uso interno, mermas y cuadratura."""
from decimal import Decimal
from io import StringIO

from django.core import mail
from django.core.management import call_command
from django.db import DatabaseError, transaction
from django.urls import reverse

from compras.models import Proveedor
from core.factories import ADMIN, ADM, BOD, SUP, TEC, BaseOmega, FIRMA, nuevo_uuid
from core.models import IntentoLogin, LogAuditoria
from logistica.models import Cardex


class OperacionesTests(BaseOmega):
    def mov(self, rol, **datos):
        self.como(rol)
        cuerpo = {'id_articulo': self.articulo.pk, **datos}
        return self.client.post(reverse('logistica:cardex_list_create'), cuerpo, format='json')

    def stock(self):
        self.articulo.refresh_from_db()
        return self.articulo.stock_disponible

    def egreso(self, cantidad=4):
        res = self.mov(BOD, tipo_movimiento='Egreso', cantidad=cantidad, id_obra=self.obra.pk)
        self.assertEqual(res.status_code, 201, res.data)
        return res.data['id']

    def test_devolucion_ligada_al_egreso_y_acotada(self):
        egreso = self.egreso(4)
        self.assertEqual(self.mov(BOD, tipo_movimiento='Devolucion', cantidad=1).status_code, 400)
        base = {'tipo_movimiento': 'Devolucion', 'id_movimiento_original': egreso}
        self.assertEqual(self.mov(BOD, cantidad=5, **base).status_code, 400)
        res = self.mov(BOD, cantidad=3, **base)
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual((res.data['precio_unitario'], res.data['id_obra']), (5000, self.obra.pk))
        self.assertEqual(self.mov(BOD, cantidad=2, **base).status_code, 400)
        # La reversa del egreso tampoco puede incluir lo ya devuelto.
        reversa = {'tipo_movimiento': 'Reversa', 'id_movimiento_original': egreso, 'motivo_reversa': 'Error de digitación'}
        self.assertEqual(self.mov(ADMIN, cantidad=2, **reversa).status_code, 400)
        self.assertEqual(self.mov(ADMIN, cantidad=1, **reversa).status_code, 201)
        self.assertEqual(self.stock(), Decimal('10.00'))

    def test_uso_interno_exige_area_responsable_y_motivo(self):
        datos = {'tipo_movimiento': 'UsoInterno', 'cantidad': 2}
        self.assertEqual(self.mov(BOD, **datos).status_code, 400)
        completo = {**datos, 'area': 'Taller', 'responsable': 'Jefe de taller', 'motivo': 'Mantención propia'}
        self.assertEqual(self.mov(BOD, id_obra=self.obra.pk, **completo).status_code, 400)
        self.assertEqual(self.mov(TEC, **completo).status_code, 403)
        self.assertEqual(self.mov(BOD, **completo).status_code, 201)
        self.assertEqual(self.stock(), Decimal('8.00'))

    def test_cambio_es_atomico_e_idempotente(self):
        egreso = self.egreso(4)
        self.como(BOD)
        url = reverse('logistica:cambio_create')
        datos = {'client_uuid': nuevo_uuid(), 'id_movimiento_original': egreso, 'id_articulo_nuevo': self.articulo.pk,
                 'cantidad': 2, 'cantidad_nueva': 99, 'motivo': 'Repuesto defectuoso'}
        self.assertEqual(self.client.post(url, datos, format='json').status_code, 400)
        self.assertEqual(self.stock(), Decimal('6.00'))
        self.assertEqual(Cardex.objects.count(), 1)
        datos['cantidad_nueva'] = 3
        self.assertEqual(self.client.post(url, datos, format='json').status_code, 201)
        self.assertEqual(self.client.post(url, datos, format='json').status_code, 200)
        self.assertEqual(self.stock(), Decimal('5.00'))
        self.assertEqual(Cardex.objects.count(), 3)

    def test_merma_requiere_foto_y_autorizacion(self):
        self.assertEqual(self.mov(BOD, tipo_movimiento='Merma', cantidad=1).status_code, 400)
        self.como(BOD)
        url = reverse('logistica:merma_list_create')
        datos = {'id_articulo': self.articulo.pk, 'cantidad': 3, 'motivo': 'Tubo aplastado'}
        self.assertEqual(self.client.post(url, datos, format='json').status_code, 400)
        datos['ruta_fotografia'] = 'https://res.cloudinary.com/demo/image/upload/merma.jpg'
        res = self.client.post(url, datos, format='json')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(self.stock(), Decimal('10.00'))
        resolver = reverse('logistica:merma_resolver', kwargs={'pk': res.data['id']})
        self.assertEqual(self.client.post(resolver, {'estado': 'APROBADA'}, format='json').status_code, 403)
        self.como(SUP)
        self.assertEqual(self.client.post(resolver, {'estado': 'APROBADA'}, format='json').status_code, 200)
        self.assertEqual(self.client.post(resolver, {'estado': 'APROBADA'}, format='json').status_code, 400)
        self.assertEqual(self.stock(), Decimal('7.00'))
        self.assertEqual(Cardex.objects.get(tipo_movimiento='Merma').precio_unitario, 4000)

    def test_cuadratura_y_exportacion(self):
        self.como(BOD)
        res = self.client.post(reverse('logistica:conteo_list_create'),
                               {'id_articulo': self.articulo.pk, 'stock_fisico': '8.50'}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual((res.data['diferencia'], res.data['valor_diferencia']), ('-1.50', -6000))
        self.assertEqual(self.stock(), Decimal('10.00'))
        for formato in ('excel', 'pdf'):
            self.assertEqual(self.client.get(reverse('reportes:exportar_conteos'), {'formato': formato}).status_code, 200)

    def test_bodega_actualiza_precio_de_lista_solo_con_documento(self):
        proveedor = Proveedor.objects.create(rut='76.111.111-6', razon_social='Proveedor X', direccion='Calle 1')
        self.como(BOD)
        res = self.client.post(reverse('compras:documentos_list_create'), {
            'id_proveedor': proveedor.pk, 'tipo_documento': 'Factura', 'folio': 'F-1', 'fecha_ingreso': '2026-01-10',
            'detalles': [{'id_articulo': self.articulo.pk, 'cantidad': 1, 'costo_base': 7000, 'precio_lista_nuevo': 9000}],
        }, format='json')
        self.assertEqual(res.status_code, 201, res.data)
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.precio_lista_vigente, 9000)
        ficha = self.client.get(reverse('logistica:articulo_detail', kwargs={'pk': self.articulo.pk}))
        self.assertEqual(ficha.data['ultimos_precios'], [{'fecha': '2026-01-10', 'costo_neto': 7000}])

    def test_solicitud_de_presupuesto_desde_terreno(self):
        self.como(TEC)
        url = reverse('obras:presupuesto_terreno_list_create', kwargs={'obra_id': self.obra.pk})
        datos = {'client_uuid': nuevo_uuid(), 'descripcion': 'Cambiar evaporador dañado en cámara 2'}
        self.assertEqual(self.client.post(url, datos, format='json').status_code, 201)
        self.assertEqual(self.client.post(url, datos, format='json').status_code, 200)
        ajena = reverse('obras:presupuesto_terreno_list_create', kwargs={'obra_id': self.obra_ajena.pk})
        self.assertEqual(self.client.post(ajena, datos, format='json').status_code, 404)

    def test_hoja_con_checklist(self):
        self.como(TEC)
        url = reverse('obras:hojas_servicio_list_create')
        datos = {'id_obra': self.obra.pk, 'firma_canvas_base64': FIRMA, 'observaciones': 'Sin novedad',
                 'checklist': [{'tarea': 'Revisar compresor', 'realizado': True}]}
        res = self.client.post(url, {**datos, 'client_uuid': nuevo_uuid(), 'fecha_servicio': '2026-01-10'}, format='json')
        self.assertEqual(res.status_code, 201, res.data)
        datos['checklist'] = ['texto suelto']
        res = self.client.post(url, {**datos, 'client_uuid': nuevo_uuid(), 'fecha_servicio': '2026-01-10'}, format='json')
        self.assertEqual(res.status_code, 400)

    def test_alertas_por_correo(self):
        self.articulo.stock_disponible = Decimal('1')
        self.articulo.save()
        usuario = self.u[BOD]
        usuario.email = 'bodega@example.com'
        usuario.save()
        call_command('enviar_alertas', stdout=StringIO())
        a_bodega = [m for m in mail.outbox if m.to == ['bodega@example.com']]
        self.assertEqual(len(a_bodega), 1)
        self.assertIn(self.articulo.codigo_interno, a_bodega[0].body)


class AccesoTests(BaseOmega):
    def entrar(self, clave, usuario=None):
        usuario = usuario or self.u[ADM].username
        return self.client.post(reverse('core:token_obtain_pair'),
                                {'username': usuario, 'password': clave}, format='json')

    def test_bloqueo_tras_intentos_fallidos(self):
        from core.factories import CLAVE
        for _ in range(5):
            self.assertEqual(self.entrar('incorrecta').status_code, 401)
        self.assertEqual(self.entrar(CLAVE).status_code, 429)
        self.assertEqual(self.entrar(CLAVE, self.u[BOD].username).status_code, 429)  # misma IP
        IntentoLogin.objects.all().delete()  # equivale a que venza la ventana
        self.assertEqual(self.entrar(CLAVE).status_code, 200)

    def test_logout_invalida_el_refresh(self):
        from core.factories import CLAVE
        tokens = self.entrar(CLAVE).data
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        cuerpo = {'refresh': tokens['refresh']}
        self.assertEqual(self.client.post(reverse('core:logout'), cuerpo, format='json').status_code, 204)
        self.assertEqual(self.client.post(reverse('core:token_refresh'), cuerpo, format='json').status_code, 401)

    def test_auditoria_inmutable_en_base_de_datos_y_consultable(self):
        from core.factories import CLAVE
        self.entrar(CLAVE)
        for operacion in (lambda q: q.update(tabla_afectada='x'), lambda q: q.delete()):
            with self.assertRaises(DatabaseError), transaction.atomic():
                operacion(LogAuditoria.objects.all())
        self.como(ADMIN)
        res = self.client.get(reverse('core:auditoria_list'), {'operacion': 'ACCESO'})
        self.assertEqual((res.status_code, res.data['count']), (200, 1))
