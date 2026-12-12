"""
Serializadores explícitos para el módulo de Logística y Cardex.
"""
from rest_framework import serializers

from core.models import Rol
from .models import Articulo, Cardex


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
        ]
        read_only_fields = [
            'id',
            'stock_disponible',
            'stock_comprometido',
            'ultimo_costo',
        ]

    def to_representation(self, instance):
        return _ocultar_costos(self, super().to_representation(instance), ('ultimo_costo', 'precio_lista_vigente'))

    def validate_precio_lista_vigente(self, value: int) -> int:
        if value < 0:
            raise serializers.ValidationError("El precio de lista no puede ser negativo.")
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
        ]
        read_only_fields = [
            'id',
            'articulo_nombre',
            'id_usuario',
            'usuario_username',
            'fecha_movimiento',
        ]

    def to_representation(self, instance):
        return _ocultar_costos(self, super().to_representation(instance), ('precio_unitario',))

    def validate(self, data: dict) -> dict:
        tipo = data.get('tipo_movimiento')

        if data.get('cantidad') is not None and data['cantidad'] <= 0:
            raise serializers.ValidationError({"cantidad": "La cantidad debe ser mayor a 0."})
        if data.get('precio_unitario') is not None and data['precio_unitario'] < 0:
            raise serializers.ValidationError({"precio_unitario": "El precio unitario no puede ser negativo."})
        if tipo != Cardex.TIPO_REVERSA:
            data.pop('id_movimiento_original', None)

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