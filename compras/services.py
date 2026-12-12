"""
Servicios transaccionales para Cuentas por Pagar y Pagos de Compras.
"""
from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from core.models import LogAuditoria
from .models import DocumentoCompra, PagoCompra


from decimal import ROUND_HALF_UP, Decimal


def calcular_precio_lista(costo_neto: int, margen_porcentaje: Decimal) -> int:
    """Precio de lista CLP = costo neto unitario más margen, con redondeo comercial."""
    precio = Decimal(costo_neto) * (Decimal('100') + Decimal(margen_porcentaje)) / Decimal('100')
    return int(precio.quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def calcular_costo_neto_cascada(costo_base: int,descuento_1: Decimal = Decimal('0.0000'),descuento_2: Decimal = Decimal('0.0000'),descuento_3: Decimal = Decimal('0.0000')) -> int:
    """Calcula el costo neto aplicando descuentos sucesivos multiplicativos."""
    d1 = descuento_1 or Decimal('0.0000')
    d2 = descuento_2 or Decimal('0.0000')
    d3 = descuento_3 or Decimal('0.0000')
    factor = (Decimal('1') - d1) * (Decimal('1') - d2) * (Decimal('1') - d3)
    return int(round(Decimal(costo_base) * factor))


def obtener_resumen_cuenta_documento(documento: DocumentoCompra) -> dict:
    """Calcula total pagado, saldo pendiente y estado de vencimiento de un documento."""
    total_pagado = documento.pagos.filter(
        estado=PagoCompra.ESTADO_ACTIVO
    ).aggregate(total=Coalesce(Sum('monto'), 0))['total']

    saldo_pendiente = max(documento.total_final - total_pagado, 0)
    esta_vencido = bool(
        documento.fecha_vencimiento
        and documento.fecha_vencimiento < timezone.localdate()
        and saldo_pendiente > 0
    )

    return {
        'total_pagado': total_pagado,
        'saldo_pendiente': saldo_pendiente,
        'esta_vencido': esta_vencido,
    }


def sincronizar_estado_pago_documento(documento: DocumentoCompra) -> dict:
    """Recalcula y persiste estado_pago en DocumentoCompra."""
    resumen = obtener_resumen_cuenta_documento(documento)
    pagado = resumen['total_pagado']

    if pagado <= 0:
        nuevo_estado = DocumentoCompra.ESTADO_PENDIENTE
    elif pagado < documento.total_final:
        nuevo_estado = DocumentoCompra.ESTADO_ABONADA
    else:
        nuevo_estado = DocumentoCompra.ESTADO_PAGADA

    if documento.estado_pago != nuevo_estado:
        documento.estado_pago = nuevo_estado
        documento.save(update_fields=['estado_pago'])

    resumen['estado_pago'] = documento.estado_pago
    return resumen


@transaction.atomic
def registrar_pago_documento(documento_id: int, validated_data: dict, usuario) -> tuple[PagoCompra, dict]:
    """Registra un abono o pago total con bloqueo pesimista y trazabilidad en LogAuditoria."""
    documento = get_object_or_404(
        DocumentoCompra.objects.select_for_update(),
        pk=documento_id,
    )

    resumen_previo = obtener_resumen_cuenta_documento(documento)
    saldo_actual = resumen_previo['saldo_pendiente']
    monto = validated_data['monto']
    tipo_pago = validated_data['tipo_pago']

    if saldo_actual <= 0:
        raise ValidationError("Este documento ya se encuentra pagado en su totalidad.")

    if monto > saldo_actual:
        raise ValidationError({
            "monto": f"El monto ingresado (${monto}) excede el saldo pendiente (${saldo_actual})."
        })

    if tipo_pago == PagoCompra.TIPO_PAGO_TOTAL and monto != saldo_actual:
        raise ValidationError({
            "monto": f"Para registrar un Pago Total debe ingresar el saldo pendiente exacto: ${saldo_actual}."
        })

    pago = PagoCompra.objects.create(
        documento=documento,
        registrado_por=usuario,
        **validated_data,
    )

    resumen_nuevo = sincronizar_estado_pago_documento(documento)

    LogAuditoria.objects.create(
        usuario=usuario,
        tabla_afectada='compras_pago',
        tipo_operacion=LogAuditoria.OP_INSERT,
        valor_anterior=None,
        valor_nuevo={
            'id_pago': pago.id,
            'id_documento': documento.id,
            'folio': documento.folio,
            'tipo_pago': pago.tipo_pago,
            'monto': pago.monto,
            'medio_pago': pago.medio_pago,
            'saldo_pendiente_resultante': resumen_nuevo['saldo_pendiente'],
        },
    )

    return pago, resumen_nuevo


@transaction.atomic
def anular_pago_documento(pago_id: int, motivo_anulacion: str, usuario) -> dict:
    """Anula lógicamente un pago sin borrado físico y recalcula el saldo del documento."""
    pago = get_object_or_404(PagoCompra.objects.select_for_update(), pk=pago_id)
    documento = get_object_or_404(DocumentoCompra.objects.select_for_update(), pk=pago.documento_id)

    if pago.estado == PagoCompra.ESTADO_ANULADO:
        raise ValidationError({"estado": "Este pago ya se encuentra anulado."})

    valor_anterior = {'id_pago': pago.id, 'monto': pago.monto, 'estado': pago.estado}

    pago.estado = PagoCompra.ESTADO_ANULADO
    pago.motivo_anulacion = motivo_anulacion
    pago.save(update_fields=['estado', 'motivo_anulacion'])

    resumen_nuevo = sincronizar_estado_pago_documento(documento)

    LogAuditoria.objects.create(
        usuario=usuario,
        tabla_afectada='compras_pago',
        tipo_operacion=LogAuditoria.OP_UPDATE,
        valor_anterior=valor_anterior,
        valor_nuevo={
            'id_pago': pago.id,
            'estado': pago.estado,
            'motivo_anulacion': pago.motivo_anulacion,
            'saldo_pendiente_resultante': resumen_nuevo['saldo_pendiente'],
        },
    )

    return resumen_nuevo