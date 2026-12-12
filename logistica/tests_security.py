"""Cardex inmutable, reversas, stock, precios y ocultamiento de costos."""
from django.urls import reverse

from core.factories import ADM, ADMIN, BOD, SUP, TEC, BaseOmega, nuevo_uuid
from core.models import LogAuditoria
from logistica.models import Articulo, Cardex


class CardexSeguridadTests(BaseOmega):

    def mover(self, rol, **datos):
        base = {'id_articulo': self.articulo.pk, 'tipo_movimiento': 'Egreso', 'cantidad': '1', 'precio_unitario': 0, 'id_obra': self.obra.pk}
        cuerpo = {k: v for k, v in {**base, **datos}.items() if v is not None}
        return self.como(rol).post(reverse('logistica:cardex_list_create'), cuerpo, format='json')

    def stock(self):
        self.articulo.refresh_from_db()
        return self.articulo.stock_disponible

    def test_a01_tecnico_solo_egresa_en_su_obra(self):
        """A01 | Técnico limitado a egresos en obra propia | Egreso propio 201 sin precio en la respuesta | Ingreso, Merma, Reversa u obra ajena responden 403 sin mover stock"""
        res = self.mover(TEC)
        self.assertEqual(res.status_code, 201)
        self.assertNotIn('precio_unitario', res.data)
        for datos in ({'tipo_movimiento': 'Ingreso'}, {'tipo_movimiento': 'Merma'}, {'id_obra': self.obra_ajena.pk}):
            self.assertEqual(self.mover(TEC, **datos).status_code, 403)
        self.assertEqual(self.stock(), 9)

    def test_a01_reversa_exclusiva_admin_general(self):
        """A01 | Solo Admin General reversa | Reversa con motivo repone stock y queda como REVERSA | Bodega 403, motivo corto 400, exceso 400, reversa de reversa 400"""
        original = self.mover(BOD, cantidad='2').data['id']
        reversa = {'tipo_movimiento': 'Reversa', 'id_movimiento_original': original, 'motivo_reversa': 'Error de digitación', 'id_obra': None}
        self.assertEqual(self.mover(BOD, **reversa).status_code, 403)
        self.assertEqual(self.mover(ADMIN, **{**reversa, 'motivo_reversa': ' abc '}).status_code, 400)
        self.assertEqual(self.mover(ADMIN, **{**reversa, 'cantidad': '3'}).status_code, 400)
        res = self.mover(ADMIN, **{**reversa, 'cantidad': '2'})
        self.assertEqual((res.status_code, self.stock()), (201, 10))
        self.assertEqual(self.mover(ADMIN, **{**reversa, 'id_movimiento_original': res.data['id']}).status_code, 400)
        self.assertEqual(self.log('logistica_cardex').tipo_operacion, LogAuditoria.OP_REVERSA)

    def test_a04_stock_y_cantidades(self):
        """A04 | Stock nunca negativo | Egreso hasta el total disponible | Cantidad 0, negativa, 3 decimales o mayor al stock responden 400; egreso sin obra 400"""
        for cantidad in ('0', '-1', '1.005', '10.01', 'NaN'):
            with self.subTest(cantidad=cantidad):
                self.assertEqual(self.mover(BOD, cantidad=cantidad).status_code, 400)
        self.assertEqual(self.mover(BOD, id_obra=None).status_code, 400)
        self.assertEqual(self.mover(BOD, cantidad='10').status_code, 201)
        self.assertEqual(self.stock(), 0)

    def test_a04_egreso_valorizado_por_servidor(self):
        """A04 | El precio del egreso lo fija el servidor | Se guarda precio_lista_vigente | El precio enviado por el cliente se ignora; precio negativo responde 400"""
        res = self.mover(BOD, precio_unitario=1)
        self.assertEqual(Cardex.objects.get(pk=res.data['id']).precio_unitario, 5000)
        self.assertEqual(self.mover(BOD, precio_unitario=-1).status_code, 400)

    def test_a04_idempotencia_por_uuid(self):
        """A04 | Reintentos con el mismo client_uuid | 201 y luego 200 con el mismo id | El stock se descuenta una sola vez"""
        uid = nuevo_uuid()
        a, b = self.mover(TEC, client_uuid=uid), self.mover(TEC, client_uuid=uid)
        self.assertEqual((a.status_code, b.status_code, a.data['id']), (201, 200, b.data['id']))
        self.assertEqual((self.stock(), Cardex.objects.count()), (9, 1))

    def test_a01_replay_de_uuid_ajeno(self):
        """A01 | UUID de otro usuario no entrega su movimiento a un Técnico | Bodega puede releer su movimiento | El Técnico recibe 403"""
        uid = nuevo_uuid()
        self.assertEqual(self.mover(BOD, client_uuid=uid).status_code, 201)
        self.assertEqual(self.mover(TEC, client_uuid=uid).status_code, 403)

    def test_a08_cardex_sin_edicion_ni_borrado(self):
        """A08 | Cardex append-only por API y base de datos | Se listan los movimientos | PUT, PATCH y DELETE responden 405/403 y no existe ruta de detalle"""
        pk = self.mover(BOD).data['id']
        self.como(ADMIN)
        for metodo in ('put', 'patch', 'delete'):
            self.assertIn(getattr(self.client, metodo)(reverse('logistica:cardex_list_create')).status_code, (403, 405))
            self.assertEqual(getattr(self.client, metodo)(f'/api/logistica/cardex/{pk}/').status_code, 404)


