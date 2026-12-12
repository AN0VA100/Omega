"""
Matriz de permisos por acción. Los valores por defecto reproducen las reglas del sistema;
PermisoRol solo guarda las excepciones que configura el Administrador General.
"""
from .models import PermisoRol, Rol

A, D, B, S, T, C = (Rol.ADMIN_GENERAL, Rol.ADMINISTRACION, Rol.BODEGA,
                    Rol.SUPERVISOR, Rol.TECNICO, Rol.CONSULTA)
ROLES = (A, D, B, S, T, C)

# codigo: (etiqueta, es_lectura, roles permitidos por defecto)
ACCIONES = {
    'articulos.ver': ('Ver catálogo de artículos', True, (A, D, B, S, T, C)),
    'articulos.editar': ('Crear y editar artículos', False, (A, D, B)),
    'cardex.ver': ('Ver Cardex', True, (A, D, B, S, C)),
    'cardex.registrar': ('Registrar movimientos de Cardex', False, (A, B, T)),
    'mermas.ver': ('Ver mermas', True, (A, D, B, S, C)),
    'mermas.registrar': ('Registrar mermas', False, (A, B)),
    'mermas.resolver': ('Autorizar o rechazar mermas', False, (A, S)),
    'cambios.registrar': ('Registrar cambios de material', False, (A, B)),
    'conteos.ver': ('Ver conteos físicos', True, (A, D, B, S, C)),
    'conteos.registrar': ('Registrar conteo físico', False, (A, B)),
    'compras.ver': ('Ver compras y proveedores', True, (A, D, B, C)),
    'compras.registrar': ('Registrar compras y proveedores', False, (A, D, B)),
    'pagos_compra.ver': ('Ver pagos a proveedores', True, (A, D, B, C)),
    'pagos_compra.registrar': ('Registrar y anular pagos a proveedores', False, (A, D)),
    'cotizaciones.ver': ('Ver clientes y cotizaciones', True, (A, D, S, C)),
    'cotizaciones.editar': ('Editar clientes y cotizaciones', False, (A, D, S)),
    'presupuestos.aprobar': ('Aprobar presupuestos', False, (A, D)),
    'obras.ver': ('Ver obras', True, (A, D, S, T, C)),
    'obras.editar': ('Crear y editar obras', False, (A, D, S)),
    'terreno.ver': ('Ver operaciones en terreno', True, (A, D, S, T, C)),
    'terreno.registrar': ('Registrar operaciones en terreno', False, (A, D, S, T)),
    'gastos.ver': ('Ver gastos de obra', True, (A, D, S, T, C)),
    'gastos.registrar': ('Rendir gastos de obra', False, (A, D, S, T)),
    'gastos.validar': ('Aprobar o rechazar gastos', False, (A, D)),
    'rentabilidad.ver': ('Ver rentabilidad de obras', True, (A, D, S, C)),
    'alertas_financieras.ver': ('Ver alertas y cuentas financieras', True, (A, D, C)),
    'pagos_obra.ver': ('Ver cobranzas de obras', True, (A, D, C)),
    'pagos_obra.registrar': ('Registrar y anular cobranzas', False, (A, D)),
    'solicitudes.gestionar': ('Gestionar solicitudes de servicio', False, (A, D, S)),
    'reportes.ver': ('Ver dashboard y reportes', True, (A, D, B, S, C)),
    'auditoria.ver': ('Consultar bitácora de auditoría', True, (A, D)),
    'usuarios.gestionar': ('Gestionar usuarios', False, (A, D)),
}


def por_defecto(rol: str, codigo: str) -> bool:
    return rol in ACCIONES[codigo][2]


def esta_bloqueado(rol: str, codigo: str) -> bool:
    """Combinaciones no configurables: protegen reglas de negocio y evitan escalar privilegios."""
    if rol == A:
        return True  # el Administrador General no puede quedarse sin acceso
    if codigo == 'usuarios.gestionar':
        return rol != D
    if rol == T:
        return not por_defecto(rol, codigo)  # nunca gana acceso a montos ni a gestión
    if rol == C:
        return not ACCIONES[codigo][1]  # solo lectura
    return False


def permitido(rol: str, codigo: str) -> bool:
    if not esta_bloqueado(rol, codigo):
        fila = PermisoRol.objects.filter(rol__nombre_rol=rol, codigo_accion=codigo).first()
        if fila:
            return fila.permitido
    return por_defecto(rol, codigo)


def matriz() -> list[dict]:
    guardados = {(p.rol.nombre_rol, p.codigo_accion): p.permitido
                 for p in PermisoRol.objects.select_related('rol')}
    filas = []
    for codigo in ACCIONES:
        for rol in ROLES:
            fijo = esta_bloqueado(rol, codigo)
            valor = por_defecto(rol, codigo)
            if not fijo:
                valor = guardados.get((rol, codigo), valor)
            filas.append({'rol': rol, 'codigo_accion': codigo, 'permitido': valor, 'bloqueado': fijo})
    return filas
