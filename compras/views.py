"""
Lógica transaccional para Compras e integración con Inventario.
"""
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from core.models import LogAuditoria
from logistica.models import Articulo, Cardex
from .models import ContactoProveedor, DocumentoCompra, PagoCompra, Proveedor
from .permissions import CanAccessCompras, CanManagePagosCompra
from .serializers import (
    AnularPagoCompraSerializer,
    ContactoProveedorSerializer,
    DocumentoCompraSerializer,
    PagoCompraSerializer,
    ProveedorSerializer,
)
from .services import anular_pago_documento, obtener_resumen_cuenta_documento, registrar_pago_documento


def _auditar(usuario, tabla, operacion, anterior=None, nuevo=None):
    LogAuditoria.objects.create(
        usuario=usuario, tabla_afectada=tabla, tipo_operacion=operacion,
        valor_anterior=anterior, valor_nuevo=nuevo,
    )


class ContactoProveedorListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = ContactoProveedorSerializer
    permission_classes = [CanAccessCompras]

    def get_queryset(self):
        queryset = ContactoProveedor.objects.all().order_by('id')
        id_proveedor = self.request.query_params.get('id_proveedor')
        if id_proveedor is not None:
            if not (id_proveedor.isascii() and id_proveedor.isdigit()):
                raise ValidationError({"id_proveedor": "El parámetro id_proveedor debe ser un entero positivo."})
            queryset = queryset.filter(id_proveedor=int(id_proveedor))
        return queryset

    @transaction.atomic
    def perform_create(self, serializer):
        serializer.save()
        _auditar(self.request.user, 'compras_contacto_proveedor', LogAuditoria.OP_INSERT, nuevo=dict(serializer.data))


class ContactoProveedorDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    queryset = ContactoProveedor.objects.all()
    serializer_class = ContactoProveedorSerializer
    permission_classes = [CanAccessCompras]

    @transaction.atomic
    def perform_update(self, serializer):
        anterior = dict(self.get_serializer(serializer.instance).data)
        serializer.save()
        _auditar(self.request.user, 'compras_contacto_proveedor', LogAuditoria.OP_UPDATE,
                 anterior=anterior, nuevo=dict(serializer.data))

    @transaction.atomic
    def perform_destroy(self, instance):
        anterior = dict(self.get_serializer(instance).data)
        instance.delete()
        _auditar(self.request.user, 'compras_contacto_proveedor', 'DELETE', anterior=anterior)


class ProveedorListCreateAPIView(generics.ListCreateAPIView):
    queryset = Proveedor.objects.prefetch_related('contactos').all().order_by('id')
    serializer_class = ProveedorSerializer
    permission_classes = [CanAccessCompras]

    @transaction.atomic
    def perform_create(self, serializer):
        proveedor = serializer.save()
        _auditar(self.request.user, 'compras_proveedor', LogAuditoria.OP_INSERT,
                 nuevo={'id_proveedor': proveedor.id, 'rut': proveedor.rut, 'razon_social': proveedor.razon_social})


