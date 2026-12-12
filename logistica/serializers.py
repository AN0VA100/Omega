"""
Serializadores explícitos para el módulo de Logística y Cardex.
"""
from decimal import Decimal

from rest_framework import serializers

from core.models import Rol
from core.security import es_url_publica
from .models import Articulo, Cardex, ConteoInventario, SolicitudMerma


def _ocultar_costos(serializer, datos: dict, campos: tuple) -> dict:
    """El perfil Técnico nunca recibe costos ni precios."""
    request = serializer.context.get('request')
    usuario = getattr(request, 'user', None)
    if usuario and not usuario.is_superuser and getattr(usuario, 'rol', None) and usuario.rol.nombre_rol == Rol.TECNICO:
        for campo in campos:
            datos.pop(campo, None)
    return datos


class ArticuloLookupSerializer(serializers.ModelSerializer):
    class Meta:
        model = Articulo
        fields = [
            'id',
            'codigo_interno',
            'nombre',
            'unidad_medida',
            'stock_disponible',
            'ultimo_costo',
        ]

class ArticuloSerializer(serializers.ModelSerializer):
    """Serializador explícito para el catálogo de artículos."""

    def validate_nombre(self, value: str) -> str:
        repetidos = Articulo.objects.filter(nombre__iexact=value)
        if self.instance:
            repetidos = repetidos.exclude(pk=self.instance.pk)
        if repetidos.exists() and (not self.instance or self.instance.nombre.lower() != value.lower()):
            raise serializers.ValidationError("Ya existe un artículo con ese nombre.")
        return value

    class Meta:
        model = Articulo
        fields = [
            'id',
            'codigo_interno',
            'codigo_barras',
            'nombre',
            'categoria',
            'unidad_medida',
            'ubicacion',
            'stock_disponible',
            'stock_comprometido',
            'stock_minimo',
            'ultimo_costo',
            'precio_lista_vigente',
            'margen_porcentaje',
        ]
        read_only_fields = [
            'id',
            'stock_disponible',
            'stock_comprometido',
            'ultimo_costo',
        ]

    def to_representation(self, instance):
        return _ocultar_costos(self, super().to_representation(instance), ('ultimo_costo', 'precio_lista_vigente', 'margen_porcentaje'))

    def validate_precio_lista_vigente(self, value: int) -> int:
        if value < 0:
            raise serializers.ValidationError("El precio de lista no puede ser negativo.")
        return value

    def validate_margen_porcentaje(self, value):
        if value < 0:
            raise serializers.ValidationError("El margen no puede ser negativo.")
        return value

    def validate_stock_minimo(self, value):
        if value < 0:
            raise serializers.ValidationError("El stock mínimo no puede ser negativo.")
        return value


class CardexSerializer(serializers.ModelSerializer):
    """Serializador explícito para los movimientos inmutables del Cardex."""
    articulo_nombre = serializers.CharField(source='id_articulo.nombre', read_only=True)
    usuario_username = serializers.CharField(source='id_usuario.username', read_only=True)
    client_uuid = serializers.UUIDField(required=False, allow_null=True)
    class Meta:
        model = Cardex
        fields = [
            'id',
            'id_articulo',
            'client_uuid',
            'articulo_nombre',
            'id_usuario',
            'usuario_username',
            'id_obra',
            'tipo_movimiento',
            'cantidad',
            'precio_unitario',
            'fecha_movimiento',
            'motivo_reversa',
            'id_movimiento_original',
            'motivo',
            'area',
            'responsable',
            'grupo_cambio',
        ]
        read_only_fields = [
            'id',
            'articulo_nombre',
            'id_usuario',
            'usuario_username',
            'fecha_movimiento',
            'grupo_cambio',
        ]
        # El servidor valoriza egresos, devoluciones, reversas y usos internos.
        extra_kwargs = {'precio_unitario': {'required': False}}

    def to_representation(self, instance):
        return _ocultar_costos(self, super().to_representation(instance), ('precio_unitario',))

    def validate(self, data: dict) -> dict:
        tipo = data.get('tipo_movimiento')

        if data.get('cantidad') is not None and data['cantidad'] <= 0:
            raise serializers.ValidationError({"cantidad": "La cantidad debe ser mayor a 0."})
        if data.get('precio_unitario') is not None and data['precio_unitario'] < 0:
            raise serializers.ValidationError({"precio_unitario": "El precio unitario no puede ser negativo."})
        if tipo not in (Cardex.TIPO_REVERSA, Cardex.TIPO_DEVOLUCION):
            data.pop('id_movimiento_original', None)
        if tipo == Cardex.TIPO_INGRESO and data.get('precio_unitario') is None:
            raise serializers.ValidationError({"precio_unitario": "Este campo es requerido."})

        if tipo == Cardex.TIPO_DEVOLUCION and not data.get('id_movimiento_original'):
            raise serializers.ValidationError(
                {"id_movimiento_original": "Debe indicar el egreso que se está devolviendo."})

        if tipo == Cardex.TIPO_USO_INTERNO:
            if data.get('id_obra'):
                raise serializers.ValidationError({"id_obra": "El uso interno no se asocia a una obra."})
            for campo in ('area', 'responsable'):
                if not (data.get(campo) or '').strip():
                    raise serializers.ValidationError({campo: "Obligatorio para uso interno."})
            if len((data.get('motivo') or '').strip()) < 5:
                raise serializers.ValidationError({"motivo": "Indique un motivo de al menos 5 caracteres."})

        # 1. Validación de Egresos
        if tipo == Cardex.TIPO_EGRESO and not data.get('id_obra'):
            raise serializers.ValidationError(
                {"id_obra": "El ID de la obra es obligatorio para registrar un Egreso."}
            )

        # 2. Validación de Reversas
        if tipo == Cardex.TIPO_REVERSA:
            if not data.get('id_movimiento_original'):
                raise serializers.ValidationError(
                    {"id_movimiento_original": "Debe indicar el movimiento original a reversar."}
                )
            if not data.get('motivo_reversa') or len(data.get('motivo_reversa').strip()) < 5:
                raise serializers.ValidationError(
                    {"motivo_reversa": "Debe proveer una justificación detallada para la reversa."}
                )

        return data


