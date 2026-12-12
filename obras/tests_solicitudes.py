"""Portal público: honeypot, consentimiento, throttle, deduplicación e inmutabilidad."""
from django.urls import reverse

from core.factories import ADM, BaseOmega
from obras.models import SolicitudServicio

VALIDA = {
    'nombre': 'Ana Pérez', 'empresa': 'Lácteos Sur', 'email': 'Ana@Correo.cl', 'telefono': '+56912345678',
    'comuna': 'Chillán', 'tipo_servicio': 'Visita técnica',
    'descripcion': 'La cámara de frío no alcanza la temperatura.', 'acepta_contacto': True, 'sitio_web': '',
}


class SolicitudPublicaTests(BaseOmega):

    def enviar(self, ip='10.0.0.1', **cambios):
        self.client.force_authenticate(user=None)
        return self.client.post(reverse('obras:solicitudes_publicas_create'), {**VALIDA, **cambios},
                                format='json', REMOTE_ADDR=ip)

    def test_a04_solicitud_valida_sin_jwt(self):
        """A04 | Registro anónimo de una solicitud | 201 con solo id y mensaje, email normalizado y estado Nueva | No devuelve datos personales ni crea clientes o presupuestos"""
        res = self.enviar(estado='Cerrada', nota_interna='inyectada', id_cliente=self.cliente.pk)
        self.assertEqual(res.status_code, 201)
        self.assertEqual(set(res.data), {'id', 'mensaje'})
        s = SolicitudServicio.objects.get(pk=res.data['id'])
        self.assertEqual((s.email, s.estado, s.nota_interna, s.id_cliente), ('ana@correo.cl', 'Nueva', '', None))

    def test_a05_honeypot_y_consentimiento(self):
        """A05 | Antispam y consentimiento obligatorio | Honeypot vacío y acepta_contacto=True pasan | sitio_web con texto o sin consentimiento responden 400"""
        self.assertIn('sitio_web', self.enviar(sitio_web='http://spam.example').data)
        self.assertIn('acepta_contacto', self.enviar(acepta_contacto=False).data)
        self.assertEqual(SolicitudServicio.objects.count(), 0)

    def test_a05_throttle_seis_por_hora_por_ip(self):
        """A05 | Límite de 6 solicitudes por hora e IP | Las 6 primeras responden 201 y otra IP sigue operando | La séptima responde 429"""
        for i in range(6):
            self.assertEqual(self.enviar(descripcion=f'Solicitud número {i} detallada').status_code, 201)
        self.assertEqual(self.enviar(descripcion='Una séptima solicitud distinta').status_code, 429)
        self.assertEqual(self.enviar(ip='10.0.0.2', descripcion='Desde otra dirección IP').status_code, 201)

    def test_a04_reintento_identico_no_duplica(self):
        """A04 | Deduplicación ante reintentos en 2 minutos | El reintento devuelve el mismo folio | No se crea una segunda fila"""
        self.assertEqual(self.enviar().data['id'], self.enviar().data['id'])
        self.assertEqual(SolicitudServicio.objects.count(), 1)

    def test_a03_validacion_de_campos(self):
        """A03 | Límites y formatos de cada campo | Datos dentro de rango se aceptan | Teléfono con letras, email inválido, textos cortos o largos, tipo desconocido y Null Byte responden 400"""
        casos = [
            {'telefono': '1234'}, {'telefono': '+56 9<script>'}, {'email': 'sin-arroba'}, {'nombre': '   '},
            {'nombre': 'x' * 121}, {'comuna': ' '}, {'descripcion': 'corta'}, {'descripcion': 'x' * 2001},
            {'tipo_servicio': 'Hackeo'}, {'nombre': 'Ana\x00'},
        ]
        for i, caso in enumerate(casos):
            with self.subTest(caso=caso):
                self.assertEqual(self.enviar(ip=f'10.1.0.{i}', **caso).status_code, 400)

    def test_a03_xss_almacenado_se_trata_como_dato(self):
        """A03 | Payload XSS y SQLi en texto libre | Se guarda literal y se entrega como application/json | El servidor no ejecuta ni interpreta el contenido"""
        xss = '<script>alert(1)</script><img src=x onerror=alert(2)>'
        folio = self.enviar(nombre=xss, descripcion=f"{xss} ' OR 1=1 --").data['id']
        res = self.como(ADM).get(reverse('obras:solicitudes_detail_update', kwargs={'pk': folio}))
        self.assertEqual(res['Content-Type'], 'application/json')
        self.assertEqual(res.data['nombre'], xss)

    def test_a08_datos_del_solicitante_inmutables(self):
        """A08 | PATCH solo permite estado y nota_interna | Cambio de estado queda auditado con valor anterior y nuevo | Cualquier campo original responde 400, PUT 405 y DELETE 405"""
        folio = self.enviar().data['id']
        url = reverse('obras:solicitudes_detail_update', kwargs={'pk': folio})
        for campo in ('nombre', 'email', 'telefono', 'descripcion', 'acepta_contacto', 'id_cliente'):
            self.assertEqual(self.como(ADM).patch(url, {campo: 'x'}, format='json').status_code, 400)
        self.assertEqual(self.client.put(url, {'estado': 'Cerrada'}).status_code, 405)
        self.assertEqual(self.client.delete(url).status_code, 405)
        self.assertEqual(self.client.patch(url, {'estado': 'Inventado'}).status_code, 400)
        self.assertEqual(self.client.patch(url, {'estado': 'Contactada', 'nota_interna': 'Llamada'}).status_code, 200)
        log = self.log('obras_solicitud_servicio')
        self.assertEqual((log.valor_anterior['estado'], log.valor_nuevo['estado']), ('Nueva', 'Contactada'))
