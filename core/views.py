import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import generics, status
from rest_framework.exceptions import AuthenticationFailed, Throttled, ValidationError
from rest_framework.pagination import LimitOffsetPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import BaseThrottle
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView

from .models import IntentoLogin, LogAuditoria, PermisoRol, Rol, Usuario
from .permisos import ACCIONES, ROLES, matriz, permitido, por_defecto
from .permissions import CanViewAuditoria, IsAdminOAdministracion, IsAdministradorGeneral
from .serializers import (
	CustomTokenObtainPairSerializer, LogAuditoriaSerializer, LogoutSerializer, PermisoRolSerializer,
	UsuarioSerializer,
)


logger = logging.getLogger(__name__)


class CustomTokenObtainPairView(TokenObtainPairView):
	"""Endpoint de Login que retorna los tokens y claims de rol."""
	serializer_class = CustomTokenObtainPairSerializer

	def post(self, request, *args, **kwargs):
		"""Bloquea con 429 tras LOGIN_MAX_INTENTOS fallos por usuario o IP dentro de la ventana."""
		username = str(request.data.get('username') or '')[:150].lower()
		ip = (BaseThrottle().get_ident(request) or '')[:200]
		ahora = timezone.now()
		ventana = timedelta(minutes=settings.LOGIN_VENTANA_MINUTOS)
		IntentoLogin.objects.filter(fecha__lt=ahora - ventana).delete()

		# El intento se anota antes de verificar la clave: así las ráfagas paralelas también cuentan.
		intento = IntentoLogin.objects.create(username=username, ip=ip)
		maximo = settings.LOGIN_MAX_INTENTOS
		if (IntentoLogin.objects.filter(username=username).count() > maximo
				or IntentoLogin.objects.filter(ip=ip).count() > maximo):
			intento.delete()
			self._registrar(username, ip, 'login_bloqueado')
			raise Throttled(wait=ventana.total_seconds(), detail='Demasiados intentos fallidos.')

		try:
			respuesta = super().post(request, *args, **kwargs)
		except AuthenticationFailed:
			self._registrar(username, ip, 'login_fallido')
			raise
		except ValidationError:
			intento.delete()
			raise
		IntentoLogin.objects.filter(Q(pk=intento.pk) | Q(username=username)).delete()
		self._registrar(username, ip, 'login_exitoso')
		return respuesta

	def _registrar(self, username, ip, evento):
		usuario = Usuario.objects.filter(username__iexact=username).first()
		if not usuario:
			logger.warning('Acceso con usuario inexistente: %s', evento)
			return
		LogAuditoria.objects.create(
			usuario=usuario, tabla_afectada='usuarios', tipo_operacion=LogAuditoria.OP_ACCESO,
			valor_nuevo={'evento': evento, 'ip': ip},
		)


class LogoutAPIView(generics.GenericAPIView):
	"""Invalida el refresh token en el servidor."""
	serializer_class = LogoutSerializer
	permission_classes = [IsAuthenticated]

	def post(self, request, *args, **kwargs):
		serializer = self.get_serializer(data=request.data)
		serializer.is_valid(raise_exception=True)
		try:
			token = RefreshToken(serializer.validated_data['refresh'])
		except TokenError:
			raise ValidationError({'refresh': 'Token inválido o vencido.'})
		if str(token.get('user_id')) != str(request.user.pk):
			raise ValidationError({'refresh': 'El token no pertenece a esta sesión.'})
		token.blacklist()
		return Response(status=status.HTTP_204_NO_CONTENT)


class AuditoriaPagination(LimitOffsetPagination):
	default_limit = 100
	max_limit = 500


class LogAuditoriaListAPIView(generics.ListAPIView):
	"""Consulta de la bitácora: ?usuario=&tabla=&operacion=&desde=&hasta="""
	serializer_class = LogAuditoriaSerializer
	permission_classes = [CanViewAuditoria]
	pagination_class = AuditoriaPagination

	def get_queryset(self):
		parametros = self.request.query_params
		qs = LogAuditoria.objects.select_related('usuario').order_by('-id_log')
		usuario = parametros.get('usuario')
		if usuario:
			if not (usuario.isascii() and usuario.isdigit() and len(usuario) < 10):
				raise ValidationError({'usuario': 'Debe ser un entero positivo.'})
			qs = qs.filter(usuario_id=int(usuario))
		if parametros.get('tabla'):
			qs = qs.filter(tabla_afectada=parametros['tabla'])
		if parametros.get('operacion'):
			qs = qs.filter(tipo_operacion=parametros['operacion'])
		for nombre, filtro in (('desde', 'fecha_hora__date__gte'), ('hasta', 'fecha_hora__date__lte')):
			if parametros.get(nombre):
				try:
					fecha = parse_date(parametros[nombre])
				except ValueError:
					fecha = None
				if not fecha:
					raise ValidationError({nombre: 'Use el formato AAAA-MM-DD.'})
				qs = qs.filter(**{filtro: fecha})
		return qs


