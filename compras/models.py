"""
Modelos de datos para el módulo de Compras y Proveedores (Proyecto Omega - FYAG).
"""
from decimal import Decimal
from django.conf import settings
from django.db import models
from logistica.models import Articulo


class Proveedor(models.Model):
    id = models.AutoField(primary_key=True)
    rut = models.CharField(max_length=12, unique=True)
    razon_social = models.CharField(max_length=200)
    direccion = models.CharField(max_length=250)
    banco = models.CharField(max_length=100, blank=True, null=True)
    tipo_cuenta = models.CharField(max_length=50, blank=True, null=True)
    numero_cuenta = models.CharField(max_length=50, blank=True, null=True)
    email_pagos = models.EmailField(blank=True, null=True)

    class Meta:
        db_table = 'compras_proveedor'
        verbose_name = 'Proveedor'
        verbose_name_plural = 'Proveedores'

    def __str__(self):
        return f"{self.razon_social} ({self.rut})"


class ContactoProveedor(models.Model):
    id = models.AutoField(primary_key=True)
    id_proveedor = models.ForeignKey(Proveedor, on_delete=models.CASCADE, related_name='contactos')
    nombre = models.CharField(max_length=150)
    rut = models.CharField(max_length=12)
    cargo = models.CharField(max_length=100)
    email = models.EmailField()
    telefono = models.CharField(max_length=20)

    class Meta:
        db_table = 'compras_contacto_proveedor'


class DocumentoCompra(models.Model):
    TIPO_FACTURA = 'Factura'
    TIPO_BOLETA = 'Boleta'
    TIPO_GUIA = 'Guía'
    TIPO_NOTA_CREDITO = 'Nota de Crédito'

    DOCUMENTO_CHOICES = [
        (TIPO_FACTURA, 'Factura'),
        (TIPO_BOLETA, 'Boleta'),
        (TIPO_GUIA, 'Guía de Despacho'),
        (TIPO_NOTA_CREDITO, 'Nota de Crédito'),
    ]

    ESTADO_PENDIENTE = 'PENDIENTE'
    ESTADO_ABONADA = 'ABONADA'
    ESTADO_PAGADA = 'PAGADA'

    ESTADO_PAGO_CHOICES = [
        (ESTADO_PENDIENTE, 'Pendiente'),
        (ESTADO_ABONADA, 'Abonada'),
        (ESTADO_PAGADA, 'Pagada'),
    ]

    id = models.AutoField(primary_key=True)
    id_proveedor = models.ForeignKey(Proveedor, on_delete=models.PROTECT, related_name='documentos')
    tipo_documento = models.CharField(max_length=30, choices=DOCUMENTO_CHOICES)
    folio = models.CharField(max_length=50)
    fecha_ingreso = models.DateField()
    fecha_vencimiento = models.DateField(null=True, blank=True)

    # Campos financieros obligatoriamente en Integer (Pesos Chilenos)
    subtotal = models.IntegerField(default=0)
    descuentos_generales = models.IntegerField(default=0)
    descuento_pago_anticipado = models.IntegerField(default=0)
    total_neto = models.IntegerField(default=0)
    iva = models.IntegerField(default=0)
    total_final = models.IntegerField(default=0)

    estado_pago = models.CharField(
        max_length=15,
        choices=ESTADO_PAGO_CHOICES,
        default=ESTADO_PENDIENTE,
    )

    class Meta:
        db_table = 'compras_documento'

    def __str__(self):
        return f"{self.tipo_documento} #{self.folio}"


class DetalleCompra(models.Model):
    id = models.AutoField(primary_key=True)
    id_documento = models.ForeignKey(DocumentoCompra, on_delete=models.CASCADE, related_name='detalles')
    id_articulo = models.ForeignKey(Articulo, on_delete=models.PROTECT)

    cantidad = models.DecimalField(max_digits=10, decimal_places=2)
    costo_base = models.IntegerField()
    costo_neto_final = models.IntegerField(blank=True)

    descuento_1 = models.DecimalField(max_digits=5, decimal_places=4, default=0)
    descuento_2 = models.DecimalField(max_digits=5, decimal_places=4, default=0)
    descuento_3 = models.DecimalField(max_digits=5, decimal_places=4, default=0)

    actualizar_precio_lista = models.BooleanField(default=False)
    margen_porcentaje = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)

    class Meta:
        db_table = 'compras_detalle'


class PagoCompra(models.Model):
    TIPO_ABONO = 'ABONO'
    TIPO_PAGO_TOTAL = 'PAGO_TOTAL'

    TIPO_PAGO_CHOICES = [
        (TIPO_ABONO, 'Abono Parcial'),
        (TIPO_PAGO_TOTAL, 'Pago Total'),
    ]

    MEDIO_TRANSFERENCIA = 'TRANSFERENCIA'
    MEDIO_EFECTIVO = 'EFECTIVO'
    MEDIO_CHEQUE = 'CHEQUE'
    MEDIO_TARJETA = 'TARJETA'

    MEDIO_PAGO_CHOICES = [
        (MEDIO_TRANSFERENCIA, 'Transferencia Electrónica'),
        (MEDIO_EFECTIVO, 'Efectivo'),
        (MEDIO_CHEQUE, 'Cheque'),
        (MEDIO_TARJETA, 'Tarjeta Débito/Crédito'),
    ]

    ESTADO_ACTIVO = 'ACTIVO'
    ESTADO_ANULADO = 'ANULADO'

    ESTADO_CHOICES = [
        (ESTADO_ACTIVO, 'Activo'),
        (ESTADO_ANULADO, 'Anulado'),
    ]

    id = models.AutoField(primary_key=True)
    documento = models.ForeignKey(DocumentoCompra, on_delete=models.PROTECT, related_name='pagos')
    tipo_pago = models.CharField(max_length=15, choices=TIPO_PAGO_CHOICES)
    monto = models.IntegerField()
    fecha_pago = models.DateField()
    medio_pago = models.CharField(max_length=20, choices=MEDIO_PAGO_CHOICES)
    referencia_comprobante = models.CharField(max_length=100, blank=True, null=True)
    estado = models.CharField(max_length=15, choices=ESTADO_CHOICES, default=ESTADO_ACTIVO)
    motivo_anulacion = models.TextField(blank=True, null=True)
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='pagos_compras_registrados',
    )
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'compras_pago'
        ordering = ['-fecha_pago', '-id']

    def __str__(self):
        return f"Pago #{self.id} - Doc #{self.documento_id} (${self.monto})"