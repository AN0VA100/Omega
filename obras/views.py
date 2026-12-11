"""
Vistas de Obras, Presupuestos y Terreno. Incluye la Máquina de Estados de FYAG.
"""

import os
import uuid
from django.core.files.storage import default_storage
from rest_framework.parsers import FormParser, MultiPartParser

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from core.models import LogAuditoria, Rol
from logistica.models import Cardex
from .models import (
    ClienteMandante,
    ContactoCliente,
    CuentaObra,
    DetallePresupuesto,
    GastoObra,
    HojaServicio,
    HorasTrabajadas,
    Obra,
    PagoObra,
    Presupuesto,
    SolicitudServicio,
)
from .permissions import (
    CanAccessCotizacionesObra,
    CanAprobarPresupuestoObra,
    CanManageGastosObra,
    CanManageObras,
    CanManagePagosObra,
    CanManageSolicitudes,
    CanManageTerreno,
    CanValidateGastoObra,
    CanViewAlertasFinancieras,
    CanViewRentabilidadObra,
)
from .serializers import (
    AnularPagoObraSerializer,
    AprobarPresupuestoSerializer,
    ClienteMandanteSerializer,
    ContactoClienteSerializer,
    DetallePresupuestoSerializer,
    GastoObraSerializer,
    HojaServicioSerializer,
    HorasTrabajadasSerializer,
    ObraActivaLookupSerializer,
    ObraSerializer,
    PagoObraSerializer,
    PresupuestoSerializer,
    SolicitudServicioPublicCreateSerializer,
    SolicitudServicioSerializer,
    SugerirPrecioSerializer,
    ValidarGastoObraSerializer,
    EvidenciaHojaServicioUploadSerializer,
)
from .services import (
    actualizar_seguimiento_solicitud,
    anular_pago_obra,
    aprobar_presupuesto_y_generar_obra,
    calcular_rentabilidad_y_finanzas_obra,
    calcular_subtotal_detalle,
    calcular_sugerencia_precio_presupuesto,
    crear_solicitud_servicio_publica,
    obtener_alertas_financieras_globales,
    obtener_resumen_cuenta_obra,
    recalcular_totales_presupuesto,
    registrar_gasto_obra,
    registrar_pago_obra,
    validar_gasto_obra,
)


class SolicitudPublicaIPThrottle(SimpleRateThrottle):
    """Límite de 6 solicitudes públicas por hora por dirección IP."""
    scope = 'solicitud_publica_ip'

    def get_rate(self):
        return '6/hour'

    def get_cache_key(self, request, view):
        return self.cache_format % {
            'scope': self.scope,
            'ident': self.get_ident(request),
        }


class MisObrasActivasLookupView(generics.ListAPIView):
    serializer_class = ObraActivaLookupSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        usuario = self.request.user
        qs = Obra.objects.filter(estado=Obra.ESTADO_PROCESO).select_related('id_cliente')
        if not usuario.is_superuser and usuario.rol and usuario.rol.nombre_rol == Rol.TECNICO:
            qs = qs.filter(id_tecnico=usuario)
        return qs.order_by('-id')


class ClienteMandanteLookupView(generics.ListAPIView):
    serializer_class = ClienteMandanteSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        usuario = self.request.user
        if not usuario.is_superuser and usuario.rol and usuario.rol.nombre_rol == Rol.TECNICO:
            raise PermissionDenied("No tiene permisos para consultar clientes mandantes.")
        return ClienteMandante.objects.order_by('razon_social')


class ClienteMandanteListCreateAPIView(generics.ListCreateAPIView):
    queryset = ClienteMandante.objects.all().order_by('id')
    serializer_class = ClienteMandanteSerializer
    permission_classes = [CanAccessCotizacionesObra]


class PresupuestoListCreateAPIView(generics.ListCreateAPIView):
    queryset = Presupuesto.objects.prefetch_related('detalles').all().order_by('id')
    serializer_class = PresupuestoSerializer
    permission_classes = [CanAccessCotizacionesObra]


