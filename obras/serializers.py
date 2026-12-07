"""
Serializadores explícitos para el módulo Obras.
"""
import re
from rest_framework import serializers
from .models import (
    ClienteMandante,
    ContactoCliente,
    Presupuesto,
    DetallePresupuesto,
    Obra,
    GastoObra,
    PagoObra,
    HojaServicio,
    HorasTrabajadas,
)
from .services import (
    calcular_subtotal_detalle,
    calcular_analisis_teorico_presupuesto,
    recalcular_totales_presupuesto,
)


def validar_rut_chileno(value: str) -> str:
    if not re.match(r'^\d{7,8}-[kK0-9]$', value):
        raise serializers.ValidationError("Formato de RUT inválido. Utilice el formato 12345678-9.")
    return value


def _obtener_nombre_usuario(usuario) -> str | None:
    if not usuario:
        return None
    return getattr(usuario, 'nombre', None) or usuario.get_full_name() or getattr(usuario, 'email', str(usuario))


class ObraActivaLookupSerializer(serializers.ModelSerializer):
    label = serializers.SerializerMethodField(read_only=True)
    cliente = serializers.CharField(source='id_cliente.razon_social', read_only=True)

    class Meta:
        model = Obra
        fields = ['id', 'label', 'cliente', 'tipo_servicio']

    def get_label(self, obj: Obra) -> str:
        return f"Obra #{obj.id} - {obj.id_cliente.razon_social} ({obj.tipo_servicio})"

class ContactoClienteSerializer(serializers.ModelSerializer):
    rut = serializers.CharField(max_length=12, validators=[validar_rut_chileno])

    class Meta:
        model = ContactoCliente
        fields = ['id', 'id_cliente', 'nombre', 'rut', 'cargo', 'email', 'telefono']


class ClienteMandanteSerializer(serializers.ModelSerializer):
    contactos = ContactoClienteSerializer(many=True, read_only=True)

    class Meta:
        model = ClienteMandante
        fields = ['id', 'rut', 'razon_social', 'giro', 'contactos']


class DetallePresupuestoSerializer(serializers.ModelSerializer):
    subtotal_costo = serializers.SerializerMethodField(read_only=True)
    articulo_nombre = serializers.CharField(source='articulo.nombre', read_only=True)
    descripcion = serializers.CharField(max_length=255, required=False, allow_blank=True)
    analisis_teorico = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = DetallePresupuesto
        fields = [
            'id', 'presupuesto', 'tipo_item', 'articulo', 'articulo_nombre',
            'descripcion', 'cantidad', 'costo_unitario_estimado', 'subtotal_costo', 'analisis_teorico',
        ]
        read_only_fields = ['id', 'presupuesto', 'subtotal_costo', 'analisis_teorico']

    def get_subtotal_costo(self, obj: DetallePresupuesto) -> int:
        return calcular_subtotal_detalle(obj)

    def get_analisis_teorico(self, obj: DetallePresupuesto) -> dict:
        return calcular_analisis_teorico_presupuesto(obj.presupuesto)

    def validate(self, attrs):
        tipo_item = attrs.get('tipo_item', getattr(self.instance, 'tipo_item', None))
        articulo = attrs.get('articulo', getattr(self.instance, 'articulo', None))
        cantidad = attrs.get('cantidad', getattr(self.instance, 'cantidad', None))
        costo_unitario = attrs.get('costo_unitario_estimado', 0)
        descripcion = (attrs.get('descripcion') or '').strip()

        if cantidad is not None and cantidad <= 0:
            raise serializers.ValidationError({"cantidad": "La cantidad debe ser mayor a 0."})

        if costo_unitario is not None and costo_unitario < 0:
            raise serializers.ValidationError({"costo_unitario_estimado": "El costo unitario no puede ser negativo."})

        if tipo_item == DetallePresupuesto.TIPO_MATERIAL:
            if not articulo:
                raise serializers.ValidationError({"articulo": "Debe seleccionar un artículo de bodega cuando el ítem es de tipo MATERIAL."})
            if not costo_unitario:
                attrs['costo_unitario_estimado'] = articulo.ultimo_costo or 0

        if not descripcion:
            if articulo:
                attrs['descripcion'] = articulo.nombre
            else:
                raise serializers.ValidationError({"descripcion": "Debe ingresar una descripción para el ítem."})

        return attrs


