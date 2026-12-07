import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'Omega.settings')
django.setup()

from django.db import connection


TABLAS_A_LIMPIAR = [
    # Obras y terreno
    'obras_pago',
    'obras_cuenta',
    'obras_gasto',
    'obras_hoja_servicio',
    'obras_horas_trabajadas',
    'obras_obra',
    'obras_detalle_presupuesto',
    'obras_presupuesto',
    'obras_contacto_cliente',
    'obras_cliente_mandante',
    # Compras
    'compras_pago',
    'compras_detalle',
    'compras_documento',
    'compras_contacto_proveedor',
    'compras_proveedor',
    # Logística y auditoría
    'logistica_cardex',
    'logistica_articulos',
    'log_auditoria',
]


def run_clean():
    print("Limpiando tablas operativas de Proyecto Omega...")
    tablas_sql = ", ".join(TABLAS_A_LIMPIAR)
    with connection.cursor() as cursor:
        cursor.execute(f"TRUNCATE TABLE {tablas_sql} RESTART IDENTITY CASCADE;")
    print("Base de datos operativa limpiada con éxito.")


if __name__ == '__main__':
    run_clean()