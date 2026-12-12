"""
Permisos analíticos y gerenciales para el módulo de Reportes.
"""
from core.permissions import PermisoPorAccion


class CanViewDashboard(PermisoPorAccion):
    message = "Acceso denegado. El perfil Técnico no tiene autorización para visualizar reportes gerenciales."
    lectura = 'reportes.ver'
    escritura = None
