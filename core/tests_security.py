"""Matriz RBAC completa, autenticación, exposición de datos, inyección y auditoría transversal."""
import base64
import json
from datetime import timedelta

import jwt
from django.core.exceptions import ImproperlyConfigured
from django.urls import URLResolver, get_resolver, reverse
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from core.factories import (
    ADM, ADMIN, BOD, CLAVE, CON, SUP, TEC, TODOS, BaseOmega,
)
from core.models import LogAuditoria, Usuario
from obras.models import HojaServicio

N = 999999
GESTION = (ADMIN, ADM)
COTIZA_LEE = (ADMIN, ADM, SUP, CON)
COTIZA_ESCRIBE = (ADMIN, ADM, SUP)
TERRENO_LEE = TODOS[:2] + (SUP, TEC, CON)
TERRENO_ESCRIBE = (ADMIN, ADM, SUP, TEC)
COMPRAS_LEE = (ADMIN, ADM, BOD, CON)
COMPRAS_ESCRIBE = (ADMIN, ADM, BOD)
REPORTES = (ADMIN, ADM, BOD, SUP, CON)

# (nombre de ruta, kwargs, {método: roles permitidos})
MATRIZ = [
    ('core:usuario_list_create', {}, {'get': GESTION, 'post': GESTION}),
    ('core:usuario_detail', {'id_usuario': N}, {'get': GESTION, 'patch': GESTION, 'put': GESTION}),
    ('core:rol_list', {}, {'get': GESTION}),
    ('core:lookup_tecnicos', {}, {'get': TODOS}),
    ('core:lookup_articulos', {}, {'get': TODOS}),
    ('logistica:articulo_list_create', {}, {'get': TODOS, 'post': COMPRAS_ESCRIBE}),
    ('logistica:articulo_detail', {'pk': N}, {'get': TODOS, 'patch': COMPRAS_ESCRIBE, 'put': COMPRAS_ESCRIBE}),
    ('logistica:cardex_list_create', {}, {'get': REPORTES, 'post': (ADMIN, BOD, TEC)}),
    ('logistica:lookup_articulos', {}, {'get': TODOS}),
    ('compras:proveedores_list_create', {}, {'get': COMPRAS_LEE, 'post': COMPRAS_ESCRIBE}),
    ('compras:documentos_list_create', {}, {'get': COMPRAS_LEE, 'post': COMPRAS_ESCRIBE}),
    ('compras:documento_pagos_list_create', {'documento_id': N}, {'get': COMPRAS_LEE, 'post': GESTION}),
    ('compras:pago_compra_anular', {'pago_id': N}, {'post': GESTION}),
    ('compras:contacto_proveedor_list_create', {}, {'get': COMPRAS_LEE, 'post': COMPRAS_ESCRIBE}),
    ('compras:contacto_proveedor_detail', {'pk': N},
     {'get': COMPRAS_LEE, 'patch': COMPRAS_ESCRIBE, 'put': COMPRAS_ESCRIBE, 'delete': COMPRAS_ESCRIBE}),
    ('obras:clientes_list_create', {}, {'get': COTIZA_LEE, 'post': COTIZA_ESCRIBE}),
    ('obras:presupuestos_list_create', {}, {'get': COTIZA_LEE, 'post': COTIZA_ESCRIBE}),
    ('obras:presupuesto_detail', {'pk': N}, {'get': COTIZA_LEE, 'patch': COTIZA_ESCRIBE, 'put': COTIZA_ESCRIBE}),
    ('obras:presupuesto_detalles_list_create', {'presupuesto_id': N}, {'get': COTIZA_LEE, 'post': COTIZA_ESCRIBE}),
    ('obras:presupuesto_detalle_destroy', {'pk': N}, {'delete': COTIZA_ESCRIBE}),
    ('obras:presupuesto_sugerir_precio', {'presupuesto_id': N}, {'post': COTIZA_ESCRIBE}),
    ('obras:presupuesto_aprobar', {'presupuesto_id': N}, {'post': GESTION}),
    ('obras:obras_list_create', {}, {'get': TERRENO_LEE, 'post': COTIZA_ESCRIBE}),
    ('obras:obras_detail', {'pk': N}, {'get': TERRENO_LEE, 'patch': COTIZA_ESCRIBE, 'put': COTIZA_ESCRIBE}),
    ('obras:obra_rentabilidad', {'obra_id': N}, {'get': COTIZA_LEE}),
    ('obras:obra_gastos_list_create', {'obra_id': N}, {'get': TERRENO_LEE, 'post': TERRENO_ESCRIBE}),
    ('obras:gasto_comprobante_upload', {}, {'post': TERRENO_ESCRIBE}),
    ('obras:gasto_obra_validar', {'gasto_id': N}, {'patch': GESTION}),
    ('obras:obra_pagos_list_create', {'obra_id': N}, {'get': (ADMIN, ADM, CON), 'post': GESTION}),
    ('obras:pago_obra_anular', {'pago_id': N}, {'post': GESTION}),
    ('obras:alertas_financieras_globales', {}, {'get': (ADMIN, ADM, CON)}),
    ('obras:hojas_servicio_list_create', {}, {'get': TERRENO_LEE, 'post': TERRENO_ESCRIBE}),
    ('obras:horas_trabajadas_list_create', {}, {'get': TERRENO_LEE, 'post': TERRENO_ESCRIBE}),
    ('obras:hojas_servicio_evidencia_upload', {}, {'post': TERRENO_ESCRIBE}),
    ('obras:contacto_cliente_list_create', {}, {'get': COTIZA_LEE, 'post': COTIZA_ESCRIBE}),
    ('obras:contacto_cliente_detail', {'pk': N},
     {'get': COTIZA_LEE, 'patch': COTIZA_ESCRIBE, 'put': COTIZA_ESCRIBE, 'delete': COTIZA_ESCRIBE}),
    ('obras:solicitudes_list', {}, {'get': COTIZA_ESCRIBE}),
    ('obras:solicitudes_detail_update', {'pk': N}, {'get': COTIZA_ESCRIBE, 'patch': COTIZA_ESCRIBE}),
    ('obras:lookup_mis_obras', {}, {'get': TODOS}),
    ('obras:lookup_clientes', {}, {'get': (ADMIN, ADM, BOD, SUP, CON)}),
    ('reportes:dashboard_kpis', {}, {'get': REPORTES}),
    ('reportes:rentabilidad_obras', {}, {'get': REPORTES}),
    ('reportes:alertas_stock', {}, {'get': REPORTES}),
    ('reportes:exportar_cardex_excel', {}, {'get': REPORTES}),
    ('core:logout', {}, {'post': TODOS}),
    ('core:auditoria_list', {}, {'get': (ADMIN, ADM)}),
    ('core:permisos_rol', {}, {'get': (ADMIN,), 'patch': (ADMIN,)}),
    ('core:mis_permisos', {}, {'get': TODOS}),
    ('logistica:merma_list_create', {}, {'get': REPORTES, 'post': (ADMIN, BOD)}),
    ('logistica:merma_evidencia_upload', {}, {'post': (ADMIN, BOD)}),
    ('logistica:merma_resolver', {'pk': N}, {'post': (ADMIN, SUP)}),
    ('logistica:cambio_create', {}, {'post': (ADMIN, BOD)}),
    ('logistica:conteo_list_create', {}, {'get': REPORTES, 'post': (ADMIN, BOD)}),
    ('obras:presupuesto_terreno_list_create', {'obra_id': N}, {'get': TERRENO_LEE, 'post': TERRENO_ESCRIBE}),
    ('obras:presupuesto_terreno_update', {'pk': N}, {'patch': COTIZA_ESCRIBE}),
    ('reportes:cuentas_filtradas', {}, {'get': (ADMIN, ADM, CON)}),
    ('reportes:exportar_conteos', {}, {'get': REPORTES}),
]
# Rutas anónimas por diseño y PDF (se prueban aparte).
EXENTAS = {
    'core:token_obtain_pair', 'core:token_refresh', 'obras:solicitudes_publicas_create',
    'reportes:exportar_hoja_pdf',
}


