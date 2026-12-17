"""Seal ordered experiment checks and each successful answer's complete evaluation."""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

TENANT = "org_id = nullif(current_setting('app.org_id', true),'')::uuid"


def upgrade() -> None:
    op.execute("""ALTER TABLE experiments
        ADD COLUMN check_count integer NOT NULL DEFAULT 0,
        ADD COLUMN check_profile jsonb,
        ADD CONSTRAINT ck_experiments_check_profile CHECK (
            (check_count=0 AND check_profile IS NULL) OR
            (check_count BETWEEN 1 AND 4 AND check_profile IS NOT NULL AND
                jsonb_typeof(check_profile)='object' AND
                check_profile = jsonb_build_object('version',1,
                    'json_check_max_bytes',(check_profile->>'json_check_max_bytes')::integer,
                    'schema_max_bytes',(check_profile->>'schema_max_bytes')::integer,
                    'schema_max_depth',(check_profile->>'schema_max_depth')::integer) AND
                check_profile ?& ARRAY['json_check_max_bytes','schema_max_bytes','schema_max_depth']
                AND (check_profile->'json_check_max_bytes') BETWEEN '1'::jsonb AND '65536'::jsonb
                AND (check_profile->'schema_max_bytes') BETWEEN '1'::jsonb AND '16384'::jsonb
                AND (check_profile->'schema_max_depth') BETWEEN '1'::jsonb AND '10'::jsonb))""")
    op.execute("""CREATE TABLE experiment_checks (
        org_id uuid NOT NULL, experiment_id uuid NOT NULL,
        position integer NOT NULL CHECK (position BETWEEN 1 AND 4),
        kind text NOT NULL, expected_column text, schema_text text,
        CONSTRAINT pk_experiment_checks PRIMARY KEY (org_id, experiment_id, position),
        CONSTRAINT fk_experiment_checks_org_id_experiments FOREIGN KEY (org_id,experiment_id)
            REFERENCES experiments(org_id,id) ON DELETE CASCADE,
        CONSTRAINT ck_experiment_checks_shape CHECK (
            (kind IN ('exact','contains') AND expected_column IS NOT NULL
                AND octet_length(expected_column) BETWEEN 1 AND 300 AND schema_text IS NULL)
            OR (kind='json_valid' AND expected_column IS NULL AND schema_text IS NULL)
            OR (kind='json_schema' AND expected_column IS NULL AND schema_text IS NOT NULL
                AND octet_length(schema_text) BETWEEN 1 AND 16384)))""")
    op.execute("""CREATE TABLE check_results (
        org_id uuid NOT NULL, experiment_id uuid NOT NULL, result_id uuid NOT NULL,
        position integer NOT NULL, generation integer NOT NULL CHECK (generation>0),
        passed boolean, detail_code text,
        CONSTRAINT pk_check_results PRIMARY KEY (org_id, result_id, position),
        CONSTRAINT fk_check_results_org_id_results FOREIGN KEY (org_id,result_id)
            REFERENCES results(org_id,id) ON DELETE CASCADE,
        CONSTRAINT fk_check_results_org_id_experiment_checks
            FOREIGN KEY (org_id,experiment_id,position)
            REFERENCES experiment_checks(org_id,experiment_id,position) ON DELETE CASCADE,
        CONSTRAINT ck_check_results_detail CHECK (
            CASE WHEN passed IS TRUE THEN detail_code IS NULL
                 WHEN passed IS FALSE THEN detail_code IS NOT NULL AND detail_code IN
                    ('exact_mismatch','not_contained','empty_output','json_invalid',
                     'json_too_large','schema_mismatch')
                 ELSE detail_code IS NOT NULL AND detail_code IN
                    ('evaluation_limit','evaluator_error') END))""")
    op.execute("""CREATE INDEX ix_check_results_experiment
        ON check_results(org_id,experiment_id,position)""")

    for table in ("experiment_checks", "check_results"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC, benchpress_app, benchpress_worker")
        op.execute(f"GRANT SELECT ON {table} TO benchpress_app, benchpress_worker")
        op.execute(f"CREATE POLICY tenant ON {table} USING ({TENANT}) WITH CHECK ({TENANT})")
    op.execute("GRANT INSERT ON experiment_checks TO benchpress_app")
    op.execute("GRANT INSERT ON check_results TO benchpress_worker")
    op.execute("""CREATE POLICY launch_check ON experiment_checks AS RESTRICTIVE
        FOR INSERT TO benchpress_app WITH CHECK (EXISTS (
            SELECT FROM experiments e
            WHERE (e.org_id,e.id)=(experiment_checks.org_id,experiment_checks.experiment_id)
            AND e.created_by=nullif(current_setting('app.user_id',true),'')::uuid
            AND e.status='queued' AND experiment_checks.position<=e.check_count))""")
    op.execute("""CREATE POLICY claimed_check ON check_results AS RESTRICTIVE
        FOR INSERT TO benchpress_worker WITH CHECK (EXISTS (
            SELECT FROM results r
            JOIN experiment_cells c ON (c.org_id,c.id)=(r.org_id,r.cell_id)
            JOIN experiments e ON (e.org_id,e.id)=(c.org_id,c.experiment_id)
            JOIN job_queue j ON (j.org_id,j.cell_id)=(c.org_id,c.id)
            WHERE (r.org_id,r.id)=(check_results.org_id,check_results.result_id)
              AND r.status='succeeded' AND r.attempts=check_results.generation
              AND e.id=check_results.experiment_id AND e.dataset_id=r.dataset_id
              AND c.status='running' AND e.status IN ('running','cancelling')
              AND j.state='running' AND j.lease_until>clock_timestamp()
              AND j.id=nullif(current_setting('app.claim_id',true),'')::uuid
              AND j.claim_token=nullif(current_setting('app.claim_token',true),'')::bigint))""")

    # K immutable, unique positions in 1..K leave no slot for a later app transaction,
    # including a second transaction while the experiment is still queued.
    op.execute("""CREATE FUNCTION public.seal_experiment_checks() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $$
        BEGIN
            IF NEW.check_count <> (SELECT count(*) FROM public.experiment_checks d
                WHERE (d.org_id,d.experiment_id)=(NEW.org_id,NEW.id)) THEN
                RAISE EXCEPTION 'incomplete experiment checks' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION public.seal_experiment_checks() FROM PUBLIC")
    op.execute("""CREATE CONSTRAINT TRIGGER seal_experiment_checks AFTER INSERT ON experiments
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.check_count>0)
        EXECUTE FUNCTION public.seal_experiment_checks()""")

    # The ledger protects measured results. Fake runs have no ledger. Protect both paths
    # without adding work to pending row initialization or cancellation of pending rows.
    op.execute("""CREATE FUNCTION public.guard_checked_success() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $$
        DECLARE n integer;
        BEGIN
            SELECT e.check_count INTO n FROM public.experiment_cells c
                JOIN public.experiments e ON (e.org_id,e.id)=(c.org_id,c.experiment_id)
                WHERE (c.org_id,c.id)=(NEW.org_id,NEW.cell_id);
            IF n IS NULL OR (n>0 AND (TG_OP='INSERT' OR OLD.status<>'running'
               OR NEW.attempts<=0 OR OLD.attempts<>NEW.attempts)) THEN
                RAISE EXCEPTION 'invalid checked success transition' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION public.guard_checked_success() FROM PUBLIC")
    op.execute("""CREATE TRIGGER guard_checked_insert BEFORE INSERT ON results
        FOR EACH ROW WHEN (NEW.status='succeeded')
        EXECUTE FUNCTION public.guard_checked_success()""")
    op.execute("""CREATE TRIGGER guard_checked_update BEFORE UPDATE ON results
        FOR EACH ROW WHEN (OLD.status='succeeded' OR NEW.status='succeeded')
        EXECUTE FUNCTION public.guard_checked_success()""")

    # The claim is checked at insertion. A terminal callback may close the job before
    # COMMIT. Check only the final immutable set here, failing closed on a hidden parent.
    op.execute("""CREATE FUNCTION public.seal_check_results() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $$
        DECLARE n integer; experiment uuid; dataset uuid; reservation uuid;
        BEGIN
            SELECT e.check_count,e.id,e.dataset_id,c.reservation_id
                INTO n,experiment,dataset,reservation
                FROM public.experiment_cells c
                JOIN public.experiments e ON (e.org_id,e.id)=(c.org_id,c.experiment_id)
                WHERE (c.org_id,c.id)=(NEW.org_id,NEW.cell_id);
            IF n IS NULL OR (n>0 AND (dataset<>NEW.dataset_id OR n<>(
                SELECT count(*) FROM public.check_results cr
                WHERE cr.org_id=NEW.org_id AND cr.experiment_id=experiment AND cr.result_id=NEW.id
                AND cr.generation=NEW.attempts AND cr.position BETWEEN 1 AND n))) THEN
                RAISE EXCEPTION 'incomplete check results' USING ERRCODE='23514';
            END IF;
            -- CompletionResult includes usage. Failures with estimated cost settle at close.
            IF n>0 AND (NEW.output_text IS NULL OR (reservation IS NOT NULL AND NOT EXISTS (
                SELECT FROM public.budget_ledger a
                WHERE a.kind='actual' AND a.org_id=NEW.org_id AND a.reservation_id=reservation
                  AND a.result_id=NEW.id AND a.generation=NEW.attempts
                  AND a.cell_id=NEW.cell_id AND a.experiment_id=experiment
                  AND a.result_status=NEW.status AND a.basis='measured'
                  AND a.basis=NEW.cost_basis AND a.amount_usd=NEW.cost_usd))) THEN
                RAISE EXCEPTION 'incomplete checked success' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION public.seal_check_results() FROM PUBLIC")
    op.execute("""CREATE CONSTRAINT TRIGGER seal_check_results AFTER UPDATE ON results
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.status='succeeded')
        EXECUTE FUNCTION public.seal_check_results()""")


def downgrade() -> None:
    # Validate every tenant including rows invisible to the owner under FORCE RLS.
    op.execute(
        "LOCK TABLE experiments, experiment_cells, results, experiment_checks, "
        "check_results IN ACCESS EXCLUSIVE MODE"
    )
    op.execute("ALTER TABLE experiments ADD CONSTRAINT require_no_checks CHECK (check_count=0)")
    op.execute("DROP TRIGGER seal_check_results ON results")
    op.execute("DROP TRIGGER guard_checked_update ON results")
    op.execute("DROP TRIGGER guard_checked_insert ON results")
    op.execute("DROP TRIGGER seal_experiment_checks ON experiments")
    op.execute("DROP FUNCTION public.seal_check_results()")
    op.execute("DROP FUNCTION public.guard_checked_success()")
    op.execute("DROP FUNCTION public.seal_experiment_checks()")
    op.drop_table("check_results")
    op.drop_table("experiment_checks")
    op.execute("ALTER TABLE experiments DROP COLUMN check_profile, DROP COLUMN check_count")