class ArticulosSeguridadTests(BaseOmega):

    def test_a01_tecnico_no_ve_costos_del_catalogo(self):
        """A01 | Costos ocultos al Técnico en todos los catálogos | Administración y Supervisor ven ultimo_costo y precio | Técnico no recibe ninguno de los dos"""
        urls = [reverse(n) for n in ('logistica:articulo_list_create', 'logistica:lookup_articulos', 'core:lookup_articulos')]
        urls.append(reverse('logistica:articulo_detail', kwargs={'pk': self.articulo.pk}))
        for url in urls:
            for rol, visible in ((TEC, False), (SUP, True)):
                datos = self.como(rol).get(url).data
                fila = datos[0] if isinstance(datos, list) else datos
                self.assertEqual('ultimo_costo' in fila, visible)
                self.assertEqual('precio_lista_vigente' in fila, visible)

    def test_a01_bodega_no_fija_precio_al_crear_ni_editar(self):
        """A01 | Bodega sin control del precio de lista | Crea artículo (precio 0) y edita nombre | Precio al crear se fuerza a 0 y al editar responde 403"""
        datos = {'codigo_interno': 'N-1', 'nombre': 'Nuevo', 'categoria': 'C', 'unidad_medida': 'U', 'precio_lista_vigente': 9999}
        res = self.como(BOD).post(reverse('logistica:articulo_list_create'), datos)
        self.assertEqual((res.status_code, res.data['precio_lista_vigente']), (201, 0))
        url = reverse('logistica:articulo_detail', kwargs={'pk': res.data['id']})
        self.assertEqual(self.client.patch(url, {'precio_lista_vigente': 5}).status_code, 403)
        self.assertEqual(self.client.patch(url, {'nombre': 'Editado'}).status_code, 200)
        self.assertEqual(self.como(ADM).patch(url, {'precio_lista_vigente': 5}).data['precio_lista_vigente'], 5)

    def test_a04_campos_protegidos_y_negativos(self):
        """A04 | Stock y costo solo cambian por Cardex y compras | Edición de stock_minimo válida | stock_disponible se ignora; negativos y decimales en CLP responden 400"""
        url = reverse('logistica:articulo_detail', kwargs={'pk': self.articulo.pk})
        self.como(ADMIN).patch(url, {'stock_disponible': '999', 'ultimo_costo': 1})
        self.articulo.refresh_from_db()
        self.assertEqual((self.articulo.stock_disponible, self.articulo.ultimo_costo), (10, 4000))
        for cambio in ({'precio_lista_vigente': -1}, {'precio_lista_vigente': '1.5'}, {'stock_minimo': '-1'}):
            self.assertEqual(self.client.patch(url, cambio).status_code, 400)
        self.assertEqual(Articulo.objects.count(), 1)
        self.client.patch(url, {'stock_minimo': '3'})
        log = self.log('logistica_articulos')
        self.assertEqual((log.valor_anterior['stock_minimo'], log.valor_nuevo['stock_minimo']), ('2.00', '3.00'))