def rutas_api(patrones=None, espacio=''):
    for p in patrones if patrones is not None else get_resolver().url_patterns:
        if isinstance(p, URLResolver):
            if p.namespace != 'admin':
                yield from rutas_api(p.url_patterns, p.namespace or espacio)
        elif p.name and espacio:
            yield f'{espacio}:{p.name}'


class MatrizPermisosTests(BaseOmega):

    def test_a01_matriz_cubre_todas_las_rutas(self):
        """A01 | Ninguna ruta de la API queda fuera de la matriz de permisos | Toda ruta registrada está en MATRIZ o en las exentas | Una ruta nueva sin declarar hace fallar la prueba"""
        declaradas = {nombre for nombre, _, _ in MATRIZ} | EXENTAS
        self.assertEqual(set(rutas_api()) - declaradas, set())

    def test_a01_matriz_de_seis_roles_en_todos_los_endpoints(self):
        """A01 | Los 6 roles contra cada ruta y método | Los roles autorizados nunca reciben 401/403/5xx | Los demás reciben exactamente 403"""
        for nombre, kwargs, metodos in MATRIZ:
            url = reverse(nombre, kwargs=kwargs)
            for metodo, permitidos in metodos.items():
                for rol in TODOS:
                    with self.subTest(ruta=nombre, metodo=metodo, rol=rol):
                        res = getattr(self.como(rol), metodo)(url, {}, format='json')
                        if rol in permitidos:
                            self.assertNotIn(res.status_code, (401, 403))
                            self.assertLess(res.status_code, 500)
                        else:
                            self.assertEqual(res.status_code, 403)

    def test_a05_anonimo_recibe_401_en_todo_endpoint_privado(self):
        """A05 | Acceso anónimo bloqueado en todas las rutas privadas | Login, refresh y solicitud pública quedan abiertos | Cualquier otra ruta y método responde 401"""
        self.client.force_authenticate(user=None)
        hoja = HojaServicio.objects.create(id_obra=self.obra)
        rutas = MATRIZ + [('reportes:exportar_hoja_pdf', {'id_hoja': hoja.id}, {'get': ()})]
        for nombre, kwargs, metodos in rutas:
            for metodo in metodos:
                with self.subTest(ruta=nombre, metodo=metodo):
                    res = getattr(self.client, metodo)(reverse(nombre, kwargs=kwargs), {}, format='json')
                    self.assertEqual(res.status_code, 401)

    def test_a01_usuario_sin_rol_no_accede(self):
        """A01 | Denegación por defecto para cuentas sin rol | No aplica | Usuario autenticado sin rol recibe 403"""
        sin_rol = Usuario.objects.create_user(username='sinrol', rut='9999999-9', password=CLAVE)
        self.assertEqual(self.como(sin_rol).get(reverse('obras:obras_list_create')).status_code, 403)