class PresupuestoDetailAPIView(generics.RetrieveUpdateAPIView):
    queryset = Presupuesto.objects.prefetch_related('detalles').all()
    serializer_class = PresupuestoSerializer
    permission_classes = [CanAccessCotizacionesObra]

    @transaction.atomic
    def perform_update(self, serializer):
        instancia_previa = self.get_object()
        estado_anterior = instancia_previa.estado
        precio_anterior = instancia_previa.precio_venta_neto

        nuevo_estado = serializer.validated_data.get('estado', estado_anterior)
        nuevo_precio = serializer.validated_data.get('precio_venta_neto', precio_anterior)

        if estado_anterior == Presupuesto.ESTADO_APROBADO:
            if nuevo_estado == Presupuesto.ESTADO_PENDIENTE:
                raise ValidationError({"estado": "Un presupuesto 'Aprobado' no puede retroceder al estado 'Pendiente'."})
            if nuevo_precio != precio_anterior:
                raise ValidationError({"precio_venta_neto": "No se puede alterar el precio de un presupuesto ya aprobado."})

        if nuevo_estado == Presupuesto.ESTADO_APROBADO and estado_anterior != Presupuesto.ESTADO_APROBADO:
            raise ValidationError({"estado": "Para aprobar un presupuesto y generar su obra utilice POST /api/obras/presupuestos/<id>/aprobar/."})

        presupuesto_actualizado = serializer.save()

        if estado_anterior != nuevo_estado or precio_anterior != nuevo_precio:
            LogAuditoria.objects.create(
                usuario=self.request.user,
                tabla_afectada='obras_presupuesto',
                tipo_operacion=LogAuditoria.OP_UPDATE,
                valor_anterior={'estado': estado_anterior, 'precio_venta_neto': precio_anterior},
                valor_nuevo={
                    'estado': presupuesto_actualizado.estado,
                    'precio_venta_neto': presupuesto_actualizado.precio_venta_neto,
                    'monto_total': presupuesto_actualizado.monto_total,
                },
            )


class DetallePresupuestoListCreateView(generics.ListCreateAPIView):
    serializer_class = DetallePresupuestoSerializer
    permission_classes = [CanAccessCotizacionesObra]

    def get_queryset(self):
        return DetallePresupuesto.objects.filter(presupuesto_id=self.kwargs['presupuesto_id']).select_related('articulo', 'presupuesto').order_by('id')

    @transaction.atomic
    def perform_create(self, serializer):
        presupuesto = get_object_or_404(Presupuesto.objects.select_for_update(), pk=self.kwargs['presupuesto_id'])
        if presupuesto.estado == Presupuesto.ESTADO_APROBADO:
            raise ValidationError({"estado": "No se pueden agregar ítems a un presupuesto ya aprobado."})

        detalle = serializer.save(presupuesto=presupuesto)
        recalcular_totales_presupuesto(presupuesto, persistir=True)

        LogAuditoria.objects.create(
            usuario=self.request.user,
            tabla_afectada='obras_detalle_presupuesto',
            tipo_operacion=LogAuditoria.OP_INSERT,
            valor_anterior=None,
            valor_nuevo={
                'id_detalle': detalle.id,
                'id_presupuesto': presupuesto.id,
                'tipo_item': detalle.tipo_item,
                'descripcion': detalle.descripcion,
                'subtotal_costo': calcular_subtotal_detalle(detalle),
                'costo_teorico_total': presupuesto.costo_teorico_total,
            },
        )


class DetallePresupuestoDestroyAPIView(generics.DestroyAPIView):
    queryset = DetallePresupuesto.objects.all()
    serializer_class = DetallePresupuestoSerializer
    permission_classes = [CanAccessCotizacionesObra]

    @transaction.atomic
    def perform_destroy(self, instance):
        presupuesto = Presupuesto.objects.select_for_update().get(pk=instance.presupuesto_id)
        if presupuesto.estado == Presupuesto.ESTADO_APROBADO:
            raise ValidationError({"estado": "No se pueden eliminar ítems de un presupuesto ya aprobado."})

        valor_anterior = {
            'id_detalle': instance.id,
            'id_presupuesto': presupuesto.id,
            'tipo_item': instance.tipo_item,
            'descripcion': instance.descripcion,
            'subtotal_costo': calcular_subtotal_detalle(instance),
        }

        instance.delete()
        recalcular_totales_presupuesto(presupuesto, persistir=True)

        LogAuditoria.objects.create(
            usuario=self.request.user,
            tabla_afectada='obras_detalle_presupuesto',
            tipo_operacion=getattr(LogAuditoria, 'OP_DELETE', 'DELETE'),
            valor_anterior=valor_anterior,
            valor_nuevo={'costo_teorico_total': presupuesto.costo_teorico_total},
        )