class ArticuloDetalleSerializer(ArticuloSerializer):
    """Ficha con los tres últimos precios de compra."""
    ultimos_precios = serializers.SerializerMethodField()

    class Meta(ArticuloSerializer.Meta):
        fields = ArticuloSerializer.Meta.fields + ['ultimos_precios']

    def get_ultimos_precios(self, obj) -> list:
        lineas = (obj.detallecompra_set.exclude(id_documento__tipo_documento='Nota de Crédito')
                  .select_related('id_documento').order_by('-id_documento__fecha_ingreso', '-id')[:3])
        return [{'fecha': str(d.id_documento.fecha_ingreso), 'costo_neto': d.costo_neto_final} for d in lineas]

    def to_representation(self, instance):
        return _ocultar_costos(self, super().to_representation(instance), ('ultimos_precios',))


class SolicitudMermaSerializer(serializers.ModelSerializer):
    solicitado_por_username = serializers.CharField(source='solicitado_por.username', read_only=True)
    client_uuid = serializers.UUIDField(required=False, allow_null=True)
    cantidad = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('0.01'))
    articulo_nombre = serializers.CharField(source='id_articulo.nombre', read_only=True)

    class Meta:
        model = SolicitudMerma
        fields = [
            'id', 'client_uuid', 'id_articulo', 'articulo_nombre', 'id_obra', 'cantidad', 'motivo',
            'ruta_fotografia', 'estado', 'observacion', 'solicitado_por', 'solicitado_por_username', 'resuelto_por',
            'fecha_solicitud', 'fecha_resolucion', 'movimiento',
        ]
        read_only_fields = [
            'id', 'estado', 'observacion', 'solicitado_por', 'resuelto_por',
            'fecha_solicitud', 'fecha_resolucion', 'movimiento',
        ]

    def validate_motivo(self, value):
        if len(value.strip()) < 5:
            raise serializers.ValidationError("Indique un motivo de al menos 5 caracteres.")
        return value.strip()

    def validate_ruta_fotografia(self, value):
        request = self.context.get('request')
        if not es_url_publica(value, request.get_host() if request else None):
            raise serializers.ValidationError("La URL de la fotografía no está permitida.")
        return value


class ResolverMermaSerializer(serializers.Serializer):
    estado = serializers.ChoiceField(choices=[SolicitudMerma.ESTADO_APROBADA, SolicitudMerma.ESTADO_RECHAZADA])
    observacion = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')


class CambioMaterialSerializer(serializers.Serializer):
    client_uuid = serializers.UUIDField(required=False, allow_null=True)
    id_movimiento_original = serializers.PrimaryKeyRelatedField(queryset=Cardex.objects.all())
    id_articulo_nuevo = serializers.PrimaryKeyRelatedField(queryset=Articulo.objects.all())
    cantidad = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('0.01'))
    cantidad_nueva = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('0.01'))
    motivo = serializers.CharField(min_length=5, max_length=500)


class ConteoInventarioSerializer(serializers.ModelSerializer):
    stock_fisico = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('0'))
    articulo_nombre = serializers.CharField(source='id_articulo.nombre', read_only=True)
    codigo_interno = serializers.CharField(source='id_articulo.codigo_interno', read_only=True)

    class Meta:
        model = ConteoInventario
        fields = [
            'id', 'id_articulo', 'codigo_interno', 'articulo_nombre', 'stock_sistema', 'stock_fisico',
            'diferencia', 'costo_unitario', 'valor_diferencia', 'usuario', 'fecha',
        ]
        read_only_fields = [
            'id', 'stock_sistema', 'diferencia', 'costo_unitario', 'valor_diferencia', 'usuario', 'fecha',
        ]
