from decimal import Decimal

from django.db import transaction, IntegrityError
from django.db.models import Sum
from rest_framework import generics, status
from rest_framework.exceptions import ValidationError, PermissionDenied
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from .models import Articulo, Cardex
from .serializers import ArticuloSerializer, CardexSerializer, ArticuloLookupSerializer
from core.permissions import CanReadArticulosOrWriteBodega, CanAccessCardex
from core.models import LogAuditoria, Rol
from obras.models import Obra, Presupuesto
from obras.services import ESTADOS_OBRA_CERRADA, bloquear_obra_operable, reserva_pendiente

MAX_STOCK = Decimal('99999999.99')


def _snapshot_articulo(articulo: Articulo) -> dict:
    return {
        'id_articulo': articulo.id, 'codigo_interno': articulo.codigo_interno, 'nombre': articulo.nombre,
        'precio_lista_vigente': articulo.precio_lista_vigente, 'stock_minimo': str(articulo.stock_minimo),
    }


class ArticuloLookupView(generics.ListAPIView):
    serializer_class = ArticuloLookupSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        usuario = self.request.user
        if not usuario.is_superuser and usuario.rol and usuario.rol.nombre_rol == Rol.TECNICO:
            raise PermissionDenied("No tiene permisos para consultar el catálogo de artículos.")
        return Articulo.objects.order_by('nombre')

class ArticuloListCreateAPIView(generics.ListCreateAPIView):
    queryset = Articulo.objects.all().order_by('id')
    serializer_class = ArticuloSerializer
    permission_classes = [CanReadArticulosOrWriteBodega]

    @transaction.atomic
    def perform_create(self, serializer):
        usuario = self.request.user
        es_bodega = (not usuario.is_superuser and usuario.rol and usuario.rol.nombre_rol == Rol.BODEGA)
        precio_intentado = serializer.validated_data.get('precio_lista_vigente', 0)
        if es_bodega:
            # Bodega no fija precio de lista: se fuerza a 0 hasta que exista un documento de compra.
            articulo = serializer.save(precio_lista_vigente=0)
            if precio_intentado:
                LogAuditoria.objects.create(
                    usuario=usuario, tabla_afectada='logistica_articulos',
                    tipo_operacion=LogAuditoria.OP_INSERT, valor_anterior=None,
                    valor_nuevo={
                        'id_articulo': articulo.id,
                        'evento': 'precio_lista_vigente forzado a 0 (Bodega sin documento de compra)',
                        'precio_lista_intentado': precio_intentado,
                    },
                )
        else:
            articulo = serializer.save()
        LogAuditoria.objects.create(
            usuario=self.request.user, tabla_afectada='logistica_articulos',
            tipo_operacion=LogAuditoria.OP_INSERT, valor_anterior=None,
            valor_nuevo=_snapshot_articulo(articulo),
        )

class ArticuloDetailAPIView(generics.RetrieveUpdateAPIView):
    queryset = Articulo.objects.all()
    serializer_class = ArticuloSerializer
    permission_classes = [CanReadArticulosOrWriteBodega]

    def get_queryset(self):
        # Bloquea la fila al editar para no pisar el stock de un Cardex concurrente.
        queryset = super().get_queryset()
        if self.request.method in ('PUT', 'PATCH'):
            queryset = queryset.select_for_update()
        return queryset

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    def perform_update(self, serializer):
        usuario = self.request.user
        es_bodega = (not usuario.is_superuser and usuario.rol and usuario.rol.nombre_rol == Rol.BODEGA)
        
        # Regla de negocio: Bodega no puede alterar el precio_lista_vigente sin un documento de compra
        if es_bodega and 'precio_lista_vigente' in serializer.validated_data:
            nuevo_precio = serializer.validated_data['precio_lista_vigente']
            if nuevo_precio != serializer.instance.precio_lista_vigente:
                raise PermissionDenied("Bodega no puede alterar el precio de lista manualmente sin documento de compra.")
        anterior = _snapshot_articulo(serializer.instance)
        nuevo = _snapshot_articulo(serializer.save())
        if nuevo != anterior:
            LogAuditoria.objects.create(
                usuario=usuario, tabla_afectada='logistica_articulos',
                tipo_operacion=LogAuditoria.OP_UPDATE, valor_anterior=anterior, valor_nuevo=nuevo,
            )

