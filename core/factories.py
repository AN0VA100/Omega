"""Datos y utilidades compartidas por las suites de pruebas (no contiene tests)."""
import base64
import io
import uuid
from decimal import Decimal

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APITestCase

from core.models import LogAuditoria, Rol, Usuario
from logistica.models import Articulo, Cardex
from obras.models import (
    ClienteMandante, CuentaObra, DetallePresupuesto, HojaServicio, HorasTrabajadas, Obra, Presupuesto,
)

ADMIN, ADM, BOD, SUP, TEC, CON = 'admin', 'adm', 'bodega', 'supervisor', 'tecnico', 'consulta'
TODOS = (ADMIN, ADM, BOD, SUP, TEC, CON)
NOMBRE_ROL = {
    ADMIN: Rol.ADMIN_GENERAL, ADM: Rol.ADMINISTRACION, BOD: Rol.BODEGA,
    SUP: Rol.SUPERVISOR, TEC: Rol.TECNICO, CON: Rol.CONSULTA,
}
CLAVE = 'Clave-Segura-2026'


def imagen(formato='PNG', tamano=(8, 8)) -> bytes:
    buffer = io.BytesIO()
    Image.new('RGB', tamano, (10, 60, 110)).save(buffer, format=formato)
    return buffer.getvalue()


def archivo(nombre, contenido, mime='application/octet-stream'):
    return SimpleUploadedFile(nombre, contenido, content_type=mime)


FIRMA = 'data:image/png;base64,' + base64.b64encode(imagen()).decode()


def nuevo_uuid() -> str:
    return str(uuid.uuid4())


class BaseOmega(APITestCase):
    """Seis roles, dos técnicos y un escenario mínimo de obra lista para operar."""

    def setUp(self):
        super().setUp()
        cache.clear()  # reinicia el throttle entre pruebas
        self.roles = {k: Rol.objects.get_or_create(nombre_rol=v)[0] for k, v in NOMBRE_ROL.items()}
        self.u = {k: self.crear_usuario(k, k) for k in TODOS}
        self.tec2 = self.crear_usuario('tecnico_ajeno', TEC)

        self.cliente = ClienteMandante.objects.create(rut='76111111-1', razon_social='Frutícola Ñuble', giro='Agro')
        self.articulo = Articulo.objects.create(
            codigo_interno='GAS-1', nombre='Gas R404A', categoria='Gas', unidad_medida='Kg',
            stock_disponible=Decimal('10.00'), stock_minimo=Decimal('2.00'),
            ultimo_costo=4000, precio_lista_vigente=5000,
        )
        self.presupuesto = self.crear_presupuesto()
        self.obra = self.crear_obra(self.u[TEC])
        self.obra_ajena = self.crear_obra(self.tec2)

    def crear_usuario(self, username, rol, **extra):
        n = Usuario.objects.count()
        return Usuario.objects.create_user(
            username=username, rut=f'{10000000 + n}-{n % 10}', password=CLAVE, rol=self.roles[rol],
            email=f'{username}@fyag.test', **extra,
        )

    def crear_presupuesto(self, estado=Presupuesto.ESTADO_PENDIENTE, neto=100000, con_detalle=True):
        p = Presupuesto.objects.create(
            id_cliente=self.cliente, estado=estado, precio_venta_neto=neto,
            iva_estimado=neto * 19 // 100, monto_total=neto * 119 // 100,
        )
        if con_detalle:
            DetallePresupuesto.objects.create(
                presupuesto=p, tipo_item='MANO_OBRA', descripcion='Servicio', cantidad=1, costo_unitario_estimado=10000,
            )
        return p

    def crear_obra(self, tecnico, estado=Obra.ESTADO_PROCESO, presupuesto=None):
        return Obra.objects.create(
            id_presupuesto=presupuesto, id_cliente=self.cliente, id_tecnico=tecnico,
            tipo_servicio='Mantención', estado=estado,
        )

    def crear_cuenta(self, obra, monto=100000, vence=None):
        return CuentaObra.objects.create(obra=obra, monto_total=monto, fecha_vencimiento=vence)

    def completar_requisitos(self, obra, omitir=None):
        if omitir != 'hoja':
            HojaServicio.objects.create(id_obra=obra, estado_firma=True, firma_canvas_base64=FIRMA)
        if omitir != 'horas':
            HorasTrabajadas.objects.create(id_obra=obra, id_tecnico=self.u[TEC], cantidad_horas=2, costo_hora=15000)
        if omitir != 'egreso':
            Cardex.objects.create(
                id_articulo=self.articulo, id_usuario=self.u[BOD], id_obra=obra,
                tipo_movimiento='Egreso', cantidad=1, precio_unitario=5000,
            )

    def como(self, rol_o_usuario):
        usuario = self.u.get(rol_o_usuario, rol_o_usuario) if isinstance(rol_o_usuario, str) else rol_o_usuario
        self.client.force_authenticate(user=usuario)
        return self.client

    def log(self, tabla):
        return LogAuditoria.objects.filter(tabla_afectada=tabla).order_by('id_log').last()
