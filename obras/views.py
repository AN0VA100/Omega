"""
Vistas de Obras, Presupuestos y Terreno. Incluye la Máquina de Estados de FYAG.
"""

import logging
import os
import uuid

import cloudinary.uploader
from django.conf import settings
from django.core.files.storage import default_storage
from core.security import SafeFormParser, SafeMultiPartParser

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from core.models import LogAuditoria, Rol
from logistica.models import Cardex
from logistica.services import saldo_movimiento
from .models import (
    ClienteMandante,
    ContactoCliente,
    CuentaObra,
    DetallePresupuesto,
    GastoObra,
    HojaServicio,
    HorasTrabajadas,
    Obra,
    PagoObra,
    Presupuesto,
    SolicitudServicio,
    SolicitudPresupuestoTerreno,
)
from .permissions import (
    CanAccessCotizacionesObra,
    CanAprobarPresupuestoObra,
    CanManageGastosObra,
    CanManageObras,
    CanManagePagosObra,
    CanManageSolicitudes,
    CanManageTerreno,
    CanValidateGastoObra,
    CanViewAlertasFinancieras,
    CanViewRentabilidadObra,
)
from .serializers import (
    AnularPagoObraSerializer,
    AprobarPresupuestoSerializer,
    ClienteMandanteSerializer,
    ContactoClienteSerializer,
    DetallePresupuestoSerializer,
    GastoObraSerializer,
    HojaServicioSerializer,
    HorasTrabajadasSerializer,
    ObraActivaLookupSerializer,
    ObraSerializer,
    PagoObraSerializer,
    PresupuestoSerializer,
    SolicitudServicioPublicCreateSerializer,
    SolicitudServicioSerializer,
    SugerirPrecioSerializer,
    ValidarGastoObraSerializer,
    EvidenciaHojaServicioUploadSerializer,
    ComprobanteGastoUploadSerializer,
    SolicitudPresupuestoTerrenoSerializer,
    SeguimientoPresupuestoTerrenoSerializer,
)
from .services import (
    actualizar_seguimiento_solicitud,
    ajustar_reserva_por_cambio_estado,
    bloquear_obra_operable,
    es_tecnico,
    anular_pago_obra,
    aprobar_presupuesto_y_generar_obra,
    calcular_rentabilidad_y_finanzas_obra,
    calcular_subtotal_detalle,
    calcular_sugerencia_precio_presupuesto,
    crear_solicitud_servicio_publica,
    obtener_alertas_financieras_globales,
    obtener_resumen_cuenta_obra,
    recalcular_totales_presupuesto,
    registrar_gasto_obra,
    registrar_pago_obra,
    validar_gasto_obra,
)


MAX_INT = 2_147_483_647


def _auditar(usuario, tabla, operacion, anterior=None, nuevo=None):
    LogAuditoria.objects.create(
        usuario=usuario, tabla_afectada=tabla, tipo_operacion=operacion,
        valor_anterior=anterior, valor_nuevo=nuevo,
    )


def _snapshot_obra(obra: Obra) -> dict:
    return {
        'id_obra': obra.id, 'estado': obra.estado, 'id_tecnico': obra.id_tecnico_id,
        'id_presupuesto': obra.id_presupuesto_id, 'id_cliente': obra.id_cliente_id,
        'tipo_servicio': obra.tipo_servicio, 'costo_hora_tecnico': obra.costo_hora_tecnico,
    }


def _snapshot_presupuesto(p: Presupuesto) -> dict:
    return {
        'id_presupuesto': p.id, 'id_cliente': p.id_cliente_id, 'estado': p.estado,
        'precio_venta_neto': p.precio_venta_neto, 'monto_total': p.monto_total,
        'margen_objetivo_porcentaje': f'{p.margen_objetivo_porcentaje:.2f}',
        'factor_imprevistos_porcentaje': f'{p.factor_imprevistos_porcentaje:.2f}',
        'costo_hora_tecnico': p.costo_hora_tecnico,
    }


class SolicitudPublicaIPThrottle(SimpleRateThrottle):
    """Límite de 6 solicitudes públicas por hora por dirección IP."""
    scope = 'solicitud_publica_ip'

    def get_rate(self):
        return '6/hour'

    def get_cache_key(self, request, view):
        return self.cache_format % {
            'scope': self.scope,
            'ident': self.get_ident(request),
        }