class AutenticacionTests(BaseOmega):

    def _bearer(self, token):
        self.client.force_authenticate(user=None)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
        return self.client.get(reverse('core:lookup_tecnicos'))

    def test_a07_tokens_invalidos(self):
        """A07 | Rechazo de JWT expirado, sin firma, con otra clave o usado como tipo equivocado | Un access vigente responde 200 | Expirado, alg=none, firma ajena, refresh como access y basura responden 401"""
        usuario = self.u[ADMIN]
        self.assertEqual(self._bearer(AccessToken.for_user(usuario)).status_code, 200)
        expirado = AccessToken.for_user(usuario)
        expirado.set_exp(lifetime=-timedelta(minutes=1))
        claims = dict(AccessToken.for_user(usuario).payload)
        parte = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip('=')
        sin_firma = f'{parte({"alg": "none", "typ": "JWT"})}.{parte(claims)}.'
        ajena = jwt.encode(claims, 'otra-clave-distinta-de-32-bytes!!', algorithm='HS256')
        for token in (expirado, sin_firma, ajena, RefreshToken.for_user(usuario), 'no.es.jwt'):
            with self.subTest(token=str(token)[:20]):
                self.assertEqual(self._bearer(token).status_code, 401)

    def test_a07_refresh_de_usuario_desactivado(self):
        """A07 | Desactivar la cuenta corta la renovación | Refresh de cuenta activa entrega access nuevo | Con estado_activo=False el refresh responde 401"""
        url = reverse('core:token_refresh')
        self.assertIn('access', self.client.post(url, {'refresh': str(RefreshToken.for_user(self.u[SUP]))}).data)
        token = str(RefreshToken.for_user(self.u[SUP]))
        self.u[SUP].estado_activo = False
        self.u[SUP].save()
        self.assertEqual(self.client.post(url, {'refresh': token}).status_code, 401)

    def test_a03_login_con_inyeccion(self):
        """A03 | SQLi y Null Byte en el login | Credenciales correctas responden 200 | Payload SQLi responde 401 y Null Byte 400"""
        url = reverse('core:token_obtain_pair')
        self.assertEqual(self.client.post(url, {'username': 'admin', 'password': CLAVE}).status_code, 200)
        self.assertEqual(self.client.post(url, {'username': "admin' OR '1'='1", 'password': 'x'}, format='json').status_code, 401)
        self.assertEqual(self.client.post(url, {'username': 'admin\x00', 'password': CLAVE}, format='json').status_code, 400)


