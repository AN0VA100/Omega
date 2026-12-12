"""
Permisos específicos para el módulo de Compras.
"""
from core.permissions import PermisoPorAccion


class CanAccessCompras(PermisoPorAccion):
    message = "No tiene permisos para acceder al módulo de compras."
    lectura = 'compras.ver'
    escritura = 'compras.registrar'


class CanManagePagosCompra(PermisoPorAccion):
    message = "No tiene permisos para registrar o anular pagos de compras."
    lectura = 'pagos_compra.ver'
    escritura = 'pagos_compra.registrar'