class MisObrasActivasLookupView(generics.ListAPIView):
    serializer_class = ObraActivaLookupSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        usuario = self.request.user
        qs = Obra.objects.filter(estado=Obra.ESTADO_PROCESO).select_related('id_cliente')
        if not usuario.is_superuser and not usuario.rol:
            return qs.none()
        if es_tecnico(usuario):
            qs = qs.filter(id_tecnico=usuario)
        return qs.order_by('-id')


class ClienteMandanteLookupView(generics.ListAPIView):
    serializer_class = ClienteMandanteSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_serializer(self, *args, **kwargs):
        serializer = super().get_serializer(*args, **kwargs)
        # Los datos de contacto solo para quienes pueden gestionar cotizaciones.
        if not CanAccessCotizacionesObra().has_permission(self.request, self):
            getattr(serializer, 'child', serializer).fields.pop('contactos', None)
        return serializer

    def get_queryset(self):
        usuario = self.request.user
        if not usuario.is_superuser and (not usuario.rol or usuario.rol.nombre_rol == Rol.TECNICO):
            raise PermissionDenied("No tiene permisos para consultar clientes mandantes.")
        return ClienteMandante.objects.order_by('razon_social')


class ClienteMandanteListCreateAPIView(generics.ListCreateAPIView):
    queryset = ClienteMandante.objects.all().order_by('id')
    serializer_class = ClienteMandanteSerializer
    permission_classes = [CanAccessCotizacionesObra]

    @transaction.atomic
    def perform_create(self, serializer):
        cliente = serializer.save()
        _auditar(self.request.user, 'obras_cliente_mandante', LogAuditoria.OP_INSERT,
                 nuevo={'id_cliente': cliente.id, 'rut': cliente.rut, 'razon_social': cliente.razon_social})


class PresupuestoListCreateAPIView(generics.ListCreateAPIView):
    queryset = Presupuesto.objects.prefetch_related('detalles').all().order_by('id')
    serializer_class = PresupuestoSerializer
    permission_classes = [CanAccessCotizacionesObra]

    @transaction.atomic
    def perform_create(self, serializer):
        presupuesto = serializer.save()
        _auditar(self.request.user, 'obras_presupuesto', LogAuditoria.OP_INSERT, nuevo=_snapshot_presupuesto(presupuesto))


class PresupuestoDetailAPIView(generics.RetrieveUpdateAPIView):
    queryset = Presupuesto.objects.prefetch_related('detalles').all()
    serializer_class = PresupuestoSerializer
    permission_classes = [CanAccessCotizacionesObra]

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.request.method in ('PUT', 'PATCH'):
            queryset = queryset.select_for_update()
        return queryset

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    def perform_update(self, serializer):
        instancia_previa = serializer.instance  # fila bloqueada en update()
        estado_anterior = instancia_previa.estado
        precio_anterior = instancia_previa.precio_venta_neto

        nuevo_estado = serializer.validated_data.get('estado', estado_anterior)
        nuevo_precio = serializer.validated_data.get('precio_venta_neto', precio_anterior)

        if estado_anterior == Presupuesto.ESTADO_APROBADO:
            if nuevo_estado == Presupuesto.ESTADO_PENDIENTE:
                raise ValidationError({"estado": "Un presupuesto 'Aprobado' no puede retroceder al estado 'Pendiente'."})
            if nuevo_estado != estado_anterior:
                raise ValidationError({"estado": "Un presupuesto 'Aprobado' no puede cambiar de estado."})
            if serializer.validated_data.get('id_cliente', instancia_previa.id_cliente) != instancia_previa.id_cliente:
                raise ValidationError({"id_cliente": "No se puede cambiar el cliente de un presupuesto aprobado."})
            if nuevo_precio != precio_anterior:
                raise ValidationError({"precio_venta_neto": "No se puede alterar el precio de un presupuesto ya aprobado."})
            if serializer.validated_data.get('costo_hora_tecnico', instancia_previa.costo_hora_tecnico) != instancia_previa.costo_hora_tecnico:
                raise ValidationError({"costo_hora_tecnico": "Presupuesto aprobado: ajuste la tarifa directamente en la obra."})

        if nuevo_estado == Presupuesto.ESTADO_APROBADO and estado_anterior != Presupuesto.ESTADO_APROBADO:
            raise ValidationError({"estado": "Para aprobar un presupuesto y generar su obra utilice POST /api/obras/presupuestos/<id>/aprobar/."})

        anterior = _snapshot_presupuesto(instancia_previa)
        nuevo = _snapshot_presupuesto(serializer.save())
        if nuevo != anterior:
            _auditar(self.request.user, 'obras_presupuesto', LogAuditoria.OP_UPDATE, anterior=anterior, nuevo=nuevo)


