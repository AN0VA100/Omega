"""
Rutas del módulo de Obras y Terreno.
"""
from django.urls import path
from .views import (
    ClienteMandanteListCreateAPIView,
    PresupuestoListCreateAPIView,
    PresupuestoDetailAPIView,
    DetallePresupuestoListCreateView,
    DetallePresupuestoDestroyAPIView,
    PresupuestoSugerirPrecioView,
    PresupuestoAprobarView,
    ObraListCreateAPIView,
    ObraDetailAPIView,
    ObraRentabilidadDetailView,
    AlertasFinancierasGlobalesView,
    GastoObraListCreateView,
    GastoObraValidarView,
    PagoObraListCreateView,
    PagoObraAnularView,
    HojaServicioListCreateAPIView,
    HorasTrabajadasListCreateAPIView,
    ContactoClienteListCreateAPIView,
    ContactoClienteDetailAPIView,
    MisObrasActivasLookupView,
    ClienteMandanteLookupView,
    SolicitudServicioPublicCreateView,
    SolicitudServicioListView,
    SolicitudServicioDetailUpdateView,
    HojaServicioEvidenciaUploadView,
    GastoComprobanteUploadView,
    SolicitudPresupuestoTerrenoListCreateView,
    SolicitudPresupuestoTerrenoUpdateView,
)

app_name = 'obras'

urlpatterns = [
    path('clientes/', ClienteMandanteListCreateAPIView.as_view(), name='clientes_list_create'),
    path('presupuestos/', PresupuestoListCreateAPIView.as_view(), name='presupuestos_list_create'),
    path('presupuestos/<int:pk>/', PresupuestoDetailAPIView.as_view(), name='presupuesto_detail'),
    path('presupuestos/<int:presupuesto_id>/detalles/', DetallePresupuestoListCreateView.as_view(), name='presupuesto_detalles_list_create'),
    path('presupuestos/detalles/<int:pk>/', DetallePresupuestoDestroyAPIView.as_view(), name='presupuesto_detalle_destroy'),
    path('presupuestos/<int:presupuesto_id>/sugerir-precio/', PresupuestoSugerirPrecioView.as_view(), name='presupuesto_sugerir_precio'),
    path('presupuestos/<int:presupuesto_id>/aprobar/', PresupuestoAprobarView.as_view(), name='presupuesto_aprobar'),

    path('obras/', ObraListCreateAPIView.as_view(), name='obras_list_create'),
    path('obras/<int:pk>/', ObraDetailAPIView.as_view(), name='obras_detail'),
    path('<int:obra_id>/rentabilidad/', ObraRentabilidadDetailView.as_view(), name='obra_rentabilidad'),
    path('<int:obra_id>/gastos/', GastoObraListCreateView.as_view(), name='obra_gastos_list_create'),
    path('gastos/comprobante/', GastoComprobanteUploadView.as_view(), name='gasto_comprobante_upload'),
    path('gastos/<int:gasto_id>/validar/', GastoObraValidarView.as_view(), name='gasto_obra_validar'),
    path('<int:obra_id>/solicitudes-presupuesto/', SolicitudPresupuestoTerrenoListCreateView.as_view(), name='presupuesto_terreno_list_create'),
    path('solicitudes-presupuesto/<int:pk>/', SolicitudPresupuestoTerrenoUpdateView.as_view(), name='presupuesto_terreno_update'),
    path('<int:obra_id>/pagos/', PagoObraListCreateView.as_view(), name='obra_pagos_list_create'),
    path('pagos/<int:pago_id>/anular/', PagoObraAnularView.as_view(), name='pago_obra_anular'),
    path('alertas-financieras/', AlertasFinancierasGlobalesView.as_view(), name='alertas_financieras_globales'),

    path('hojas-servicio/', HojaServicioListCreateAPIView.as_view(), name='hojas_servicio_list_create'),
    path('horas-trabajadas/', HorasTrabajadasListCreateAPIView.as_view(), name='horas_trabajadas_list_create'),
    path('hojas-servicio/evidencia/', HojaServicioEvidenciaUploadView.as_view(), name='hojas_servicio_evidencia_upload'),
    path('contactos-cliente/', ContactoClienteListCreateAPIView.as_view(), name='contacto_cliente_list_create'),
    path('contactos-cliente/<int:pk>/', ContactoClienteDetailAPIView.as_view(), name='contacto_cliente_detail'),

    path('solicitudes/publicas/', SolicitudServicioPublicCreateView.as_view(), name='solicitudes_publicas_create'),
    path('solicitudes/', SolicitudServicioListView.as_view(), name='solicitudes_list'),
    path('solicitudes/<int:pk>/', SolicitudServicioDetailUpdateView.as_view(), name='solicitudes_detail_update'),

    path('lookups/mis-obras/', MisObrasActivasLookupView.as_view(), name='lookup_mis_obras'),
    path('lookups/clientes/', ClienteMandanteLookupView.as_view(), name='lookup_clientes'),
]