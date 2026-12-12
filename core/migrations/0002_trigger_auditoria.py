from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [('core', '0001_initial')]

    operations = [
        migrations.RunSQL(
            sql="""
            CREATE OR REPLACE FUNCTION prevent_log_auditoria_mutation()
            RETURNS TRIGGER AS $$
            BEGIN
                RAISE EXCEPTION 'Operación no permitida: la bitácora de auditoría es inmutable.';
            END;
            $$ LANGUAGE plpgsql;

            CREATE TRIGGER trg_prevent_log_auditoria_mutation
            BEFORE UPDATE OR DELETE ON log_auditoria
            FOR EACH ROW EXECUTE PROCEDURE prevent_log_auditoria_mutation();
            """,
            reverse_sql="""
            DROP TRIGGER IF EXISTS trg_prevent_log_auditoria_mutation ON log_auditoria;
            DROP FUNCTION IF EXISTS prevent_log_auditoria_mutation();
            """,
        )
    ]