class DetallePresupuestoListCreateView(generics.ListCreateAPIView):
    serializer_class = DetallePresupuestoSerializer
    permission_classes = [CanAccessCotizacionesObra]

    def get_queryset(self):
        return DetallePresupuesto.objects.filter(presupuesto_id=self.kwargs['presupuesto_id']).select_related('articulo', 'presupuesto').order_by('id')

    @transaction.atomic
    def perform_create(self, serializer):
        presupuesto = get_object_or_404(Presupuesto.objects.select_for_update(), pk=self.kwargs['presupuesto_id'])
        if presupuesto.estado == Presupuesto.ESTADO_APROBADO:
            raise ValidationError({"estado": "No se pueden agregar ítems a un presupuesto ya aprobado."})

        datos = serializer.validated_data
        total = sum(calcular_subtotal_detalle(d) for d in presupuesto.detalles.all())
        total += calcular_subtotal_detalle(DetallePresupuesto(
            cantidad=datos['cantidad'], costo_unitario_estimado=datos.get('costo_unitario_estimado', 0),
        ))
        if total > MAX_INT:
            raise ValidationError({"costo_unitario_estimado": "El costo total del presupuesto excede el máximo permitido."})

        detalle = serializer.save(presupuesto=presupuesto)
        recalcular_totales_presupuesto(presupuesto, persistir=True)

        LogAuditoria.objects.create(
            usuario=self.request.user,
            tabla_afectada='obras_detalle_presupuesto',
            tipo_operacion=LogAuditoria.OP_INSERT,
            valor_anterior=None,
            valor_nuevo={
                'id_detalle': detalle.id,
                'id_presupuesto': presupuesto.id,
                'tipo_item': detalle.tipo_item,
                'descripcion': detalle.descripcion,
                'subtotal_costo': calcular_subtotal_detalle(detalle),
                'costo_teorico_total': presupuesto.costo_teorico_total,
            },
        )


class DetallePresupuestoDestroyAPIView(generics.DestroyAPIView):
    queryset = DetallePresupuesto.objects.all()
    serializer_class = DetallePresupuestoSerializer
    permission_classes = [CanAccessCotizacionesObra]

    @transaction.atomic
    def perform_destroy(self, instance):
        presupuesto = Presupuesto.objects.select_for_update().get(pk=instance.presupuesto_id)
        if presupuesto.estado == Presupuesto.ESTADO_APROBADO:
            raise ValidationError({"estado": "No se pueden eliminar ítems de un presupuesto ya aprobado."})

        valor_anterior = {
            'id_detalle': instance.id,
            'id_presupuesto': presupuesto.id,
            'tipo_item': instance.tipo_item,
            'descripcion': instance.descripcion,
            'subtotal_costo': calcular_subtotal_detalle(instance),
        }

        instance.delete()
        recalcular_totales_presupuesto(presupuesto, persistir=True)

        LogAuditoria.objects.create(
            usuario=self.request.user,
            tabla_afectada='obras_detalle_presupuesto',
            tipo_operacion=getattr(LogAuditoria, 'OP_DELETE', 'DELETE'),
            valor_anterior=valor_anterior,
            valor_nuevo={'costo_teorico_total': presupuesto.costo_teorico_total},
        )


class PresupuestoSugerirPrecioView(generics.GenericAPIView):
    queryset = Presupuesto.objects.all()
    serializer_class = SugerirPrecioSerializer
    permission_classes = [CanAccessCotizacionesObra]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        analisis = calcular_sugerencia_precio_presupuesto(
            presupuesto_id=self.kwargs['presupuesto_id'],
            margen_objetivo=serializer.validated_data.get('margen_objetivo'),
            imprevistos=serializer.validated_data.get('imprevistos'),
            aplicar=serializer.validated_data.get('aplicar', False),
            usuario=request.user,
        )
        return Response(analisis, status=status.HTTP_200_OK)


