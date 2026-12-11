"""
Permisos granulares para el módulo de Obras y Terreno.
"""
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.request import Request
from rest_framework.views import View

from core.models import Rol
from core.permissions import _tiene_rol

ROL_CONSULTA = getattr(Rol, 'CONSULTA', 'Consulta')


class CanAccessCotizacionesObra(BasePermission):
    """
    Bloquea completamente al Técnico y Bodega.
    Lectura (GET): Administrador General, Administración, Supervisor y Consulta.
    Escritura (POST, PUT, PATCH, DELETE): Administrador General, Administración y Supervisor.
    """
    message = "No tiene permisos para acceder o editar cotizaciones y clientes."

    def has_permission(self, request: Request, view: View) -> bool:
        if request.method in SAFE_METHODS:
            return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.SUPERVISOR, ROL_CONSULTA])
        return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.SUPERVISOR])


class CanAprobarPresupuestoObra(BasePermission):
    """
    Permite ejecutar la conversión 1-clic de presupuesto a Obra y reserva de stock.
    Exclusivo Administrador General y Administración.
    """
    message = "No tiene permisos para aprobar presupuestos."

    def has_permission(self, request: Request, view: View) -> bool:
        return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION])


class CanViewRentabilidadObra(BasePermission):
    """
    Permite consultar rentabilidad, desviaciones y flujo de caja de una obra.
    Bloquea al Técnico. Permite lectura a Admin General, Administración, Supervisor y Consulta.
    """
    message = "No tiene permisos para consultar la rentabilidad de obras."

    def has_permission(self, request: Request, view: View) -> bool:
        return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.SUPERVISOR, ROL_CONSULTA])


class CanViewAlertasFinancieras(BasePermission):
    """
    Permite consultar el tablero consolidado de vencimientos y cuentas pendientes.
    Solo Administrador General, Administración y Consulta.
    """
    message = "No tiene permisos para consultar las alertas financieras globales."

    def has_permission(self, request: Request, view: View) -> bool:
        return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, ROL_CONSULTA])


class CanManagePagosObra(BasePermission):
    """
    Lectura (GET): Administrador General, Administración y Consulta.
    Registro y anulación de pagos (POST): Exclusivo Administrador General y Administración.
    """
    message = "No tiene permisos para gestionar pagos o cobranzas de obras."

    def has_permission(self, request: Request, view: View) -> bool:
        if request.method in SAFE_METHODS:
            return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, ROL_CONSULTA])
        return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION])


class CanValidateGastoObra(BasePermission):
    """
    Permite aprobar o rechazar gastos operacionales rendidos en obra.
    Exclusivo Administrador General y Administración.
    """
    message = "No tiene permisos para aprobar o rechazar gastos de obra."

    def has_permission(self, request: Request, view: View) -> bool:
        return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION])


class CanManageGastosObra(BasePermission):
    """
    Lectura (GET): Admin General, Administración, Supervisor, Técnico (sus rendiciones) y Consulta.
    Registro (POST): Admin General, Administración, Supervisor y Técnico (en estado PENDIENTE).
    """
    message = "No tiene permisos para consultar o rendir gastos de obra."

    def has_permission(self, request: Request, view: View) -> bool:
        if request.method in SAFE_METHODS:
            return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.SUPERVISOR, Rol.TECNICO, ROL_CONSULTA])
        return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.SUPERVISOR, Rol.TECNICO])


class CanManageObras(BasePermission):
    """
    Lectura (GET): Admin General, Administración, Supervisor, Técnico y Consulta.
    Escritura (POST, PUT, PATCH): Admin General, Administración y Supervisor.
    """
    message = "No tiene permisos para modificar o gestionar obras."

    def has_permission(self, request: Request, view: View) -> bool:
        if request.method in SAFE_METHODS:
            return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.SUPERVISOR, Rol.TECNICO, ROL_CONSULTA])
        return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.SUPERVISOR])


class CanManageTerreno(BasePermission):
    """
    Lectura (GET): Admin General, Administración, Supervisor, Técnico y Consulta.
    Escritura (POST): Admin General, Administración, Supervisor y Técnico.
    """
    message = "No tiene permisos para gestionar operaciones en terreno."

    def has_permission(self, request: Request, view: View) -> bool:
        if request.method in SAFE_METHODS:
            return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.SUPERVISOR, Rol.TECNICO, ROL_CONSULTA])
        return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.SUPERVISOR, Rol.TECNICO])


class CanManageSolicitudes(BasePermission):
    """
    Acceso interno a la bandeja de Solicitudes de Servicio (GET y PATCH).
    Exclusivo Administrador General, Administración y Supervisor de Obras.
    Bloquea acceso anónimo, Técnicos, Bodega y Consulta para proteger datos de contacto.
    """
    message = "No tiene permisos para consultar o gestionar solicitudes de servicio."

    def has_permission(self, request: Request, view: View) -> bool:
        return _tiene_rol(request, [Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.SUPERVISOR])