class PresupuestoSugerirPrecioView(generics.GenericAPIView):
    queryset = Presupuesto.objects.all()
    serializer_class = SugerirPrecioSerializer
    permission_classes = [CanAccessCotizacionesObra]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        analisis = calcular_sugerencia_precio_presupuesto(
            presupuesto_id=self.kwargs['presupuesto_id'],
            margen_objetivo=serializer.validated_data.get('margen_objetivo'),
            imprevistos=serializer.validated_data.get('imprevistos'),
            aplicar=serializer.validated_data.get('aplicar', False),
        )
        return Response(analisis, status=status.HTTP_200_OK)


class PresupuestoAprobarView(generics.GenericAPIView):
    queryset = Presupuesto.objects.all()
    serializer_class = AprobarPresupuestoSerializer
    permission_classes = [CanAprobarPresupuestoObra]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        resultado = aprobar_presupuesto_y_generar_obra(
            presupuesto_id=self.kwargs['presupuesto_id'],
            tecnico_id=serializer.validated_data.get('tecnico_id'),
            tipo_servicio=serializer.validated_data['tipo_servicio'],
            fecha_vencimiento_cuenta=serializer.validated_data.get('fecha_vencimiento_cuenta'),
            usuario=request.user,
        )
        return Response(resultado, status=status.HTTP_201_CREATED)


class ObraListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = ObraSerializer
    permission_classes = [CanManageObras]

    def get_queryset(self):
        usuario = self.request.user
        if not usuario.is_superuser and usuario.rol and usuario.rol.nombre_rol == Rol.TECNICO:
            return Obra.objects.filter(id_tecnico=usuario).order_by('-fecha_creacion')
        return Obra.objects.all().order_by('-fecha_creacion')