class DocumentoCompraListCreateAPIView(generics.ListCreateAPIView):
    queryset = (
        DocumentoCompra.objects.prefetch_related('detalles', 'pagos')
        .annotate(total_pagado_db=Coalesce(Sum('pagos__monto', filter=Q(pagos__estado=PagoCompra.ESTADO_ACTIVO)), 0))
        .all()
        .order_by('-fecha_ingreso')
    )
    serializer_class = DocumentoCompraSerializer
    permission_classes = [CanAccessCompras]

    @transaction.atomic
    def perform_create(self, serializer):
        """Guarda el documento con sus cálculos backend y afecta al Cardex atómicamente."""
        documento = serializer.save()
        usuario = self.request.user

        for detalle in documento.detalles.all():
            try:
                articulo = Articulo.objects.select_for_update().get(id=detalle.id_articulo_id)
            except Articulo.DoesNotExist:
                raise ValidationError({"id_articulo": f"El artículo ID {detalle.id_articulo_id} no existe."})

            if documento.tipo_documento == DocumentoCompra.TIPO_NOTA_CREDITO:
                if articulo.stock_disponible < detalle.cantidad:
                    raise ValidationError({"cantidad": f"Stock insuficiente en '{articulo.nombre}' para procesar Nota de Crédito."})
                articulo.stock_disponible -= detalle.cantidad
                tipo_mov = Cardex.TIPO_DEVOLUCION
            else:
                articulo.stock_disponible += detalle.cantidad
                if articulo.stock_disponible > Decimal('99999999.99'):
                    raise ValidationError({"cantidad": "El stock resultante excede el máximo permitido."})
                tipo_mov = Cardex.TIPO_INGRESO
                articulo.ultimo_costo = detalle.costo_neto_final

            precio_anterior = articulo.precio_lista_vigente
            articulo.precio_lista_vigente = documento.precios_lista.get(articulo.pk, precio_anterior)

            articulo.save()

            movimiento = Cardex.objects.create(
                id_articulo=articulo,
                id_usuario=usuario,
                tipo_movimiento=tipo_mov,
                cantidad=detalle.cantidad,
                precio_unitario=detalle.costo_neto_final,
            )

            LogAuditoria.objects.create(
                usuario=usuario,
                tabla_afectada='compras_documento_cardex',
                tipo_operacion=LogAuditoria.OP_INSERT,
                valor_anterior={'precio_lista_vigente': precio_anterior},
                valor_nuevo={
                    'precio_lista_vigente': articulo.precio_lista_vigente,
                    'id_documento': documento.id,
                    'id_movimiento_cardex': movimiento.id,
                    'id_articulo': articulo.id,
                    'costo_neto_final': detalle.costo_neto_final,
                    'stock_resultante': float(articulo.stock_disponible),
                },
            )


class PagoCompraListCreateView(generics.ListCreateAPIView):
    serializer_class = PagoCompraSerializer
    permission_classes = [CanManagePagosCompra]

    def get_queryset(self):
        return PagoCompra.objects.filter(documento_id=self.kwargs['documento_id']).select_related('registrado_por').order_by('-fecha_pago', '-id')

    def list(self, request, *args, **kwargs):
        documento = get_object_or_404(DocumentoCompra, pk=self.kwargs['documento_id'])
        resumen = obtener_resumen_cuenta_documento(documento)
        serializer = self.get_serializer(self.get_queryset(), many=True)
        return Response({
            'documento_id': documento.id,
            'folio': documento.folio,
            'total_final': documento.total_final,
            'total_pagado': resumen['total_pagado'],
            'saldo_pendiente': resumen['saldo_pendiente'],
            'estado_pago': documento.estado_pago,
            'esta_vencido': resumen['esta_vencido'],
            'pagos': serializer.data,
        })

    def create(self, request, *args, **kwargs):
        documento = get_object_or_404(DocumentoCompra, pk=self.kwargs['documento_id'])
        serializer = self.get_serializer(data=request.data, context={'request': request, 'documento': documento})
        serializer.is_valid(raise_exception=True)

        pago, resumen = registrar_pago_documento(documento_id=documento.id, validated_data=serializer.validated_data, usuario=request.user)
        return Response({
            'pago': self.get_serializer(pago).data,
            'total_pagado': resumen['total_pagado'],
            'saldo_pendiente': resumen['saldo_pendiente'],
            'estado_pago': resumen['estado_pago'],
        }, status=status.HTTP_201_CREATED)


class PagoCompraAnularView(generics.GenericAPIView):
    queryset = PagoCompra.objects.all()
    serializer_class = AnularPagoCompraSerializer
    permission_classes = [CanManagePagosCompra]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        resumen = anular_pago_documento(pago_id=self.kwargs['pago_id'], motivo_anulacion=serializer.validated_data['motivo_anulacion'], usuario=request.user)
        return Response({
            'detail': 'Pago anulado correctamente.',
            'saldo_pendiente': resumen['saldo_pendiente'],
            'estado_pago': resumen['estado_pago'],
        }, status=status.HTTP_200_OK)