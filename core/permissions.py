from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.request import Request
from rest_framework.views import View

from .models import Rol
from .permisos import permitido

def _tiene_rol(request: Request, roles_permitidos: list[str]) -> bool:
    """Función auxiliar que verifica autenticación, actividad y pertenencia al rol."""
    user = request.user
    if not (user and user.is_authenticated and user.estado_activo):
        return False
    if user.is_superuser:
        return True
    return bool(user.rol and user.rol.nombre_rol in roles_permitidos)

def tiene_permiso(request: Request, codigo: str) -> bool:
    """Autentica igual que _tiene_rol y resuelve la acción en la matriz configurable."""
    user = request.user
    if not (user and user.is_authenticated and user.estado_activo):
        return False
    if user.is_superuser:
        return True
    return bool(user.rol and permitido(user.rol.nombre_rol, codigo))


class PermisoPorAccion(BasePermission):
    """GET exige `lectura`; el resto exige `escritura` (None = no permitido)."""
    lectura: str | None = None
    escritura: str | None = None

    def has_permission(self, request: Request, view: View) -> bool:
        codigo = self.lectura if request.method in SAFE_METHODS else self.escritura
        return bool(codigo and tiene_permiso(request, codigo))


class IsAdministradorGeneral(BasePermission):
    message = "No tiene permisos para realizar esta acción. Se requiere perfil Administrador General."
    def has_permission(self, request: Request, view: View) -> bool:
        return _tiene_rol(request, [Rol.ADMIN_GENERAL])

class IsAdminOAdministracion(PermisoPorAccion):
    message = "No tiene permisos para gestionar usuarios. Se requiere perfil Administrador General o Administración."
    lectura = 'usuarios.gestionar'
    escritura = 'usuarios.gestionar'

    def has_object_permission(self, request: Request, view: View, obj) -> bool:
        # Administración no puede tocar cuentas de Administrador General (evita toma de cuenta).
        if request.method in SAFE_METHODS:
            return True
        es_privilegiada = obj.is_superuser or bool(obj.rol and obj.rol.nombre_rol == Rol.ADMIN_GENERAL)
        return not es_privilegiada or _tiene_rol(request, [Rol.ADMIN_GENERAL])


class CanViewAuditoria(PermisoPorAccion):
    message = "No tiene permisos para consultar la bitácora de auditoría."
    lectura = 'auditoria.ver'


class CanReadArticulosOrWriteBodega(PermisoPorAccion):
    message = "No tiene permisos para modificar el catálogo de artículos."
    lectura = 'articulos.ver'
    escritura = 'articulos.editar'


class CanAccessCardex(PermisoPorAccion):
    message = "No tiene permisos para operar sobre el Cardex."
    lectura = 'cardex.ver'
    escritura = 'cardex.registrar'

    def has_permission(self, request: Request, view: View) -> bool:
        if request.method not in SAFE_METHODS and request.method != 'POST':
            return False
        return super().has_permission(request, view)


class CanManageMermas(PermisoPorAccion):
    message = "No tiene permisos para gestionar mermas."
    lectura = 'mermas.ver'
    escritura = 'mermas.registrar'


class CanResolverMermas(PermisoPorAccion):
    message = "Solo el Supervisor de Obras o el Administrador General autorizan mermas."
    lectura = 'mermas.resolver'
    escritura = 'mermas.resolver'


class CanRegistrarCambios(PermisoPorAccion):
    message = "No tiene permisos para registrar cambios de material."
    lectura = 'cambios.registrar'
    escritura = 'cambios.registrar'


class CanManageConteos(PermisoPorAccion):
    message = "No tiene permisos para la cuadratura de inventario."
    lectura = 'conteos.ver'
    escritura = 'conteos.registrar'
