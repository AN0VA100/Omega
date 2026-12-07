"""
Serializadores explícitos para el módulo de Compras.
"""
import re
from decimal import Decimal
from rest_framework import serializers
from .models import Proveedor, ContactoProveedor, DocumentoCompra, DetalleCompra, PagoCompra
from .services import calcular_costo_neto_cascada, obtener_resumen_cuenta_documento


def validar_rut_chileno(value: str) -> str:
    """Valida el formato básico del RUT (ej: 12345678-9 o 1234567-K)."""
    if not re.match(r'^\d{7,8}-[kK0-9]$', value):
        raise serializers.ValidationError("Formato de RUT inválido. Utilice el formato 12345678-9.")
    return value


def _obtener_nombre_usuario(usuario) -> str | None:
    if not usuario:
        return None
    return getattr(usuario, 'nombre', None) or usuario.get_full_name() or getattr(usuario, 'email', str(usuario))


class ContactoProveedorSerializer(serializers.ModelSerializer):
    rut = serializers.CharField(max_length=12, validators=[validar_rut_chileno])

    class Meta:
        model = ContactoProveedor
        fields = ['id', 'id_proveedor', 'nombre', 'rut', 'cargo', 'email', 'telefono']


class ProveedorSerializer(serializers.ModelSerializer):
    contactos = ContactoProveedorSerializer(many=True, read_only=True)

    class Meta:
        model = Proveedor
        fields = ['id', 'rut', 'razon_social', 'direccion', 'banco', 'tipo_cuenta', 'numero_cuenta', 'email_pagos', 'contactos']


class DetalleCompraSerializer(serializers.ModelSerializer):
    class Meta:
        model = DetalleCompra
        fields = ['id', 'id_articulo', 'cantidad', 'costo_base', 'descuento_1', 'descuento_2', 'descuento_3', 'costo_neto_final']
        read_only_fields = ['id', 'costo_neto_final']


class PagoCompraSerializer(serializers.ModelSerializer):
    registrado_por_nombre = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = PagoCompra
        fields = [
            'id', 'documento', 'tipo_pago', 'monto', 'fecha_pago', 'medio_pago',
            'referencia_comprobante', 'estado', 'motivo_anulacion',
            'registrado_por', 'registrado_por_nombre', 'creado_en',
        ]
        read_only_fields = ['id', 'documento', 'estado', 'motivo_anulacion', 'registrado_por', 'creado_en']

    def get_registrado_por_nombre(self, obj: PagoCompra) -> str | None:
        return _obtener_nombre_usuario(obj.registrado_por)

    def validate_monto(self, value: int) -> int:
        if value <= 0:
            raise serializers.ValidationError("El monto del pago debe ser mayor a $0 CLP.")
        return value

    def validate(self, attrs):
        documento = self.context.get('documento')
        if not documento:
            return attrs

        resumen = obtener_resumen_cuenta_documento(documento)
        saldo_actual = resumen['saldo_pendiente']
        monto = attrs['monto']
        tipo_pago = attrs['tipo_pago']

        if saldo_actual <= 0:
            raise serializers.ValidationError("Este documento ya se encuentra pagado en su totalidad.")

        if monto > saldo_actual:
            raise serializers.ValidationError({"monto": f"El monto ingresado (${monto}) excede el saldo pendiente (${saldo_actual})."})

        if tipo_pago == PagoCompra.TIPO_PAGO_TOTAL and monto != saldo_actual:
            raise serializers.ValidationError({"monto": f"Para registrar un Pago Total debe ingresar el saldo pendiente exacto: ${saldo_actual}."})

        return attrs


class AnularPagoCompraSerializer(serializers.Serializer):
    motivo_anulacion = serializers.CharField(required=True, allow_blank=False)

    def validate_motivo_anulacion(self, value: str) -> str:
        if len(value.strip()) < 5:
            raise serializers.ValidationError("Debe indicar un motivo detallado de al menos 5 caracteres.")
        return value.strip()


class DocumentoCompraSerializer(serializers.ModelSerializer):
    detalles = DetalleCompraSerializer(many=True)
    pagos = PagoCompraSerializer(many=True, read_only=True)
    total_pagado = serializers.IntegerField(read_only=True)
    saldo_pendiente = serializers.IntegerField(read_only=True)
    esta_vencido = serializers.BooleanField(read_only=True)

    class Meta:
        model = DocumentoCompra
        fields = [
            'id', 'id_proveedor', 'tipo_documento', 'folio', 'fecha_ingreso',
            'fecha_vencimiento', 'subtotal', 'descuentos_generales',
            'descuento_pago_anticipado', 'total_neto', 'iva', 'total_final',
            'estado_pago', 'total_pagado', 'saldo_pendiente', 'esta_vencido',
            'detalles', 'pagos',
        ]
        read_only_fields = ['id', 'estado_pago', 'total_pagado', 'saldo_pendiente', 'esta_vencido']

    def create(self, validated_data):
        detalles_data = validated_data.pop('detalles')
        subtotal = 0

        for detalle in detalles_data:
            costo_neto_final = calcular_costo_neto_cascada(
                costo_base=detalle.get('costo_base', 0),
                descuento_1=detalle.get('descuento_1', Decimal('0.0000')),
                descuento_2=detalle.get('descuento_2', Decimal('0.0000')),
                descuento_3=detalle.get('descuento_3', Decimal('0.0000')),
            )
            cantidad = detalle.get('cantidad', Decimal('0.00'))

            detalle['costo_neto_final'] = costo_neto_final
            subtotal += int(round(Decimal(costo_neto_final) * cantidad))

        descuentos_generales = validated_data.get('descuentos_generales', 0)
        descuento_pago = validated_data.get('descuento_pago_anticipado', 0)

        total_neto = max(0, subtotal - descuentos_generales - descuento_pago)
        iva = int(round(total_neto * 0.19))
        total_final = total_neto + iva

        validated_data['subtotal'] = subtotal
        validated_data['total_neto'] = total_neto
        validated_data['iva'] = iva
        validated_data['total_final'] = total_final

        documento = DocumentoCompra.objects.create(**validated_data)
        for detalle_data in detalles_data:
            DetalleCompra.objects.create(id_documento=documento, **detalle_data)

        return documento