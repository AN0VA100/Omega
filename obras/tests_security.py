"""IDOR, máquina de estados, idempotencia, cargas de archivos, SSRF, finanzas y auditoría de Obras."""
import shutil
import tempfile
from datetime import date, timedelta
from unittest.mock import patch
from urllib.parse import urlsplit

from django.test import override_settings
from django.urls import reverse

from core.factories import (
    ADM, ADMIN, BOD, CON, FIRMA, SUP, TEC, BaseOmega, archivo, imagen, nuevo_uuid,
)
from core.models import LogAuditoria
from obras.models import GastoObra, HojaServicio, HorasTrabajadas, Obra, PagoObra, Presupuesto


def u(nombre, **kwargs):
    return reverse(f'obras:{nombre}', kwargs=kwargs)


class IdorTecnicoTests(BaseOmega):

    def test_a01_obras_ajenas_invisibles(self):
        """A01 | IDOR de obras entre técnicos | El técnico ve y abre su obra | La obra ajena no se lista y el detalle responde 404"""
        cliente = self.como(TEC)
        self.assertEqual([o['id'] for o in cliente.get(u('obras_list_create')).data], [self.obra.pk])
        self.assertEqual(cliente.get(u('obras_detail', pk=self.obra.pk)).status_code, 200)
        self.assertEqual(cliente.get(u('obras_detail', pk=self.obra_ajena.pk)).status_code, 404)
        self.assertEqual([o['id'] for o in cliente.get(u('lookup_mis_obras')).data], [self.obra.pk])

    def test_a01_escritura_en_obra_ajena(self):
        """A01 | IDOR de escritura en terreno | Horas, hoja y gasto en obra propia responden 201 | En obra ajena responden 403 y no se crea nada"""
        self.como(TEC)
        for obra, esperado in ((self.obra, 201), (self.obra_ajena, 403)):
            res = self.client.post(u('horas_trabajadas_list_create'), {'id_obra': obra.pk, 'id_tecnico': self.u[TEC].pk, 'cantidad_horas': '1'})
            self.assertEqual(res.status_code, esperado)
            res = self.client.post(u('hojas_servicio_list_create'), {'id_obra': obra.pk, 'firma_canvas_base64': FIRMA, 'estado_firma': True}, format='json')
            self.assertEqual(res.status_code, esperado)
            res = self.client.post(u('obra_gastos_list_create', obra_id=obra.pk), {'categoria': 'FLETE', 'descripcion': 'Peaje', 'monto': 1000, 'fecha_gasto': date.today()})
            self.assertEqual(res.status_code, esperado)
        self.assertFalse(HorasTrabajadas.objects.filter(id_obra=self.obra_ajena).exists())

    def test_a01_horas_a_nombre_de_otro(self):
        """A01 | Un técnico no puede imputar horas a otro | Con su propio id responde 201 | Con id ajeno responde 403"""
        res = self.como(TEC).post(u('horas_trabajadas_list_create'), {'id_obra': self.obra.pk, 'id_tecnico': self.tec2.pk, 'cantidad_horas': '1'})
        self.assertEqual(res.status_code, 403)

    def test_a01_tecnico_no_lee_tarifas_ni_finanzas(self):
        """A01 | Lectura de costos y tarifas bloqueada al Técnico | Supervisor ve costo_hora | Técnico no recibe costo_hora ni costo_hora_tecnico y rentabilidad responde 403"""
        datos = {'id_obra': self.obra.pk, 'id_tecnico': self.u[TEC].pk, 'cantidad_horas': '2', 'costo_hora': 999999}
        res = self.como(TEC).post(u('horas_trabajadas_list_create'), datos)
        self.assertNotIn('costo_hora', res.data)
        self.assertEqual(HorasTrabajadas.objects.get(pk=res.data['id']).costo_hora, 15000)
        self.assertNotIn('costo_hora', self.client.get(u('horas_trabajadas_list_create')).data[0])
        self.assertNotIn('costo_hora_tecnico', self.client.get(u('obras_detail', pk=self.obra.pk)).data)
        self.assertEqual(self.client.get(u('obra_rentabilidad', obra_id=self.obra.pk)).status_code, 403)
        self.assertEqual(self.como(SUP).get(u('horas_trabajadas_list_create')).data[0]['costo_hora'], 15000)

    def test_a01_listados_filtrados_por_tecnico(self):
        """A01 | Hojas, horas y gastos se filtran por dueño | El técnico ve sus registros | No ve registros de obras ajenas ni gastos de terceros"""
        self.completar_requisitos(self.obra_ajena, omitir='egreso')
        GastoObra.objects.create(obra=self.obra, categoria='OTRO', descripcion='De admin', monto=1, fecha_gasto=date.today(), registrado_por=self.u[ADM])
        self.como(TEC)
        for url in (u('hojas_servicio_list_create'), u('horas_trabajadas_list_create'),
                    u('obra_gastos_list_create', obra_id=self.obra.pk), u('obra_gastos_list_create', obra_id=self.obra_ajena.pk)):
            self.assertEqual(self.client.get(url).data, [])

    def test_a01_replay_de_uuid_ajeno(self):
        """A01 | Reutilizar el client_uuid de otro técnico no filtra su registro | El dueño recibe 200 con su hoja | Otro técnico recibe 403"""
        datos = {'client_uuid': nuevo_uuid(), 'id_obra': self.obra.pk, 'firma_canvas_base64': FIRMA, 'estado_firma': True}
        url = u('hojas_servicio_list_create')
        self.assertEqual(self.como(TEC).post(url, datos, format='json').status_code, 201)
        self.assertEqual(self.client.post(url, datos, format='json').status_code, 200)
        self.assertEqual(self.como(self.tec2).post(url, {**datos, 'id_obra': self.obra_ajena.pk}, format='json').status_code, 403)

    def test_a01_contactos_de_cliente_en_lookup(self):
        """A02 | El lookup de clientes no expone contactos a Bodega | Administración recibe contactos | Bodega no los recibe y el Técnico recibe 403"""
        self.assertIn('contactos', self.como(ADM).get(u('lookup_clientes')).data[0])
        self.assertNotIn('contactos', self.como(BOD).get(u('lookup_clientes')).data[0])
        self.assertEqual(self.como(TEC).get(u('lookup_clientes')).status_code, 403)


