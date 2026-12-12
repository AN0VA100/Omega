"""
Mermas con autorización, cambios de material y cuadratura de inventario.
"""
import uuid

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from core.models import LogAuditoria
from core.permissions import CanManageConteos, CanManageMermas, CanResolverMermas, CanRegistrarCambios
from core.security import SafeFormParser, SafeMultiPartParser
from obras.models import Obra
from obras.serializers import EvidenciaHojaServicioUploadSerializer
from obras.services import bloquear_obra_operable
from obras.views import _guardar_archivo

from .models import Articulo, Cardex, ConteoInventario, SolicitudMerma
from .serializers import (
    CambioMaterialSerializer, CardexSerializer, ConteoInventarioSerializer,
    ResolverMermaSerializer, SolicitudMermaSerializer,
)
from .services import aplicar_reserva_y_guardar, auditar_movimiento, validar_devolucion


class SolicitudMermaListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = SolicitudMermaSerializer
    permission_classes = [CanManageMermas]

    def get_queryset(self):
        queryset = SolicitudMerma.objects.select_related('id_articulo', 'solicitado_por')
        estado = self.request.query_params.get('estado')
        return queryset.filter(estado=estado) if estado else queryset

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        client_uuid = serializer.validated_data.get('client_uuid')
        if client_uuid:
            existente = SolicitudMerma.objects.filter(client_uuid=client_uuid).first()
            if existente:
                return Response(self.get_serializer(existente).data)
        try:
            self.perform_create(serializer)
        except IntegrityError:
            existente = SolicitudMerma.objects.filter(client_uuid=client_uuid).first()
            if not existente:
                raise
            return Response(self.get_serializer(existente).data)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @transaction.atomic
    def perform_create(self, serializer):
        datos = serializer.validated_data
        if datos['cantidad'] > datos['id_articulo'].stock_disponible:
            raise ValidationError({"cantidad": "Stock insuficiente para registrar la merma."})
        merma = serializer.save(solicitado_por=self.request.user)
        LogAuditoria.objects.create(
            usuario=self.request.user, tabla_afectada='logistica_solicitud_merma',
            tipo_operacion=LogAuditoria.OP_INSERT,
            valor_nuevo={'id_merma': merma.id, 'id_articulo': merma.id_articulo_id,
                         'cantidad': str(merma.cantidad), 'motivo': merma.motivo},
        )


