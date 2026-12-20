"""Let the read-only query role read stock-count anchors, which worked-out fields use (ADR-29)."""

from django.db import migrations

GRANT = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'syntropy_query') THEN
        GRANT SELECT ON balance_anchors TO syntropy_query;
    END IF;
EXCEPTION WHEN insufficient_privilege THEN
    RAISE NOTICE 'Could not grant balance_anchors to syntropy_query: %', SQLERRM;
END
$$;
"""

REVOKE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'syntropy_query') THEN
        REVOKE SELECT ON balance_anchors FROM syntropy_query;
    END IF;
EXCEPTION WHEN insufficient_privilege THEN
    RAISE NOTICE 'Could not revoke balance_anchors from syntropy_query: %', SQLERRM;
END
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("query", "0001_query_role"),
        ("storage", "0006_balance_anchors"),
    ]

    operations = [migrations.RunSQL(GRANT, REVOKE)]