class MaquinaDeEstadosTests(BaseOmega):

    def test_a04_presupuesto_aprobado_congelado(self):
        """A04 | Presupuesto aprobado no admite cambios | Pendiente se edita y aprueba una vez | Volver a Pendiente, rechazar, cambiar precio, tarifa, ítems o re-aprobar responden 400"""
        p = self.presupuesto
        self.como(ADMIN)
        detalle = u('presupuesto_detail', pk=p.pk)
        self.assertEqual(self.client.patch(detalle, {'precio_venta_neto': 200000}).status_code, 200)
        aprobar = u('presupuesto_aprobar', presupuesto_id=p.pk)
        self.assertEqual(self.client.post(aprobar, {'tipo_servicio': 'Mantención'}).status_code, 201)
        self.assertEqual(self.client.post(aprobar, {'tipo_servicio': 'Mantención'}).status_code, 400)
        for cambio in ({'estado': 'Pendiente'}, {'estado': 'Rechazado'}, {'precio_venta_neto': 1}, {'costo_hora_tecnico': 1}):
            with self.subTest(cambio=cambio):
                self.assertEqual(self.client.patch(detalle, cambio).status_code, 400)
        item = {'tipo_item': 'MANO_OBRA', 'descripcion': 'Extra', 'cantidad': '1', 'costo_unitario_estimado': 1}
        self.assertEqual(self.client.post(u('presupuesto_detalles_list_create', presupuesto_id=p.pk), item).status_code, 400)
        self.assertEqual(self.client.delete(u('presupuesto_detalle_destroy', pk=p.detalles.first().pk)).status_code, 400)
        res = self.client.post(u('presupuesto_sugerir_precio', presupuesto_id=p.pk), {'aplicar': True})
        self.assertEqual(res.status_code, 400)

    def test_a04_aprobacion_solo_por_endpoint(self):
        """A04 | No se aprueba por PATCH ni se crea ya aprobado | POST /aprobar/ genera obra y cuenta | PATCH estado=Aprobado y POST con estado Aprobado responden 400"""
        self.como(ADMIN)
        self.assertEqual(self.client.patch(u('presupuesto_detail', pk=self.presupuesto.pk), {'estado': 'Aprobado'}).status_code, 400)
        res = self.client.post(u('presupuestos_list_create'), {'id_cliente': self.cliente.pk, 'estado': 'Aprobado'})
        self.assertEqual(res.status_code, 400)

    def test_a04_aprobacion_con_datos_invalidos(self):
        """A04 | Precondiciones de aprobación | Con ítems y precio > 0 se aprueba | Sin ítems, precio 0, rechazado, técnico inexistente o sin perfil responden 400 sin crear obra"""
        self.como(ADMIN)
        casos = [
            (self.crear_presupuesto(con_detalle=False), {}),
            (self.crear_presupuesto(neto=0), {}),
            (self.crear_presupuesto(estado='Rechazado'), {}),
            (self.presupuesto, {'tecnico_id': 999999}),
            (self.presupuesto, {'tecnico_id': self.u[BOD].pk}),
        ]
        antes = Obra.objects.count()
        for p, extra in casos:
            res = self.client.post(u('presupuesto_aprobar', presupuesto_id=p.pk), {'tipo_servicio': 'M', **extra})
            self.assertEqual(res.status_code, 400)
        self.assertEqual(Obra.objects.count(), antes)

    def test_a04_cierre_exige_las_cuatro_condiciones(self):
        """A04 | Finalizar obra exige técnico, hoja firmada, horas y egreso | Con las 4 responde 200 | Faltando cualquiera responde 422 con el detalle y la obra sigue En proceso"""
        for omitir in ('tecnico', 'hoja', 'horas', 'egreso'):
            with self.subTest(falta=omitir):
                obra = self.crear_obra(None if omitir == 'tecnico' else self.u[TEC])
                self.completar_requisitos(obra, omitir=omitir)
                res = self.como(SUP).patch(u('obras_detail', pk=obra.pk), {'estado': 'Finalizada'})
                self.assertEqual((res.status_code, len(res.data['errores'])), (422, 1))
                obra.refresh_from_db()
                self.assertEqual(obra.estado, 'En proceso')
        self.completar_requisitos(self.obra)
        self.assertEqual(self.client.patch(u('obras_detail', pk=self.obra.pk), {'estado': 'Finalizada'}).status_code, 200)

    def test_a01_reapertura_exclusiva_admin_general(self):
        """A01 | Reabrir una obra Finalizada | Admin General responde 200 | Administración y Supervisor reciben 403"""
        obra = self.crear_obra(self.u[TEC], estado='Finalizada')
        url = u('obras_detail', pk=obra.pk)
        for rol in (ADM, SUP):
            self.assertEqual(self.como(rol).patch(url, {'estado': 'En proceso'}).status_code, 403)
        self.assertEqual(self.como(ADMIN).patch(url, {'estado': 'En proceso'}).status_code, 200)

    def test_a01_gastos_en_obra_finalizada(self):
        """A01 | Rendición rezagada en obra Finalizada | Administración y Admin General responden 201 | Técnico recibe 400; obra Cancelada rechaza a todos"""
        obra = self.crear_obra(self.u[TEC], estado='Finalizada')
        gasto = {'categoria': 'FLETE', 'descripcion': 'Rezagado', 'monto': 500, 'fecha_gasto': date.today()}
        url = u('obra_gastos_list_create', obra_id=obra.pk)
        self.assertEqual(self.como(ADM).post(url, gasto).status_code, 201)
        self.assertEqual(self.como(ADMIN).post(url, gasto).status_code, 201)
        self.assertEqual(self.como(TEC).post(url, gasto).status_code, 400)
        obra.estado = 'Cancelada'
        obra.save()
        self.assertEqual(self.como(ADM).post(url, gasto).status_code, 400)

    def test_a04_obra_cerrada_no_admite_registros(self):
        """A04 | Sin horas ni hojas en obras cerradas | En proceso se aceptan | En Finalizada o Cancelada responden 400"""
        for estado in ('Finalizada', 'Cancelada'):
            obra = self.crear_obra(self.u[TEC], estado=estado)
            res = self.como(TEC).post(u('horas_trabajadas_list_create'), {'id_obra': obra.pk, 'id_tecnico': self.u[TEC].pk, 'cantidad_horas': '1'})
            self.assertEqual(res.status_code, 400)
            res = self.client.post(u('hojas_servicio_list_create'), {'id_obra': obra.pk}, format='json')
            self.assertEqual(res.status_code, 400)

    def test_a04_horas_fuera_de_rango(self):
        """A04 | Horas por jornada en (0, 24] | 0.1 y 24 responden 201 | 0, -1, 24.01, texto y 3 decimales responden 400"""
        self.como(TEC)
        datos = {'id_obra': self.obra.pk, 'id_tecnico': self.u[TEC].pk}
        for valor, esperado in (('0.1', 201), ('24', 201), ('0', 400), ('-1', 400), ('24.01', 400), ('NaN', 400), ('abc', 400), ('1.234', 400)):
            with self.subTest(horas=valor):
                res = self.client.post(u('horas_trabajadas_list_create'), {**datos, 'cantidad_horas': valor})
                self.assertEqual(res.status_code, esperado)

    def test_a04_montos_clp_invalidos(self):
        """A04 | Dinero siempre entero no negativo y sin desborde | Enteros positivos se aceptan | Negativos, decimales, cero en pagos y valores que desbordan int32 responden 400, nunca 500"""
        self.como(ADMIN)
        self.crear_cuenta(self.obra)
        presupuesto = u('presupuesto_detail', pk=self.presupuesto.pk)
        for valor in (-1, '10.5', 1_800_000_001, 10**12):
            self.assertEqual(self.client.patch(presupuesto, {'precio_venta_neto': valor}).status_code, 400)
        for monto in (0, -5, '1.5', 10**12):
            res = self.client.post(u('obra_gastos_list_create', obra_id=self.obra.pk), {'categoria': 'OTRO', 'descripcion': 'x y z', 'monto': monto, 'fecha_gasto': date.today()})
            self.assertEqual(res.status_code, 400)
            res = self.client.post(u('obra_pagos_list_create', obra_id=self.obra.pk), {'tipo_pago': 'ABONO', 'monto': monto, 'fecha_pago': date.today(), 'medio_pago': 'EFECTIVO'})
            self.assertEqual(res.status_code, 400)
        item = {'tipo_item': 'MANO_OBRA', 'descripcion': 'Gigante', 'cantidad': '99999999', 'costo_unitario_estimado': 2000000000}
        res = self.client.post(u('presupuesto_detalles_list_create', presupuesto_id=self.presupuesto.pk), item)
        self.assertEqual(res.status_code, 400)
        self.client.post(u('presupuesto_detalles_list_create', presupuesto_id=self.presupuesto.pk), {**item, 'cantidad': '1', 'costo_unitario_estimado': 2000000000})
        res = self.client.post(u('presupuesto_sugerir_precio', presupuesto_id=self.presupuesto.pk), {'aplicar': True, 'margen_objetivo': '94'})
        self.assertEqual(res.status_code, 400)