class PermisoRolAPIView(generics.GenericAPIView):
	"""Consulta y conmuta la matriz de permisos (solo Administrador General)."""
	serializer_class = PermisoRolSerializer
	permission_classes = [IsAdministradorGeneral]

	def get(self, request, *args, **kwargs):
		return Response({
			'roles': list(ROLES),
			'acciones': [{'codigo': c, 'etiqueta': v[0]} for c, v in ACCIONES.items()],
			'permisos': matriz(),
		})

	@transaction.atomic
	def patch(self, request, *args, **kwargs):
		serializer = self.get_serializer(data=request.data)
		serializer.is_valid(raise_exception=True)
		datos = serializer.validated_data
		rol, _ = Rol.objects.get_or_create(nombre_rol=datos['rol'])
		Rol.objects.select_for_update().get(pk=rol.pk)
		fila = PermisoRol.objects.filter(rol=rol, codigo_accion=datos['codigo_accion']).first()
		anterior = fila.permitido if fila else por_defecto(datos['rol'], datos['codigo_accion'])
		PermisoRol.objects.update_or_create(
			rol=rol, codigo_accion=datos['codigo_accion'], defaults={'permitido': datos['permitido']})
		LogAuditoria.objects.create(
			usuario=request.user, tabla_afectada='permisos_rol', tipo_operacion=LogAuditoria.OP_UPDATE,
			valor_anterior={'rol': datos['rol'], 'codigo_accion': datos['codigo_accion'], 'permitido': anterior},
			valor_nuevo=dict(datos),
		)
		return Response({**datos, 'bloqueado': False})


class MisPermisosAPIView(generics.GenericAPIView):
	"""Acciones habilitadas para el usuario actual (la interfaz las usa para mostrar u ocultar)."""
	permission_classes = [IsAuthenticated]

	def get(self, request, *args, **kwargs):
		usuario = request.user
		rol = usuario.rol.nombre_rol if usuario.rol else None
		acciones = [c for c in ACCIONES if usuario.is_superuser or (rol and permitido(rol, c))]
		return Response({'acciones': acciones})


class UsuarioListCreateAPIView(generics.ListCreateAPIView):
	"""
	GET: Lista todos los usuarios.
	POST: Crea un nuevo usuario y le asigna un rol RBAC, registrando auditoría.
	"""
	queryset = Usuario.objects.select_related('rol').all().order_by('id_usuario')
	serializer_class = UsuarioSerializer
	permission_classes = [IsAdminOAdministracion]

	def perform_create(self, serializer):
		usuario_creado = serializer.save()
		LogAuditoria.objects.create(
			usuario=self.request.user,
			tabla_afectada='usuarios',
			tipo_operacion=LogAuditoria.OP_INSERT,
			valor_anterior=None,
			valor_nuevo={
				'id_usuario': usuario_creado.id_usuario,
				'username': usuario_creado.username,
				'rut': usuario_creado.rut,
				'rol': usuario_creado.rol.nombre_rol if usuario_creado.rol else None,
				'estado_activo': usuario_creado.estado_activo,
			}
		)


class UsuarioDetailAPIView(generics.RetrieveUpdateAPIView):
	"""
	GET: Consulta el detalle de un usuario.
	PATCH/PUT: Permite reasignar rol o cambiar estado_activo con trazabilidad.
	"""
	queryset = Usuario.objects.select_related('rol').all()
	serializer_class = UsuarioSerializer
	permission_classes = [IsAdminOAdministracion]
	lookup_field = 'id_usuario'

	def perform_update(self, serializer):
		instancia_previa = self.get_object()
		def snapshot(usuario):
			return {
				'id_usuario': usuario.id_usuario,
				'username': usuario.username,
				'rut': usuario.rut,
				'first_name': usuario.first_name,
				'last_name': usuario.last_name,
				'email': usuario.email,
				'rol': usuario.rol.nombre_rol if usuario.rol else None,
				'estado_activo': usuario.estado_activo,
			}
		snapshot_anterior = snapshot(instancia_previa)
		usuario_actualizado = serializer.save()
		LogAuditoria.objects.create(
			usuario=self.request.user,
			tabla_afectada='usuarios',
			tipo_operacion=LogAuditoria.OP_UPDATE,
			valor_anterior=snapshot_anterior,
			valor_nuevo={
				**snapshot(usuario_actualizado),
				'password_actualizada': 'password' in serializer.validated_data,
			}
		)