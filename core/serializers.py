from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from .models import LogAuditoria, Rol, Usuario
from .permisos import ACCIONES, esta_bloqueado

"""
Serializadores para gestión de usuarios, roles y generación de tokens JWT.
"""





class RolSerializer(serializers.ModelSerializer):
    """Serializador para lectura y listado de roles."""

    class Meta:
        model = Rol
        fields = ['id_rol', 'nombre_rol']


class UsuarioSerializer(serializers.ModelSerializer):
    """
    Serializador para creación y lectura de usuarios.
    Garantiza el hasheo de contraseñas y ocultamiento en respuestas HTTP.
    """
    nombre_rol = serializers.CharField(source='rol.nombre_rol', read_only=True)
    password = serializers.CharField(
        write_only=True,
        required=True,
        style={'input_type': 'password'}
    )

    class Meta:
        model = Usuario
        fields = [
            'id_usuario',
            'username',
            'rut',
            'first_name',
            'last_name',
            'email',
            'password',
            'rol',
            'nombre_rol',
            'estado_activo',
        ]
        extra_kwargs = {
            'rol': {'required': True, 'allow_null': False}
        }

    def validate(self, attrs: dict) -> dict:
        """Aplica AUTH_PASSWORD_VALIDATORS también a las cuentas creadas o editadas por API."""
        clave = attrs.get('password')
        if clave is not None:
            datos = {c: attrs[c] for c in ('username', 'first_name', 'last_name', 'email') if c in attrs}
            try:
                validate_password(clave, user=self.instance or Usuario(**datos))
            except DjangoValidationError as exc:
                raise serializers.ValidationError({'password': list(exc.messages)})
        return attrs

    def create(self, validated_data: dict) -> Usuario:
        """Encripta la contraseña utilizando el hasher configurado antes de guardar."""
        validated_data['password'] = make_password(validated_data['password'])
        return super().create(validated_data)

    def validate_rol(self, rol: Rol) -> Rol:
        """Evita escalada de privilegios por parte del perfil Administración."""
        request = self.context.get('request')
        if request and request.user.is_authenticated and not request.user.is_superuser:
            es_solo_administracion = (
                request.user.rol
                and request.user.rol.nombre_rol == Rol.ADMINISTRACION
            )
            if es_solo_administracion and rol.nombre_rol == Rol.ADMIN_GENERAL:
                raise serializers.ValidationError(
                    "El perfil Administración no puede asignar el rol Administrador General."
                )
        return rol

    def update(self, instance: Usuario, validated_data: dict) -> Usuario:
        """Encripta la contraseña si es actualizada en una petición PUT/PATCH."""
        if 'password' in validated_data:
            validated_data['password'] = make_password(validated_data['password'])
        return super().update(instance, validated_data)


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    """
    Serializador JWT personalizado.
    Inyecta claims de rol y RUT directamente en el payload del token y en la respuesta.
    """

    @classmethod
    def get_token(cls, user: Usuario):
        token = super().get_token(user)
        token['rut'] = user.rut
        token['id_rol'] = user.rol.id_rol if user.rol else None
        token['nombre_rol'] = user.rol.nombre_rol if user.rol else None
        return token

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        data['id_usuario'] = self.user.id_usuario
        data['rut'] = self.user.rut
        data['id_rol'] = self.user.rol.id_rol if self.user.rol else None
        data['nombre_rol'] = self.user.rol.nombre_rol if self.user.rol else None
        return data


class PermisoRolSerializer(serializers.Serializer):
    rol = serializers.ChoiceField(choices=Rol.ROLES_CHOICES)
    codigo_accion = serializers.ChoiceField(choices=[(c, v[0]) for c, v in ACCIONES.items()])
    permitido = serializers.BooleanField()

    def validate(self, attrs):
        if 'permitido' not in self.initial_data:
            raise serializers.ValidationError({'permitido': 'Este campo es requerido.'})
        if esta_bloqueado(attrs['rol'], attrs['codigo_accion']):
            raise serializers.ValidationError({'codigo_accion': 'Este permiso es fijo para ese rol.'})
        return attrs


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class LogAuditoriaSerializer(serializers.ModelSerializer):
    usuario_username = serializers.CharField(source='usuario.username', read_only=True)

    class Meta:
        model = LogAuditoria
        fields = [
            'id_log', 'usuario', 'usuario_username', 'tabla_afectada', 'fecha_hora',
            'tipo_operacion', 'valor_anterior', 'valor_nuevo',
        ]
