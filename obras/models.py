"""
Modelos de datos para el módulo de Clientes, Obras y Terreno (Proyecto Omega).
"""
from decimal import Decimal
from django.conf import settings
from django.db import models


class ClienteMandante(models.Model):
    id = models.AutoField(primary_key=True)
    rut = models.CharField(max_length=12, unique=True)
    razon_social = models.CharField(max_length=200)
    giro = models.CharField(max_length=150)

    class Meta:
        db_table = 'obras_cliente_mandante'

    def __str__(self):
        return f"{self.razon_social} ({self.rut})"


class ContactoCliente(models.Model):
    id = models.AutoField(primary_key=True)
    id_cliente = models.ForeignKey(ClienteMandante, on_delete=models.CASCADE, related_name='contactos')
    nombre = models.CharField(max_length=150)
    rut = models.CharField(max_length=12)
    cargo = models.CharField(max_length=100)
    email = models.EmailField()
    telefono = models.CharField(max_length=20)

    class Meta:
        db_table = 'obras_contacto_cliente'


class Presupuesto(models.Model):
    ESTADO_PENDIENTE = 'Pendiente'
    ESTADO_APROBADO = 'Aprobado'
    ESTADO_RECHAZADO = 'Rechazado'

    ESTADO_CHOICES = [
        (ESTADO_PENDIENTE, 'Pendiente'),
        (ESTADO_APROBADO, 'Aprobado'),
        (ESTADO_RECHAZADO, 'Rechazado'),
    ]

    id = models.AutoField(primary_key=True)
    id_cliente = models.ForeignKey(ClienteMandante, on_delete=models.PROTECT, related_name='presupuestos')
    estado = models.CharField(max_length=20, choices=ESTADO_CHOICES, default=ESTADO_PENDIENTE)

    # Restricción: Financiero siempre en Integer (Pesos Chilenos CLP)
    costo_teorico_total = models.IntegerField(default=0)
    precio_venta_neto = models.IntegerField(default=0)
    iva_estimado = models.IntegerField(default=0)
    monto_total = models.IntegerField(default=0)

    margen_objetivo_porcentaje = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('30.00'))
    factor_imprevistos_porcentaje = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('5.00'))
    # Tarifa CLP por hora del técnico; la obra la hereda al aprobarse el presupuesto.
    costo_hora_tecnico = models.IntegerField(default=15000)

    class Meta:
        db_table = 'obras_presupuesto'

    def __str__(self):
        return f"Presupuesto #{self.id} ({self.estado})"


class DetallePresupuesto(models.Model):
    TIPO_MATERIAL = 'MATERIAL'
    TIPO_MANO_OBRA = 'MANO_OBRA'
    TIPO_GASTO_DIRECTO = 'GASTO_DIRECTO'

    TIPO_ITEM_CHOICES = [
        (TIPO_MATERIAL, 'Material de Bodega'),
        (TIPO_MANO_OBRA, 'Mano de Obra (Horas)'),
        (TIPO_GASTO_DIRECTO, 'Gasto Directo Operacional'),
    ]

    id = models.AutoField(primary_key=True)
    presupuesto = models.ForeignKey(Presupuesto, on_delete=models.CASCADE, related_name='detalles')
    tipo_item = models.CharField(max_length=20, choices=TIPO_ITEM_CHOICES)
    articulo = models.ForeignKey('logistica.Articulo', on_delete=models.PROTECT, null=True, blank=True, related_name='detalles_presupuesto')
    descripcion = models.CharField(max_length=255)
    cantidad = models.DecimalField(max_digits=10, decimal_places=2)
    costo_unitario_estimado = models.IntegerField(default=0)

    class Meta:
        db_table = 'obras_detalle_presupuesto'
        ordering = ['id']

    def __str__(self):
        return f"{self.descripcion} ({self.tipo_item})"


class Obra(models.Model):
    ESTADO_PROCESO = 'En proceso'
    ESTADO_FINALIZADA = 'Finalizada'
    ESTADO_SUSPENDIDA = 'Suspendida'
    ESTADO_CANCELADA = 'Cancelada'

    ESTADO_CHOICES = [
        (ESTADO_PROCESO, 'En proceso'),
        (ESTADO_FINALIZADA, 'Finalizada'),
        (ESTADO_SUSPENDIDA, 'Suspendida'),
        (ESTADO_CANCELADA, 'Cancelada'),
    ]

    id = models.AutoField(primary_key=True)
    id_presupuesto = models.ForeignKey(Presupuesto, on_delete=models.PROTECT, null=True, blank=True)
    id_cliente = models.ForeignKey(ClienteMandante, on_delete=models.PROTECT, related_name='obras')
    id_tecnico = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)

    client_uuid = models.UUIDField(unique=True, null=True, blank=True, db_index=True, help_text="UUID v4 generado en dispositivo para idempotencia offline")
    tipo_servicio = models.CharField(max_length=100)
    estado = models.CharField(max_length=30, choices=ESTADO_CHOICES, default=ESTADO_PROCESO)
    fecha_creacion = models.DateField(auto_now_add=True)
    # Tarifa CLP por hora del técnico (se asigna a cada HorasTrabajadas en el servidor).
    costo_hora_tecnico = models.IntegerField(default=15000)

    class Meta:
        db_table = 'obras_obra'

    def __str__(self):
        return f"Obra #{self.id} ({self.estado})"


