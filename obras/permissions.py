"""
Permisos granulares para el módulo de Obras y Terreno.
"""
from core.permissions import PermisoPorAccion


class CanAccessCotizacionesObra(PermisoPorAccion):
    message = "No tiene permisos para acceder o editar cotizaciones y clientes."
    lectura = 'cotizaciones.ver'
    escritura = 'cotizaciones.editar'


class CanAprobarPresupuestoObra(PermisoPorAccion):
    message = "No tiene permisos para aprobar presupuestos."
    lectura = 'presupuestos.aprobar'
    escritura = 'presupuestos.aprobar'


class CanViewRentabilidadObra(PermisoPorAccion):
    message = "No tiene permisos para consultar la rentabilidad de obras."
    lectura = 'rentabilidad.ver'
    escritura = 'rentabilidad.ver'


class CanViewAlertasFinancieras(PermisoPorAccion):
    message = "No tiene permisos para consultar las alertas financieras globales."
    lectura = 'alertas_financieras.ver'
    escritura = 'alertas_financieras.ver'


class CanManagePagosObra(PermisoPorAccion):
    message = "No tiene permisos para gestionar pagos o cobranzas de obras."
    lectura = 'pagos_obra.ver'
    escritura = 'pagos_obra.registrar'


class CanValidateGastoObra(PermisoPorAccion):
    message = "No tiene permisos para aprobar o rechazar gastos de obra."
    lectura = 'gastos.validar'
    escritura = 'gastos.validar'


class CanManageGastosObra(PermisoPorAccion):
    message = "No tiene permisos para consultar o rendir gastos de obra."
    lectura = 'gastos.ver'
    escritura = 'gastos.registrar'


class CanManageObras(PermisoPorAccion):
    message = "No tiene permisos para modificar o gestionar obras."
    lectura = 'obras.ver'
    escritura = 'obras.editar'


class CanManageTerreno(PermisoPorAccion):
    message = "No tiene permisos para gestionar operaciones en terreno."
    lectura = 'terreno.ver'
    escritura = 'terreno.registrar'


class CanManageSolicitudes(PermisoPorAccion):
    message = "No tiene permisos para consultar o gestionar solicitudes de servicio."
    lectura = 'solicitudes.gestionar'
    escritura = 'solicitudes.gestionar'