class CuentasYDatosSensiblesTests(BaseOmega):

    def test_a01_administracion_no_controla_admin_general(self):
        """A01 | Escalada: Administración no puede tomar la cuenta de un Administrador General | Administración edita a un técnico y el Admin General edita a otro Admin | PATCH/PUT de Administración sobre Admin General o superusuario responde 403 sin cambios"""
        url = reverse('core:usuario_detail', kwargs={'id_usuario': self.u[ADMIN].pk})
        for cuerpo in ({'password': 'Nueva-Clave-1'}, {'estado_activo': False}, {'rol': self.roles[CON].pk}):
            self.assertEqual(self.como(ADM).patch(url, cuerpo, format='json').status_code, 403)
        self.u[ADMIN].refresh_from_db()
        self.assertTrue(self.u[ADMIN].check_password(CLAVE))
        root = Usuario.objects.create_superuser(username='root', rut='8888888-8', password=CLAVE)
        self.assertEqual(self.como(ADM).patch(reverse('core:usuario_detail', kwargs={'id_usuario': root.pk}), {'password': 'x'}).status_code, 403)
        ajeno = reverse('core:usuario_detail', kwargs={'id_usuario': self.u[TEC].pk})
        self.assertEqual(self.como(ADM).patch(ajeno, {'first_name': 'Juan'}).status_code, 200)
        self.assertEqual(self.como(ADMIN).patch(url, {'first_name': 'Root'}).status_code, 200)

    def test_a02_ninguna_respuesta_expone_hashes_ni_secretos(self):
        """A02 | Sin contraseñas, hashes ni SECRET_KEY en respuestas | Listados responden 200 con datos | No aparecen password, argon2, pbkdf2 ni la clave secreta"""
        from django.conf import settings
        self.como(ADMIN)
        for nombre in ('core:usuario_list_create', 'core:lookup_tecnicos', 'core:rol_list'):
            cuerpo = self.client.get(reverse(nombre)).content.decode()
            for prohibido in ('password', 'argon2', 'pbkdf2', settings.SECRET_KEY):
                self.assertNotIn(prohibido, cuerpo)

    def test_a02_lookup_de_tecnicos_minimiza_datos(self):
        """A02 | El selector de técnicos no filtra contacto ni RUT | Administración ve id, nombre y RUT | Nadie recibe email; Técnico, Bodega y Consulta no reciben RUT"""
        url = reverse('core:lookup_tecnicos')
        self.assertIn('rut', self.como(ADM).get(url).data[0])
        for rol in (TEC, BOD, CON):
            fila = self.como(rol).get(url).data[0]
            self.assertNotIn('rut', fila)
            self.assertNotIn('email', fila)

    def test_a07_password_se_guarda_con_hash(self):
        """A02 | Hash Argon2 al crear y al cambiar contraseña | La nueva clave permite el login | El texto plano nunca queda en la base"""
        self.como(ADMIN).post(reverse('core:usuario_list_create'), {
            'username': 'nuevo', 'password': 'Clave-Nueva-99', 'rut': '7777777-7', 'rol': self.roles[TEC].pk,
        })
        nuevo = Usuario.objects.get(username='nuevo')
        self.assertTrue(nuevo.password.startswith('argon2$'))
        self.como(ADMIN).patch(reverse('core:usuario_detail', kwargs={'id_usuario': nuevo.pk}), {'password': 'Otra-Clave-77'})
        nuevo.refresh_from_db()
        self.assertTrue(nuevo.password.startswith('argon2$') and nuevo.check_password('Otra-Clave-77'))

    def test_a05_secret_key_obligatoria_en_produccion(self):
        """A05 | En Render no se permite la clave por defecto | Con SECRET_KEY definida el proyecto carga | Con RENDER=true y sin SECRET_KEY lanza ImproperlyConfigured"""
        import os
        import runpy
        from unittest import mock
        from django.conf import settings
        ruta = str(settings.BASE_DIR / 'Omega' / 'settings.py')
        with mock.patch.dict(os.environ, {'RENDER': 'true', 'SECRET_KEY': 'k' * 40}):
            self.assertEqual(runpy.run_path(ruta)['SECRET_KEY'], 'k' * 40)
        with mock.patch.dict(os.environ, {'RENDER': 'true', 'SECRET_KEY': ''}):
            with self.assertRaises(ImproperlyConfigured):
                runpy.run_path(ruta)