class GastoObra(models.Model):
    CAT_VIATICO = 'VIATICO'
    CAT_FLETE = 'FLETE'
    CAT_ARRIENDO = 'ARRIENDO'
    CAT_SUBCONTRATO = 'SUBCONTRATO'
    CAT_OTRO = 'OTRO'

    CATEGORIA_CHOICES = [
        (CAT_VIATICO, 'Viático y Alimentación'),
        (CAT_FLETE, 'Flete y Transporte'),
        (CAT_ARRIENDO, 'Arriendo de Maquinaria/Herramientas'),
        (CAT_SUBCONTRATO, 'Subcontrato Especializado'),
        (CAT_OTRO, 'Otro Gasto Operacional'),
    ]

    ESTADO_PENDIENTE = 'PENDIENTE'
    ESTADO_APROBADO = 'APROBADO'
    ESTADO_RECHAZADO = 'RECHAZADO'

    ESTADO_APROBACION_CHOICES = [
        (ESTADO_PENDIENTE, 'Pendiente de Aprobación'),
        (ESTADO_APROBADO, 'Aprobado'),
        (ESTADO_RECHAZADO, 'Rechazado'),
    ]

    id = models.AutoField(primary_key=True)
    obra = models.ForeignKey(Obra, on_delete=models.PROTECT, related_name='gastos_directos')
    categoria = models.CharField(max_length=20, choices=CATEGORIA_CHOICES)
    descripcion = models.CharField(max_length=255)
    monto = models.IntegerField()
    fecha_gasto = models.DateField()
    numero_documento = models.CharField(max_length=50, blank=True, null=True)
    ruta_comprobante = models.CharField(max_length=500, blank=True, null=True)
    estado_aprobacion = models.CharField(max_length=15, choices=ESTADO_APROBACION_CHOICES, default=ESTADO_PENDIENTE)
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='gastos_registrados')
    aprobado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='gastos_aprobados')
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'obras_gasto'
        ordering = ['-fecha_gasto', '-id']

    def __str__(self):
        return f"Gasto #{self.id} - Obra #{self.obra_id} (${self.monto})"


class CuentaObra(models.Model):
    ESTADO_PENDIENTE = 'PENDIENTE'
    ESTADO_ABONADA = 'ABONADA'
    ESTADO_PAGADA = 'PAGADA'

    ESTADO_CHOICES = [
        (ESTADO_PENDIENTE, 'Pendiente'),
        (ESTADO_ABONADA, 'Abonada'),
        (ESTADO_PAGADA, 'Pagada'),
    ]

    id = models.AutoField(primary_key=True)
    obra = models.OneToOneField(Obra, on_delete=models.PROTECT, related_name='cuenta')
    monto_total = models.IntegerField()
    fecha_vencimiento = models.DateField(null=True, blank=True)
    estado = models.CharField(max_length=15, choices=ESTADO_CHOICES, default=ESTADO_PENDIENTE)

    class Meta:
        db_table = 'obras_cuenta'

    def __str__(self):
        return f"Cuenta Obra #{self.obra_id} - ${self.monto_total}"


class PagoObra(models.Model):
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
    cuenta = models.ForeignKey(CuentaObra, on_delete=models.PROTECT, related_name='pagos')
    tipo_pago = models.CharField(max_length=15, choices=TIPO_PAGO_CHOICES)
    monto = models.IntegerField()
    fecha_pago = models.DateField()
    medio_pago = models.CharField(max_length=20, choices=MEDIO_PAGO_CHOICES)
    referencia_comprobante = models.CharField(max_length=100, blank=True, null=True)
    estado = models.CharField(max_length=15, choices=ESTADO_CHOICES, default=ESTADO_ACTIVO)
    motivo_anulacion = models.TextField(blank=True, null=True)
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='pagos_obras_registrados')
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'obras_pago'
        ordering = ['-fecha_pago', '-id']

    def __str__(self):
        return f"Pago Obra #{self.id} - Cuenta #{self.cuenta_id} (${self.monto})"


