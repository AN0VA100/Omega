"""
Servicios de lógica de negocio, rentabilidad y transacciones atómicas para el módulo Obras.
"""
from datetime import timedelta
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from compras.models import DocumentoCompra, PagoCompra
from core.models import LogAuditoria, Rol
from logistica.models import Articulo, Cardex
from .models import (
    CuentaObra,
    DetallePresupuesto,
    GastoObra,
    Obra,
    PagoObra,
    Presupuesto,
    SolicitudServicio,
)

Usuario = get_user_model()
IVA_CHILE = Decimal('0.19')


ESTADOS_OBRA_CERRADA = (Obra.ESTADO_FINALIZADA, Obra.ESTADO_CANCELADA)


def es_tecnico(usuario) -> bool:
    return bool(not usuario.is_superuser and usuario.rol and usuario.rol.nombre_rol == Rol.TECNICO)


def bloquear_obra_operable(obra_id: int, usuario) -> Obra:
    """Bloquea la obra y exige que esté abierta y, para un Técnico, asignada a él. Requiere transacción."""
    obra = Obra.objects.select_for_update().get(pk=obra_id)
    if es_tecnico(usuario) and obra.id_tecnico_id != usuario.pk:
        raise PermissionDenied("Solo puede registrar operaciones en obras asignadas a su usuario.")
    if obra.estado in ESTADOS_OBRA_CERRADA:
        raise ValidationError({"id_obra": f"La obra está en estado '{obra.estado}' y no admite nuevos registros."})
    return obra


def signo_consumo(mov: Cardex) -> int:
    """+1 si el movimiento consume material de la obra, -1 si lo repone, 0 si no le afecta."""
    if mov.tipo_movimiento == Cardex.TIPO_EGRESO:
        return 1
    if mov.tipo_movimiento == Cardex.TIPO_DEVOLUCION:
        return -1
    if mov.tipo_movimiento == Cardex.TIPO_REVERSA and mov.id_movimiento_original:
        return {Cardex.TIPO_EGRESO: -1, Cardex.TIPO_DEVOLUCION: 1}.get(mov.id_movimiento_original.tipo_movimiento, 0)
    return 0


def reserva_pendiente(presupuesto_id: int, articulo_id: int) -> Decimal:
    """Cantidad cotizada de un artículo que aún no ha sido consumida por las obras del presupuesto."""
    reservado = DetallePresupuesto.objects.filter(
        presupuesto_id=presupuesto_id, articulo_id=articulo_id, tipo_item=DetallePresupuesto.TIPO_MATERIAL,
    ).aggregate(total=Sum('cantidad'))['total'] or Decimal('0.00')
    movimientos = Cardex.objects.filter(
        Q(id_obra__id_presupuesto_id=presupuesto_id)
        | Q(tipo_movimiento=Cardex.TIPO_REVERSA, id_movimiento_original__id_obra__id_presupuesto_id=presupuesto_id),
        id_articulo_id=articulo_id,
    ).select_related('id_movimiento_original')
    consumido = sum((m.cantidad * signo_consumo(m) for m in movimientos), Decimal('0.00'))
    return max(reservado - max(consumido, Decimal('0.00')), Decimal('0.00'))


def ajustar_reserva_por_cambio_estado(obra: Obra, estado_anterior: str) -> None:
    """Libera la reserva pendiente al cerrar la obra y la repone si se reabre. Requiere transacción."""
    cerrada = obra.estado in ESTADOS_OBRA_CERRADA
    presupuesto = obra.id_presupuesto
    if cerrada == (estado_anterior in ESTADOS_OBRA_CERRADA):
        return
    if not presupuesto or presupuesto.estado != Presupuesto.ESTADO_APROBADO:
        return
    # Si otra obra abierta comparte el presupuesto, la reserva sigue vigente.
    if Obra.objects.filter(id_presupuesto=presupuesto).exclude(pk=obra.pk).exclude(estado__in=ESTADOS_OBRA_CERRADA).exists():
        return

    articulo_ids = presupuesto.detalles.filter(
        tipo_item=DetallePresupuesto.TIPO_MATERIAL, articulo__isnull=False,
    ).values_list('articulo_id', flat=True)
    for articulo in Articulo.objects.select_for_update().filter(pk__in=list(articulo_ids)).order_by('pk'):
        pendiente = reserva_pendiente(presupuesto.pk, articulo.pk)
        ajuste = -pendiente if cerrada else pendiente
        articulo.stock_comprometido = max(articulo.stock_comprometido + ajuste, Decimal('0.00'))
        articulo.save(update_fields=['stock_comprometido'])


