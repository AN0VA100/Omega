from rest_framework import generics, serializers
from rest_framework.permissions import IsAuthenticated

from core.models import Rol, Usuario
from core.permissions import _tiene_rol

from logistica.models import Articulo
from logistica.serializers import ArticuloSerializer

from obras.models import ClienteMandante
from obras.serializers import ClienteMandanteSerializer


class TecnicoLookupSerializer(serializers.ModelSerializer):
    """Datos mínimos para selectores; el RUT solo lo ven los roles que asignan técnicos."""

    class Meta:
        model = Usuario
        fields = ['id_usuario', 'username', 'first_name', 'last_name', 'rut']

    def to_representation(self, instance):
        datos = super().to_representation(instance)
        request = self.context.get('request')
        if not request or not _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.SUPERVISOR]):
            datos.pop('rut', None)
        return datos


class TecnicosLookupAPIView(generics.ListAPIView):
    """GET /api/core/lookups/tecnicos/"""
    serializer_class = TecnicoLookupSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        return Usuario.objects.filter(
            estado_activo=True,
            rol__nombre_rol=Rol.TECNICO
        ).order_by('username')


class ArticulosActivosLookupAPIView(generics.ListAPIView):
    """GET /api/logistica/lookups/articulos-activos/"""
    serializer_class = ArticuloSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        return Articulo.objects.all().order_by('codigo_interno')


class ClientesLookupAPIView(generics.ListAPIView):
    """GET /api/obras/lookups/clientes/"""
    serializer_class = ClienteMandanteSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        return ClienteMandante.objects.all().order_by('razon_social')