class HojaServicio(models.Model):
    id = models.AutoField(primary_key=True)
    client_uuid = models.UUIDField(unique=True, null=True, blank=True, db_index=True, help_text="UUID v4 generado en dispositivo para idempotencia offline")
    id_obra = models.ForeignKey(Obra, on_delete=models.CASCADE, related_name='hojas_servicio')
    fecha_servicio = models.DateTimeField(auto_now_add=True)

    # Restricciones: URL para fotos en cloud y TextField para firmas muy largas en Base64
    ruta_fotografia = models.URLField(max_length=500, blank=True, null=True)
    firma_canvas_base64 = models.TextField(blank=True, null=True)
    estado_firma = models.BooleanField(default=False)
    observaciones = models.TextField(blank=True, default='')
    checklist = models.JSONField(blank=True, default=list)

    class Meta:
        db_table = 'obras_hoja_servicio'


class HorasTrabajadas(models.Model):
    id = models.AutoField(primary_key=True)
    client_uuid = models.UUIDField(unique=True, null=True, blank=True)
    id_obra = models.ForeignKey(Obra, on_delete=models.CASCADE, related_name='horas_trabajadas')
    id_tecnico = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    # Restricciones: Horas en decimal (ej. 2.5 horas), costo monetario en enteros
    cantidad_horas = models.DecimalField(max_digits=5, decimal_places=2)
    costo_hora = models.IntegerField()

    class Meta:
        db_table = 'obras_horas_trabajadas'


class SolicitudServicio(models.Model):
    ESTADO_NUEVA = 'Nueva'
    ESTADO_EN_REVISION = 'En revisión'
    ESTADO_CONTACTADA = 'Contactada'
    ESTADO_CERRADA = 'Cerrada'
    ESTADO_DESCARTADA = 'Descartada'

    ESTADO_CHOICES = [
        (ESTADO_NUEVA, 'Nueva'),
        (ESTADO_EN_REVISION, 'En revisión'),
        (ESTADO_CONTACTADA, 'Contactada'),
        (ESTADO_CERRADA, 'Cerrada'),
        (ESTADO_DESCARTADA, 'Descartada'),
    ]

    SERVICIO_VISITA = 'Visita técnica'
    SERVICIO_MANTENCION = 'Mantención preventiva'
    SERVICIO_REPARACION = 'Reparación de equipo'
    SERVICIO_PROYECTO = 'Proyecto de refrigeración'
    SERVICIO_CLIMATIZACION = 'Climatización'
    SERVICIO_OTRO = 'Otro'

    TIPO_SERVICIO_CHOICES = [
        (SERVICIO_VISITA, 'Visita técnica'),
        (SERVICIO_MANTENCION, 'Mantención preventiva'),
        (SERVICIO_REPARACION, 'Reparación de equipo'),
        (SERVICIO_PROYECTO, 'Proyecto de refrigeración'),
        (SERVICIO_CLIMATIZACION, 'Climatización'),
        (SERVICIO_OTRO, 'Otro'),
    ]

    id = models.AutoField(primary_key=True)
    nombre = models.CharField(max_length=120)
    empresa = models.CharField(max_length=150, blank=True, default='')
    email = models.EmailField()
    telefono = models.CharField(max_length=25)
    comuna = models.CharField(max_length=100)
    tipo_servicio = models.CharField(max_length=50, choices=TIPO_SERVICIO_CHOICES)
    descripcion = models.TextField()
    acepta_contacto = models.BooleanField(default=False)

    estado = models.CharField(max_length=20, choices=ESTADO_CHOICES, default=ESTADO_NUEVA, db_index=True)
    nota_interna = models.TextField(blank=True, default='')
    fecha_creacion = models.DateTimeField(auto_now_add=True, db_index=True)

    id_cliente = models.ForeignKey(
        ClienteMandante,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='solicitudes',
    )
    id_presupuesto = models.ForeignKey(
        Presupuesto,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='solicitudes',
    )
    id_obra = models.OneToOneField(
        Obra,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='solicitud_origen',
    )

    class Meta:
        db_table = 'obras_solicitud_servicio'
        ordering = ['-fecha_creacion', '-id']

    def __str__(self):
        return f"Solicitud #{self.id} - {self.nombre} ({self.estado})"


class SolicitudPresupuestoTerreno(models.Model):
    """Trabajo adicional detectado en faena; no contiene precios."""
    ESTADO_PENDIENTE = 'PENDIENTE'
    ESTADO_ATENDIDA = 'ATENDIDA'
    ESTADO_DESCARTADA = 'DESCARTADA'
    ESTADO_CHOICES = [
        (ESTADO_PENDIENTE, 'Pendiente'),
        (ESTADO_ATENDIDA, 'Atendida'),
        (ESTADO_DESCARTADA, 'Descartada'),
    ]

    client_uuid = models.UUIDField(unique=True, null=True, blank=True)
    id_obra = models.ForeignKey(Obra, on_delete=models.PROTECT, related_name='solicitudes_presupuesto')
    solicitado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='solicitudes_presupuesto')
    descripcion = models.CharField(max_length=2000)
    estado = models.CharField(max_length=15, choices=ESTADO_CHOICES, default=ESTADO_PENDIENTE)
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'obras_solicitud_presupuesto_terreno'
        ordering = ['-id']
