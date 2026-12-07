"""
Permisos específicos para el módulo de Compras.
"""
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.request import Request
from rest_framework.views import View

from core.models import Rol
from core.permissions import _tiene_rol

ROL_CONSULTA = getattr(Rol, 'CONSULTA', 'Consulta')


class CanAccessCompras(BasePermission):
    """
    Lectura (GET): Administrador General, Administración, Bodega y Consulta.
    Escritura (POST, PUT, PATCH, DELETE): Administrador General, Administración y Bodega.
    """
    message = "No tiene permisos para acceder al módulo de compras."

    def has_permission(self, request: Request, view: View) -> bool:
        if request.method in SAFE_METHODS:
            return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.BODEGA, ROL_CONSULTA])
        return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.BODEGA])


class CanManagePagosCompra(BasePermission):
    """
    Consulta de pagos (GET): Administrador General, Administración, Bodega y Consulta.
    Registro y anulación de pagos (POST): Exclusivo Administrador General y Administración.
    """
    message = "No tiene permisos para registrar o anular pagos de compras."

    def has_permission(self, request: Request, view: View) -> bool:
        if request.method in SAFE_METHODS:
            return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.BODEGA, ROL_CONSULTA])
        return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION])