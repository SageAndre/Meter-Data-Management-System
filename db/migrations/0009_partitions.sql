-- Monthly partition management (PS-P3, R-08). Run by a scheduled job as mdms_owner.

CREATE FUNCTION ops.partitioned_tables() RETURNS TABLE (parent regclass)
  LANGUAGE sql STABLE AS $$
  SELECT c.oid::regclass
    FROM pg_partitioned_table p JOIN pg_class c ON c.oid = p.partrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname IN ('audit','ingest','decoding','observation');
$$;

-- Creates monthly partitions covering [p_from, p_to). Existing ones are skipped.
-- If the DEFAULT partition already holds rows for a month, PostgreSQL refuses to create that partition:
-- that is the intended block until the R-08 recovery procedure has been run.
CREATE FUNCTION ops.ensure_monthly_partitions(p_from date, p_to date) RETURNS integer
  LANGUAGE plpgsql AS $$
DECLARE
  t regclass; m date; v_name text; v_schema text; v_rel text; n integer := 0;
BEGIN
  FOR t IN SELECT parent FROM ops.partitioned_tables() LOOP
    SELECT nspname, relname INTO v_schema, v_rel FROM pg_class c JOIN pg_namespace ns ON ns.oid = c.relnamespace WHERE c.oid = t;
    m := date_trunc('month', p_from)::date;
    WHILE m < p_to LOOP
      v_name := format('%s_%s', v_rel, to_char(m, 'YYYYMM'));
      IF to_regclass(format('%I.%I', v_schema, v_name)) IS NULL THEN
        EXECUTE format('CREATE TABLE %I.%I PARTITION OF %s FOR VALUES FROM (%L) TO (%L)',
                       v_schema, v_name, t, m::timestamptz, (m + interval '1 month')::timestamptz);
        n := n + 1;
      END IF;
      m := (m + interval '1 month')::date;
    END LOOP;
  END LOOP;
  RETURN n;
END $$;

-- Daily check: rows in any DEFAULT partition (alert when non-empty) and missing future months.
CREATE FUNCTION ops.partition_health(p_months_ahead integer DEFAULT 3)
  RETURNS TABLE (parent regclass, issue text, detail text)
  LANGUAGE plpgsql STABLE AS $$
DECLARE t regclass; d regclass; c bigint; m date; v_schema text; v_rel text;
BEGIN
  FOR t IN SELECT p.parent FROM ops.partitioned_tables() p LOOP
    SELECT i.inhrelid::regclass INTO d FROM pg_inherits i JOIN pg_class k ON k.oid = i.inhrelid
     WHERE i.inhparent = t AND k.relname LIKE '%\_default';
    IF d IS NOT NULL THEN
      EXECUTE format('SELECT count(*) FROM %s', d) INTO c;
      IF c > 0 THEN
        parent := t; issue := 'default_partition_not_empty'; detail := c::text || ' rows'; RETURN NEXT;
      END IF;
    END IF;
    SELECT nspname, relname INTO v_schema, v_rel FROM pg_class k JOIN pg_namespace ns ON ns.oid = k.relnamespace WHERE k.oid = t;
    m := date_trunc('month', now())::date;
    FOR i IN 0..p_months_ahead LOOP
      IF to_regclass(format('%I.%I_%s', v_schema, v_rel, to_char(m, 'YYYYMM'))) IS NULL THEN
        parent := t; issue := 'missing_partition'; detail := to_char(m, 'YYYY-MM'); RETURN NEXT;
      END IF;
      m := (m + interval '1 month')::date;
    END LOOP;
  END LOOP;
END $$;

-- R-08 recovery: move rows of one month out of DEFAULT into a new partition, verified, in one transaction.
CREATE FUNCTION ops.recover_default_partition(p_parent regclass, p_month date) RETURNS bigint
  LANGUAGE plpgsql AS $$
DECLARE
  v_schema text; v_rel text; v_default regclass; v_key text; v_new text; v_from timestamptz; v_to timestamptz;
  v_before bigint; v_after bigint; v_hash_before text; v_hash_after text;
BEGIN
  SELECT nspname, relname INTO v_schema, v_rel FROM pg_class k JOIN pg_namespace ns ON ns.oid = k.relnamespace WHERE k.oid = p_parent;
  v_default := format('%I.%I', v_schema, v_rel || '_default')::regclass;
  SELECT a.attname INTO v_key FROM pg_partitioned_table pt
    JOIN pg_attribute a ON a.attrelid = pt.partrelid AND a.attnum = pt.partattrs[0]
   WHERE pt.partrelid = p_parent;
  v_from := date_trunc('month', p_month)::timestamptz; v_to := v_from + interval '1 month';
  v_new := format('%s_%s', v_rel, to_char(v_from, 'YYYYMM'));

  EXECUTE format('SELECT count(*), md5(string_agg(t::text, '','' ORDER BY t::text)) FROM %s t WHERE %I >= %L AND %I < %L',
                 v_default, v_key, v_from, v_key, v_to) INTO v_before, v_hash_before;
  EXECUTE format('CREATE TABLE %I.%I (LIKE %s INCLUDING DEFAULTS INCLUDING CONSTRAINTS)', v_schema, v_new, p_parent);
  EXECUTE format('INSERT INTO %I.%I SELECT * FROM %s WHERE %I >= %L AND %I < %L',
                 v_schema, v_new, v_default, v_key, v_from, v_key, v_to);
  EXECUTE format('ALTER TABLE %s DISABLE TRIGGER USER', v_default);
  EXECUTE format('DELETE FROM %s WHERE %I >= %L AND %I < %L', v_default, v_key, v_from, v_key, v_to);
  EXECUTE format('ALTER TABLE %s ENABLE TRIGGER USER', v_default);
  EXECUTE format('ALTER TABLE %s ATTACH PARTITION %I.%I FOR VALUES FROM (%L) TO (%L)',
                 p_parent, v_schema, v_new, v_from, v_to);
  EXECUTE format('SELECT count(*), md5(string_agg(t::text, '','' ORDER BY t::text)) FROM %I.%I t', v_schema, v_new)
    INTO v_after, v_hash_after;
  IF v_before <> v_after OR v_hash_before IS DISTINCT FROM v_hash_after THEN
    RAISE EXCEPTION 'recovery verification failed for % %', p_parent, p_month;
  END IF;
  INSERT INTO audit.audit_log (actor_kind, action, entity_schema, entity_table, after)
  VALUES ('system', 'partition.recover_default', v_schema, v_rel,
          jsonb_build_object('month', to_char(v_from, 'YYYY-MM'), 'rows', v_after, 'hash', v_hash_after));
  RETURN v_after;
END $$;
REVOKE ALL ON FUNCTION ops.ensure_monthly_partitions(date, date), ops.partition_health(integer),
                       ops.recover_default_partition(regclass, date) FROM PUBLIC;

-- Initial months: from the start of 2025 (sample history) to three months ahead.
SELECT ops.ensure_monthly_partitions('2025-01-01', (date_trunc('month', now()) + interval '4 months')::date);