class InyeccionTransversalTests(BaseOmega):

    def test_a03_caracteres_de_control_en_cuerpo(self):
        """A03 | Null Byte y caracteres de control en JSON, formulario y multipart | Saltos de línea y tabulaciones se aceptan | Control o Null Byte responden 400 y no crean registros"""
        url = reverse('obras:clientes_list_create')
        self.como(ADMIN)
        for i, formato in enumerate(('json', 'multipart')):
            res = self.client.post(url, {'rut': f'1-{i}', 'razon_social': 'Ana\x07', 'giro': 'G'}, format=formato)
            self.assertEqual(res.status_code, 400)
        res = self.client.post(url, 'rut=1-3&razon_social=a%00&giro=g', content_type='application/x-www-form-urlencoded')
        self.assertEqual(res.status_code, 400)
        res = self.client.post(url, {'rut': '1-9', 'razon_social': 'Línea\tuno', 'giro': 'a\nb'}, format='json')
        self.assertEqual(res.status_code, 201)

    def test_a03_caracteres_de_control_en_filtros(self):
        """A03 | Null Byte en query string (PostgreSQL daría 500) | Filtro normal responde 200 | %00 o %07 responden 400"""
        self.como(ADMIN)
        url = reverse('obras:solicitudes_list')
        self.assertEqual(self.client.get(url + '?search=ana').status_code, 200)
        for malo in ('?search=%00', '?estado=%07', '?search=a%00b'):
            self.assertEqual(self.client.get(url + malo).status_code, 400)

    def test_a03_sqli_en_filtros(self):
        """A03 | Payloads SQLi en todos los filtros | Devuelven vacío o 400 sin alterar tablas | Nunca 500 ni fuga de filas"""
        self.como(ADMIN)
        payload = "1' OR '1'='1'; DROP TABLE usuarios;--"
        total = Usuario.objects.count()
        res = self.client.get(reverse('obras:solicitudes_list'), {'search': payload, 'estado': payload})
        self.assertEqual((res.status_code, len(res.data)), (200, 0))
        for nombre, parametro in (('obras:contacto_cliente_list_create', 'id_cliente'),
                                  ('compras:contacto_proveedor_list_create', 'id_proveedor'),
                                  ('reportes:exportar_cardex_excel', 'id_articulo'),
                                  ('reportes:exportar_cardex_excel', 'fecha_inicio')):
            for valor in (payload, '²'):
                with self.subTest(ruta=nombre, valor=valor):
                    self.assertEqual(self.client.get(reverse(nombre), {parametro: valor}).status_code, 400)
        self.assertEqual(Usuario.objects.count(), total)

    def test_a09_log_de_auditoria_inmutable(self):
        """A08 | LogAuditoria es de solo inserción | Se puede crear un registro | save() sobre existente, delete() y rutas HTTP de logs fallan"""
        log = LogAuditoria.objects.create(usuario=self.u[ADMIN], tabla_afectada='x', tipo_operacion='INSERT')
        with self.assertRaises(ValueError):
            log.save()
        with self.assertRaises(ValueError):
            log.delete()
        self.como(ADMIN)
        for metodo in ('put', 'patch', 'delete'):
            for url in ('/api/core/logs/', f'/api/core/auditoria/{log.pk}/'):
                self.assertIn(getattr(self.client, metodo)(url).status_code, (403, 404, 405))

    def test_a09_auditoria_de_edicion_de_usuario(self):
        """A09 | Valor anterior y nuevo al editar cuentas | El cambio de nombre y clave queda registrado | La contraseña ni su hash aparecen en el log"""
        url = reverse('core:usuario_detail', kwargs={'id_usuario': self.u[CON].pk})
        self.como(ADMIN).patch(url, {'first_name': 'Nuevo', 'password': 'Clave-Nueva-55'})
        log = self.log('usuarios')
        self.assertEqual((log.valor_anterior['first_name'], log.valor_nuevo['first_name']), ('', 'Nuevo'))
        self.assertTrue(log.valor_nuevo['password_actualizada'])
        self.assertNotIn('argon2', str(log.valor_nuevo))
        self.assertNotIn('Clave-Nueva-55', str(log.valor_nuevo))
