from django.urls import path
from .views import ArticuloListCreateAPIView, ArticuloDetailAPIView, CardexListCreateAPIView
from core.views_lookups import ArticulosActivosLookupAPIView
from .views_operaciones import (
    CambioMaterialCreateAPIView, ConteoInventarioListCreateAPIView, MermaEvidenciaUploadView,
    SolicitudMermaListCreateAPIView, SolicitudMermaResolverAPIView,
)
app_name = 'logistica'

urlpatterns = [
    # Catálogo de Artículos
    path('articulos/', ArticuloListCreateAPIView.as_view(), name='articulo_list_create'),
    path('articulos/<int:pk>/', ArticuloDetailAPIView.as_view(), name='articulo_detail'),
    
    # Movimientos del Cardex (Endpoint de solo Inserción y Lectura, Inmutable)
    path('cardex/', CardexListCreateAPIView.as_view(), name='cardex_list_create'),
    path('mermas/', SolicitudMermaListCreateAPIView.as_view(), name='merma_list_create'),
    path('mermas/evidencia/', MermaEvidenciaUploadView.as_view(), name='merma_evidencia_upload'),
    path('mermas/<int:pk>/resolver/', SolicitudMermaResolverAPIView.as_view(), name='merma_resolver'),
    path('cambios/', CambioMaterialCreateAPIView.as_view(), name='cambio_create'),
    path('conteos/', ConteoInventarioListCreateAPIView.as_view(), name='conteo_list_create'),
    path('lookups/articulos-activos/', ArticulosActivosLookupAPIView.as_view(), name='lookup_articulos'),
]