def calcular_subtotal_detalle(detalle: DetallePresupuesto) -> int:
    """Calcula el costo neto redondeado a CLP de una línea de presupuesto."""
    return int(round(detalle.cantidad * Decimal(detalle.costo_unitario_estimado)))


def recalcular_totales_presupuesto(presupuesto: Presupuesto, persistir: bool = True) -> Presupuesto:
    """Actualiza costo_teorico_total, iva_estimado y monto_total bruto desde los detalles."""
    presupuesto.costo_teorico_total = sum(calcular_subtotal_detalle(d) for d in presupuesto.detalles.all())
    presupuesto.iva_estimado = int(round(Decimal(presupuesto.precio_venta_neto) * IVA_CHILE))
    presupuesto.monto_total = presupuesto.precio_venta_neto + presupuesto.iva_estimado

    if persistir and presupuesto.pk:
        presupuesto.save(update_fields=['costo_teorico_total', 'iva_estimado', 'monto_total'])

    return presupuesto


def calcular_analisis_teorico_presupuesto(presupuesto: Presupuesto) -> dict:
    """Evalúa rentabilidad teórica neta, semáforo de margen y precio neto sugerido."""
    costo_teorico = sum(calcular_subtotal_detalle(d) for d in presupuesto.detalles.all())
    utilidad_teorica = presupuesto.precio_venta_neto - costo_teorico

    if presupuesto.precio_venta_neto > 0:
        margen_real = round((Decimal(utilidad_teorica) / Decimal(presupuesto.precio_venta_neto)) * Decimal('100'), 2)
    elif costo_teorico > 0:
        margen_real = Decimal('-100.00')
    else:
        margen_real = Decimal('0.00')

    if margen_real < Decimal('15.00'):
        nivel_alerta = 'ROJO'
    elif margen_real < Decimal('25.00'):
        nivel_alerta = 'AMARILLO'
    else:
        nivel_alerta = 'VERDE'

    factor_imprevistos = Decimal('1') + (presupuesto.factor_imprevistos_porcentaje / Decimal('100'))
    denominador_margen = Decimal('1') - (presupuesto.margen_objetivo_porcentaje / Decimal('100'))

    if denominador_margen > Decimal('0'):
        precio_neto_sugerido = int(round((Decimal(costo_teorico) * factor_imprevistos) / denominador_margen))
    else:
        precio_neto_sugerido = 0

    iva_sugerido = int(round(Decimal(precio_neto_sugerido) * IVA_CHILE))
    precio_bruto_sugerido = precio_neto_sugerido + iva_sugerido

    return {
        'costo_teorico_total': costo_teorico,
        'precio_venta_neto': presupuesto.precio_venta_neto,
        'iva_estimado': presupuesto.iva_estimado,
        'monto_total_bruto': presupuesto.monto_total,
        'utilidad_teorica_neta': utilidad_teorica,
        'margen_real_porcentaje': float(margen_real),
        'nivel_alerta': nivel_alerta,
        'sugerencia': {
            'margen_objetivo_porcentaje': float(presupuesto.margen_objetivo_porcentaje),
            'factor_imprevistos_porcentaje': float(presupuesto.factor_imprevistos_porcentaje),
            'precio_neto_sugerido': precio_neto_sugerido,
            'iva_sugerido': iva_sugerido,
            'precio_bruto_sugerido': precio_bruto_sugerido,
        },
    }


