from django.db import migrations


def precargar(apps, schema_editor):
    """Guarda la matriz vigente para los roles que ya existen (no crea roles)."""
    from core.permisos import ACCIONES, esta_bloqueado, por_defecto
    Rol = apps.get_model('core', 'Rol')
    PermisoRol = apps.get_model('core', 'PermisoRol')
    for rol in Rol.objects.all():
        for codigo in ACCIONES:
            if not esta_bloqueado(rol.nombre_rol, codigo):
                PermisoRol.objects.get_or_create(
                    rol=rol, codigo_accion=codigo,
                    defaults={'permitido': por_defecto(rol.nombre_rol, codigo)},
                )


class Migration(migrations.Migration):
    dependencies = [('core', '0004_permisorol')]
    operations = [migrations.RunPython(precargar, migrations.RunPython.noop)]
