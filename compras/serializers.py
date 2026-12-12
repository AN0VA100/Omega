"""
Serializadores explícitos para el módulo de Compras.
"""
import re
from decimal import Decimal
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from core.models import Rol
from .models import Proveedor, ContactoProveedor, DocumentoCompra, DetalleCompra, PagoCompra
from .services import calcular_costo_neto_cascada, calcular_precio_lista, obtener_resumen_cuenta_documento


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
    # Único camino para que Bodega cambie el precio de lista: con documento de compra.
    precio_lista_nuevo = serializers.IntegerField(
        write_only=True, required=False, min_value=0, max_value=2_147_483_647)

    margen_porcentaje = serializers.DecimalField(
        max_digits=6, decimal_places=2, min_value=Decimal('0'), required=False, allow_null=True)

    class Meta:
        model = DetalleCompra
        fields = ['id', 'id_articulo', 'cantidad', 'costo_base', 'descuento_1', 'descuento_2', 'descuento_3', 'costo_neto_final', 'precio_lista_nuevo',
                  'actualizar_precio_lista', 'margen_porcentaje']
        read_only_fields = ['id', 'costo_neto_final']

    def validate_cantidad(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("La cantidad debe ser mayor a 0.")
        return value

    def validate_costo_base(self, value: int) -> int:
        if value < 0:
            raise serializers.ValidationError("El costo no puede ser negativo.")
        return value

    def validate(self, attrs):
        for campo in ('descuento_1', 'descuento_2', 'descuento_3'):
            if not Decimal('0') <= attrs.get(campo, Decimal('0')) <= Decimal('1'):
                raise serializers.ValidationError({campo: "El descuento debe estar entre 0 y 1 (0% a 100%)."})
        return attrs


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
    total_pagado = serializers.SerializerMethodField()
    saldo_pendiente = serializers.SerializerMethodField()
    esta_vencido = serializers.SerializerMethodField()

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

    def get_total_pagado(self, obj: DocumentoCompra) -> int:
        # Usa los pagos precargados por la vista (sin consultas por fila).
        return sum(p.monto for p in obj.pagos.all() if p.estado == PagoCompra.ESTADO_ACTIVO)

    def get_saldo_pendiente(self, obj: DocumentoCompra) -> int:
        return max(obj.total_final - self.get_total_pagado(obj), 0)

    def get_esta_vencido(self, obj: DocumentoCompra) -> bool:
        return bool(obj.fecha_vencimiento and obj.fecha_vencimiento < timezone.localdate()
                    and self.get_saldo_pendiente(obj) > 0)

    def validate_detalles(self, value):
        if not value:
            raise serializers.ValidationError("El documento debe incluir al menos un detalle.")
        return value

    def validate_descuentos_generales(self, value: int) -> int:
        if value < 0:
            raise serializers.ValidationError("El descuento no puede ser negativo.")
        return value

    def validate_descuento_pago_anticipado(self, value: int) -> int:
        if value < 0:
            raise serializers.ValidationError("El descuento no puede ser negativo.")
        return value

    def create(self, validated_data):
        detalles_data = validated_data.pop('detalles')
        subtotal = 0

        precios = {}
        es_nota_credito = validated_data.get('tipo_documento') == DocumentoCompra.TIPO_NOTA_CREDITO
        request = self.context.get('request')
        usuario = getattr(request, 'user', None)
        es_bodega = bool(usuario and not usuario.is_superuser and usuario.rol
                         and usuario.rol.nombre_rol == Rol.BODEGA)
        for detalle in detalles_data:
            precio = detalle.pop('precio_lista_nuevo', None)
            margen = detalle.get('margen_porcentaje')
            automatico = detalle.get('actualizar_precio_lista', False)
            if es_bodega and (automatico or margen is not None):
                raise PermissionDenied("Bodega no puede recalcular el precio de lista con margen.")
            if automatico:
                if es_nota_credito:
                    raise serializers.ValidationError({"detalles": "Una Nota de Crédito no cambia precios de lista."})
                if precio is not None:
                    raise serializers.ValidationError(
                        {"detalles": "Use precio manual o cálculo por margen, no ambos."})
                if margen is None:
                    margen = detalle['id_articulo'].margen_porcentaje
                detalle['margen_porcentaje'] = margen
            else:
                detalle.pop('margen_porcentaje', None)
            if precio is not None:
                if es_nota_credito:
                    raise serializers.ValidationError({"detalles": "Una Nota de Crédito no cambia precios de lista."})
                precios[detalle['id_articulo'].pk] = precio
            costo_neto_final = calcular_costo_neto_cascada(
                costo_base=detalle.get('costo_base', 0),
                descuento_1=detalle.get('descuento_1', Decimal('0.0000')),
                descuento_2=detalle.get('descuento_2', Decimal('0.0000')),
                descuento_3=detalle.get('descuento_3', Decimal('0.0000')),
            )
            cantidad = detalle.get('cantidad', Decimal('0.00'))

            detalle['costo_neto_final'] = costo_neto_final
            if automatico:
                nuevo_precio = calcular_precio_lista(costo_neto_final, margen)
                if nuevo_precio > 2_147_483_647:
                    raise serializers.ValidationError({"detalles": "El precio calculado excede el máximo permitido."})
                precios[detalle['id_articulo'].pk] = nuevo_precio
            subtotal += int(round(Decimal(costo_neto_final) * cantidad))

        descuentos_generales = validated_data.get('descuentos_generales', 0)
        descuento_pago = validated_data.get('descuento_pago_anticipado', 0)

        total_neto = max(0, subtotal - descuentos_generales - descuento_pago)
        iva = int(round(Decimal(total_neto) * Decimal('0.19')))
        total_final = total_neto + iva
        if max(subtotal, total_final) > 2_147_483_647:
            raise serializers.ValidationError({"detalles": "El total del documento excede el máximo permitido."})

        validated_data['subtotal'] = subtotal
        validated_data['total_neto'] = total_neto
        validated_data['iva'] = iva
        validated_data['total_final'] = total_final

        documento = DocumentoCompra.objects.create(**validated_data)
        for detalle_data in detalles_data:
            DetalleCompra.objects.create(id_documento=documento, **detalle_data)

        documento.precios_lista = precios
        return documento