@transaction.atomic
def calcular_sugerencia_precio_presupuesto(presupuesto_id: int, margen_objetivo: Decimal | None = None, imprevistos: Decimal | None = None, aplicar: bool = False, usuario=None) -> dict:
    """Calcula y opcionalmente aplica el precio sugerido en el presupuesto."""
    queryset = Presupuesto.objects.prefetch_related('detalles')
    if aplicar:
        queryset = queryset.select_for_update()
    presupuesto = get_object_or_404(queryset, pk=presupuesto_id)
    precio_anterior = presupuesto.precio_venta_neto

    if margen_objetivo is not None:
        if margen_objetivo < Decimal('0.00') or margen_objetivo >= Decimal('95.00'):
            raise ValidationError({"margen_objetivo": "El margen objetivo debe estar entre 0% y 94.99%."})
        presupuesto.margen_objetivo_porcentaje = margen_objetivo

    if imprevistos is not None:
        if imprevistos < Decimal('0.00') or imprevistos > Decimal('100.00'):
            raise ValidationError({"imprevistos": "El factor de imprevistos debe estar entre 0% y 100%."})
        presupuesto.factor_imprevistos_porcentaje = imprevistos

    recalcular_totales_presupuesto(presupuesto, persistir=False)
    analisis = calcular_analisis_teorico_presupuesto(presupuesto)

    if aplicar:
        if presupuesto.estado == Presupuesto.ESTADO_APROBADO:
            raise ValidationError({"estado": "No se puede modificar el precio de un presupuesto ya aprobado."})
        if analisis['sugerencia']['precio_neto_sugerido'] > 1_800_000_000:
            raise ValidationError({"precio_venta_neto": "El precio sugerido excede el máximo permitido."})
        presupuesto.precio_venta_neto = analisis['sugerencia']['precio_neto_sugerido']
        recalcular_totales_presupuesto(presupuesto, persistir=False)
        presupuesto.save(update_fields=['margen_objetivo_porcentaje', 'factor_imprevistos_porcentaje', 'costo_teorico_total', 'precio_venta_neto', 'iva_estimado', 'monto_total'])
        analisis = calcular_analisis_teorico_presupuesto(presupuesto)
        LogAuditoria.objects.create(
            usuario=usuario,
            tabla_afectada='obras_presupuesto',
            tipo_operacion=LogAuditoria.OP_UPDATE,
            valor_anterior={'id_presupuesto': presupuesto.id, 'precio_venta_neto': precio_anterior},
            valor_nuevo={'id_presupuesto': presupuesto.id, 'precio_venta_neto': presupuesto.precio_venta_neto},
        )

    return analisis


@transaction.atomic
def aprobar_presupuesto_y_generar_obra(presupuesto_id: int, tecnico_id: int | None, tipo_servicio: str, fecha_vencimiento_cuenta, usuario) -> dict:
    """Convierte atómicamente un presupuesto pendiente en Obra, CuentaObra y reserva stock."""
    presupuesto = get_object_or_404(Presupuesto.objects.select_for_update(), pk=presupuesto_id)

    if presupuesto.estado == Presupuesto.ESTADO_APROBADO:
        raise ValidationError({"estado": "Este presupuesto ya fue aprobado anteriormente."})

    if presupuesto.estado == Presupuesto.ESTADO_RECHAZADO:
        raise ValidationError({"estado": "No es posible aprobar un presupuesto rechazado."})

    if not tipo_servicio or not tipo_servicio.strip():
        raise ValidationError({"tipo_servicio": "Debe especificar el tipo de servicio de la obra."})

    detalles = list(presupuesto.detalles.select_related('articulo').all())
    if not detalles:
        raise ValidationError({"detalles": "El presupuesto no contiene ítems cotizados para convertir en obra."})

    recalcular_totales_presupuesto(presupuesto, persistir=False)

    if presupuesto.precio_venta_neto <= 0 or presupuesto.monto_total <= 0:
        raise ValidationError({"precio_venta_neto": "El presupuesto debe tener un precio de venta neto mayor a $0 CLP."})

    tecnico = None
    if tecnico_id is not None:
        try:
            tecnico = Usuario.objects.get(pk=tecnico_id)
        except Usuario.DoesNotExist:
            raise ValidationError({"tecnico_id": f"El técnico ID {tecnico_id} no existe."})
        if not tecnico.is_active:
            raise ValidationError({"tecnico_id": "El técnico seleccionado se encuentra inactivo."})
        if not tecnico.rol or tecnico.rol.nombre_rol != Rol.TECNICO:
            raise ValidationError({"tecnico_id": "El usuario seleccionado no tiene perfil Técnico."})

    estado_anterior = presupuesto.estado
    presupuesto.estado = Presupuesto.ESTADO_APROBADO
    presupuesto.save(update_fields=['estado', 'costo_teorico_total', 'iva_estimado', 'monto_total'])

    obra = Obra.objects.create(
        id_presupuesto=presupuesto,
        id_cliente=presupuesto.id_cliente,
        id_tecnico=tecnico,
        tipo_servicio=tipo_servicio.strip(),
        estado=Obra.ESTADO_PROCESO,
        costo_hora_tecnico=presupuesto.costo_hora_tecnico,
    )

    cuenta = CuentaObra.objects.create(
        obra=obra,
        monto_total=presupuesto.monto_total,
        fecha_vencimiento=fecha_vencimiento_cuenta,
        estado=CuentaObra.ESTADO_PENDIENTE,
    )

    materiales_reservados = []
    for item in sorted(detalles, key=lambda d: d.articulo_id or 0):
        if item.tipo_item == DetallePresupuesto.TIPO_MATERIAL and item.articulo_id:
            articulo = Articulo.objects.select_for_update().get(pk=item.articulo_id)
            comprometido_actual = articulo.stock_comprometido or Decimal('0.00')
            articulo.stock_comprometido = comprometido_actual + item.cantidad
            articulo.save(update_fields=['stock_comprometido'])

            materiales_reservados.append({
                'articulo_id': articulo.id,
                'nombre': articulo.nombre,
                'cantidad_reservada': float(item.cantidad),
                'stock_comprometido_total': float(articulo.stock_comprometido),
                'requiere_compra': (articulo.stock_disponible or Decimal('0.00')) < articulo.stock_comprometido,
            })

    LogAuditoria.objects.create(
        usuario=usuario,
        tabla_afectada='obras_presupuesto_obra',
        tipo_operacion=LogAuditoria.OP_UPDATE,
        valor_anterior={'id_presupuesto': presupuesto.id, 'estado': estado_anterior},
        valor_nuevo={
            'id_presupuesto': presupuesto.id,
            'estado': presupuesto.estado,
            'id_obra_generada': obra.id,
            'id_cuenta_obra': cuenta.id,
            'monto_total_bruto': cuenta.monto_total,
            'fecha_vencimiento': str(fecha_vencimiento_cuenta) if fecha_vencimiento_cuenta else None,
            'materiales_reservados': materiales_reservados,
        },
    )

    return {
        'presupuesto_id': presupuesto.id,
        'estado_presupuesto': presupuesto.estado,
        'obra_id': obra.id,
        'cuenta_obra_id': cuenta.id,
        'monto_a_cobrar_bruto': cuenta.monto_total,
        'materiales_reservados': materiales_reservados,
    }