class CardexListCreateAPIView(generics.ListCreateAPIView):
    queryset = Cardex.objects.select_related('id_articulo', 'id_usuario', 'id_obra').all()
    serializer_class = CardexSerializer
    permission_classes = [CanAccessCardex]

    @transaction.atomic
    def perform_create(self, serializer):
        data = serializer.validated_data
        tipo = data['tipo_movimiento']
        cantidad = data['cantidad']
        usuario = self.request.user
        rol_actual = usuario.rol.nombre_rol if usuario.rol else None
        
        # Validaciones de perfil vs tipo de movimiento
        if not usuario.is_superuser:
         if rol_actual == Rol.TECNICO:
             if tipo != Cardex.TIPO_EGRESO:
                 raise PermissionDenied("El perfil Técnico solo puede registrar egresos de material en obra.")
             obra = data.get('id_obra')
             if obra and obra.id_tecnico_id != usuario.id_usuario:
                 raise PermissionDenied("No puede imputar materiales a una obra asignada a otro técnico.")

         if tipo == Cardex.TIPO_REVERSA and rol_actual != Rol.ADMIN_GENERAL:
             raise PermissionDenied("Solo el Administrador General puede ejecutar movimientos de Reversa.")

        # Orden de bloqueo: obra -> artículo (igual que al cerrar una obra).
        obra = data.get('id_obra')
        mov_original = None
        if tipo == Cardex.TIPO_REVERSA:
            mov_original = Cardex.objects.select_for_update().get(pk=data['id_movimiento_original'].pk)
            obra = mov_original.id_obra
        if obra:
            if tipo == Cardex.TIPO_EGRESO:
                obra = bloquear_obra_operable(obra.pk, usuario)
            else:
                obra = Obra.objects.select_for_update().get(pk=obra.pk)

        try:
            articulo = Articulo.objects.select_for_update().get(id=data['id_articulo'].id)
        except Articulo.DoesNotExist:
            raise ValidationError({"id_articulo": "El artículo no existe."})

        if tipo in [Cardex.TIPO_EGRESO, Cardex.TIPO_MERMA]:
            if articulo.stock_disponible < cantidad:
                raise ValidationError({"cantidad": f"Stock insuficiente. Disponible: {articulo.stock_disponible}"})
            articulo.stock_disponible -= cantidad
        elif tipo in [Cardex.TIPO_INGRESO, Cardex.TIPO_DEVOLUCION]:
            articulo.stock_disponible += cantidad
        elif tipo == Cardex.TIPO_REVERSA:
            if mov_original.tipo_movimiento in [Cardex.TIPO_REVERSA, Cardex.TIPO_CAMBIO]:
                raise ValidationError({"id_movimiento_original": "Este tipo de movimiento no admite reversa."})
            if mov_original.id_articulo_id != articulo.id:
                raise ValidationError({"id_articulo": "El artículo no coincide con el del movimiento original."})
            reversado = mov_original.reversas.filter(
                tipo_movimiento=Cardex.TIPO_REVERSA,
            ).aggregate(total=Sum('cantidad'))['total'] or Decimal('0.00')
            if cantidad > mov_original.cantidad - reversado:
                raise ValidationError({"cantidad": f"Solo quedan {mov_original.cantidad - reversado} por reversar."})
            if mov_original.tipo_movimiento in [Cardex.TIPO_EGRESO, Cardex.TIPO_MERMA]:
                articulo.stock_disponible += cantidad
            else:
                if articulo.stock_disponible < cantidad:
                    raise ValidationError({"cantidad": "Stock insuficiente para reversar este ingreso."})
                articulo.stock_disponible -= cantidad
        
        if articulo.stock_disponible > MAX_STOCK:
            raise ValidationError({"cantidad": "El stock resultante excede el máximo permitido."})

        # Valorizar egresos al último precio de lista; las reversas heredan obra y precio del original
        extra = {}
        if tipo == Cardex.TIPO_EGRESO:
            precio_aplicado = articulo.precio_lista_vigente
        elif tipo == Cardex.TIPO_REVERSA:
            precio_aplicado = mov_original.precio_unitario
            extra['id_obra'] = obra
        else:
            precio_aplicado = data['precio_unitario']

        presupuesto = obra.id_presupuesto if obra and obra.estado not in ESTADOS_OBRA_CERRADA else None
        if presupuesto and presupuesto.estado != Presupuesto.ESTADO_APROBADO:
            presupuesto = None
        pendiente_antes = reserva_pendiente(presupuesto.pk, articulo.pk) if presupuesto else None

        movimiento = serializer.save(id_usuario=usuario, precio_unitario=precio_aplicado, **extra)

        if presupuesto:
            ajuste = reserva_pendiente(presupuesto.pk, articulo.pk) - pendiente_antes
            articulo.stock_comprometido = max(articulo.stock_comprometido + ajuste, Decimal('0.00'))
        articulo.save()
        
        LogAuditoria.objects.create(
            usuario=usuario,
            tabla_afectada='logistica_cardex',
            tipo_operacion=LogAuditoria.OP_REVERSA if mov_original else LogAuditoria.OP_INSERT,
            valor_anterior=None,
            valor_nuevo={
                'id_movimiento_original': mov_original.id if mov_original else None,
                'motivo_reversa': movimiento.motivo_reversa,
                'id_movimiento': movimiento.id,
                'id_articulo': articulo.id,
                'id_obra': movimiento.id_obra_id,
                'tipo_movimiento': tipo,
                'cantidad': float(cantidad),
                'stock_resultante': float(articulo.stock_disponible)
            }
        )

    def _respuesta_existente(self, existente):
        usuario = self.request.user
        if (not usuario.is_superuser and usuario.rol and usuario.rol.nombre_rol == Rol.TECNICO
                and existente.id_usuario_id != usuario.pk):
            raise PermissionDenied("Ese movimiento pertenece a otro usuario.")
        return Response(self.get_serializer(existente).data, status=status.HTTP_200_OK)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        client_uuid = serializer.validated_data.get('client_uuid')
        if client_uuid:
            existente = Cardex.objects.select_related(
                'id_articulo', 'id_usuario', 'id_obra'
            ).filter(client_uuid=client_uuid).first()
            if existente:
                return self._respuesta_existente(existente)

        try:
            self.perform_create(serializer)
        except IntegrityError:
            # Respaldo ante dos reintentos simultáneos en el mismo milisegundo
            if client_uuid:
                existente = Cardex.objects.get(client_uuid=client_uuid)
                return self._respuesta_existente(existente)
            raise

        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)