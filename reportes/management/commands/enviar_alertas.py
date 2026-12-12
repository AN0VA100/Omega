"""
Envía por correo el resumen de stock crítico, vencimientos y presupuestos pendientes.
Programar una vez al día: python manage.py enviar_alertas
"""
from django.core.mail import send_mail
from django.core.management.base import BaseCommand
from django.db.models import F

from core.models import Rol, Usuario
from logistica.models import Articulo
from obras.models import Presupuesto
from obras.services import obtener_alertas_financieras_globales


def _destinatarios(*roles):
    return list(Usuario.objects.filter(estado_activo=True, rol__nombre_rol__in=roles)
                .exclude(email='').values_list('email', flat=True))


class Command(BaseCommand):
    help = 'Envía las alertas de stock mínimo, vencimientos y presupuestos pendientes.'

    def handle(self, *args, **options):
        stock = [
            f'- {a.codigo_interno} {a.nombre}: {a.stock_disponible} (mínimo {a.stock_minimo})'
            for a in Articulo.objects.filter(stock_disponible__lte=F('stock_minimo')).order_by('codigo_interno')
        ]
        alertas = obtener_alertas_financieras_globales()
        finanzas = [
            f"- Por cobrar: {c['cliente_razon_social']} ${c['saldo_pendiente']} vence {c['fecha_vencimiento']}"
            for c in alertas['cuentas_por_cobrar_alerta']
        ] + [
            f"- Por pagar: {c['proveedor_razon_social']} folio {c['folio']} ${c['saldo_pendiente']} vence {c['fecha_vencimiento']}"
            for c in alertas['cuentas_por_pagar_alerta']
        ]
        finanzas += [
            f'- Presupuesto #{p.pk} de {p.id_cliente.razon_social} pendiente de aprobación'
            for p in Presupuesto.objects.filter(estado=Presupuesto.ESTADO_PENDIENTE).select_related('id_cliente')
        ]

        enviados = 0
        for asunto, lineas, roles in (
            ('Omega: stock crítico', stock, (Rol.BODEGA, Rol.ADMIN_GENERAL)),
            ('Omega: vencimientos y presupuestos', finanzas, (Rol.ADMINISTRACION, Rol.ADMIN_GENERAL)),
        ):
            correos = _destinatarios(*roles)
            if lineas and correos:
                # Un correo por persona: no expone la lista de destinatarios.
                for correo in correos:
                    enviados += send_mail(asunto, '\n'.join(lineas), None, [correo])
        self.stdout.write(f'Correos enviados: {enviados}')