class PresupuestoSerializer(serializers.ModelSerializer):
    detalles = DetallePresupuestoSerializer(many=True, read_only=True)
    analisis_teorico = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Presupuesto
        fields = [
            'id', 'id_cliente', 'estado', 'costo_teorico_total', 'precio_venta_neto',
            'iva_estimado', 'monto_total', 'margen_objetivo_porcentaje',
            'factor_imprevistos_porcentaje', 'detalles', 'analisis_teorico',
        ]
        read_only_fields = ['id', 'costo_teorico_total', 'iva_estimado', 'monto_total', 'detalles', 'analisis_teorico']

    def get_analisis_teorico(self, obj: Presupuesto) -> dict:
        return calcular_analisis_teorico_presupuesto(obj)

    def validate_precio_venta_neto(self, value: int) -> int:
        if value < 0:
            raise serializers.ValidationError("El precio de venta neto no puede ser negativo.")
        return value

    def create(self, validated_data):
        presupuesto = super().create(validated_data)
        return recalcular_totales_presupuesto(presupuesto, persistir=True)

    def update(self, instance, validated_data):
        presupuesto = super().update(instance, validated_data)
        return recalcular_totales_presupuesto(presupuesto, persistir=True)


class SugerirPrecioSerializer(serializers.Serializer):
    margen_objetivo = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)
    imprevistos = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)
    aplicar = serializers.BooleanField(default=False)


class AprobarPresupuestoSerializer(serializers.Serializer):
    tecnico_id = serializers.IntegerField(required=False, allow_null=True)
    tipo_servicio = serializers.CharField(max_length=100, required=True)
    fecha_vencimiento_cuenta = serializers.DateField(required=False, allow_null=True)


class GastoObraSerializer(serializers.ModelSerializer):
    registrado_por_nombre = serializers.SerializerMethodField(read_only=True)
    aprobado_por_nombre = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = GastoObra
        fields = [
            'id', 'obra', 'categoria', 'descripcion', 'monto', 'fecha_gasto',
            'numero_documento', 'ruta_comprobante', 'estado_aprobacion',
            'registrado_por', 'registrado_por_nombre', 'aprobado_por', 'aprobado_por_nombre', 'creado_en',
        ]
        read_only_fields = ['id', 'obra', 'estado_aprobacion', 'registrado_por', 'aprobado_por', 'creado_en']

    def get_registrado_por_nombre(self, obj: GastoObra) -> str | None:
        return _obtener_nombre_usuario(obj.registrado_por)

    def get_aprobado_por_nombre(self, obj: GastoObra) -> str | None:
        return _obtener_nombre_usuario(obj.aprobado_por)

    def validate_monto(self, value: int) -> int:
        if value <= 0:
            raise serializers.ValidationError("El monto del gasto debe ser mayor a $0 CLP.")
        return value


class ValidarGastoObraSerializer(serializers.Serializer):
    estado_aprobacion = serializers.ChoiceField(choices=[GastoObra.ESTADO_APROBADO, GastoObra.ESTADO_RECHAZADO])


class PagoObraSerializer(serializers.ModelSerializer):
    registrado_por_nombre = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = PagoObra
        fields = [
            'id', 'cuenta', 'tipo_pago', 'monto', 'fecha_pago', 'medio_pago',
            'referencia_comprobante', 'estado', 'motivo_anulacion',
            'registrado_por', 'registrado_por_nombre', 'creado_en',
        ]
        read_only_fields = ['id', 'cuenta', 'estado', 'motivo_anulacion', 'registrado_por', 'creado_en']

    def get_registrado_por_nombre(self, obj: PagoObra) -> str | None:
        return _obtener_nombre_usuario(obj.registrado_por)

    def validate_monto(self, value: int) -> int:
        if value <= 0:
            raise serializers.ValidationError("El monto del pago debe ser mayor a $0 CLP.")
        return value


class AnularPagoObraSerializer(serializers.Serializer):
    motivo_anulacion = serializers.CharField(required=True, allow_blank=False)

    def validate_motivo_anulacion(self, value: str) -> str:
        if len(value.strip()) < 5:
            raise serializers.ValidationError("Debe indicar un motivo detallado de al menos 5 caracteres.")
        return value.strip()


class HojaServicioSerializer(serializers.ModelSerializer):
    client_uuid = serializers.UUIDField(required=False, allow_null=True)

    class Meta:
        model = HojaServicio
        fields = ['id', 'client_uuid', 'id_obra', 'fecha_servicio', 'ruta_fotografia', 'firma_canvas_base64', 'estado_firma']
        read_only_fields = ['id', 'fecha_servicio']


class HorasTrabajadasSerializer(serializers.ModelSerializer):
    class Meta:
        model = HorasTrabajadas
        fields = ['id', 'id_obra', 'id_tecnico', 'cantidad_horas', 'costo_hora']


class ObraSerializer(serializers.ModelSerializer):
    class Meta:
        model = Obra
        fields = ['id', 'id_presupuesto', 'id_cliente', 'id_tecnico', 'tipo_servicio', 'estado', 'fecha_creacion']
        read_only_fields = ['id', 'fecha_creacion']