@transaction.atomic
def registrar_gasto_obra(obra_id: int, validated_data: dict, usuario) -> GastoObra:
    """Registra una rendición de gasto operacional en estado PENDIENTE y audita el evento."""
    obra = get_object_or_404(Obra.objects.select_for_update(), pk=obra_id)

    if es_tecnico(usuario) and obra.id_tecnico_id != usuario.pk:
        raise PermissionDenied("Solo puede rendir gastos en obras asignadas a su usuario.")

    # Administración puede rendir documentos rezagados de una obra Finalizada; el Técnico no.
    if obra.estado == Obra.ESTADO_CANCELADA or (es_tecnico(usuario) and obra.estado == Obra.ESTADO_FINALIZADA):
        raise ValidationError({"obra": f"La obra está en estado '{obra.estado}' y no admite rendiciones."})

    gasto = GastoObra.objects.create(
        obra=obra,
        estado_aprobacion=GastoObra.ESTADO_PENDIENTE,
        registrado_por=usuario,
        **validated_data,
    )

    LogAuditoria.objects.create(
        usuario=usuario,
        tabla_afectada='obras_gasto',
        tipo_operacion=LogAuditoria.OP_INSERT,
        valor_anterior=None,
        valor_nuevo={
            'id_gasto': gasto.id,
            'id_obra': obra.id,
            'categoria': gasto.categoria,
            'descripcion': gasto.descripcion,
            'monto': gasto.monto,
            'estado_aprobacion': gasto.estado_aprobacion,
        },
    )

    return gasto


@transaction.atomic
def validar_gasto_obra(gasto_id: int, nuevo_estado: str, usuario) -> GastoObra:
    """Aprueba o rechaza un gasto operacional rendido y registra auditoría."""
    gasto = get_object_or_404(GastoObra.objects.select_for_update(), pk=gasto_id)

    if gasto.estado_aprobacion != GastoObra.ESTADO_PENDIENTE:
        raise ValidationError({"estado_aprobacion": f"Este gasto ya fue procesado ({gasto.estado_aprobacion})."})

    estado_anterior = gasto.estado_aprobacion
    gasto.estado_aprobacion = nuevo_estado
    gasto.aprobado_por = usuario
    gasto.save(update_fields=['estado_aprobacion', 'aprobado_por'])

    LogAuditoria.objects.create(
        usuario=usuario,
        tabla_afectada='obras_gasto',
        tipo_operacion=LogAuditoria.OP_UPDATE,
        valor_anterior={'id_gasto': gasto.id, 'estado_aprobacion': estado_anterior},
        valor_nuevo={
            'id_gasto': gasto.id,
            'id_obra': gasto.obra_id,
            'monto': gasto.monto,
            'estado_aprobacion': gasto.estado_aprobacion,
        },
    )

    return gasto