class ObraDetailAPIView(generics.RetrieveUpdateAPIView):
    serializer_class = ObraSerializer
    permission_classes = [CanManageObras]

    def get_queryset(self):
        usuario = self.request.user
        if not usuario.is_superuser and usuario.rol and usuario.rol.nombre_rol == Rol.TECNICO:
            return Obra.objects.filter(id_tecnico=usuario)
        return Obra.objects.all()

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)

        nuevo_estado = serializer.validated_data.get('estado')

        if nuevo_estado == Obra.ESTADO_FINALIZADA and instance.estado != Obra.ESTADO_FINALIZADA:
            errores = []

            if not instance.id_tecnico:
                errores.append("La obra no tiene un técnico asignado.")

            if not instance.hojas_servicio.filter(estado_firma=True).exists():
                errores.append("La obra no tiene una hoja de servicio firmada adjunta.")

            if not instance.horas_trabajadas.exists():
                errores.append("La obra no tiene registro de horas trabajadas imputadas.")

            tiene_egresos = Cardex.objects.filter(id_obra=instance.id, tipo_movimiento=Cardex.TIPO_EGRESO).exists()
            if not tiene_egresos:
                errores.append("La obra carece de egresos de materiales registrados en el Cardex de Bodega.")

            if errores:
                return Response({"errores": errores}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        self.perform_update(serializer)
        return Response(serializer.data)


class ObraRentabilidadDetailView(generics.RetrieveAPIView):
    queryset = Obra.objects.select_related('id_presupuesto', 'id_cliente').prefetch_related('id_presupuesto__detalles', 'horas_trabajadas', 'gastos_directos').all()
    serializer_class = ObraSerializer
    permission_classes = [CanViewRentabilidadObra]
    lookup_url_kwarg = 'obra_id'

    def retrieve(self, request, *args, **kwargs):
        obra = self.get_object()
        datos = calcular_rentabilidad_y_finanzas_obra(obra)
        return Response(datos, status=status.HTTP_200_OK)


class AlertasFinancierasGlobalesView(generics.GenericAPIView):
    queryset = Obra.objects.none()
    serializer_class = ObraSerializer
    permission_classes = [CanViewAlertasFinancieras]

    def get(self, request, *args, **kwargs):
        datos = obtener_alertas_financieras_globales()
        return Response(datos, status=status.HTTP_200_OK)


class GastoObraListCreateView(generics.ListCreateAPIView):
    serializer_class = GastoObraSerializer
    permission_classes = [CanManageGastosObra]

    def get_queryset(self):
        usuario = self.request.user
        queryset = GastoObra.objects.filter(obra_id=self.kwargs['obra_id']).select_related('registrado_por', 'aprobado_por').order_by('-fecha_gasto', '-id')
        if not usuario.is_superuser and usuario.rol and usuario.rol.nombre_rol == Rol.TECNICO:
            return queryset.filter(obra__id_tecnico=usuario, registrado_por=usuario)
        return queryset

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        gasto = registrar_gasto_obra(obra_id=self.kwargs['obra_id'], validated_data=serializer.validated_data, usuario=request.user)
        return Response(self.get_serializer(gasto).data, status=status.HTTP_201_CREATED)


class GastoObraValidarView(generics.UpdateAPIView):
    queryset = GastoObra.objects.all()
    serializer_class = ValidarGastoObraSerializer
    permission_classes = [CanValidateGastoObra]
    lookup_url_kwarg = 'gasto_id'
    http_method_names = ['patch']

    def update(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        gasto = validar_gasto_obra(gasto_id=self.kwargs['gasto_id'], nuevo_estado=serializer.validated_data['estado_aprobacion'], usuario=request.user)
        return Response(GastoObraSerializer(gasto).data, status=status.HTTP_200_OK)


class PagoObraListCreateView(generics.ListCreateAPIView):
    serializer_class = PagoObraSerializer
    permission_classes = [CanManagePagosObra]

    def get_queryset(self):
        return PagoObra.objects.filter(cuenta__obra_id=self.kwargs['obra_id']).select_related('registrado_por').order_by('-fecha_pago', '-id')

    def list(self, request, *args, **kwargs):
        cuenta = get_object_or_404(CuentaObra, obra_id=self.kwargs['obra_id'])
        resumen = obtener_resumen_cuenta_obra(cuenta)
        serializer = self.get_serializer(self.get_queryset(), many=True)
        return Response({
            'obra_id': cuenta.obra_id,
            'cuenta_id': cuenta.id,
            'monto_total': cuenta.monto_total,
            'total_abonado': resumen['total_abonado'],
            'saldo_pendiente': resumen['saldo_pendiente'],
            'estado': cuenta.estado,
            'fecha_vencimiento': cuenta.fecha_vencimiento,
            'esta_vencida': resumen['esta_vencida'],
            'pagos': serializer.data,
        })

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        pago, resumen = registrar_pago_obra(obra_id=self.kwargs['obra_id'], validated_data=serializer.validated_data, usuario=request.user)
        return Response({
            'pago': self.get_serializer(pago).data,
            'total_abonado': resumen['total_abonado'],
            'saldo_pendiente': resumen['saldo_pendiente'],
            'estado': resumen['estado'],
        }, status=status.HTTP_201_CREATED)


class PagoObraAnularView(generics.GenericAPIView):
    queryset = PagoObra.objects.all()
    serializer_class = AnularPagoObraSerializer
    permission_classes = [CanManagePagosObra]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        resumen = anular_pago_obra(pago_id=self.kwargs['pago_id'], motivo_anulacion=serializer.validated_data['motivo_anulacion'], usuario=request.user)
        return Response({
            'detail': 'Pago anulado correctamente.',
            'saldo_pendiente': resumen['saldo_pendiente'],
            'estado': resumen['estado'],
        }, status=status.HTTP_200_OK)


class HojaServicioListCreateAPIView(generics.ListCreateAPIView):
    queryset = HojaServicio.objects.all().order_by('-fecha_servicio')
    serializer_class = HojaServicioSerializer
    permission_classes = [CanManageTerreno]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        client_uuid = serializer.validated_data.get('client_uuid')
        if client_uuid:
            existente = HojaServicio.objects.filter(client_uuid=client_uuid).first()
            if existente:
                return Response(self.get_serializer(existente).data, status=status.HTTP_200_OK)

        try:
            self.perform_create(serializer)
        except IntegrityError:
            if client_uuid:
                existente = HojaServicio.objects.get(client_uuid=client_uuid)
                return Response(self.get_serializer(existente).data, status=status.HTTP_200_OK)
            raise

        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)


class HorasTrabajadasListCreateAPIView(generics.ListCreateAPIView):
    queryset = HorasTrabajadas.objects.all().order_by('-id')
    serializer_class = HorasTrabajadasSerializer
    permission_classes = [CanManageTerreno]


class ContactoClienteListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = ContactoClienteSerializer
    permission_classes = [CanAccessCotizacionesObra]

    def get_queryset(self):
        queryset = ContactoCliente.objects.all().order_by('id')
        id_cliente = self.request.query_params.get('id_cliente')
        if id_cliente is not None:
            if not id_cliente.isdigit():
                raise ValidationError({"id_cliente": "El parámetro id_cliente debe ser un entero positivo."})
            queryset = queryset.filter(id_cliente=int(id_cliente))
        return queryset


class ContactoClienteDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    queryset = ContactoCliente.objects.all()
    serializer_class = ContactoClienteSerializer
    permission_classes = [CanAccessCotizacionesObra]


class SolicitudServicioPublicCreateView(generics.CreateAPIView):
    """
    Endpoint público (sin JWT) para recepción de solicitudes de servicio desde PortalPublico.
    Incluye validación antispam (honeypot) y límite de 6 solicitudes/hora por IP.
    """
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [SolicitudPublicaIPThrottle]
    serializer_class = SolicitudServicioPublicCreateSerializer
    http_method_names = ['post', 'options']

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        solicitud = crear_solicitud_servicio_publica(serializer.validated_data)
        return Response(
            {
                'id': solicitud.id,
                'mensaje': 'Solicitud registrada.',
            },
            status=status.HTTP_201_CREATED,
        )


class SolicitudServicioListView(generics.ListAPIView):
    """
    Bandeja interna de solicitudes para Administrador General, Administración y Supervisor.
    """
    permission_classes = [CanManageSolicitudes]
    serializer_class = SolicitudServicioSerializer
    http_method_names = ['get', 'head', 'options']

    def get_queryset(self):
        qs = SolicitudServicio.objects.select_related('id_cliente', 'id_presupuesto', 'id_obra').all()
        estado = self.request.query_params.get('estado')
        if estado and estado != 'Todas':
            qs = qs.filter(estado=estado)
        q = (self.request.query_params.get('search') or '').strip()
        if q:
            qs = qs.filter(
                Q(nombre__icontains=q)
                | Q(empresa__icontains=q)
                | Q(email__icontains=q)
                | Q(comuna__icontains=q)
                | Q(tipo_servicio__icontains=q)
            )
        return qs


class SolicitudServicioDetailUpdateView(generics.RetrieveUpdateAPIView):
    """
    Consulta y actualización de seguimiento interno (solo estado y nota_interna).
    """
    queryset = SolicitudServicio.objects.select_related('id_cliente', 'id_presupuesto', 'id_obra').all()
    permission_classes = [CanManageSolicitudes]
    serializer_class = SolicitudServicioSerializer
    http_method_names = ['get', 'patch', 'head', 'options']

    def update(self, request, *args, **kwargs):
        if not kwargs.get('partial', False):
            return Response(
                {'detail': 'Utilice PATCH para actualizar el seguimiento de la solicitud.'},
                status=status.HTTP_405_METHOD_NOT_ALLOWED,
            )
        instancia = self.get_object()
        serializer = self.get_serializer(instancia, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        actualizada = actualizar_seguimiento_solicitud(
            solicitud_id=instancia.id,
            validated_data=serializer.validated_data,
            usuario=request.user,
        )
        return Response(self.get_serializer(actualizada).data, status=status.HTTP_200_OK)

# Agregar junto a HojaServicioListCreateAPIView en obras/views.py:
class HojaServicioEvidenciaUploadView(generics.CreateAPIView):
    """
    Recibe una fotografía desde el portal móvil técnico (multipart/form-data)
    y devuelve su URL absoluta para persistirla en HojaServicio.ruta_fotografia.
    """
    queryset = HojaServicio.objects.none()
    serializer_class = EvidenciaHojaServicioUploadSerializer
    permission_classes = [CanManageTerreno]
    parser_classes = [MultiPartParser, FormParser]
    http_method_names = ['post', 'options']

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        archivo = serializer.validated_data['foto']
        _, ext = os.path.splitext(archivo.name.lower())
        nombre_destino = f"hojas_servicio/{uuid.uuid4().hex}{ext}"

        ruta_guardada = default_storage.save(nombre_destino, archivo)
        url_relativa = default_storage.url(ruta_guardada)
        url_absoluta = request.build_absolute_uri(url_relativa)

        return Response({'url': url_absoluta}, status=status.HTTP_201_CREATED)