class IdempotenciaTests(BaseOmega):

    def test_a04_reintento_de_horas(self):
        """A04 | Mismo client_uuid no duplica horas | Primer envío 201 | Reintento 200 con el mismo id y una sola fila"""
        datos = {'client_uuid': nuevo_uuid(), 'id_obra': self.obra.pk, 'id_tecnico': self.u[TEC].pk, 'cantidad_horas': '3'}
        url = u('horas_trabajadas_list_create')
        a = self.como(TEC).post(url, datos)
        b = self.client.post(url, datos)
        self.assertEqual((a.status_code, b.status_code, a.data['id']), (201, 200, b.data['id']))
        self.assertEqual(HorasTrabajadas.objects.count(), 1)
        self.assertEqual(LogAuditoria.objects.filter(tabla_afectada='obras_horas_trabajadas').count(), 1)

    def test_a04_reintento_de_hoja_tras_cierre(self):
        """A04 | Reintento offline de hoja cuando la obra ya cerró | Devuelve 200 con el registro existente | No crea duplicados ni nuevos logs"""
        datos = {'client_uuid': nuevo_uuid(), 'id_obra': self.obra.pk, 'firma_canvas_base64': FIRMA, 'estado_firma': True}
        url = u('hojas_servicio_list_create')
        self.assertEqual(self.como(TEC).post(url, datos, format='json').status_code, 201)
        self.obra.estado = 'Finalizada'
        self.obra.save()
        self.assertEqual(self.client.post(url, datos, format='json').status_code, 200)
        self.assertEqual(HojaServicio.objects.count(), 1)

    def test_a03_uuid_y_firma_invalidos(self):
        """A03 | client_uuid y firma validados | UUID v4 y PNG real responden 201 | UUID malformado, SVG/HTML, base64 roto, no-PNG o firmada sin firma responden 400"""
        self.como(TEC)
        url = u('hojas_servicio_list_create')
        base = {'id_obra': self.obra.pk}
        casos = [
            {'client_uuid': 'no-uuid'}, {'firma_canvas_base64': '<svg onload=alert(1)>'},
            {'firma_canvas_base64': 'data:image/png;base64,@@@'}, {'firma_canvas_base64': 'data:image/png;base64,aG9sYQ=='},
            {'firma_canvas_base64': 'data:image/png;base64,'}, {'estado_firma': True},
            {'firma_canvas_base64': 'data:image/png;base64,' + 'A' * 2_000_001},
        ]
        for caso in casos:
            self.assertEqual(self.client.post(url, {**base, **caso}, format='json').status_code, 400)
        self.assertEqual(HojaServicio.objects.count(), 0)


