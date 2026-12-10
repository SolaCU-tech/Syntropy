"""Filled-in values (ADR-32) are required by the store, not the database trigger.

A bulk import inserts its rows first and fills in blank filled-in values once every record
and link is in place, inside the same transaction; the store then checks they are there.
Versions published before this keep the rules they were compiled with.
"""

from django.db import migrations

FORWARD = r"""
CREATE OR REPLACE FUNCTION storage_compile_field_rules(version_id uuid, content jsonb) RETURNS void AS $$
    INSERT INTO storage_field_rules (schema_version_id, table_id, allowed, fields)
    SELECT version_id,
           t.value ->> 'id',
           coalesce(jsonb_object_agg(f.value ->> 'id', true)
                    FILTER (WHERE f.value ->> 'type' <> 'reference'), '{}'),
           coalesce(jsonb_agg(jsonb_strip_nulls(jsonb_build_object(
               'id', f.value ->> 'id',
               'type', f.value ->> 'type',
               -- A filled-in value (ADR-32) may arrive blank in a bulk import and is filled
               -- in by the store inside the same transaction, which checks it is there.
               'required', coalesce((f.value ->> 'required')::boolean, false)
                           AND coalesce(f.value #>> '{rule,kind}', '') <> 'fill',
               'options', CASE WHEN jsonb_typeof(f.value -> 'options') = 'array' THEN
                              (SELECT jsonb_object_agg(o.value ->> 'key', true)
                               FROM jsonb_array_elements(f.value -> 'options') AS o)
                          END,
               'max_length', coalesce((f.value ->> 'max_length')::int,
                                      CASE WHEN f.value ->> 'type' = 'text' THEN 10000 END),
               'min', f.value ->> 'min_value',
               'max', f.value ->> 'max_value',
               'scale', CASE WHEN f.value ->> 'type' = 'decimal'
                             THEN coalesce((f.value ->> 'scale')::int, 0) END,
               'precision', CASE WHEN f.value ->> 'type' = 'decimal'
                                 THEN coalesce((f.value ->> 'precision')::int, 28) END
           ))) FILTER (WHERE f.value ->> 'type' <> 'reference'), '[]')
    FROM jsonb_array_elements(content -> 'tables') AS t,
         jsonb_array_elements(t.value -> 'fields') AS f
    GROUP BY t.value ->> 'id'
    ON CONFLICT DO NOTHING;
$$ LANGUAGE sql;
"""

BACKWARD = r"""
CREATE OR REPLACE FUNCTION storage_compile_field_rules(version_id uuid, content jsonb) RETURNS void AS $$
    INSERT INTO storage_field_rules (schema_version_id, table_id, allowed, fields)
    SELECT version_id,
           t.value ->> 'id',
           coalesce(jsonb_object_agg(f.value ->> 'id', true)
                    FILTER (WHERE f.value ->> 'type' <> 'reference'), '{}'),
           coalesce(jsonb_agg(jsonb_strip_nulls(jsonb_build_object(
               'id', f.value ->> 'id',
               'type', f.value ->> 'type',
               'required', coalesce((f.value ->> 'required')::boolean, false),
               'options', CASE WHEN jsonb_typeof(f.value -> 'options') = 'array' THEN
                              (SELECT jsonb_object_agg(o.value ->> 'key', true)
                               FROM jsonb_array_elements(f.value -> 'options') AS o)
                          END,
               'max_length', coalesce((f.value ->> 'max_length')::int,
                                      CASE WHEN f.value ->> 'type' = 'text' THEN 10000 END),
               'min', f.value ->> 'min_value',
               'max', f.value ->> 'max_value',
               'scale', CASE WHEN f.value ->> 'type' = 'decimal'
                             THEN coalesce((f.value ->> 'scale')::int, 0) END,
               'precision', CASE WHEN f.value ->> 'type' = 'decimal'
                                 THEN coalesce((f.value ->> 'precision')::int, 28) END
           ))) FILTER (WHERE f.value ->> 'type' <> 'reference'), '[]')
    FROM jsonb_array_elements(content -> 'tables') AS t,
         jsonb_array_elements(t.value -> 'fields') AS f
    GROUP BY t.value ->> 'id'
    ON CONFLICT DO NOTHING;
$$ LANGUAGE sql;
"""


class Migration(migrations.Migration):
    dependencies = [("storage", "0008_worked_out_fields")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