class PresupuestoAprobarView(generics.GenericAPIView):
    queryset = Presupuesto.objects.all()
    serializer_class = AprobarPresupuestoSerializer
    permission_classes = [CanAprobarPresupuestoObra]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        resultado = aprobar_presupuesto_y_generar_obra(
            presupuesto_id=self.kwargs['presupuesto_id'],
            tecnico_id=serializer.validated_data.get('tecnico_id'),
            tipo_servicio=serializer.validated_data['tipo_servicio'],
            fecha_vencimiento_cuenta=serializer.validated_data.get('fecha_vencimiento_cuenta'),
            usuario=request.user,
        )
        return Response(resultado, status=status.HTTP_201_CREATED)


class ObraListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = ObraSerializer
    permission_classes = [CanManageObras]

    def get_queryset(self):
        usuario = self.request.user
        if not usuario.is_superuser and usuario.rol and usuario.rol.nombre_rol == Rol.TECNICO:
            return Obra.objects.filter(id_tecnico=usuario).order_by('-fecha_creacion')
        return Obra.objects.all().order_by('-fecha_creacion')

    @transaction.atomic
    def perform_create(self, serializer):
        obra = serializer.save()
        _auditar(self.request.user, 'obras_obra', LogAuditoria.OP_INSERT, nuevo=_snapshot_obra(obra))