def obtener_resumen_cuenta_obra(cuenta: CuentaObra) -> dict:
    """Calcula total abonado, saldo pendiente y estado de vencimiento de una CuentaObra."""
    total_abonado = cuenta.pagos.filter(estado=PagoObra.ESTADO_ACTIVO).aggregate(total=Coalesce(Sum('monto'), 0))['total']
    saldo_pendiente = max(cuenta.monto_total - total_abonado, 0)
    esta_vencida = bool(cuenta.fecha_vencimiento and cuenta.fecha_vencimiento < timezone.localdate() and saldo_pendiente > 0)

    return {
        'total_abonado': total_abonado,
        'saldo_pendiente': saldo_pendiente,
        'esta_vencida': esta_vencida,
    }


def sincronizar_estado_cuenta_obra(cuenta: CuentaObra) -> dict:
    """Recalcula y persiste el estado de cobranza de CuentaObra."""
    resumen = obtener_resumen_cuenta_obra(cuenta)
    abonado = resumen['total_abonado']

    if abonado <= 0:
        nuevo_estado = CuentaObra.ESTADO_PENDIENTE
    elif abonado < cuenta.monto_total:
        nuevo_estado = CuentaObra.ESTADO_ABONADA
    else:
        nuevo_estado = CuentaObra.ESTADO_PAGADA

    if cuenta.estado != nuevo_estado:
        cuenta.estado = nuevo_estado
        cuenta.save(update_fields=['estado'])

    resumen['estado'] = cuenta.estado
    return resumen


@transaction.atomic
def registrar_pago_obra(obra_id: int, validated_data: dict, usuario) -> tuple[PagoObra, dict]:
    """Registra un abono o pago total de cliente con bloqueo pesimista y trazabilidad."""
    cuenta = get_object_or_404(CuentaObra.objects.select_for_update(), obra_id=obra_id)

    resumen_previo = obtener_resumen_cuenta_obra(cuenta)
    saldo_actual = resumen_previo['saldo_pendiente']
    monto = validated_data['monto']
    tipo_pago = validated_data['tipo_pago']

    if saldo_actual <= 0:
        raise ValidationError("La cuenta de esta obra ya se encuentra pagada en su totalidad.")

    if monto > saldo_actual:
        raise ValidationError({"monto": f"El monto ingresado (${monto}) excede el saldo pendiente (${saldo_actual})."})

    if tipo_pago == PagoObra.TIPO_PAGO_TOTAL and monto != saldo_actual:
        raise ValidationError({"monto": f"Para registrar un Pago Total debe ingresar el saldo pendiente exacto: ${saldo_actual}."})

    pago = PagoObra.objects.create(cuenta=cuenta, registrado_por=usuario, **validated_data)
    resumen_nuevo = sincronizar_estado_cuenta_obra(cuenta)

    LogAuditoria.objects.create(
        usuario=usuario,
        tabla_afectada='obras_pago',
        tipo_operacion=LogAuditoria.OP_INSERT,
        valor_anterior=None,
        valor_nuevo={
            'id_pago': pago.id,
            'id_cuenta': cuenta.id,
            'id_obra': obra_id,
            'tipo_pago': pago.tipo_pago,
            'monto': pago.monto,
            'medio_pago': pago.medio_pago,
            'saldo_pendiente_resultante': resumen_nuevo['saldo_pendiente'],
        },
    )

    return pago, resumen_nuevo