MEDIA_TEMPORAL = tempfile.mkdtemp(prefix='omega-test-media-')


@override_settings(MEDIA_ROOT=MEDIA_TEMPORAL)
class CargaDeArchivosTests(BaseOmega):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_TEMPORAL, ignore_errors=True)

    def subir(self, ruta, campo, nombre, contenido, rol=TEC):
        return self.como(rol).post(u(ruta), {campo: archivo(nombre, contenido)}, format='multipart')

    def test_a03_evidencia_valida(self):
        """A03 | Fotos reales JPG, PNG y WebP | 201 con URL propia y nombre aleatorio | El nombre original nunca se usa en disco"""
        for nombre, formato in (('a.jpg', 'JPEG'), ('b.png', 'PNG'), ('c.webp', 'WEBP'), ('../../etc/passwd.png', 'PNG')):
            res = self.subir('hojas_servicio_evidencia_upload', 'foto', nombre, imagen(formato))
            self.assertEqual(res.status_code, 201)
            ruta = urlsplit(res.data['url']).path
            self.assertRegex(ruta, r'^/media/hojas_servicio/[0-9a-f]{32}\.(jpg|png|webp)$')

    def test_a03_evidencia_maliciosa(self):
        """A03 | Archivos falsos, renombrados o enormes | No aplica | Ejecutable renombrado, HTML, SVG, GIF como PNG, extensión .php, vacío y > 8 MB responden 400"""
        casos = [
            ('virus.jpg', b'MZ\x90\x00' + b'\x00' * 64), ('x.png', b'<html><script>alert(1)</script>'),
            ('x.svg', b'<svg xmlns="http://www.w3.org/2000/svg"/>'), ('gif.png', imagen('GIF')),
            ('foto.jpg', imagen('PNG')), ('shell.php', imagen('PNG')), ('vacio.png', b''),
            ('grande.png', imagen('PNG') + b'0' * (8 * 1024 * 1024)),
        ]
        for nombre, contenido in casos:
            with self.subTest(archivo=nombre):
                res = self.subir('hojas_servicio_evidencia_upload', 'foto', nombre, contenido)
                self.assertEqual(res.status_code, 400)

    def test_a03_comprobante_valido(self):
        """A03 | Comprobantes PDF e imágenes reales hasta 5 MB | 201 con URL aleatoria | No aplica"""
        for nombre, contenido in (('a.pdf', b'%PDF-1.7 contenido'), ('b.jpg', imagen('JPEG')), ('c.png', imagen()), ('d.webp', imagen('WEBP'))):
            res = self.subir('gasto_comprobante_upload', 'archivo', nombre, contenido)
            self.assertEqual(res.status_code, 201)
            self.assertIn('/media/comprobantes_gastos/', res.data['url'])

    def test_a03_comprobante_malicioso(self):
        """A03 | Cabecera binaria, extensión y tamaño del comprobante | No aplica | Ejecutable como PDF, extensión prohibida, cabecera cruzada y > 5 MB responden 400"""
        for nombre, contenido in (('a.pdf', b'MZ ejecutable'), ('b.exe', b'%PDF-1.7'), ('c.html', b'<script>'),
                                  ('d.png', imagen('JPEG')), ('e.pdf', b'%PDF-' + b'0' * (5 * 1024 * 1024))):
            with self.subTest(archivo=nombre):
                self.assertEqual(self.subir('gasto_comprobante_upload', 'archivo', nombre, contenido).status_code, 400)

    def test_a01_subida_restringida_por_rol(self):
        """A01 | Solo perfiles que rinden gastos suben comprobantes | Técnico y Supervisor responden 201 | Bodega y Consulta reciben 403"""
        for rol, esperado in ((TEC, 201), (SUP, 201), (BOD, 403), (CON, 403)):
            self.assertEqual(self.subir('gasto_comprobante_upload', 'archivo', 'a.pdf', b'%PDF-1.4', rol).status_code, esperado)

    def test_a10_ruta_fotografia_ssrf(self):
        """A10 | ruta_fotografia solo admite http(s) público o del propio backend | URL subida y URL pública responden 201 | javascript:, file://, ftp, localhost, IP privada/metadata y credenciales responden 400"""
        self.client.defaults['HTTP_HOST'] = '127.0.0.1:8000'
        self.como(TEC)
        url = u('hojas_servicio_list_create')
        propia = self.subir('hojas_servicio_evidencia_upload', 'foto', 'a.png', imagen()).data['url']
        for buena in (propia, 'https://cdn.ejemplo.cl/foto.jpg'):
            self.assertEqual(self.client.post(url, {'id_obra': self.obra.pk, 'ruta_fotografia': buena}, format='json').status_code, 201)
        for mala in ('javascript:alert(1)', 'file:///etc/passwd', 'ftp://cdn.ejemplo.cl/a', 'http://localhost/a.jpg',
                     'http://127.0.0.1/a', 'http://10.0.0.8/a', 'http://192.168.1.1/a', 'http://169.254.169.254/latest/',
                     'http://[::1]/a', 'http://127.1/a', 'http://2130706433/a', 'https://u:p@cdn.ejemplo.cl/a', 'http://db.internal/a'):
            with self.subTest(url=mala):
                res = self.client.post(url, {'id_obra': self.obra.pk, 'ruta_fotografia': mala}, format='json')
                self.assertEqual(res.status_code, 400)

    def test_a10_ruta_comprobante_ssrf(self):
        """A10 | ruta_comprobante admite enlaces públicos o referencias de texto | Referencia 'Carpeta 2026/boleta.pdf' y https público responden 201 | Esquemas peligrosos, IP internas, //host y ../ responden 400"""
        self.como(ADM)
        url = u('obra_gastos_list_create', obra_id=self.obra.pk)
        base = {'categoria': 'OTRO', 'descripcion': 'Boleta', 'monto': 100, 'fecha_gasto': date.today()}
        for buena in ('https://cdn.ejemplo.cl/b.pdf', 'Carpeta 2026/boleta.pdf', 'Ref: 1234'):
            self.assertEqual(self.client.post(url, {**base, 'ruta_comprobante': buena}).status_code, 201)
        for mala in ('javascript:alert(1)', ' JavaScript: alert(1)', 'data:text/html,x', 'file:///etc/passwd', 'ftp://a.cl/x',
                     'http://127.0.0.1/x', 'http://169.254.169.254/', '//evil.example/x', '../../etc/passwd', 'gopher://a.cl/x'):
            with self.subTest(ruta=mala):
                self.assertEqual(self.client.post(url, {**base, 'ruta_comprobante': mala}).status_code, 400)


