"""
Lógica transaccional de inventario. Todas las funciones que escriben requieren una transacción.
"""
from decimal import Decimal

from django.db.models import Sum
from rest_framework.exceptions import ValidationError

from core.models import LogAuditoria
from obras.models import Presupuesto
from obras.services import ESTADOS_OBRA_CERRADA, reserva_pendiente
from .models import Cardex

MAX_STOCK = Decimal('99999999.99')
CERO = Decimal('0.00')
TIPOS_SALIDA = (Cardex.TIPO_EGRESO, Cardex.TIPO_MERMA, Cardex.TIPO_USO_INTERNO)


def _suma(queryset) -> Decimal:
    return queryset.aggregate(total=Sum('cantidad'))['total'] or CERO


def saldo_movimiento(movimiento: Cardex) -> Decimal:
    """Cantidad de un movimiento que aún no ha sido reversada ni devuelta."""
    saldo = movimiento.cantidad - _suma(movimiento.reversas.filter(tipo_movimiento=Cardex.TIPO_REVERSA))
    if movimiento.tipo_movimiento == Cardex.TIPO_EGRESO:
        devoluciones = movimiento.reversas.filter(tipo_movimiento=Cardex.TIPO_DEVOLUCION)
        devuelto = _suma(devoluciones) - _suma(Cardex.objects.filter(
            tipo_movimiento=Cardex.TIPO_REVERSA, id_movimiento_original__in=devoluciones,
        ))
        saldo -= devuelto
    return saldo


def validar_devolucion(original: Cardex, id_articulo: int, cantidad: Decimal) -> None:
    if original.tipo_movimiento != Cardex.TIPO_EGRESO:
        raise ValidationError({"id_movimiento_original": "Solo se puede devolver contra un Egreso."})
    if original.id_articulo_id != id_articulo:
        raise ValidationError({"id_articulo": "El artículo no coincide con el del egreso original."})
    disponible = saldo_movimiento(original)
    if cantidad > disponible:
        raise ValidationError({"cantidad": f"Solo quedan {disponible} por devolver de ese egreso."})


def presupuesto_con_reserva(obra):
    presupuesto = obra.id_presupuesto if obra and obra.estado not in ESTADOS_OBRA_CERRADA else None
    if presupuesto and presupuesto.estado != Presupuesto.ESTADO_APROBADO:
        return None
    return presupuesto


def aplicar_reserva_y_guardar(articulo, obra, crear):
    """Ejecuta `crear()`, ajusta el stock comprometido de la obra y guarda el artículo bloqueado."""
    if articulo.stock_disponible > MAX_STOCK:
        raise ValidationError({"cantidad": "El stock resultante excede el máximo permitido."})
    presupuesto = presupuesto_con_reserva(obra)
    antes = reserva_pendiente(presupuesto.pk, articulo.pk) if presupuesto else None
    movimiento = crear()
    if presupuesto:
        ajuste = reserva_pendiente(presupuesto.pk, articulo.pk) - antes
        articulo.stock_comprometido = max(articulo.stock_comprometido + ajuste, CERO)
    articulo.save()
    return movimiento


def auditar_movimiento(usuario, movimiento, articulo, **extra):
    LogAuditoria.objects.create(
        usuario=usuario,
        tabla_afectada='logistica_cardex',
        tipo_operacion=(LogAuditoria.OP_REVERSA if movimiento.tipo_movimiento == Cardex.TIPO_REVERSA
                        else LogAuditoria.OP_INSERT),
        valor_anterior=None,
        valor_nuevo={
            'id_movimiento_original': movimiento.id_movimiento_original_id,
            'motivo_reversa': movimiento.motivo_reversa,
            'motivo': movimiento.motivo,
            'area': movimiento.area,
            'responsable': movimiento.responsable,
            'id_movimiento': movimiento.id,
            'id_articulo': articulo.id,
            'id_obra': movimiento.id_obra_id,
            'tipo_movimiento': movimiento.tipo_movimiento,
            'cantidad': float(movimiento.cantidad),
            'stock_resultante': float(articulo.stock_disponible),
            **extra,
        },
    )