class ObraDetailAPIView(generics.RetrieveUpdateAPIView):
    serializer_class = ObraSerializer
    permission_classes = [CanManageObras]

    def get_queryset(self):
        usuario = self.request.user
        queryset = Obra.objects.all()
        if self.request.method in ('PUT', 'PATCH'):
            queryset = queryset.select_for_update()
        if es_tecnico(usuario):
            return queryset.filter(id_tecnico=usuario)
        return queryset

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)

        nuevo_estado = serializer.validated_data.get('estado')
        estado_anterior = instance.estado
        anterior = _snapshot_obra(instance)

        if estado_anterior == Obra.ESTADO_FINALIZADA and nuevo_estado not in (None, estado_anterior):
            usuario = request.user
            if not usuario.is_superuser and (not usuario.rol or usuario.rol.nombre_rol != Rol.ADMIN_GENERAL):
                raise PermissionDenied("Solo el Administrador General puede reabrir una obra Finalizada.")

        if nuevo_estado == Obra.ESTADO_FINALIZADA and instance.estado != Obra.ESTADO_FINALIZADA:
            errores = []

            if not serializer.validated_data.get('id_tecnico', instance.id_tecnico):
                errores.append("La obra no tiene un técnico asignado.")

            if not instance.hojas_servicio.filter(estado_firma=True).exists():
                errores.append("La obra no tiene una hoja de servicio firmada adjunta.")

            if not instance.horas_trabajadas.exists():
                errores.append("La obra no tiene registro de horas trabajadas imputadas.")

            # Un egreso reversado o devuelto por completo no cuenta como consumo de la obra.
            tiene_egresos = any(saldo_movimiento(e) > 0 for e in Cardex.objects.filter(
                id_obra=instance.id, tipo_movimiento=Cardex.TIPO_EGRESO,
            ))
            if not tiene_egresos:
                errores.append("La obra carece de egresos de materiales registrados en el Cardex de Bodega.")

            if errores:
                return Response({"errores": errores}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        self.perform_update(serializer)
        obra = serializer.instance
        ajustar_reserva_por_cambio_estado(obra, estado_anterior)
        nuevo = _snapshot_obra(obra)
        if nuevo != anterior:
            _auditar(request.user, 'obras_obra', LogAuditoria.OP_UPDATE, anterior=anterior, nuevo=nuevo)
        return Response(serializer.data)


class ObraRentabilidadDetailView(generics.RetrieveAPIView):
    queryset = Obra.objects.select_related('id_presupuesto', 'id_cliente').prefetch_related('id_presupuesto__detalles', 'horas_trabajadas', 'gastos_directos').all()
    serializer_class = ObraSerializer
    permission_classes = [CanViewRentabilidadObra]
    lookup_url_kwarg = 'obra_id'

    def retrieve(self, request, *args, **kwargs):
        obra = self.get_object()
        datos = calcular_rentabilidad_y_finanzas_obra(obra)
        return Response(datos, status=status.HTTP_200_OK)


class AlertasFinancierasGlobalesView(generics.GenericAPIView):
    queryset = Obra.objects.none()
    serializer_class = ObraSerializer
    permission_classes = [CanViewAlertasFinancieras]

    def get(self, request, *args, **kwargs):
        datos = obtener_alertas_financieras_globales()
        return Response(datos, status=status.HTTP_200_OK)


class GastoObraListCreateView(generics.ListCreateAPIView):
    serializer_class = GastoObraSerializer
    permission_classes = [CanManageGastosObra]

    def get_queryset(self):
        usuario = self.request.user
        queryset = GastoObra.objects.filter(obra_id=self.kwargs['obra_id']).select_related('registrado_por', 'aprobado_por').order_by('-fecha_gasto', '-id')
        if not usuario.is_superuser and usuario.rol and usuario.rol.nombre_rol == Rol.TECNICO:
            return queryset.filter(obra__id_tecnico=usuario, registrado_por=usuario)
        return queryset

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        gasto = registrar_gasto_obra(obra_id=self.kwargs['obra_id'], validated_data=serializer.validated_data, usuario=request.user)
        return Response(self.get_serializer(gasto).data, status=status.HTTP_201_CREATED)


class GastoObraValidarView(generics.UpdateAPIView):
    queryset = GastoObra.objects.all()
    serializer_class = ValidarGastoObraSerializer
    permission_classes = [CanValidateGastoObra]
    lookup_url_kwarg = 'gasto_id'
    http_method_names = ['patch']

    def update(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        gasto = validar_gasto_obra(gasto_id=self.kwargs['gasto_id'], nuevo_estado=serializer.validated_data['estado_aprobacion'], usuario=request.user)
        return Response(GastoObraSerializer(gasto).data, status=status.HTTP_200_OK)


class PagoObraListCreateView(generics.ListCreateAPIView):
    serializer_class = PagoObraSerializer
    permission_classes = [CanManagePagosObra]

    def get_queryset(self):
        return PagoObra.objects.filter(cuenta__obra_id=self.kwargs['obra_id']).select_related('registrado_por').order_by('-fecha_pago', '-id')

    def list(self, request, *args, **kwargs):
        cuenta = get_object_or_404(CuentaObra, obra_id=self.kwargs['obra_id'])
        resumen = obtener_resumen_cuenta_obra(cuenta)
        serializer = self.get_serializer(self.get_queryset(), many=True)
        return Response({
            'obra_id': cuenta.obra_id,
            'cuenta_id': cuenta.id,
            'monto_total': cuenta.monto_total,
            'total_abonado': resumen['total_abonado'],
            'saldo_pendiente': resumen['saldo_pendiente'],
            'estado': cuenta.estado,
            'fecha_vencimiento': cuenta.fecha_vencimiento,
            'esta_vencida': resumen['esta_vencida'],
            'pagos': serializer.data,
        })

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        pago, resumen = registrar_pago_obra(obra_id=self.kwargs['obra_id'], validated_data=serializer.validated_data, usuario=request.user)
        return Response({
            'pago': self.get_serializer(pago).data,
            'total_abonado': resumen['total_abonado'],
            'saldo_pendiente': resumen['saldo_pendiente'],
            'estado': resumen['estado'],
        }, status=status.HTTP_201_CREATED)


class PagoObraAnularView(generics.GenericAPIView):
    queryset = PagoObra.objects.all()
    serializer_class = AnularPagoObraSerializer
    permission_classes = [CanManagePagosObra]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        resumen = anular_pago_obra(pago_id=self.kwargs['pago_id'], motivo_anulacion=serializer.validated_data['motivo_anulacion'], usuario=request.user)
        return Response({
            'detail': 'Pago anulado correctamente.',
            'saldo_pendiente': resumen['saldo_pendiente'],
            'estado': resumen['estado'],
        }, status=status.HTTP_200_OK)


class HojaServicioListCreateAPIView(generics.ListCreateAPIView):
    queryset = HojaServicio.objects.all().order_by('-fecha_servicio')
    serializer_class = HojaServicioSerializer
    permission_classes = [CanManageTerreno]

    def get_queryset(self):
        queryset = super().get_queryset()
        id_cliente = self.request.query_params.get('id_cliente')
        if id_cliente is not None:
            if not (id_cliente.isascii() and id_cliente.isdigit() and len(id_cliente) < 10):
                raise ValidationError({"id_cliente": "El parámetro id_cliente debe ser un entero positivo."})
            queryset = queryset.filter(id_obra__id_cliente=int(id_cliente))
        if es_tecnico(self.request.user):
            return queryset.filter(id_obra__id_tecnico=self.request.user)
        return queryset

    @transaction.atomic
    def perform_create(self, serializer):
        bloquear_obra_operable(serializer.validated_data['id_obra'].pk, self.request.user)
        hoja = serializer.save()
        _auditar(self.request.user, 'obras_hoja_servicio', LogAuditoria.OP_INSERT,
                 nuevo={'id_hoja': hoja.id, 'id_obra': hoja.id_obra_id, 'estado_firma': hoja.estado_firma})

    def _respuesta_existente(self, existente):
        usuario = self.request.user
        if es_tecnico(usuario) and existente.id_obra.id_tecnico_id != usuario.pk:
            raise PermissionDenied("Esa hoja de servicio pertenece a otro técnico.")
        return Response(self.get_serializer(existente).data, status=status.HTTP_200_OK)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        client_uuid = serializer.validated_data.get('client_uuid')
        if client_uuid:
            existente = HojaServicio.objects.filter(client_uuid=client_uuid).first()
            if existente:
                return self._respuesta_existente(existente)

        try:
            self.perform_create(serializer)
        except IntegrityError:
            if client_uuid:
                return self._respuesta_existente(HojaServicio.objects.get(client_uuid=client_uuid))
            raise

        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)


class HorasTrabajadasListCreateAPIView(generics.ListCreateAPIView):
    queryset = HorasTrabajadas.objects.all().order_by('-id')
    serializer_class = HorasTrabajadasSerializer
    permission_classes = [CanManageTerreno]

    def get_queryset(self):
        queryset = super().get_queryset()
        if es_tecnico(self.request.user):
            return queryset.filter(id_obra__id_tecnico=self.request.user)
        return queryset

    @transaction.atomic
    def perform_create(self, serializer):
        usuario = self.request.user
        if es_tecnico(usuario) and serializer.validated_data['id_tecnico'].pk != usuario.pk:
            raise PermissionDenied("Solo puede registrar sus propias horas.")
        obra = bloquear_obra_operable(serializer.validated_data['id_obra'].pk, usuario)
        # La tarifa la resuelve el servidor; un Técnico nunca puede fijarla.
        if es_tecnico(usuario) or 'costo_hora' not in serializer.validated_data:
            costo_hora = obra.costo_hora_tecnico
        else:
            costo_hora = serializer.validated_data['costo_hora']
        horas = serializer.save(costo_hora=costo_hora)
        _auditar(usuario, 'obras_horas_trabajadas', LogAuditoria.OP_INSERT, nuevo={
            'id_registro': horas.id, 'id_obra': horas.id_obra_id, 'id_tecnico': horas.id_tecnico_id,
            'cantidad_horas': str(horas.cantidad_horas), 'costo_hora': horas.costo_hora,
        })

    def _existente_idempotente(self, client_uuid):
        with transaction.atomic():
            existente = HorasTrabajadas.objects.select_for_update().filter(client_uuid=client_uuid).first()
        if existente and es_tecnico(self.request.user) and existente.id_tecnico_id != self.request.user.pk:
            raise PermissionDenied("Solo puede registrar sus propias horas.")
        return existente

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        client_uuid = serializer.validated_data.get('client_uuid')
        if client_uuid:
            existente = self._existente_idempotente(client_uuid)
            if existente:
                return Response(self.get_serializer(existente).data, status=status.HTTP_200_OK)

        try:
            self.perform_create(serializer)
        except IntegrityError:
            if client_uuid:
                existente = self._existente_idempotente(client_uuid)
                if existente:
                    return Response(self.get_serializer(existente).data, status=status.HTTP_200_OK)
            raise

        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)


class ContactoClienteListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = ContactoClienteSerializer
    permission_classes = [CanAccessCotizacionesObra]

    def get_queryset(self):
        queryset = ContactoCliente.objects.all().order_by('id')
        id_cliente = self.request.query_params.get('id_cliente')
        if id_cliente is not None:
            if not (id_cliente.isascii() and id_cliente.isdigit()):
                raise ValidationError({"id_cliente": "El parámetro id_cliente debe ser un entero positivo."})
            queryset = queryset.filter(id_cliente=int(id_cliente))
        return queryset

    @transaction.atomic
    def perform_create(self, serializer):
        serializer.save()
        _auditar(self.request.user, 'obras_contacto_cliente', LogAuditoria.OP_INSERT, nuevo=dict(serializer.data))


class ContactoClienteDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    queryset = ContactoCliente.objects.all()
    serializer_class = ContactoClienteSerializer
    permission_classes = [CanAccessCotizacionesObra]

    @transaction.atomic
    def perform_update(self, serializer):
        anterior = dict(self.get_serializer(serializer.instance).data)
        serializer.save()
        _auditar(self.request.user, 'obras_contacto_cliente', LogAuditoria.OP_UPDATE,
                 anterior=anterior, nuevo=dict(serializer.data))

    @transaction.atomic
    def perform_destroy(self, instance):
        anterior = dict(self.get_serializer(instance).data)
        instance.delete()
        _auditar(self.request.user, 'obras_contacto_cliente', 'DELETE', anterior=anterior)