def subida_simulada(archivo, **opciones):
    """Imita la respuesta de Cloudinary sin usar la red."""
    cabecera = archivo.read(5)
    archivo.seek(0)
    ext = 'pdf' if cabecera == b'%PDF-' else 'png'
    return {'secure_url': f"https://res.cloudinary.com/demo/image/upload/v1/{opciones['folder']}/{opciones['public_id']}.{ext}"}


@override_settings(CLOUDINARY_ACTIVO=True)
@patch('cloudinary.uploader.upload', side_effect=subida_simulada)
class CloudinaryTests(BaseOmega):

    CASOS = (
        ('hojas_servicio_evidencia_upload', 'foto', 'omega/evidencias', '../../mi foto.png'),
        ('gasto_comprobante_upload', 'archivo', 'omega/comprobantes', 'boleta original.pdf'),
    )

    def subir(self, ruta, campo, nombre, contenido):
        return self.como(TEC).post(u(ruta), {campo: archivo(nombre, contenido)}, format='multipart')

    def contenido(self, nombre):
        return b'%PDF-1.7 contenido' if nombre.endswith('.pdf') else imagen()

    def test_a03_subida_con_nombre_aleatorio(self, upload):
        """A03 | Imagen y PDF van a Cloudinary | 201 con secure_url y public_id aleatorio | El nombre original no se usa"""
        for ruta, campo, carpeta, nombre in self.CASOS:
            with self.subTest(archivo=nombre):
                res = self.subir(ruta, campo, nombre, self.contenido(nombre))
                self.assertEqual(res.status_code, 201)
                opciones = upload.call_args.kwargs
                self.assertRegex(opciones['public_id'], r'^[0-9a-f]{32}$')
                self.assertEqual(
                    (opciones['folder'], opciones['resource_type'], opciones['overwrite']), (carpeta, 'auto', False))
                self.assertTrue(res.data['url'].startswith('https://res.cloudinary.com/'))
                self.assertIn(opciones['public_id'], res.data['url'])

    def test_a03_archivo_invalido_no_llega_a_cloudinary(self, upload):
        """A03 | La validación ocurre antes de la subida | No aplica | Archivo falso responde 400 sin llamar a Cloudinary"""
        for ruta, campo, _, nombre in self.CASOS:
            self.assertEqual(self.subir(ruta, campo, nombre, b'MZ ejecutable').status_code, 400)
        upload.assert_not_called()

    def test_a05_fallo_de_cloudinary_sin_filtrar_credenciales(self, upload):
        """A05 | Cloudinary caído o respuesta incompleta | No aplica | 502 genérico y ni respuesta ni log incluyen credenciales"""
        secreto = 'cloudinary://123456:SECRETO@demo'
        for efecto in (Exception(secreto), lambda *a, **k: {}):
            upload.side_effect = efecto
            for ruta, campo, _, nombre in self.CASOS:
                with self.subTest(archivo=nombre), self.assertLogs('obras.views', 'ERROR') as logs:
                    res = self.subir(ruta, campo, nombre, self.contenido(nombre))
                    self.assertEqual(res.status_code, 502)
                    self.assertNotIn('SECRETO', res.content.decode() + ''.join(logs.output))

    def test_a10_url_de_cloudinary_aceptada(self, upload):
        """A10 | La URL devuelta supera la validación SSRF | HojaServicio y GastoObra la guardan con 201 | No aplica"""
        foto, comprobante = [
            self.subir(ruta, campo, nombre, self.contenido(nombre)).data['url']
            for ruta, campo, _, nombre in self.CASOS
        ]
        res = self.client.post(u('hojas_servicio_list_create'), {'id_obra': self.obra.pk, 'ruta_fotografia': foto}, format='json')
        self.assertEqual(res.status_code, 201)
        self.assertEqual(HojaServicio.objects.get(pk=res.data['id']).ruta_fotografia, foto)
        res = self.client.post(u('obra_gastos_list_create', obra_id=self.obra.pk), {
            'categoria': 'FLETE', 'descripcion': 'Peaje', 'monto': 1000,
            'fecha_gasto': date.today(), 'ruta_comprobante': comprobante,
        })
        self.assertEqual(res.status_code, 201)
        self.assertEqual(GastoObra.objects.get(pk=res.data['id']).ruta_comprobante, comprobante)