class SolicitudMermaResolverAPIView(generics.GenericAPIView):
    queryset = SolicitudMerma.objects.all()
    serializer_class = ResolverMermaSerializer
    permission_classes = [CanResolverMermas]

    @transaction.atomic
    def post(self, request, pk, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        merma = get_object_or_404(SolicitudMerma.objects.select_for_update(), pk=pk)
        if merma.estado != SolicitudMerma.ESTADO_PENDIENTE:
            raise ValidationError({"estado": "La merma ya fue resuelta."})
        if merma.solicitado_por_id == request.user.pk:
            raise PermissionDenied("No puede autorizar su propia solicitud de merma.")

        merma.estado = serializer.validated_data['estado']
        merma.observacion = serializer.validated_data['observacion']
        merma.resuelto_por = request.user
        merma.fecha_resolucion = timezone.now()

        if merma.estado == SolicitudMerma.ESTADO_APROBADA:
            obra = Obra.objects.select_for_update().get(pk=merma.id_obra_id) if merma.id_obra_id else None
            articulo = Articulo.objects.select_for_update().get(pk=merma.id_articulo_id)
            if articulo.stock_disponible < merma.cantidad:
                raise ValidationError({"cantidad": f"Stock insuficiente. Disponible: {articulo.stock_disponible}"})
            articulo.stock_disponible -= merma.cantidad
            merma.movimiento = aplicar_reserva_y_guardar(articulo, obra, lambda: Cardex.objects.create(
                id_articulo=articulo, id_usuario=merma.solicitado_por, id_obra=obra,
                tipo_movimiento=Cardex.TIPO_MERMA, cantidad=merma.cantidad,
                precio_unitario=articulo.ultimo_costo, motivo=merma.motivo,
            ))
            auditar_movimiento(request.user, merma.movimiento, articulo, id_merma=merma.id)

        merma.save()
        LogAuditoria.objects.create(
            usuario=request.user, tabla_afectada='logistica_solicitud_merma',
            tipo_operacion=LogAuditoria.OP_UPDATE,
            valor_anterior={'id_merma': merma.id, 'estado': SolicitudMerma.ESTADO_PENDIENTE},
            valor_nuevo={'id_merma': merma.id, 'estado': merma.estado, 'observacion': merma.observacion},
        )
        return Response(SolicitudMermaSerializer(merma, context=self.get_serializer_context()).data)


class MermaEvidenciaUploadView(generics.CreateAPIView):
    queryset = SolicitudMerma.objects.none()
    serializer_class = EvidenciaHojaServicioUploadSerializer
    permission_classes = [CanManageMermas]
    parser_classes = [SafeMultiPartParser, SafeFormParser]
    http_method_names = ['post', 'options']

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        url = _guardar_archivo(request, serializer.validated_data['foto'], 'omega/evidencias', 'mermas')
        return Response({'url': url}, status=status.HTTP_201_CREATED)


class CambioMaterialCreateAPIView(generics.GenericAPIView):
    """Devolución del material original y egreso del reemplazo en una sola transacción."""
    serializer_class = CambioMaterialSerializer
    permission_classes = [CanRegistrarCambios]

    def _respuesta(self, devolucion, codigo):
        egreso = Cardex.objects.get(grupo_cambio=devolucion.grupo_cambio, tipo_movimiento=Cardex.TIPO_EGRESO)
        contexto = self.get_serializer_context()
        return Response({
            'grupo_cambio': str(devolucion.grupo_cambio),
            'devolucion': CardexSerializer(devolucion, context=contexto).data,
            'egreso': CardexSerializer(egreso, context=contexto).data,
        }, status=codigo)

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        client_uuid = serializer.validated_data.get('client_uuid')
        if client_uuid:
            existente = Cardex.objects.filter(client_uuid=client_uuid).first()
            if existente:
                if not existente.grupo_cambio:
                    raise ValidationError({"client_uuid": "El identificador pertenece a otra operación."})
                return self._respuesta(existente, status.HTTP_200_OK)
        return self._respuesta(self._registrar(serializer.validated_data), status.HTTP_201_CREATED)

    @transaction.atomic
    def _registrar(self, datos):
        usuario = self.request.user
        original = Cardex.objects.select_for_update().get(pk=datos['id_movimiento_original'].pk)
        if not original.id_obra_id:
            raise ValidationError({"id_movimiento_original": "Solo se puede cambiar material de un egreso a obra."})
        obra = bloquear_obra_operable(original.id_obra_id, usuario)
        ids = {original.id_articulo_id, datos['id_articulo_nuevo'].pk}
        articulos = {a.pk: a for a in Articulo.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
        devuelto = articulos[original.id_articulo_id]
        nuevo = articulos[datos['id_articulo_nuevo'].pk]
        validar_devolucion(original, devuelto.pk, datos['cantidad'])

        grupo = uuid.uuid4()
        comunes = {'id_usuario': usuario, 'id_obra': obra, 'grupo_cambio': grupo, 'motivo': datos['motivo']}

        devuelto.stock_disponible += datos['cantidad']
        devolucion = aplicar_reserva_y_guardar(devuelto, obra, lambda: Cardex.objects.create(
            id_articulo=devuelto, tipo_movimiento=Cardex.TIPO_DEVOLUCION, cantidad=datos['cantidad'],
            precio_unitario=original.precio_unitario, id_movimiento_original=original,
            client_uuid=datos.get('client_uuid'), **comunes,
        ))
        auditar_movimiento(usuario, devolucion, devuelto, grupo_cambio=str(grupo))

        if nuevo.stock_disponible < datos['cantidad_nueva']:
            raise ValidationError({"cantidad_nueva": f"Stock insuficiente. Disponible: {nuevo.stock_disponible}"})
        nuevo.stock_disponible -= datos['cantidad_nueva']
        egreso = aplicar_reserva_y_guardar(nuevo, obra, lambda: Cardex.objects.create(
            id_articulo=nuevo, tipo_movimiento=Cardex.TIPO_EGRESO, cantidad=datos['cantidad_nueva'],
            precio_unitario=nuevo.precio_lista_vigente, **comunes,
        ))
        auditar_movimiento(usuario, egreso, nuevo, grupo_cambio=str(grupo))
        return devolucion


class ConteoInventarioListCreateAPIView(generics.ListCreateAPIView):
    queryset = ConteoInventario.objects.select_related('id_articulo')
    serializer_class = ConteoInventarioSerializer
    permission_classes = [CanManageConteos]

    def create(self, request, *args, **kwargs):
        # 200 según el criterio de aceptación HU:04 (devuelve el resultado de la cuadratura).
        respuesta = super().create(request, *args, **kwargs)
        respuesta.status_code = status.HTTP_200_OK
        return respuesta

    @transaction.atomic
    def perform_create(self, serializer):
        articulo = Articulo.objects.select_for_update().get(pk=serializer.validated_data['id_articulo'].pk)
        diferencia = serializer.validated_data['stock_fisico'] - articulo.stock_disponible
        conteo = serializer.save(
            usuario=self.request.user, stock_sistema=articulo.stock_disponible, diferencia=diferencia,
            costo_unitario=articulo.ultimo_costo, valor_diferencia=int(round(diferencia * articulo.ultimo_costo)),
        )
        LogAuditoria.objects.create(
            usuario=self.request.user, tabla_afectada='logistica_conteo', tipo_operacion=LogAuditoria.OP_INSERT,
            valor_nuevo={'id_conteo': conteo.id, 'id_articulo': articulo.id, 'diferencia': str(diferencia),
                         'valor_diferencia': conteo.valor_diferencia},
        )
