"""The read-only role queries run under (spec section 20: least privilege, read-only role).

``syntropy_query`` can't log in and may only SELECT the record and link tables. The app's
own database user is made a member so the query engine can ``SET LOCAL ROLE`` to it for
the length of one query. Creating roles needs the CREATEROLE privilege; where the database
user doesn't have it (some managed hosts), the migration only logs a notice and the engine
falls back to read-only mode alone.
"""

from django.db import migrations

CREATE = """
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'syntropy_query') THEN
        CREATE ROLE syntropy_query NOLOGIN;
    END IF;
    GRANT USAGE ON SCHEMA public TO syntropy_query;
    GRANT SELECT ON business_records, record_relationships TO syntropy_query;
    IF NOT pg_has_role(current_user, 'syntropy_query', 'MEMBER') THEN
        EXECUTE format('GRANT syntropy_query TO %I', current_user);
    END IF;
EXCEPTION WHEN insufficient_privilege THEN
    RAISE NOTICE 'Could not set up the syntropy_query role: %', SQLERRM;
END
$$;
"""

REVOKE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'syntropy_query') THEN
        REVOKE SELECT ON business_records, record_relationships FROM syntropy_query;
    END IF;
EXCEPTION WHEN insufficient_privilege THEN
    RAISE NOTICE 'Could not revoke from syntropy_query: %', SQLERRM;
END
$$;
"""


class Migration(migrations.Migration):
    dependencies = [("storage", "0005_activation")]

    operations = [migrations.RunSQL(CREATE, REVOKE)]