class SolicitudServicioPublicCreateView(generics.CreateAPIView):
    """
    Endpoint público (sin JWT) para recepción de solicitudes de servicio desde PortalPublico.
    Incluye validación antispam (honeypot) y límite de 6 solicitudes/hora por IP.
    """
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [SolicitudPublicaIPThrottle]
    serializer_class = SolicitudServicioPublicCreateSerializer
    http_method_names = ['post', 'options']

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        solicitud = crear_solicitud_servicio_publica(serializer.validated_data)
        return Response(
            {
                'id': solicitud.id,
                'mensaje': 'Solicitud registrada.',
            },
            status=status.HTTP_201_CREATED,
        )


class SolicitudServicioListView(generics.ListAPIView):
    """
    Bandeja interna de solicitudes para Administrador General, Administración y Supervisor.
    """
    permission_classes = [CanManageSolicitudes]
    serializer_class = SolicitudServicioSerializer
    http_method_names = ['get', 'head', 'options']

    def get_queryset(self):
        qs = SolicitudServicio.objects.select_related('id_cliente', 'id_presupuesto', 'id_obra').all()
        estado = self.request.query_params.get('estado')
        if estado and estado != 'Todas':
            qs = qs.filter(estado=estado)
        q = (self.request.query_params.get('search') or '').strip()
        if q:
            qs = qs.filter(
                Q(nombre__icontains=q)
                | Q(empresa__icontains=q)
                | Q(email__icontains=q)
                | Q(comuna__icontains=q)
                | Q(tipo_servicio__icontains=q)
            )
        return qs