@transaction.atomic
def anular_pago_obra(pago_id: int, motivo_anulacion: str, usuario) -> dict:
    """Anula lógicamente un pago de cliente sin borrado físico y recalcula el saldo."""
    pago = get_object_or_404(PagoObra.objects.select_for_update(), pk=pago_id)
    cuenta = get_object_or_404(CuentaObra.objects.select_for_update(), pk=pago.cuenta_id)

    if pago.estado == PagoObra.ESTADO_ANULADO:
        raise ValidationError({"estado": "Este pago ya se encuentra anulado."})

    valor_anterior = {'id_pago': pago.id, 'monto': pago.monto, 'estado': pago.estado}

    pago.estado = PagoObra.ESTADO_ANULADO
    pago.motivo_anulacion = motivo_anulacion
    pago.save(update_fields=['estado', 'motivo_anulacion'])

    resumen_nuevo = sincronizar_estado_cuenta_obra(cuenta)

    LogAuditoria.objects.create(
        usuario=usuario,
        tabla_afectada='obras_pago',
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


def calcular_rentabilidad_y_finanzas_obra(obra: Obra) -> dict:
    """
    Motor consolidado de rentabilidad neta real, desviación presupuestaria por partida,
    alerta preventiva de sobrecosto (burn-rate), liquidez de caja y estado de cobranza.
    """
    presupuesto = obra.id_presupuesto
    ingreso_neto = presupuesto.precio_venta_neto if presupuesto else 0

    # 1. Costo Real Materiales (Egresos - Devoluciones - Reversas en Cardex)
    movimientos_cardex = Cardex.objects.filter(
        Q(id_obra=obra.id)
        | Q(tipo_movimiento=Cardex.TIPO_REVERSA, id_movimiento_original__id_obra=obra.id)
    ).select_related('id_movimiento_original')

    costo_materiales_real = max(sum(
        signo_consumo(mov) * int(round(mov.cantidad * Decimal(mov.precio_unitario)))
        for mov in movimientos_cardex
    ), 0)

    # 2. Costo Real Mano de Obra
    costo_mano_obra_real = sum(
        int(round(ht.cantidad_horas * Decimal(ht.costo_hora)))
        for ht in obra.horas_trabajadas.all()
    )

    # 3. Costo Real Gastos Directos (solo APROBADOS)
    costo_gastos_directos_real = obra.gastos_directos.filter(
        estado_aprobacion=GastoObra.ESTADO_APROBADO
    ).aggregate(total=Coalesce(Sum('monto'), 0))['total']

    costo_total_real = costo_materiales_real + costo_mano_obra_real + costo_gastos_directos_real
    utilidad_neta_real = ingreso_neto - costo_total_real

    if ingreso_neto > 0:
        margen_real_porcentaje = float(round((Decimal(utilidad_neta_real) / Decimal(ingreso_neto)) * Decimal('100'), 2))
    elif costo_total_real > 0:
        margen_real_porcentaje = -100.0
    else:
        margen_real_porcentaje = 0.0

    # 4. Comparativa Presupuestado vs. Ejecutado por partida
    cotizado_materiales = 0
    cotizado_mano_obra = 0
    cotizado_gastos_directos = 0

    if presupuesto:
        for detalle in presupuesto.detalles.all():
            subtotal_cot = calcular_subtotal_detalle(detalle)
            if detalle.tipo_item == DetallePresupuesto.TIPO_MATERIAL:
                cotizado_materiales += subtotal_cot
            elif detalle.tipo_item == DetallePresupuesto.TIPO_MANO_OBRA:
                cotizado_mano_obra += subtotal_cot
            elif detalle.tipo_item == DetallePresupuesto.TIPO_GASTO_DIRECTO:
                cotizado_gastos_directos += subtotal_cot

    costo_teorico_total = cotizado_materiales + cotizado_mano_obra + cotizado_gastos_directos

    # 5. Alertas preventivas y gastos pendientes de aprobación
    alerta_sobrecosto = bool(costo_teorico_total > 0 and (Decimal(costo_total_real) / Decimal(costo_teorico_total)) >= Decimal('0.80'))
    porcentaje_consumo = float(round((Decimal(costo_total_real) / Decimal(costo_teorico_total)) * Decimal('100'), 2)) if costo_teorico_total > 0 else 0.0

    pendientes_qs = obra.gastos_directos.filter(estado_aprobacion=GastoObra.ESTADO_PENDIENTE)
    gastos_pendientes_cantidad = pendientes_qs.count()
    gastos_pendientes_monto = pendientes_qs.aggregate(total=Coalesce(Sum('monto'), 0))['total']

    # 6. Estado de Cuenta por Cobrar y Liquidez de Caja
    cuenta = CuentaObra.objects.filter(obra_id=obra.id).first()
    if cuenta:
        resumen_cuenta = obtener_resumen_cuenta_obra(cuenta)
        monto_total_bruto = cuenta.monto_total
        total_abonado = resumen_cuenta['total_abonado']
        saldo_pendiente = resumen_cuenta['saldo_pendiente']
        fecha_vencimiento = str(cuenta.fecha_vencimiento) if cuenta.fecha_vencimiento else None
        esta_vencida = resumen_cuenta['esta_vencida']
        estado_cuenta = cuenta.estado
    else:
        monto_total_bruto = 0
        total_abonado = 0
        saldo_pendiente = 0
        fecha_vencimiento = None
        esta_vencida = False
        estado_cuenta = 'SIN_CUENTA'

    liquidez_caja = total_abonado - costo_total_real
    autofinanciada = liquidez_caja >= 0

    return {
        'obra_id': obra.id,
        'estado_obra': obra.estado,
        'resumen_rentabilidad': {
            'ingreso_neto': ingreso_neto,
            'costo_materiales_real': costo_materiales_real,
            'costo_mano_obra_real': costo_mano_obra_real,
            'costo_gastos_directos_real': costo_gastos_directos_real,
            'costo_total_real': costo_total_real,
            'utilidad_neta_real': utilidad_neta_real,
            'margen_real_porcentaje': margen_real_porcentaje,
        },
        'comparativa_partidas': {
            'materiales': {
                'monto_cotizado': cotizado_materiales,
                'monto_ejecutado': costo_materiales_real,
                'desviacion_clp': costo_materiales_real - cotizado_materiales,
            },
            'mano_obra': {
                'monto_cotizado': cotizado_mano_obra,
                'monto_ejecutado': costo_mano_obra_real,
                'desviacion_clp': costo_mano_obra_real - cotizado_mano_obra,
            },
            'gastos_directos': {
                'monto_cotizado': cotizado_gastos_directos,
                'monto_ejecutado': costo_gastos_directos_real,
                'desviacion_clp': costo_gastos_directos_real - cotizado_gastos_directos,
            },
        },
        'alertas': {
            'es_rentable': utilidad_neta_real > 0,
            'alerta_sobrecosto': alerta_sobrecosto,
            'porcentaje_consumo_presupuesto': porcentaje_consumo,
            'gastos_pendientes_aprobacion': gastos_pendientes_cantidad,
            'monto_gastos_pendientes_aprobacion': gastos_pendientes_monto,
        },
        'flujo_caja': {
            'liquidez_caja': liquidez_caja,
            'autofinanciada': autofinanciada,
        },
        'estado_cuenta': {
            'monto_total_bruto': monto_total_bruto,
            'total_abonado': total_abonado,
            'saldo_pendiente': saldo_pendiente,
            'fecha_vencimiento': fecha_vencimiento,
            'esta_vencida': esta_vencida,
            'estado': estado_cuenta,
        },
    }


def obtener_alertas_financieras_globales() -> dict:
    """
    Consolida cuentas por cobrar (Obras) y cuentas por pagar (Compras) vencidas o por
    vencer en los próximos 7 días, junto con los saldos pendientes globales en CLP.
    """
    hoy = timezone.localdate()
    limite_vencimiento = hoy + timedelta(days=7)

    # 1. Cuentas por Cobrar (Obras)
    cuentas_obra_qs = CuentaObra.objects.select_related('obra', 'obra__id_cliente').annotate(
        total_abonado_db=Coalesce(Sum('pagos__monto', filter=Q(pagos__estado=PagoObra.ESTADO_ACTIVO)), 0)
    )

    total_cxc_pendientes = 0
    cuentas_por_cobrar_alerta = []

    for cuenta in cuentas_obra_qs:
        saldo_pendiente = max(cuenta.monto_total - cuenta.total_abonado_db, 0)
        if saldo_pendiente <= 0 or cuenta.estado == CuentaObra.ESTADO_PAGADA:
            continue

        total_cxc_pendientes += saldo_pendiente

        if cuenta.fecha_vencimiento and cuenta.fecha_vencimiento <= limite_vencimiento:
            cuentas_por_cobrar_alerta.append({
                'cuenta_id': cuenta.id,
                'obra_id': cuenta.obra_id,
                'cliente_id': cuenta.obra.id_cliente_id,
                'cliente_razon_social': cuenta.obra.id_cliente.razon_social,
                'tipo_servicio': cuenta.obra.tipo_servicio,
                'monto_total_bruto': cuenta.monto_total,
                'total_abonado': cuenta.total_abonado_db,
                'saldo_pendiente': saldo_pendiente,
                'fecha_vencimiento': str(cuenta.fecha_vencimiento),
                'dias_para_vencer': (cuenta.fecha_vencimiento - hoy).days,
                'esta_vencida': cuenta.fecha_vencimiento < hoy,
                'estado': cuenta.estado,
            })

    cuentas_por_cobrar_alerta.sort(key=lambda item: item['fecha_vencimiento'])

    # 2. Cuentas por Pagar (Documentos de Compra)
    documentos_compra_qs = (
        DocumentoCompra.objects.select_related('id_proveedor')
        .exclude(tipo_documento=DocumentoCompra.TIPO_NOTA_CREDITO)
        .annotate(total_pagado_db=Coalesce(Sum('pagos__monto', filter=Q(pagos__estado=PagoCompra.ESTADO_ACTIVO)), 0))
    )

    total_cxp_pendientes = 0
    cuentas_por_pagar_alerta = []

    for doc in documentos_compra_qs:
        saldo_pendiente = max(doc.total_final - doc.total_pagado_db, 0)
        if saldo_pendiente <= 0 or doc.estado_pago == DocumentoCompra.ESTADO_PAGADA:
            continue

        total_cxp_pendientes += saldo_pendiente

        if doc.fecha_vencimiento and doc.fecha_vencimiento <= limite_vencimiento:
            cuentas_por_pagar_alerta.append({
                'documento_id': doc.id,
                'proveedor_id': doc.id_proveedor_id,
                'proveedor_razon_social': doc.id_proveedor.razon_social,
                'tipo_documento': doc.tipo_documento,
                'folio': doc.folio,
                'total_final': doc.total_final,
                'total_pagado': doc.total_pagado_db,
                'saldo_pendiente': saldo_pendiente,
                'fecha_vencimiento': str(doc.fecha_vencimiento),
                'dias_para_vencer': (doc.fecha_vencimiento - hoy).days,
                'esta_vencida': doc.fecha_vencimiento < hoy,
                'estado_pago': doc.estado_pago,
            })

    cuentas_por_pagar_alerta.sort(key=lambda item: item['fecha_vencimiento'])

    return {
        'fecha_corte': str(hoy),
        'resumen_global': {
            'total_cuentas_por_cobrar_pendientes': total_cxc_pendientes,
            'total_cuentas_por_pagar_pendientes': total_cxp_pendientes,
            'posicion_neta_pendiente': total_cxc_pendientes - total_cxp_pendientes,
            'cantidad_obras_en_alerta': len(cuentas_por_cobrar_alerta),
            'cantidad_documentos_compra_en_alerta': len(cuentas_por_pagar_alerta),
        },
        'cuentas_por_cobrar_alerta': cuentas_por_cobrar_alerta,
        'cuentas_por_pagar_alerta': cuentas_por_pagar_alerta,
    }


@transaction.atomic
def crear_solicitud_servicio_publica(validated_data: dict) -> SolicitudServicio:
    """
    Registra una solicitud pública entrante sin crear entidades comerciales.
    Incluye deduplicación ante reintentos idénticos dentro de una ventana de 2 minutos.
    """
    datos = dict(validated_data)
    datos.pop('sitio_web', None)

    ventana_reintento = timezone.now() - timedelta(minutes=2)
    duplicada = (
        SolicitudServicio.objects.filter(
            email=datos['email'],
            tipo_servicio=datos['tipo_servicio'],
            descripcion=datos['descripcion'],
            fecha_creacion__gte=ventana_reintento,
        )
        .order_by('-id')
        .first()
    )
    if duplicada:
        return duplicada

    return SolicitudServicio.objects.create(
        estado=SolicitudServicio.ESTADO_NUEVA,
        **datos,
    )


@transaction.atomic
def actualizar_seguimiento_solicitud(solicitud_id: int, validated_data: dict, usuario) -> SolicitudServicio:
    """
    Actualiza estado y nota_interna de una SolicitudServicio con bloqueo pesimista
    y registra la modificación en LogAuditoria.
    """
    solicitud = get_object_or_404(SolicitudServicio.objects.select_for_update(), pk=solicitud_id)

    estado_anterior = solicitud.estado
    nota_anterior = solicitud.nota_interna

    nuevo_estado = validated_data.get('estado', estado_anterior)
    nueva_nota = validated_data.get('nota_interna', nota_anterior)

    if nuevo_estado != estado_anterior or nueva_nota != nota_anterior:
        solicitud.estado = nuevo_estado
        solicitud.nota_interna = nueva_nota
        solicitud.save(update_fields=['estado', 'nota_interna'])

        LogAuditoria.objects.create(
            usuario=usuario,
            tabla_afectada='obras_solicitud_servicio',
            tipo_operacion=LogAuditoria.OP_UPDATE,
            valor_anterior={
                'id_solicitud': solicitud.id,
                'estado': estado_anterior,
                'nota_interna': nota_anterior,
            },
            valor_nuevo={
                'id_solicitud': solicitud.id,
                'estado': solicitud.estado,
                'nota_interna': solicitud.nota_interna,
            },
        )

    return solicitud