class FinanzasYAuditoriaTests(BaseOmega):

    def test_a04_cobranza_abonos_total_y_anulacion(self):
        """A04 | Abonos, pago total, sobrepago y anulación lógica | Abono deja ABONADA, total deja PAGADA, anular restituye saldo | Sobrepago, total inexacto, motivo corto y doble anulación responden 400; no hay borrado físico"""
        self.crear_cuenta(self.obra, monto=1000)
        url = u('obra_pagos_list_create', obra_id=self.obra.pk)
        pago = {'fecha_pago': date.today(), 'medio_pago': 'EFECTIVO'}
        self.como(ADM)
        primero = self.client.post(url, {**pago, 'tipo_pago': 'ABONO', 'monto': 400})
        self.assertEqual((primero.status_code, primero.data['estado']), (201, 'ABONADA'))
        for tipo, monto in (('ABONO', 601), ('PAGO_TOTAL', 100)):
            self.assertEqual(self.client.post(url, {**pago, 'tipo_pago': tipo, 'monto': monto}).status_code, 400)
        self.assertEqual(self.client.post(url, {**pago, 'tipo_pago': 'PAGO_TOTAL', 'monto': 600}).data['estado'], 'PAGADA')
        self.assertEqual(self.client.post(url, {**pago, 'tipo_pago': 'ABONO', 'monto': 1}).status_code, 400)
        anular = u('pago_obra_anular', pago_id=primero.data['pago']['id'])
        self.assertEqual(self.client.post(anular, {'motivo_anulacion': 'no'}).status_code, 400)
        res = self.client.post(anular, {'motivo_anulacion': 'Cheque rechazado'})
        self.assertEqual((res.data['saldo_pendiente'], res.data['estado']), (400, 'ABONADA'))
        self.assertEqual(self.client.post(anular, {'motivo_anulacion': 'Otra vez'}).status_code, 400)
        self.assertEqual(PagoObra.objects.count(), 2)
        self.assertEqual(self.log('obras_pago').valor_anterior['estado'], 'ACTIVO')

    def test_a09_gasto_alta_y_validacion_auditadas(self):
        """A09 | Ciclo del gasto con auditoría | Técnico rinde PENDIENTE y Administración aprueba | Doble validación 400, estado inventado 400, estado_aprobacion del cliente ignorado"""
        res = self.como(TEC).post(u('obra_gastos_list_create', obra_id=self.obra.pk), {
            'categoria': 'VIATICO', 'descripcion': 'Almuerzo', 'monto': 5000, 'fecha_gasto': date.today(), 'estado_aprobacion': 'APROBADO',
        })
        self.assertEqual(res.data['estado_aprobacion'], 'PENDIENTE')
        url = u('gasto_obra_validar', gasto_id=res.data['id'])
        self.assertEqual(self.como(ADM).patch(url, {'estado_aprobacion': 'PAGADO'}).status_code, 400)
        self.assertEqual(self.client.patch(url, {'estado_aprobacion': 'APROBADO'}).status_code, 200)
        self.assertEqual(self.client.patch(url, {'estado_aprobacion': 'RECHAZADO'}).status_code, 400)
        log = self.log('obras_gasto')
        self.assertEqual((log.valor_anterior['estado_aprobacion'], log.valor_nuevo['estado_aprobacion']), ('PENDIENTE', 'APROBADO'))

    def test_a09_presupuesto_cliente_y_obra_auditados(self):
        """A09 | Alta y edición comercial dejan log con anterior y nuevo | Crear y editar presupuesto, cliente, contacto y obra registran | Un PATCH sin cambios no genera log"""
        self.como(ADM)
        self.client.post(u('clientes_list_create'), {'rut': '1-9', 'razon_social': 'Nuevo', 'giro': 'G'})
        self.assertEqual(self.log('obras_cliente_mandante').valor_nuevo['razon_social'], 'Nuevo')
        res = self.client.post(u('presupuestos_list_create'), {'id_cliente': self.cliente.pk, 'precio_venta_neto': 100})
        self.assertEqual(self.log('obras_presupuesto').valor_nuevo['id_presupuesto'], res.data['id'])
        detalle = u('presupuesto_detail', pk=res.data['id'])
        self.client.patch(detalle, {'margen_objetivo_porcentaje': '40'})
        log = self.log('obras_presupuesto')
        self.assertEqual((log.valor_anterior['margen_objetivo_porcentaje'], log.valor_nuevo['margen_objetivo_porcentaje']), ('30.00', '40.00'))
        total = LogAuditoria.objects.count()
        self.client.patch(detalle, {'margen_objetivo_porcentaje': '40'})
        self.assertEqual(LogAuditoria.objects.count(), total)
        contacto = self.client.post(u('contacto_cliente_list_create'), {'id_cliente': self.cliente.pk, 'nombre': 'N', 'rut': '12345678-9', 'cargo': 'C', 'email': 'a@b.cl', 'telefono': '1'})
        url = u('contacto_cliente_detail', pk=contacto.data['id'])
        self.client.patch(url, {'cargo': 'Jefe'})
        self.assertEqual(self.log('obras_contacto_cliente').valor_anterior['cargo'], 'C')
        self.client.delete(url)
        self.assertEqual(self.log('obras_contacto_cliente').tipo_operacion, 'DELETE')
        self.client.patch(u('obras_detail', pk=self.obra.pk), {'tipo_servicio': 'Otro'})
        self.assertEqual(self.log('obras_obra').valor_nuevo['tipo_servicio'], 'Otro')

    def test_a04_alertas_financieras(self):
        """A04 | Alertas de cuentas por cobrar vencidas o a 7 días | La vencida aparece con días negativos | Las pagadas o a más de 7 días no aparecen"""
        self.crear_cuenta(self.obra, vence=date.today() - timedelta(days=3))
        self.crear_cuenta(self.obra_ajena, vence=date.today() + timedelta(days=30))
        datos = self.como(ADM).get(u('alertas_financieras_globales')).data
        self.assertEqual([c['obra_id'] for c in datos['cuentas_por_cobrar_alerta']], [self.obra.pk])
        self.assertTrue(datos['cuentas_por_cobrar_alerta'][0]['esta_vencida'])
        self.assertEqual(datos['resumen_global']['total_cuentas_por_cobrar_pendientes'], 200000)

    def test_a04_reserva_de_stock_se_libera_al_cancelar(self):
        """A04 | La reserva de materiales se libera y repone con el estado de la obra | Aprobar reserva, cancelar libera y reabrir repone | El stock comprometido nunca es negativo"""
        p = self.crear_presupuesto(con_detalle=False)
        self.como(ADMIN).post(u('presupuesto_detalles_list_create', presupuesto_id=p.pk), {'tipo_item': 'MATERIAL', 'articulo': self.articulo.pk, 'cantidad': '4'})
        obra = self.client.post(u('presupuesto_aprobar', presupuesto_id=p.pk), {'tipo_servicio': 'M'}).data['obra_id']
        for estado, esperado in (('Cancelada', 0), ('En proceso', 4)):
            self.client.patch(u('obras_detail', pk=obra), {'estado': estado})
            self.articulo.refresh_from_db()
            self.assertEqual(self.articulo.stock_comprometido, esperado)