class SolicitudServicioDetailUpdateView(generics.RetrieveUpdateAPIView):
    """
    Consulta y actualización de seguimiento interno (solo estado y nota_interna).
    """
    queryset = SolicitudServicio.objects.select_related('id_cliente', 'id_presupuesto', 'id_obra').all()
    permission_classes = [CanManageSolicitudes]
    serializer_class = SolicitudServicioSerializer
    http_method_names = ['get', 'patch', 'head', 'options']

    def update(self, request, *args, **kwargs):
        if not kwargs.get('partial', False):
            return Response(
                {'detail': 'Utilice PATCH para actualizar el seguimiento de la solicitud.'},
                status=status.HTTP_405_METHOD_NOT_ALLOWED,
            )
        instancia = self.get_object()
        serializer = self.get_serializer(instancia, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        actualizada = actualizar_seguimiento_solicitud(
            solicitud_id=instancia.id,
            validated_data=serializer.validated_data,
            usuario=request.user,
        )
        return Response(self.get_serializer(actualizada).data, status=status.HTTP_200_OK)

logger = logging.getLogger(__name__)


class AlmacenamientoNoDisponible(APIException):
    status_code = status.HTTP_502_BAD_GATEWAY
    default_detail = "No fue posible almacenar el archivo. Intente nuevamente."
    default_code = 'almacenamiento_no_disponible'


def _guardar_archivo(request, archivo, carpeta_nube: str, carpeta_local: str) -> str:
    """Guarda un archivo ya validado (Cloudinary o disco local) y devuelve su URL absoluta."""
    nombre = uuid.uuid4().hex
    archivo.seek(0)
    if not settings.CLOUDINARY_ACTIVO:
        _, ext = os.path.splitext(archivo.name.lower())
        ruta_guardada = default_storage.save(f"{carpeta_local}/{nombre}{ext}", archivo)
        return request.build_absolute_uri(default_storage.url(ruta_guardada))
    try:
        resultado = cloudinary.uploader.upload(
            archivo, folder=carpeta_nube, public_id=nombre,
            resource_type='auto', overwrite=False, timeout=20,
        )
        return resultado['secure_url']
    except Exception as exc:
        # El mensaje del SDK puede incluir credenciales: solo se registra el tipo.
        logger.error("Fallo al subir a Cloudinary: %s", type(exc).__name__)
        raise AlmacenamientoNoDisponible() from None


class HojaServicioEvidenciaUploadView(generics.CreateAPIView):
    """
    Recibe una fotografía desde el portal móvil técnico (multipart/form-data)
    y devuelve su URL absoluta para persistirla en HojaServicio.ruta_fotografia.
    """
    queryset = HojaServicio.objects.none()
    serializer_class = EvidenciaHojaServicioUploadSerializer
    permission_classes = [CanManageTerreno]
    parser_classes = [SafeMultiPartParser, SafeFormParser]
    http_method_names = ['post', 'options']

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        url = _guardar_archivo(
            request, serializer.validated_data['foto'], 'omega/evidencias', 'hojas_servicio',
        )
        return Response({'url': url}, status=status.HTTP_201_CREATED)


class GastoComprobanteUploadView(generics.CreateAPIView):
    """
    Recibe un comprobante de gasto (imagen o PDF, máx. 5 MB) y devuelve su URL
    para guardarla en GastoObra.ruta_comprobante.
    """
    queryset = GastoObra.objects.none()
    serializer_class = ComprobanteGastoUploadSerializer
    permission_classes = [CanManageGastosObra]
    parser_classes = [SafeMultiPartParser, SafeFormParser]
    http_method_names = ['post', 'options']

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        url = _guardar_archivo(
            request, serializer.validated_data['archivo'], 'omega/comprobantes', 'comprobantes_gastos',
        )
        return Response({'url': url}, status=status.HTTP_201_CREATED)


class SolicitudPresupuestoTerrenoListCreateView(generics.ListCreateAPIView):
    serializer_class = SolicitudPresupuestoTerrenoSerializer
    permission_classes = [CanManageTerreno]

    def _obra(self):
        obras = Obra.objects.all()
        if es_tecnico(self.request.user):
            obras = obras.filter(id_tecnico=self.request.user)
        return get_object_or_404(obras, pk=self.kwargs['obra_id'])

    def get_queryset(self):
        return SolicitudPresupuestoTerreno.objects.filter(id_obra=self._obra())

    def create(self, request, *args, **kwargs):
        obra = self._obra()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        client_uuid = serializer.validated_data.get('client_uuid')
        if client_uuid:
            existente = SolicitudPresupuestoTerreno.objects.filter(client_uuid=client_uuid).first()
            if existente:
                if existente.id_obra_id != obra.pk:
                    raise PermissionDenied("Esa solicitud pertenece a otra obra.")
                return Response(self.get_serializer(existente).data)
        with transaction.atomic():
            solicitud = serializer.save(id_obra=obra, solicitado_por=request.user)
            _auditar(request.user, 'obras_solicitud_presupuesto_terreno', LogAuditoria.OP_INSERT,
                     nuevo={'id_solicitud': solicitud.id, 'id_obra': obra.id})
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class SolicitudPresupuestoTerrenoUpdateView(generics.UpdateAPIView):
    queryset = SolicitudPresupuestoTerreno.objects.all()
    serializer_class = SeguimientoPresupuestoTerrenoSerializer
    permission_classes = [CanManageSolicitudes]
    http_method_names = ['patch', 'options']

    @transaction.atomic
    def perform_update(self, serializer):
        anterior = serializer.instance.estado
        solicitud = serializer.save()
        _auditar(self.request.user, 'obras_solicitud_presupuesto_terreno', LogAuditoria.OP_UPDATE,
                 anterior={'id_solicitud': solicitud.id, 'estado': anterior},
                 nuevo={'id_solicitud': solicitud.id, 'estado': solicitud.estado})
